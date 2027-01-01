"""Peer-to-peer node: sync, block and transaction relay, block production."""

import protocol
import re
import json
import collections
import threading
import random
import time
import requests
import hashlib
import os
import ipaddress
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from network.safety import (
    is_safe_peer_url, url_peer_bem_formada, url_peer_canonica, ips_do_peer, rede_do_ip, get_limitado, post_json_limitado,
    MAX_RESP_BYTES_PEQUENA, MAX_RESP_BYTES_BLOCO, MAX_RESP_BYTES_LOTE,
)

from ecdsa import VerifyingKey, SECP256k1, BadSignatureError

from ledger.ledger import Ledger, pubkey_to_address, is_valid_address_format, is_valid_address_format_legado
from ledger.crypto_lock import CRYPTO_LOCK
from ledger.phases import get_phase_for_mined, sorteio_do_seed, MAX_SUPPLY
from ledger.pow_hash import memory_hard_hexdigest
from ledger.limits import tx_within_limits, tx_canonica, block_within_limits, bloco_com_campos_conhecidos, assinatura_baixo_s
from ledger import pq, rules_v2 as regras_v2

_TRANSFERENCIAS = ("transfer", "transfer2")
_VITORIAS = ("mint", "mint2")


def _dentro_dos_limites(tx):
    return regras_v2.canonica(tx) if regras_v2.eh_v2(tx) else tx_within_limits(tx)
from ledger.block import Block
from ledger import producers as produtores
from p2p.transfer_limit import LimiteTransferencias
MIN_PRIMEIRA_TRANSFERENCIA_MICRO = 10_000

DISCO_RESERVA_TRANSFERENCIA = 2 * 1024 ** 3
DISCO_RESERVA_MINT = 512 * 1024 ** 2
_DISCO_CACHE = [0.0, None]


def disco_livre(agora=None):
    import shutil
    agora = time.time() if agora is None else agora
    if _DISCO_CACHE[1] is None or agora - _DISCO_CACHE[0] > 20:
        try:
            livre = shutil.disk_usage(os.path.dirname(os.path.abspath(__file__)) + "/../ledger").free
        except OSError:
            livre = None
        _DISCO_CACHE[0], _DISCO_CACHE[1] = agora, livre
    return _DISCO_CACHE[1]


def disco_abaixo_de(reserva):
    livre = disco_livre()
    return livre is not None and livre < reserva
from ledger.chain import MINT_REWARD, Blockchain, MSG_BLOCO_ORFAO, MSG_BLOCO_JA_CONHECIDO, MSG_BLOCO_FUTURO, MSG_BLOCO_SEM_ESPACO, MSG_BLOCO_LONGE, MSG_BLOCO_OCUPADO

PEERS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "p2p", "peers.json")
BANNED_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "p2p", "banned.json")

MAX_INVALID = 5
MAX_INVALID_USUARIO = 20
BAN_USUARIO_SEGUNDOS = 300
MAX_INVALID_SEEN_POR_PEER = 1000
BAN_TIME_SECONDS = 600
ESTADO_TTL_S = 3600.0
MAX_ORIGENS_RASTREADAS = 10000
MAX_BANIDOS = 10000
MAX_BUSCA_FALHOU = 2048
BAN_FLUSH_INTERVALO_S = 5.0
PODA_INTERVALO_S = 20.0

MAX_BLOCKS_PER_SYNC = 50
SYNC_LOTES_POR_CHAMADA = 40
SYNC_TEMPO_MAX_S = 30.0
MAX_BROADCAST_WORKERS = 8
BLOCO_WORKERS_COMPROVADOS = 8
BLOCO_WORKERS_NOVOS = 24
ENVIO_TIMEOUT_NOVO = 2.0
ENVIO_TIMEOUT = 3.0
PEER_COMPROVADO_TTL = 600.0
TX_FANOUT = 8
BLOCK_RELAY_FANOUT = 8
SYNC_PEERS_POR_RODADA = 8
MAX_FILA_BROADCAST_TX = 2000
MAX_FILA_BROADCAST_BLOCO = 2000
ENVIO_LENTO_S = 2.0
ENVIO_FALHAS_PARA_PAUSAR = 2
LIMITE_REORG_MEMPOOL = 20000
ENVIO_PAUSA_INICIAL = 30.0
ENVIO_PAUSA_MAX = 600.0
ENVIO_FALHAS_PARA_REMOVER = 10
_HASH_HEX = re.compile(r"[0-9a-f]{64}")
_MOTIVO = threading.local()
_REHASH_SEM = threading.BoundedSemaphore(4)
_PEERS_LOCK = threading.RLock()
MAX_PEERS_POR_IP = 3
MAX_PEERS_POR_REDE = 8
_REHASH_FILA = threading.BoundedSemaphore(4 + 8)
_LOG_LOCK = threading.Lock()
_LOG_ESTADO = {}
LOG_MAX_POR_JANELA = 5
LOG_JANELA_S = 10.0


MSG_BLOCO_NAO_GRAVADO = "could not persist the block"

_BLOCO_RECUSA_BENIGNA = (MSG_BLOCO_ORFAO, MSG_BLOCO_JA_CONHECIDO, MSG_BLOCO_SEM_ESPACO, MSG_BLOCO_FUTURO,
                         MSG_BLOCO_LONGE, MSG_BLOCO_NAO_GRAVADO, MSG_BLOCO_OCUPADO)


def _rejeicao_maliciosa(msg):
    return msg not in _BLOCO_RECUSA_BENIGNA


def _benigno():
    _MOTIVO.benigno = True


def _recusa(motivo, benigno=False):
    _MOTIVO.motivo = motivo
    if benigno:
        _MOTIVO.benigno = True
    return False


def _log_limitado(chave, texto):
    agora = time.time()
    with _LOG_LOCK:
        e = _LOG_ESTADO.get(chave)
        if e is None or agora - e[0] >= LOG_JANELA_S:
            resumo = e[2] if e else 0
            _LOG_ESTADO[chave] = [agora, 1, 0]
            if len(_LOG_ESTADO) > 512:
                _LOG_ESTADO.clear()
            pre = f"({resumo} similar messages omitted) " if resumo else ""
            print(pre + texto)
            return
        if e[1] < LOG_MAX_POR_JANELA:
            e[1] += 1
            print(texto)
        else:
            e[2] += 1
_SAUDE_LOCK = threading.Lock()

BUSCA_PEERS_POR_TENTATIVA = 3
BUSCA_MAX_EM_ANDAMENTO = 32
BUSCA_MAX_PROFUNDIDADE = 64
BUSCA_MAX_LOTES = 32
BUSCA_MAX_BYTES = 32 * 1024 * 1024
BUSCA_TEMPO_MAX_S = 180.0
BUSCA_ESPERA_APOS_FALHA = 60.0


class FilaLimitada:
    """Background sender with a hard limit on pending tasks."""
    OCIOSO_S = 20.0

    def __init__(self, workers, teto, ocioso_s=None):
        self._max = workers
        self._teto = teto
        self._ocioso = self.OCIOSO_S if ocioso_s is None else ocioso_s
        self._fila = collections.deque()
        self._cond = threading.Condition()
        self._em_execucao = 0
        self._vivos = 0
        self._livres = 0
        self.descartadas = 0

    def vivos(self):
        with self._cond:
            return self._vivos

    def pendentes(self):
        with self._cond:
            return len(self._fila) + self._em_execucao

    def tentar_enviar(self, fn, *args):
        with self._cond:
            if len(self._fila) >= self._teto:
                self._fila.popleft()
                self.descartadas += 1
            self._fila.append((fn, args))
            if len(self._fila) > self._livres and self._vivos < self._max:
                self._vivos += 1
                threading.Thread(target=self._trabalhar, daemon=True).start()
            else:
                self._cond.notify()
        return True

    def _trabalhar(self):
        while True:
            with self._cond:
                while not self._fila:
                    self._livres += 1
                    acordou = self._cond.wait(timeout=self._ocioso)
                    self._livres -= 1
                    if not acordou and not self._fila:
                        self._vivos -= 1
                        return
                fn, args = self._fila.pop()
                self._em_execucao += 1
            try:
                fn(*args)
            except Exception:
                pass
            finally:
                with self._cond:
                    self._em_execucao -= 1


MAX_PEERS = 200
MAX_PEERS_POR_HOST = 3
MAX_NEW_PEERS_PER_DISCOVERY = 20

SEED_NODES = ["https://ameixacoin.duckdns.org"]


def _seeds_do_operador(caminho=None):
    """Extra seed nodes: config/seeds.json (shipped with the release) and config/my-seeds.json (the user's own
    list, outside the signed release), or the file named in AMEIXA_SEEDS_FILE."""
    from network.safety import url_peer_bem_formada
    pasta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config")
    arquivos = [caminho or os.environ.get("AMEIXA_SEEDS_FILE")] if (caminho or os.environ.get("AMEIXA_SEEDS_FILE")) \
        else [os.path.join(pasta, "seeds.json"), os.path.join(pasta, "my-seeds.json")]
    saida = []
    for arq in arquivos:
        try:
            with open(arq) as f:
                dados = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(dados, list):
            continue
        for u in dados:
            if isinstance(u, str) and url_peer_bem_formada(u) and u not in saida:
                saida.append(u)
    return saida[:20]


for _extra in _seeds_do_operador():
    if _extra not in SEED_NODES:
        SEED_NODES.append(_extra)


MAX_ALTURA_ANUNCIADA = 100_000_000


class P2PNode:
    """Peer-to-peer node."""
    invalid_ts = None
    _ult_poda = 0.0
    _ult_flush = 0.0
    _ban_sujo = False
    _ult_ok = None
    _block_pool_bons = None
    _ban_lock = threading.RLock()
    ban_temp = None
    def __init__(self, mempool, chain, ledger=None):
        self.mempool = mempool
        self.chain = chain
        self.ledger = ledger
        self.lock = threading.Lock()
        self._rec_lock = threading.RLock()
        self._limite_tx = LimiteTransferencias()

        self._broadcast_pool = FilaLimitada(MAX_BROADCAST_WORKERS, MAX_FILA_BROADCAST_TX)
        self._block_pool = FilaLimitada(BLOCO_WORKERS_NOVOS, MAX_FILA_BROADCAST_BLOCO)
        self._block_pool_bons = FilaLimitada(BLOCO_WORKERS_COMPROVADOS, MAX_FILA_BROADCAST_BLOCO)

        self._busca_pool = FilaLimitada(4, 64)
        self._busca_andamento = set()
        self._busca_falhou = {}
        self._busca_lock = threading.Lock()

        self.peers = self._load_peers()

        self._add_seed_nodes()

        self.last_sync = {}

        self.invalid_counter = {}
        self.invalid_seen = {}

        self._ban_lock = threading.RLock()
        self.banned_until = self._load_bans()
        self.ban_temp = {}

        t = threading.Thread(target=self._sync_loop, daemon=True)
        t.start()


    def _load_json(self, path, default):
        try:
            if not os.path.exists(path):
                with open(path, "w") as f:
                    json.dump(default, f)
                return default

            with open(path, "r") as f:
                return json.load(f)

        except Exception:
            return default

    def _save_json(self, path, data):
        import tempfile
        d = os.path.dirname(path) or "."
        fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=d)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, path)
        except Exception:
            try: os.unlink(tmp)
            except Exception: pass
            raise


    def _load_peers(self):
        brutos = self._load_json(PEERS_FILE, [])
        if not isinstance(brutos, list):
            return []
        bons = []
        for u in brutos:
            if isinstance(u, str):
                u = u.rstrip("/")
                if not url_peer_bem_formada(u):
                    continue
                u = url_peer_canonica(u)
                if url_peer_bem_formada(u) and u not in bons:
                    bons.append(u)
        bons = bons[:MAX_PEERS]
        if bons != brutos:
            try:
                self._save_json(PEERS_FILE, bons)
            except Exception:
                pass
        return bons

    def _save_peers(self):
        with _PEERS_LOCK:
            self._save_json(PEERS_FILE, list(self.peers))

    def _add_seed_nodes(self):
        changed = False

        for seed in SEED_NODES:
            if seed not in self.peers and self._is_safe_peer_url(seed):
                print(f"[P2P] Adding seed node {seed}")
                with _PEERS_LOCK:
                    self.peers.append(seed)
                changed = True

        if changed:
            self._save_peers()

    def _is_safe_peer_url(self, url: str) -> bool:
        """Reject peer URLs that point to private or reserved addresses."""
        return is_safe_peer_url(url, anuncio=True)

    def add_peer(self, url: str):
        url = url.rstrip("/")
        if not self._is_safe_peer_url(url):
            return False
        url = url_peer_canonica(url)
        if not url_peer_bem_formada(url):
            return False
        ips = ips_do_peer(url, anuncio=True)
        conhecidos0 = self.__dict__.setdefault("_peer_ips", {})
        for p in [p for p in list(self.peers) if p not in conhecidos0]:
            conhecidos0[p] = ips_do_peer(p, anuncio=True)
        with _PEERS_LOCK:
            if url in self.peers:
                return True
            if len(self.peers) >= MAX_PEERS:
                return False
            host = urlparse(url).hostname
            if sum(1 for p in self.peers if urlparse(p).hostname == host) >= MAX_PEERS_POR_HOST:
                return False
            conhecidos = self.__dict__.setdefault("_peer_ips", {})
            por_ip, por_rede = {}, {}
            for p in self.peers:
                for ip in conhecidos.get(p, ()):
                    por_ip[ip] = por_ip.get(ip, 0) + 1
                    r = rede_do_ip(ip)
                    if r:
                        por_rede[r] = por_rede.get(r, 0) + 1
            if any(por_ip.get(ip, 0) >= MAX_PEERS_POR_IP for ip in ips):
                return False
            if any(por_rede.get(rede_do_ip(ip), 0) >= MAX_PEERS_POR_REDE for ip in ips if rede_do_ip(ip)):
                return False
            self.peers.append(url)
            conhecidos[url] = ips
            self._save_peers()
        return True

    def list_peers(self):
        return list(self.peers)


    def _load_bans(self):
        d = self._load_json(BANNED_FILE, {})
        if not isinstance(d, dict):
            return {}
        agora = time.time()
        vivos = {}
        for k, v in d.items():
            if isinstance(k, str) and isinstance(v, (int, float)) and v > agora:
                vivos[k] = v
        if len(vivos) > MAX_BANIDOS:
            mantidos = sorted(vivos.items(), key=lambda kv: kv[1], reverse=True)[:MAX_BANIDOS]
            vivos = dict(mantidos)
        return vivos

    def _save_bans(self):
        self._ban_sujo = True
        self._flush_bans(force=False)

    def _flush_bans(self, force=False):
        with self._ban_lock:
            if not self._ban_sujo:
                return
            agora = time.time()
            if not force and agora - self._ult_flush < BAN_FLUSH_INTERVALO_S:
                return
            self._save_json(BANNED_FILE, dict(self.banned_until))
            self._ban_sujo = False
            self._ult_flush = agora

    def _podar_estados(self, force=False):
        agora = time.time()
        with self._ban_lock:
            if not force and agora - self._ult_poda < PODA_INTERVALO_S:
                return
            self._ult_poda = agora
            if self.invalid_ts is None:
                self.invalid_ts = {}
            ts = self.invalid_ts
            protegidos = set(self.banned_until) | set(self.ban_temp or {})
            for p in [p for p, t in ts.items() if agora - t > ESTADO_TTL_S and p not in protegidos]:
                self._esquecer_origem(p)
            if len(ts) > MAX_ORIGENS_RASTREADAS:
                antigos = sorted((t, p) for p, t in ts.items() if p not in protegidos)
                for _, p in antigos[:max(0, len(ts) - int(MAX_ORIGENS_RASTREADAS * 0.9))]:
                    self._esquecer_origem(p)
            mudou = False
            for p in [p for p, t in self.banned_until.items() if agora >= t]:
                del self.banned_until[p]; mudou = True
            if len(self.banned_until) > MAX_BANIDOS:
                for p, _ in sorted(self.banned_until.items(), key=lambda kv: kv[1])[:len(self.banned_until) - int(MAX_BANIDOS * 0.9)]:
                    del self.banned_until[p]
                mudou = True
            if mudou:
                self._ban_sujo = True
            if self.ban_temp:
                for p in [p for p, t in self.ban_temp.items() if agora >= t]:
                    del self.ban_temp[p]
                if len(self.ban_temp) > MAX_BANIDOS:
                    for p, _ in sorted(self.ban_temp.items(), key=lambda kv: kv[1])[:len(self.ban_temp) - int(MAX_BANIDOS * 0.9)]:
                        del self.ban_temp[p]
            self._flush_bans(force=False)
        lock = getattr(self, "_busca_lock", None)
        if lock is not None and getattr(self, "_busca_falhou", None) is not None:
            with lock:
                bf = self._busca_falhou
                for h in [h for h, t in bf.items() if agora >= t]:
                    del bf[h]
                if len(bf) > MAX_BUSCA_FALHOU:
                    for h, _ in sorted(bf.items(), key=lambda kv: kv[1])[:len(bf) - int(MAX_BUSCA_FALHOU * 0.9)]:
                        del bf[h]

    def _esquecer_origem(self, p):
        self.invalid_counter.pop(p, None)
        self.invalid_counter.pop(("u", p), None)
        self.invalid_seen.pop(p, None)
        if self.invalid_ts is not None:
            self.invalid_ts.pop(p, None)

    def _is_banned(self, peer: str, usuario: bool = False) -> bool:
        """Temporary user block or peer ban."""
        with self._ban_lock:
            now = time.time()
            if usuario:
                if self.ban_temp is None:
                    self.ban_temp = {}
                tmp = self.ban_temp.get(peer)
                if tmp is not None:
                    if now < tmp:
                        return True
                    self.ban_temp.pop(peer, None)
                    self.invalid_counter.pop(("u", peer), None)
                return False

            chaves = [peer]
            if not peer.startswith("ip:"):
                chaves += ["ip:" + ip for ip in self.__dict__.get("_peer_ips", {}).get(peer, ())]
            for k in chaves:
                if k in self.banned_until:
                    if now < self.banned_until[k]:
                        return True
                    _log_limitado("P2P", f"[P2P] Ban expired for {k}")
                    del self.banned_until[k]
                    self.invalid_counter[k] = 0
                    self.invalid_seen.pop(k, None)
                    self._save_bans()

            return False

    REJEITADOS_MAX = 4096
    REJEITADOS_TTL_S = 600

    def _rejeitado_recente(self, chave):
        c = self.__dict__.setdefault("_rej_cache", collections.OrderedDict())
        item = c.get(chave)
        if item is None:
            return None
        if item[0] < time.time():
            c.pop(chave, None)
            return None
        return item[1]

    def _lembrar_rejeitado(self, chave, motivo):
        c = self.__dict__.setdefault("_rej_cache", collections.OrderedDict())
        c[chave] = (time.time() + self.REJEITADOS_TTL_S, motivo)
        while len(c) > self.REJEITADOS_MAX:
            try:
                c.popitem(last=False)
            except KeyError:
                break

    def _register_invalid(self, peer: str, block_hash: str = None, usuario: bool = False):
        with self._ban_lock:
            if self.invalid_ts is None:
                self.invalid_ts = {}
            self.invalid_ts[peer] = time.time()
            self._podar_estados(force=(len(self.invalid_ts) > MAX_ORIGENS_RASTREADAS
                                       or len(self.banned_until) > MAX_BANIDOS
                                       or len(self.ban_temp or ()) > MAX_BANIDOS))
            if block_hash is not None:
                seen = self.invalid_seen.setdefault(peer, set())
                if block_hash in seen:
                    return
                if len(seen) >= MAX_INVALID_SEEN_POR_PEER:
                    seen.clear()
                seen.add(block_hash)

            if usuario:
                if self.ban_temp is None:
                    self.ban_temp = {}
                chave = ("u", peer)
                self.invalid_counter[chave] = self.invalid_counter.get(chave, 0) + 1
                _log_limitado("API", f"[API] Malformed input from {peer} ({self.invalid_counter[chave]}/{MAX_INVALID_USUARIO})")
                if self.invalid_counter[chave] >= MAX_INVALID_USUARIO:
                    self.ban_temp[peer] = time.time() + BAN_USUARIO_SEGUNDOS
                    self.invalid_counter.pop(chave, None)
                    self.invalid_seen.pop(peer, None)
                    _log_limitado("API", f"[API] Source blocked for {BAN_USUARIO_SEGUNDOS}s: {peer}")
                return

            self.invalid_counter[peer] = self.invalid_counter.get(peer, 0) + 1
            _log_limitado("P2P", f"[P2P] Invalid from {peer} ({self.invalid_counter[peer]}/{MAX_INVALID})")

            if self.invalid_counter[peer] >= MAX_INVALID:
                self.banned_until[peer] = time.time() + BAN_TIME_SECONDS
                self._save_bans()
                _log_limitado("P2P", f"[P2P] Peer BANNED for 10 minutes: {peer}")


    def _estrito_agora(self):
        try:
            return produtores.regras_estritas(self.chain.height + 1)
        except Exception:
            return True

    def _reciclagem_imediata_agora(self):
        try:
            return produtores.reciclagem_imediata(self.chain.height + 1)
        except Exception:
            return False

    def _v22_agora(self):
        try:
            return produtores.v22(self.chain.height + 1)
        except Exception:
            return False

    def _endereco_ok(self, addr):
        if self._v22_agora():
            return regras_v2.endereco_valido(addr)
        if self._estrito_agora():
            return is_valid_address_format(addr)
        return is_valid_address_format_legado(addr)

    def _pre_limite_transfer(self, tx: dict) -> bool:
        lim = getattr(self, "_limite_tx", None)
        src = tx.get("src")
        if lim is None or not isinstance(src, str):
            return True
        motivo = lim.conferir(src)
        return True if motivo is None else _recusa(motivo, benigno=True)

    def _pre_transfer(self, tx: dict) -> bool:
        """Cheap checks first: nonce, balance and pending duplicate."""
        try:
            src, nonce, amount = tx.get("src"), tx.get("nonce"), tx.get("amount")
            if not (isinstance(src, str) and isinstance(nonce, int) and not isinstance(nonce, bool)
                    and isinstance(amount, int) and not isinstance(amount, bool)):
                return True
            if self.mempool.nonce_pendente(src, nonce):
                return _recusa("nonce_ja_pendente", benigno=True)
            saldo, prox = self.chain.saldo_e_nonce(src)
            if nonce != prox:
                return _recusa("nonce_desatualizado", benigno=True)
            if saldo < amount + regras_v2.gorjeta(tx):
                return _recusa("saldo_insuficiente", benigno=True)
            return True
        except Exception:
            return True

    def _pre_mint(self, tx: dict) -> bool:
        try:
            dst = tx.get("dst")
            if isinstance(dst, str) and self.mempool.mint_pendente(dst):
                return _recusa("mint_ja_pendente", benigno=True)
        except Exception:
            pass
        return True

    def _estatico_transfer(self, tx: dict) -> bool:
        """Stateless transfer checks: format and signature."""
        try:
            if tx.get("type") != "transfer":
                return _recusa("tipo")
            if self._estrito_agora() and not tx_canonica(tx):
                return _recusa("campos_fora_do_formato")
            for r in ("src", "dst", "amount", "nonce", "sig", "pub", "msg"):
                if r not in tx:
                    return _recusa("campo_ausente")
            src, dst = tx["src"], tx["dst"]
            amount_micro, nonce = tx["amount"], tx["nonce"]
            if not isinstance(src, str) or not isinstance(dst, str):
                return _recusa("endereco_invalido")
            if not self._endereco_ok(dst) or not self._endereco_ok(src):
                if not self._v22_agora() and pq.is_v2_address(dst):
                    return _recusa("v22_inativa", benigno=True)
                return _recusa("endereco_invalido")
            if src == dst and self._estrito_agora():
                return _recusa("para_si_mesmo")
            if not isinstance(amount_micro, int) or isinstance(amount_micro, bool) or amount_micro <= 0:
                return _recusa("valor_invalido")
            if not isinstance(nonce, int) or isinstance(nonce, bool) or nonce < 0:
                return _recusa("nonce_invalido")
            if pubkey_to_address(tx["pub"]) != src:
                return _recusa("chave_nao_confere")
            with CRYPTO_LOCK:
                vk = VerifyingKey.from_string(bytes.fromhex(tx["pub"]), curve=SECP256k1,
                                              hashfunc=hashlib.sha256)
                msg = bytes.fromhex(tx["msg"])
                sig = bytes.fromhex(tx["sig"])
                if self._estrito_agora() and not assinatura_baixo_s(sig):
                    return _recusa("assinatura_nao_canonica", benigno=True)
                if msg != f"{src}->{dst}:{amount_micro}:{nonce}".encode():
                    return _recusa("mensagem_nao_confere")
                try:
                    if not vk.verify(sig, msg):
                        return _recusa("assinatura_invalida")
                except BadSignatureError:
                    return _recusa("assinatura_invalida")
            return True
        except Exception:
            return _recusa("malformada")

    def _estatico_v2(self, tx: dict) -> bool:
        try:
            if not self._v22_agora():
                return _recusa("v22_inativa", benigno=True)
            if not regras_v2.canonica(tx):
                return _recusa("campos_fora_do_formato")
            if tx["type"] == "transfer2" and not self._endereco_ok(tx["src"]):
                return _recusa("endereco_invalido")
            dono = regras_v2.dono(tx)
            try:
                regras_v2.autorizar(tx, self.chain.chaves_registradas(dono), self.chain.height + 1)
            except RuntimeError:
                return _recusa("assinatura_invalida")
            return True
        except Exception:
            return _recusa("malformada")

    def _destino_ok(self, tx: dict) -> bool:
        if not self._v22_agora():
            return True
        try:
            regras_v2.checar_destino(tx, self.chain.height + 1)
            return True
        except RuntimeError:
            return _recusa("destino_nao_permitido", benigno=True)

    def _estado_transfer(self, tx: dict) -> bool:
        """State checks: nonce and balance on the best chain."""
        if disco_abaixo_de(DISCO_RESERVA_TRANSFERENCIA):
            return _recusa("disco_quase_cheio", benigno=True)
        saldo, prox = self.chain.saldo_e_nonce(tx["src"])
        if tx["nonce"] != prox:
            return _recusa("nonce_desatualizado", benigno=True)
        if "tip" in tx and not produtores.gorjeta(self.chain.height + 1):
            return _recusa("gorjeta_inativa", benigno=True)
        if saldo < tx["amount"] + regras_v2.gorjeta(tx):
            return _recusa("saldo_insuficiente", benigno=True)
        if tx["amount"] <= produtores.taxa_minima_micro(self.chain.height + 1):
            return _recusa("valor_menor_que_taxa", benigno=True)
        if tx["amount"] < MIN_PRIMEIRA_TRANSFERENCIA_MICRO and not self.chain.endereco_existe(tx["dst"]):
            return _recusa("valor_minimo_endereco_novo", benigno=True)
        return True

    def _validate_transfer_tx(self, tx: dict) -> bool:
        if regras_v2.eh_v2(tx):
            return self._estatico_v2(tx) and self._estado_transfer(tx)
        return self._estatico_transfer(tx) and self._destino_ok(tx) and self._estado_transfer(tx)

    def _estatico_mint(self, tx: dict) -> bool:
        """Stateless mint checks: format, ownership and signature."""
        try:
            if self._estrito_agora() and not tx_canonica(tx):
                return _recusa("campos_fora_do_formato")
            for r in ("dst", "amount", "numbers", "seed", "nonce", "pub", "sig", "msg"):
                if r not in tx:
                    return _recusa("campo_ausente")
            dst = tx["dst"]
            if not isinstance(dst, str) or not self._endereco_ok(dst):
                return _recusa("endereco_invalido")
            if not isinstance(tx["nonce"], str) or not isinstance(tx["seed"], str):
                return _recusa("nonce_ou_seed_invalido")
            if pubkey_to_address(tx["pub"]) != dst:
                return _recusa("chave_nao_confere")
            host = tx.get("host")
            if host is not None and not isinstance(host, str):
                return _recusa("host_invalido")
            host_no_msg = host if host else ""
            if produtores.tem_campos_de_recibo(tx):
                try:
                    recibo_ativo = produtores.exige_recibo_host(self.chain.height + 1)
                except Exception:
                    recibo_ativo = False
                if not host or not recibo_ativo:
                    return _recusa("recibo_de_host_nao_permitido")
            recycled_flag = tx.get("recycled", False)
            if not isinstance(recycled_flag, bool):
                return _recusa("recycled_invalido")
            numbers = tx.get("numbers")
            if not isinstance(numbers, list) or len(numbers) != 1:
                return _recusa("numeros_invalidos")
            with CRYPTO_LOCK:
                vk = VerifyingKey.from_string(bytes.fromhex(tx["pub"]), curve=SECP256k1,
                                              hashfunc=hashlib.sha256)
                _ref = tx.get("ref")
                if _ref is not None and not isinstance(_ref, str):
                    return _recusa("ref_invalido")
                expected = (f"mint:{dst}:{tx['seed']}:{tx['nonce']}:{host_no_msg}:"
                            f"{1 if recycled_flag else 0}"
                            + (f":ref:{_ref}" if _ref is not None else "")).encode()
                recebida = bytes.fromhex(tx["msg"])
                if self._estrito_agora() and not assinatura_baixo_s(tx["sig"]):
                    return _recusa("assinatura_nao_canonica", benigno=True)
                if recebida != expected:
                    antigo = f"mint:{dst}:{tx['seed']}:{tx['nonce']}".encode()
                    if not (recebida == antigo and not host and not recycled_flag and _ref is None):
                        return _recusa("mensagem_nao_confere")
                    expected = antigo
                try:
                    if not vk.verify(bytes.fromhex(tx["sig"]), expected):
                        return _recusa("assinatura_invalida")
                except BadSignatureError:
                    return _recusa("assinatura_invalida")
            return True
        except Exception:
            return _recusa("malformada")

    def _estado_mint(self, tx: dict) -> bool:
        """Mint checks against the current tip: phase, number, target and cooldown."""
        if disco_abaixo_de(DISCO_RESERVA_MINT):
            return _recusa("disco_quase_cheio", benigno=True)
        try:
            dst = tx["dst"]
            prev_hash, recentes, janela, fase, bits, ultimo, seeds_usadas = self.chain.consulta_mint_janela(dst)
            _MOTIVO.ponta = prev_hash
            ref = tx.get("ref")
            if ref is not None:
                if not janela:
                    return _recusa("ref_nao_ativo", benigno=True)
                if ref not in recentes:
                    return _recusa("ref_fora_da_janela", benigno=True)
                prev_hash = ref
                bits = self.chain.bits_da_vitoria(ref, fase, bits)
            # block template: the seed comes from the template id, and the template must be recent
            from ledger import template as _molde, producers as _prod
            _prox = self.chain.tip()["height"] + 1
            if _prod.molde(_prox) and tx.get("type") == "mint2":
                if not _molde.campos_validos(tx) or tx["ref"] not in recentes:
                    return _recusa("molde_invalido", benigno=True)
                if tx["template_height"] != _prox - (len(recentes) - list(recentes).index(tx["ref"])) + 1:
                    return _recusa("molde_invalido", benigno=True)
                prev_hash = _molde.molde_id_hex(tx)
            elif _molde.tem_algum_campo(tx):
                return _recusa("molde_antes_da_ativacao")
            if janela and tx.get("seed") in seeds_usadas:
                return _recusa("seed_ja_usada", benigno=True)
            n = tx["numbers"][0]
            if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > fase["range"]:
                return _recusa("numero_fora_da_fase", benigno=True)
            try:
                seed_int = int(tx["seed"], 16)
            except ValueError:
                return _recusa("seed_invalida")
            if seed_int >= (1 << (256 - bits)):
                return _recusa("nao_atinge_alvo", benigno=True)
            if tx.get("amount") != MINT_REWARD or isinstance(tx.get("amount"), bool):
                return _recusa("valor_invalido")
            host = tx.get("host")
            if host and not self._endereco_ok(host):
                return _recusa("host_invalido")
            if int(time.time()) - ultimo < fase["cooldown_seconds"]:
                return _recusa("cooldown", benigno=True)
            if self._reciclagem_imediata_agora():
                est = self.chain.estado_atual()[1]
                if est["recycled_available"] < MINT_REWARD and est["total_emitted"] + MINT_REWARD > MAX_SUPPLY:
                    return _recusa("teto_de_emissao", benigno=True)
            elif tx.get("recycled") is True:
                if self.chain.estado_atual()[1]["recycled_available"] < MINT_REWARD:
                    return _recusa("sem_moeda_reciclada", benigno=True)
            elif self.chain.estado_atual()[1]["total_emitted"] + MINT_REWARD > MAX_SUPPLY:
                return _recusa("teto_de_emissao", benigno=True)
            data = prev_hash + dst + json.dumps(tx["numbers"], sort_keys=True) + str(tx["nonce"])
            if not _REHASH_FILA.acquire(blocking=False):
                return _recusa("servidor_ocupado", benigno=True)
            try:
                with _REHASH_SEM:
                    seed_ok = memory_hard_hexdigest(data.encode()) == tx["seed"]
            finally:
                _REHASH_FILA.release()
            if not seed_ok:
                return _recusa("seed_nao_corresponde_ao_trabalho")
            if sorteio_do_seed(tx["seed"], fase) != n:
                return _recusa("nao_e_vitoria")
            return True
        except Exception:
            return _recusa("malformada")

    def _validate_mint_tx(self, tx: dict) -> bool:
        if regras_v2.eh_v2(tx):
            return self._estatico_v2(tx) and self._estado_mint(tx)
        return self._estatico_mint(tx) and self._destino_ok(tx) and self._estado_mint(tx)

    def _validate_tx(self, tx) -> bool:
        if not isinstance(tx, dict):
            return _recusa("malformada")
        if not _dentro_dos_limites(tx):
            return _recusa("acima_dos_limites")
        t = tx.get("type")
        if t in _TRANSFERENCIAS:
            return self._validate_transfer_tx(tx)
        if t in _VITORIAS:
            return self._validate_mint_tx(tx)
        return _recusa("tipo")


    def _peer_em_pausa(self, peer):
        with _SAUDE_LOCK:
            e = getattr(self, "_saude_envio", {}).get(peer)
            return bool(e) and time.time() < e[1]

    def _marcar_peer_bom(self, peer):
        with _SAUDE_LOCK:
            if self._ult_ok is None:
                self._ult_ok = {}
            if len(self._ult_ok) > 4096:
                self._ult_ok.clear()
            self._ult_ok[peer] = time.time()

    def _peer_comprovado(self, peer):
        with _SAUDE_LOCK:
            t = (self._ult_ok or {}).get(peer)
            return t is not None and time.time() - t < PEER_COMPROVADO_TTL

    def _registrar_envio(self, peer, ok, imediata=False):
        with _SAUDE_LOCK:
            if not hasattr(self, "_saude_envio"):
                self._saude_envio = {}
            if self._ult_ok is None:
                self._ult_ok = {}
            if ok:
                self._saude_envio.pop(peer, None)
                if len(self._ult_ok) > 4096:
                    self._ult_ok.clear()
                self._ult_ok[peer] = time.time()
                return
            comprovado = time.time() - self._ult_ok.pop(peer, 0.0) < PEER_COMPROVADO_TTL
            falhas = self._saude_envio.get(peer, (0, 0.0))[0] + 1
            if imediata and not comprovado:
                falhas = max(falhas, ENVIO_FALHAS_PARA_PAUSAR)
            pausa = 0.0 if falhas < ENVIO_FALHAS_PARA_PAUSAR else min(
                ENVIO_PAUSA_MAX, ENVIO_PAUSA_INICIAL * 2 ** (falhas - ENVIO_FALHAS_PARA_PAUSAR))
            self._saude_envio[peer] = (falhas, time.time() + pausa)
            remover = falhas >= ENVIO_FALHAS_PARA_REMOVER and peer not in SEED_NODES
            if remover:
                self._saude_envio.pop(peer, None)
        if remover:
            try:
                with _PEERS_LOCK:
                    self.peers.remove(peer)
                    self.__dict__.get("_peer_ips", {}).pop(peer, None)
                    self._save_peers()
            except (ValueError, AttributeError):
                pass

    def _enviar_um_peer(self, peer, path, payload):
        if self._peer_em_pausa(peer):
            return
        t0 = time.time()
        try:
            status = post_json_limitado(
                peer + path, payload,
                timeout=ENVIO_TIMEOUT if self._peer_comprovado(peer) else ENVIO_TIMEOUT_NOVO)
            rapido = time.time() - t0 < ENVIO_LENTO_S
            if 200 <= status < 300:
                self._registrar_envio(peer, rapido)
            elif status >= 500:
                self._registrar_envio(peer, False)
        except Exception:
            self._registrar_envio(peer, False, imediata=True)

    def _broadcast_a_todos(self, path, payload, bloco=False, fanout=None):
        """Send a payload to all non-banned peers in parallel."""
        alvos = [p for p in list(self.peers) if not self._is_banned(p) and not self._peer_em_pausa(p)]
        pool_bons = None
        if bloco:
            pool = self._block_pool
            pool_bons = self._block_pool_bons
            if fanout and len(alvos) > fanout:
                alvos = random.sample(alvos, fanout)
        else:
            pool = self._broadcast_pool
            if len(alvos) > TX_FANOUT:
                alvos = random.sample(alvos, TX_FANOUT)
        random.shuffle(alvos)
        for peer in alvos:
            p = pool_bons if (pool_bons is not None and self._peer_comprovado(peer)) else pool
            p.tentar_enviar(self._enviar_um_peer, peer, path, payload)

    def broadcast_tx(self, txid: str, tx: dict):
        self._broadcast_a_todos("/api/v1/p2p/tx", {"txid": txid, "tx": tx})

    @staticmethod
    def _txid(tx: dict):
        try:
            return hashlib.sha256(json.dumps(tx, sort_keys=True).encode()).hexdigest()
        except (TypeError, ValueError):
            return None

    def _add_bloco_e_reconciliar(self, raw: dict, ancestral_pedido: bool = False, origem=None):
        """Single entry point for peer blocks; updates the mempool when the tip changes."""
        with self._rec():
            tip_antes = self.chain.tip()["hash"]

            if ancestral_pedido:
                ok, msg = self.chain.add_block_from_peer(raw, ancestral_pedido=True)
            else:
                ok, msg = self.chain.add_block_from_peer(raw, origem=origem)
            if not ok:
                return False, msg

            tip_depois = self.chain.tip()
            if tip_depois["hash"] != tip_antes:
                self._reconciliar_mempool(tip_antes, tip_depois)

            return True, msg

    def receive_block(self, payload: dict, peer: str = None):
        """Receive a block from a peer."""
        if peer is not None and self._is_banned(peer):
            return False, "origem_bloqueada"
        if not isinstance(payload, dict):
            return False, "malformed"
        try:
            chave_rej = ("bloco", hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest())
        except (TypeError, ValueError):
            return False, "malformed"
        anterior = self._rejeitado_recente(chave_rej)
        if anterior is not None:
            return False, anterior
        ok, msg = self._add_bloco_e_reconciliar(payload, origem=peer)
        if not ok and _rejeicao_maliciosa(msg):
            self._lembrar_rejeitado(chave_rej, msg)
        if ok and msg != MSG_BLOCO_JA_CONHECIDO:
            self._broadcast_a_todos("/p2p/block", payload, bloco=True, fanout=BLOCK_RELAY_FANOUT)
            for promovido in self.chain.coletar_promovidos():
                self._broadcast_a_todos("/p2p/block", promovido, bloco=True, fanout=BLOCK_RELAY_FANOUT)
        elif not ok and msg == MSG_BLOCO_ORFAO:
            self._buscar_pai_async(payload.get("prev_hash"))
        elif not ok and peer is not None and _rejeicao_maliciosa(msg):
            h = payload.get("hash")
            self._register_invalid(peer, block_hash=h if isinstance(h, str) else None)
        return ok, msg


    def _buscar_pai_async(self, h):
        if not isinstance(h, str) or not _HASH_HEX.fullmatch(h) or not hasattr(self, "_busca_pool"):
            return
        self._podar_estados(force=len(self._busca_falhou) > MAX_BUSCA_FALHOU)
        with self._busca_lock:
            if h in self._busca_andamento or len(self._busca_andamento) >= BUSCA_MAX_EM_ANDAMENTO:
                return
            if time.time() < self._busca_falhou.get(h, 0):
                return
            self._busca_andamento.add(h)
        self._busca_pool.tentar_enviar(self._buscar_pai, h)

    @staticmethod
    def _resposta_de_bloco_ok(raw):
        try:
            if not block_within_limits(raw) or not bloco_com_campos_conhecidos(raw):
                return False
            blk = Block.from_dict(raw)
            if blk.height == 0 or not blk.verify():
                return False
            Blockchain._checar_produtor(raw)
            return True
        except Exception:
            return False

    def _baixar_lote_por_hash(self, h, n):
        candidatos = [p for p in list(self.peers) if not self._is_banned(p)]
        random.shuffle(candidatos)
        for peer in candidatos[:BUSCA_PEERS_POR_TENTATIVA]:
            try:
                r = get_limitado(f"{peer}/p2p/blocks/ancestrais/{h}?n={int(n)}", timeout=5,
                                 max_bytes=MAX_RESP_BYTES_LOTE)
                if r.status_code == 200:
                    brutos = r.json().get("blocks") if isinstance(r.json(), dict) else None
                    bons, esperado = [], h
                    for raw in (brutos or [])[:n]:
                        if (isinstance(raw, dict) and raw.get("hash") == esperado
                                and self._resposta_de_bloco_ok(raw)):
                            bons.append(raw)
                            esperado = raw.get("prev_hash")
                        else:
                            break
                    if bons:
                        return bons
                    self._register_invalid(peer, block_hash=h)
                    continue
                if r.status_code not in (404, 405):
                    continue
                try:
                    corpo = r.json()
                except Exception:
                    corpo = None
                if r.status_code == 404 and isinstance(corpo, dict) and "error" in corpo:
                    continue
                r = get_limitado(peer + "/p2p/block/" + h, timeout=3, max_bytes=MAX_RESP_BYTES_BLOCO)
                if r.status_code != 200:
                    continue
                raw = r.json()
                if isinstance(raw, dict) and raw.get("hash") == h and self._resposta_de_bloco_ok(raw):
                    return [raw]
                self._register_invalid(peer, block_hash=h)
            except Exception:
                continue
        return None

    def _baixar_bloco_por_hash(self, h):
        candidatos = [p for p in list(self.peers) if not self._is_banned(p)]
        random.shuffle(candidatos)
        for peer in candidatos[:BUSCA_PEERS_POR_TENTATIVA]:
            try:
                r = get_limitado(peer + "/p2p/block/" + h, timeout=3, max_bytes=MAX_RESP_BYTES_BLOCO)
                if r.status_code != 200:
                    continue
                raw = r.json()
                if isinstance(raw, dict) and raw.get("hash") == h and self._resposta_de_bloco_ok(raw):
                    return raw
                self._register_invalid(peer, block_hash=h)
            except Exception:
                continue
        return None

    def _busca_conta(self, chave, n=1):
        with self._busca_lock:
            if not hasattr(self, "_busca_stats"):
                self._busca_stats = {}
            self._busca_stats[chave] = self._busca_stats.get(chave, 0) + n

    def _buscar_pai(self, h):
        try:
            return self._buscar_pai_impl(h)
        finally:
            self.chain.descartar_excecoes_sem_filho()

    def _buscar_pai_impl(self, h):
        """Fetch missing ancestors of an orphan block."""
        inicial = h
        coletados = []
        lote = {}
        usados = 0
        t0 = time.time()
        motivo = None
        try:
            alcancou = False
            for _lote in range(BUSCA_MAX_LOTES):
                for _ in range(BUSCA_MAX_PROFUNDIDADE):
                    if h in self.chain.blocks:
                        alcancou = True
                        break
                    ja_orfao = self.chain.orphans.get(h)
                    if ja_orfao is not None:
                        h = ja_orfao.get("prev_hash")
                        if not isinstance(h, str) or not _HASH_HEX.fullmatch(h):
                            motivo = "malformado"; break
                        continue
                    if time.time() - t0 > BUSCA_TEMPO_MAX_S:
                        motivo = "tempo"; break
                    raw = lote.pop(h, None)
                    if raw is None:
                        pedaco = self._baixar_lote_por_hash(h, BUSCA_MAX_PROFUNDIDADE)
                        if not pedaco:
                            motivo = "sem_peer"; break
                        raw = pedaco[0]
                        for extra in pedaco[1:]:
                            lote[extra["hash"]] = extra
                    usados += len(json.dumps(raw))
                    if usados > BUSCA_MAX_BYTES:
                        motivo = "bytes"; break
                    coletados.append(raw)
                    h = raw.get("prev_hash")
                    if not isinstance(h, str) or not _HASH_HEX.fullmatch(h):
                        motivo = "malformado"; break
                if alcancou or motivo:
                    break
            else:
                motivo = "profundidade"
            if not alcancou and motivo is None:
                motivo = "profundidade"
            if motivo:
                with self._busca_lock:
                    self._busca_falhou[inicial] = time.time() + BUSCA_ESPERA_APOS_FALHA
                self._busca_conta("abandonada_" + motivo)
                _log_limitado("BUSCA", f"[FETCH] stopped ({motivo}) after {len(coletados)} ancestors downloaded; origin {inicial[:12]}")
                return
            for raw in reversed(coletados):
                ok, msg = self._add_bloco_e_reconciliar(raw, ancestral_pedido=True)
                if not ok and msg != MSG_BLOCO_JA_CONHECIDO:
                    self._busca_conta("abandonada_rejeitado")
                    with self._busca_lock:
                        self._busca_falhou[inicial] = time.time() + BUSCA_ESPERA_APOS_FALHA
                    _log_limitado("BUSCA", f"[FETCH] downloaded block was rejected ({msg}); fetch stopped")
                    return
            self._busca_conta("concluida")
            self._busca_conta("blocos_recuperados", len(coletados))
        finally:
            with self._busca_lock:
                self._busca_andamento.discard(inicial)

    def _reconciliar_mempool(self, tip_antes_hash: str, tip_depois: dict):
        """Return transactions of abandoned blocks to the mempool after a tip change."""
        ledger = getattr(self, "ledger", None)
        if ledger is not None:
            ledger._rebuild_from_chain()

        blocos = self.chain.blocks

        if tip_depois.get("prev_hash") == tip_antes_hash:
            novos, antigos = [tip_depois], []
        else:
            def _bloco(h):
                try:
                    return self.chain.bloco_por_hash(h)
                except Exception:
                    return None

            novos, antigos = [], []
            novo_cur = tip_depois
            antigo_cur = _bloco(tip_antes_hash)
            passos = 0
            while novo_cur is not None and antigo_cur is not None and passos < LIMITE_REORG_MEMPOOL:
                if novo_cur["hash"] == antigo_cur["hash"]:
                    break
                if novo_cur.get("height", 0) >= antigo_cur.get("height", 0):
                    novos.append(novo_cur)
                    novo_cur = _bloco(novo_cur["prev_hash"]) if novo_cur.get("height", 0) > 0 else None
                else:
                    antigos.append(antigo_cur)
                    antigo_cur = _bloco(antigo_cur["prev_hash"]) if antigo_cur.get("height", 0) > 0 else None
                passos += 1
            if novo_cur is None or antigo_cur is None or novo_cur["hash"] != antigo_cur["hash"]:
                antigos = []

        txids_novos = set()
        for b in novos:
            for tx in b.get("txs", []):
                txid = self._txid(tx)
                if txid is None:
                    continue
                txids_novos.add(txid)
        self.mempool.remove_many(txids_novos)

        for b in reversed(antigos):
            for tx in b.get("txs", []):
                if not isinstance(tx, dict) or tx.get("type") not in _TRANSFERENCIAS:
                    continue
                txid = self._txid(tx)
                if txid is None or txid in txids_novos or self.mempool.exists(txid):
                    continue
                if self._validate_transfer_tx(tx):
                    self.mempool.add(txid, tx)

    def admitir_tx(self, txid: str, tx: dict, peer: str = None, usuario: bool = False):
        """Single entry point for transactions (network, API and web pages)."""
        if peer is not None and self._is_banned(peer, usuario=usuario):
            _log_limitado("P2P", f"[P2P] Rejected banned peer {peer}")
            return False, "origem_bloqueada"
        if self.mempool.exists(txid):
            return False, "duplicada"
        anterior = self._rejeitado_recente(("tx", txid))
        if anterior is not None:
            return False, anterior

        _MOTIVO.benigno = False
        _MOTIVO.motivo = None
        if not isinstance(tx, dict) or not _dentro_dos_limites(tx):
            ok = _recusa("acima_dos_limites")
        elif tx.get("type") in _TRANSFERENCIAS:
            ok = self._pre_limite_transfer(tx) and self._pre_transfer(tx) and (
                self._estatico_v2(tx) if regras_v2.eh_v2(tx) else (self._estatico_transfer(tx) and self._destino_ok(tx)))
        elif tx.get("type") in _VITORIAS:
            ok = self._pre_mint(tx) and (
                self._estatico_v2(tx) if regras_v2.eh_v2(tx) else (self._estatico_mint(tx) and self._destino_ok(tx)))
        else:
            ok = _recusa("tipo")
        if not ok:
            if not getattr(_MOTIVO, "benigno", False):
                self._lembrar_rejeitado(("tx", txid), getattr(_MOTIVO, "motivo", None) or "invalida")
                if peer is not None:
                    self._register_invalid(peer, block_hash=txid, usuario=usuario)
            return False, getattr(_MOTIVO, "motivo", None) or "invalida"

        _MOTIVO.benigno = False
        ok = self._estado_transfer(tx) if tx["type"] in _TRANSFERENCIAS else self._estado_mint(tx)
        if not ok:
            if not getattr(_MOTIVO, "benigno", False):
                self._lembrar_rejeitado(("tx", txid), getattr(_MOTIVO, "motivo", None) or "invalida")
                if peer is not None:
                    self._register_invalid(peer, block_hash=txid, usuario=usuario)
            return False, getattr(_MOTIVO, "motivo", None) or "invalida"

        with self._rec(), self.lock:
            if tx["type"] in _TRANSFERENCIAS:
                saldo, prox = self.chain.saldo_e_nonce(tx["src"])
                if tx["nonce"] != prox or saldo < tx["amount"] + regras_v2.gorjeta(tx):
                    return False, "estado_mudou"
            else:
                if self.mempool.quantos_mints() >= self.chain.vagas_ate_virada():
                    return False, "virada_de_fase"
                ponta, recentes, janela, _f, _b, _u, seeds_usadas = self.chain.consulta_mint_janela(tx["dst"])
                if tx.get("ref") is not None and janela:
                    if tx["ref"] not in recentes or tx.get("seed") in seeds_usadas:
                        return False, "estado_mudou"
                elif ponta != getattr(_MOTIVO, "ponta", None):
                    return False, "estado_mudou"
            if tx["type"] in _TRANSFERENCIAS:
                lim = getattr(self, "_limite_tx", None)
                if lim is not None:
                    motivo = lim.conferir(tx["src"])
                    if motivo is not None:
                        return False, motivo
                    res = self.mempool.add_com_motivo(txid, tx)
                    if res[0]:
                        lim.registrar(tx["src"])
                    return res
            return self.mempool.add_com_motivo(txid, tx)

    def receive_tx(self, txid: str, tx: dict, peer: str = None, usuario: bool = False):
        return self.admitir_tx(txid, tx, peer=peer, usuario=usuario)[0]


    def broadcast_block(self, block):
        self._broadcast_a_todos("/p2p/block", block.to_dict(), bloco=True)


    def _discover_peers(self, peer):
        try:
            r = get_limitado(peer + "/p2p/peers", timeout=3, max_bytes=MAX_RESP_BYTES_PEQUENA)

            if r.status_code != 200:
                return

            data = r.json()
            new_peers = data.get("peers", [])

            adicionados_agora = 0
            for p in new_peers:
                if adicionados_agora >= MAX_NEW_PEERS_PER_DISCOVERY:
                    break
                if len(self.peers) >= MAX_PEERS:
                    break
                if p != peer and p not in self.peers and self.add_peer(p):
                    print(f"[P2P] Discovered peer {p}")
                    adicionados_agora += 1

        except Exception:
            pass


    def _sync_loop(self):
        while True:
            time.sleep(15)
            self._rodada_sync()

    def _rec(self):
        return self.__dict__.setdefault("_rec_lock", threading.RLock())

    def _limpar_mempool_incompativel(self):
        if not self._estrito_agora():
            return
        ids = [t for t, w in self.mempool.all().items()
               if not (regras_v2.canonica(w.get("tx")) if regras_v2.eh_v2(w.get("tx")) else tx_canonica(w.get("tx")))]
        if ids:
            self.mempool.remove_many(ids)

    def _rodada_sync(self):
        """One sync round: expire old state and query peers."""
        try:
            self._podar_estados(force=True)
            self._flush_bans(force=True)
            self._limpar_mempool_incompativel()
        except Exception as e:
            print("[P2P] state cleanup error:", repr(e))

        _todos = list(self.peers)
        if len(_todos) > SYNC_PEERS_POR_RODADA:
            _todos = random.sample(_todos, SYNC_PEERS_POR_RODADA)
        for peer in _todos:

            if self._is_banned(peer):
                continue

            self._discover_peers(peer)

            try:
                r = get_limitado(peer + "/p2p/chain/head", timeout=3, max_bytes=MAX_RESP_BYTES_PEQUENA)

                if r.status_code != 200:
                    if r.status_code != 429:
                        self._registrar_envio(peer, False)
                    continue

                try:
                    remote = r.json()
                except ValueError:
                    remote = None
                local_tip = self.chain.tip()

                if (not isinstance(remote, dict) or not isinstance(remote.get("height"), int)
                        or isinstance(remote.get("height"), bool) or not isinstance(remote.get("hash"), str)):
                    self._register_invalid(peer, block_hash="head-malformado")
                    self._registrar_envio(peer, False)
                    continue

                self._marcar_peer_bom(peer)

                if (
                    remote["height"] > local_tip["height"]
                    or remote["hash"] != local_tip["hash"]
                ):
                    self.sync_from_peer(peer)

            except Exception:
                pass

        try:
            self._retransmitir_pendentes()
        except Exception as e:
            print("[P2P] rebroadcast error:", repr(e))

    RETX_BASE_S = 30
    RETX_MAX = 4
    RETX_POR_RODADA = 10

    def _retransmitir_pendentes(self):
        retx = self.__dict__.setdefault("_retx", {})
        pool = self.mempool.all()
        for k in [k for k in retx if k not in pool]:
            retx.pop(k, None)
        agora = time.time()
        enviadas = 0
        for txid, w in pool.items():
            if enviadas >= self.RETX_POR_RODADA:
                break
            n = retx.get(txid, 0)
            if n >= self.RETX_MAX:
                continue
            if agora - w.get("added_at", agora) >= self.RETX_BASE_S * (2 ** n):
                self.broadcast_tx(txid, w["tx"])
                retx[txid] = n + 1
                enviadas += 1


    def _achar_ancestral_comum(self, peer, local_h):
        """Highest height where the local chain and the peer chain agree."""
        def hash_local(h):
            try:
                return self.chain.get_best_chain()[h]["hash"]
            except IndexError:
                return None

        def hash_remoto(h):
            try:
                r = get_limitado(peer + f"/p2p/chain/block/{h}", timeout=5, max_bytes=MAX_RESP_BYTES_BLOCO)
                if r.status_code != 200:
                    return None
                return r.json().get("hash")
            except Exception:
                return None

        if local_h <= 0:
            return 0

        if hash_local(local_h) == hash_remoto(local_h):
            return local_h

        passo = 1
        h_concorda = 0
        h_diverge = local_h
        while True:
            candidato = local_h - passo
            if candidato <= 0:
                break
            if hash_local(candidato) == hash_remoto(candidato):
                h_concorda = candidato
                break
            h_diverge = candidato
            passo *= 2

        lo, hi = h_concorda, h_diverge
        while lo + 1 < hi:
            meio = (lo + hi) // 2
            if hash_local(meio) == hash_remoto(meio):
                lo = meio
            else:
                hi = meio
        return lo

    def _baixar_faixa(self, peer, de, ate):
        try:
            r = get_limitado(peer + f"/p2p/chain/blocks?from={de}&limit={ate - de + 1}",
                             timeout=10, max_bytes=MAX_RESP_BYTES_LOTE)
            if r.status_code == 200:
                lista = r.json()
                if (isinstance(lista, list) and len(lista) <= ate - de + 1
                        and all(isinstance(b, dict) for b in lista)):
                    return lista
        except Exception:
            pass
        out = []
        for h in range(de, ate + 1):
            try:
                r = get_limitado(peer + f"/p2p/chain/block/{h}", timeout=5, max_bytes=MAX_RESP_BYTES_BLOCO)
                if r.status_code != 200:
                    break
                b = r.json()
                if not isinstance(b, dict):
                    break
                out.append(b)
            except Exception:
                break
        return out

    def sync_from_peer(self, peer):
        try:
            return self._sync_from_peer_impl(peer)
        finally:
            self.chain.descartar_excecoes_sem_filho()

    def _sync_from_peer_impl(self, peer):
        """Download and validate the peer's best chain from the common ancestor, in batches."""
        if self._is_banned(peer):
            return False

        now = time.time()
        if now - self.last_sync.get(peer, 0) < 10:
            return False

        self.last_sync[peer] = now

        try:
            head = get_limitado(peer + "/p2p/chain/head", timeout=5, max_bytes=MAX_RESP_BYTES_PEQUENA).json()
            remote_h = head["height"]
            if not isinstance(remote_h, int) or isinstance(remote_h, bool):
                return False
        except Exception:
            return False

        local_h = self.chain.height
        common_h = self._achar_ancestral_comum(peer, local_h)
        start = common_h + 1
        t0 = time.time()

        if start <= remote_h:
            if remote_h > MAX_ALTURA_ANUNCIADA or not isinstance(head.get("hash"), str):
                return False
            ponta = self._baixar_faixa(peer, remote_h, remote_h)
            if (not ponta or not isinstance(ponta[0], dict) or ponta[0].get("hash") != head.get("hash")
                    or ponta[0].get("height") != remote_h):
                print(f"[SYNC] {peer} does not serve the tip it announced (height {remote_h}), ignored")
                return False

        if protocol.CHECKPOINTS and remote_h < max(protocol.CHECKPOINTS) and start <= remote_h:
            print(f"[SYNC] {peer} announces height {remote_h}, below checkpoint "
                  f"{max(protocol.CHECKPOINTS)}, ignored")
            return False

        print(f"[SYNC] {peer} from {start} to {remote_h}")

        for _ in range(SYNC_LOTES_POR_CHAMADA):
            if start > remote_h or time.time() - t0 > SYNC_TEMPO_MAX_S:
                break
            fim = min(remote_h, start + MAX_BLOCKS_PER_SYNC - 1)
            lote = self._baixar_faixa(peer, start, fim)
            if not lote:
                return False
            for pos, raw in enumerate(lote):
                try:
                    tem_descendente = (pos < len(lote) - 1 and isinstance(lote[pos + 1], dict)
                                       and lote[pos + 1].get("prev_hash") == raw.get("hash"))
                    ok, msg = self._add_bloco_e_reconciliar(raw, ancestral_pedido=tem_descendente)
                except Exception:
                    return False
                if not ok and msg != MSG_BLOCO_JA_CONHECIDO:
                    if msg == MSG_BLOCO_ORFAO:
                        print(f"[SYNC] Orphan from {peer} (parent unknown), not penalized")
                        return False
                    print(f"[SYNC] Rejected block from {peer}: {msg}")
                    if _rejeicao_maliciosa(msg):
                        self._register_invalid(peer, block_hash=raw.get("hash") if isinstance(raw.get("hash"), str) else None)
                    return False
            start += len(lote)
        return True
