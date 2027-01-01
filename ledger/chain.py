"""Consensus: block validation, chain selection and the state derived from the best chain."""

import json
import os
import hashlib
import time
import threading
import collections
import re


def _escrever_arquivo_atomico(caminho, linhas):
    """Write lines to a file atomically (temporary file, fsync, rename)."""
    tmp = caminho + ".tmp"
    with open(tmp, "w") as f:
        for linha in linhas:
            f.write(linha + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, caminho)
    arquivo_cadeia.recuperar(caminho)

import protocol
from ecdsa import VerifyingKey, SECP256k1, BadSignatureError

from ledger.block import Block, MAX_TIMESTAMP_FUTURO_SEGUNDOS

# A block received from another node may be at most this far ahead of the local clock (it is accepted
# once the clock catches up). The node builds its own blocks within the network limit
# (MAX_TIMESTAMP_FUTURO_SEGUNDOS), so the median of block times never stops it from building.
FUTURO_ACEITO_DE_PEERS_S = 2 * 60
from ledger.safe_jsonl import recuperar_cauda_truncada
from ledger.ledger import pubkey_to_address, is_valid_address_format, is_valid_address_format_legado
from ledger.crypto_lock import CRYPTO_LOCK
from ledger import producers as produtores
from ledger import chain_file as arquivo_cadeia
from ledger.weight import peso_do_bloco
from ledger import template as molde
from ledger.pow_hash import memory_hard_hexdigest
from ledger.phases import (
    MAX_SUPPLY,
    MICRO_PER_COIN,
    PHASES,
    get_phase_for_mined,
    sorteio_do_seed,
    effective_pow_bits,
    RETARGET_WINDOW,
    dif_inicial_mb,
    ajustar_mb,
    bits_com_queda,
    FOLGA_REF_BITS,
    ALVO_REDE_S,
)

CHAIN_FILE = os.path.join(os.path.dirname(__file__), "blocks.jsonl")

# Side-branch blocks kept on disk (bounded) so a branch that later gains work
# can be rebuilt or served to other nodes.
FORKS_FILE = os.path.join(os.path.dirname(__file__), "forks.jsonl")
ARQUIVO_MAX_BLOCOS = 2000
ARQUIVO_MAX_BYTES = 64 * 1024 * 1024
ARQUIVO_FOLGA_DISCO = 1.5
ARQUIVO_VERIFICACOES_POR_S = 50.0
ARQUIVO_VERIFICACOES_RAJADA = 200.0
ARQUIVO_LINHA_MAX = 1024 * 1024

# A block timestamp must be above the median of the previous MTP_JANELA blocks.
MTP_JANELA = 11

_OLD_CHAIN_FILE = os.path.join(os.path.dirname(__file__), "blocks.json")


def _migrar_formato_antigo_se_precisar():
    if os.path.exists(CHAIN_FILE):
        return
    if not os.path.exists(_OLD_CHAIN_FILE):
        return
    with open(_OLD_CHAIN_FILE) as f:
        blocos_antigos = json.load(f)
    _escrever_arquivo_atomico(CHAIN_FILE, [json.dumps(b) for b in blocos_antigos])


def _ler_blocos_jsonl(caminho):
    """Read the chain file, one block per line."""
    recuperar_cauda_truncada(caminho)
    blocos = []
    with open(caminho) as f:
        for linha in f:
            linha = linha.strip()
            if linha:
                blocos.append(json.loads(linha))
    return blocos

from ledger.store import Armazem, Blocos, ListaCadeia
from ledger import state_v22 as estado_v22, rules_v2 as regras_v2, snapshot as retrato
from ledger.limits import MAX_TXS_PER_BLOCK, MAX_BLOCK_BYTES, cabecalho_com_campos_conhecidos, block_within_limits, bloco_com_campos_conhecidos, tx_within_limits, tx_canonica
from ledger.limits import assinatura_baixo_s

MAX_TX_PER_BLOCK = MAX_TXS_PER_BLOCK

MAX_ORPHANS = 200
MAX_ORPHAN_BYTES = 16 * 1024 * 1024
MAX_ORFAOS_POR_ORIGEM = 40
MAX_ORFAO_ADIANTE = 256
MSG_BLOCO_LONGE = "orphan too far ahead of the tip"
MSG_BLOCO_OCUPADO = "busy: too many branch blocks to re-check now, try again later"

MAX_PROMOVIDOS_PENDENTES = 200

MSG_BLOCO_ORFAO = "orphan stored"
MSG_BLOCO_JA_CONHECIDO = "already known"
MSG_BLOCO_FUTURO = "timestamp too far in the future"
_HASH_HEX_MINUSCULO = re.compile(r"[0-9a-f]{64}")
MSG_BLOCO_SEM_ESPACO = "too many competing blocks on this parent"

MAX_CHILDREN_PER_PARENT = 10
MAX_MINTS_PENDENTES_SEM_VIRADA = 10 ** 6
MAX_RAMOS_COM_ORFAO = 16
MAX_FORK_TIPS = 50
MAX_SEMENTES_MEMO = 20000
MAX_REAPLICAR = 2000
MARCO_INTERVALO = 50        # every how many blocks the state of a validated block (of any branch) is kept
MARCOS_ORCAMENTO_BYTES = 24 * 1024 * 1024        # memory cap of the states kept at marks
MARCOS_RESERVA_PONTAS_BYTES = 8 * 1024 * 1024    # part of the cap reserved for the newest mark of each tip
REAPLICAR_POR_S = 200.0     # branch transactions (plus 1 per block) re-applied per second, across all sources
REAPLICAR_RAJADA = 5100.0   # ... and at once (50 full blocks)

from ledger import pq as _pq  # noqa: E402
_LEGADO_OK = _pq._Lembradas()
MAX_LEGADO_OK = 50000


def _ecdsa_legado_ok(pub, sig, msg):
    """ECDSA signature of a legacy transaction. Only successes are remembered (the answer for the same inputs
    never changes), so a block applied again does not pay twice."""
    chave = hashlib.sha256(len(pub).to_bytes(4, "big") + pub + len(sig).to_bytes(4, "big") + sig + msg).digest()
    if chave in _LEGADO_OK:
        return True
    try:
        VerifyingKey.from_string(pub, curve=SECP256k1, hashfunc=hashlib.sha256).verify(sig, msg)
    except BadSignatureError:
        return False
    _LEGADO_OK.add(chave, MAX_LEGADO_OK)
    return True
MAX_BLOCOS_LATERAIS = 5000

MINT_REWARD = 1

RECYCLE_THRESHOLD_MICRO = MICRO_PER_COIN


def _require_hex(value, field_name):
    if not isinstance(value, str):
        raise RuntimeError(f"{field_name} must be a hex string, got {type(value).__name__}")
    try:
        return bytes.fromhex(value)
    except ValueError:
        raise RuntimeError(f"{field_name} is not valid hex")


class _Vista:
    __slots__ = ("_l", "_n")

    def __init__(self, lista, n):
        self._l = lista
        self._n = n

    def __len__(self):
        return self._n

    def __getitem__(self, i):
        n = self._n
        if isinstance(i, slice):
            ini, fim, passo = i.indices(n)
            if passo == 1:
                return self._l[ini:fim]
            return [self._l[k] for k in range(ini, fim, passo)]
        if i < 0:
            i += n
        if not 0 <= i < n:
            raise IndexError("chain index out of range")
        return self._l[i]

    def __iter__(self):
        l = self._l
        for k in range(self._n):
            yield l[k]

    def __reversed__(self):
        l = self._l
        for k in range(self._n - 1, -1, -1):
            yield l[k]

    def __eq__(self, outro):
        try:
            return len(self) == len(outro) and all(a == b for a, b in zip(self, outro))
        except TypeError:
            return NotImplemented

    __hash__ = None

    def __repr__(self):
        return f"<chain of {self._n} blocks>"


class Blockchain:
    """Block tree, best-chain selection and consensus state."""
    # Recent best-chain blocks kept in memory (older ones are read from the file): at most this many
    # blocks and this many bytes, whichever gives fewer blocks, never fewer than JANELA_QUENTE_MIN.
    JANELA_QUENTE = 2000
    JANELA_QUENTE_BYTES = 64 * 1024 * 1024
    JANELA_QUENTE_MIN = 64
    _arm = None
    ARQUIVO_ATIVO = True
    ARQUIVO_EM_DISCO = True
    TIE_BREAK = "hospedado"

    def __init__(self, enforce_genesis_pin: bool = True):
        self._enforce_genesis_pin = enforce_genesis_pin

        self.lock = threading.RLock()

        self.children = {}
        self.tips = set()
        self.orphans = {}
        self._arrival = {}
        self._arrival_seq = 0

        _migrar_formato_antigo_se_precisar()

        self.__dict__.setdefault("_caminho", CHAIN_FILE)
        if not os.path.exists(self._caminho):
            raise RuntimeError("blocks.json missing")

        recuperar_cauda_truncada(self._caminho)
        self._arm = Armazem(self._caminho)
        self._arm.sincronizar(self._acumular_linha)
        n_arq = self._arm.contagem()
        if n_arq == 0:
            raise RuntimeError("blocks.json empty")
        self.blocks = Blocos(self._arm)

        ini = self._inicio_da_janela(n_arq)
        raw = list(self._arm.sequencia(ini, n_arq))

        prev = None
        for b in raw:
            self.blocks[b["hash"]] = b
            self._marcar_chegada(b["hash"])
            self.children.setdefault(b["hash"], [])

            if prev:
                self.children.setdefault(prev, []).append(b["hash"])

            prev = b["hash"]

        self.blocks.n_frios = ini
        self.genesis = self._arm.hash_em(0)
        self.tips.add(raw[-1]["hash"])
        self.__dict__["_cc"] = (raw[-1]["hash"], ListaCadeia(self._arm, ini, raw))

        best_chain_now = self.get_best_chain()
        self._state = self._build_state_from_chain(best_chain_now, enforce_genesis_pin=getattr(self, "_enforce_genesis_pin", True))
        self._state_tip_hash = best_chain_now[-1]["hash"] if best_chain_now else None

        self._carregar_arquivo()


    _arquivo_bytes = 0
    _arquivo_linhas = 0
    _arquivo_disco = 0

    def _arq(self):
        a = self.__dict__.get("arquivo")
        if a is None:
            a = self.__dict__["arquivo"] = collections.OrderedDict()
        return a

    @staticmethod
    def _bloco_de_ramo_ok(b):
        return (isinstance(b, dict) and isinstance(b.get("hash"), str) and isinstance(b.get("prev_hash"), str)
                and isinstance(b.get("height"), int))

    @classmethod
    def _bloco_estatico_ok(cls, b):
        """Stateless checks: fields, hash and minimum proof of work."""
        try:
            if not bloco_com_campos_conhecidos(b) or not block_within_limits(b):
                return False
            blk = Block.from_dict(b)
            if blk.height == 0 or not blk.verify(checar_futuro=False):
                return False
            cls._checar_produtor(b)
            return True
        except Exception:
            return False

    def _carregar_arquivo(self):
        if not (self.ARQUIVO_ATIVO and self.ARQUIVO_EM_DISCO and os.path.exists(FORKS_FILE)):
            return
        try:
            recuperar_cauda_truncada(FORKS_FILE)
            recentes = collections.OrderedDict()
            linhas = 0
            with open(FORKS_FILE, encoding="utf-8", errors="replace") as f:
                for linha in f:
                    linhas += 1
                    if len(linha) > ARQUIVO_LINHA_MAX:
                        continue
                    try:
                        b = json.loads(linha)
                    except ValueError:
                        continue
                    if self._bloco_de_ramo_ok(b) and self._bloco_estatico_ok(b) and b["hash"] not in self.blocks:
                        recentes.pop(b["hash"], None)
                        recentes[b["hash"]] = b
                        if len(recentes) > ARQUIVO_MAX_BLOCOS:
                            recentes.popitem(last=False)
            disco = os.path.getsize(FORKS_FILE)
        except OSError:
            return
        for h, b in recentes.items():
            self._arq()[h] = b
            self._arquivo_bytes += len(json.dumps(b))
        self._arquivo_linhas = linhas
        self._arquivo_disco = disco
        self._aparar_arquivo()
        self._compactar_arquivo_se_preciso()

    def _aparar_arquivo(self):
        while self._arq() and (len(self._arq()) > ARQUIVO_MAX_BLOCOS or self._arquivo_bytes > ARQUIVO_MAX_BYTES):
            _, antigo = self._arq().popitem(last=False)
            self._arquivo_bytes -= len(json.dumps(antigo))

    def _compactar_arquivo_se_preciso(self, forcar=False):
        if not (forcar or self._arquivo_linhas > ARQUIVO_FOLGA_DISCO * ARQUIVO_MAX_BLOCOS
                or self._arquivo_disco > ARQUIVO_FOLGA_DISCO * ARQUIVO_MAX_BYTES):
            return
        try:
            linhas = [json.dumps(b) for b in self._arq().values()]
            _escrever_arquivo_atomico(FORKS_FILE, linhas)
            self._arquivo_linhas = len(linhas)
            self._arquivo_disco = sum(len(x) + 1 for x in linhas)
        except OSError:
            pass

    def _arquivar(self, raw, mesmo_na_arvore=False):
        """Keep a fully validated side-branch block in the bounded side-branch file."""
        if not self.ARQUIVO_ATIVO:
            return
        h = raw["hash"]
        if h in self._arq() or (h in self.blocks and not mesmo_na_arvore):
            return
        self._arq()[h] = raw
        self._arquivo_bytes += len(json.dumps(raw))
        self._aparar_arquivo()
        if not self.ARQUIVO_EM_DISCO:
            return
        try:
            linha = json.dumps(raw)
            with open(FORKS_FILE, "a") as f:
                f.write(linha + "\n")
            self._arquivo_linhas += 1
            self._arquivo_disco += len(linha) + 1
        except OSError:
            return
        self._compactar_arquivo_se_preciso()

    def bloco_por_hash(self, h):
        with self.lock:
            b = self.blocks.get(h)
            if b is None:
                b = self._arq().get(h)
            return b

    RESSUSCITAR_INTERVALO_S = 30.0

    def _vale_ressuscitar(self, filho, pai_hash):
        pai = self._arq().get(pai_hash)
        if pai is None:
            return False
        try:
            if filho["height"] != pai["height"] + 1:
                return False
            if filho.get("difficulty") != self.get_difficulty_for_height(filho["height"]):
                return False
        except Exception:
            return False
        agora = time.time()
        frio = self.__dict__.setdefault("_res_cool", {})
        if agora < frio.get(pai_hash, 0):
            return False
        if len(frio) > 4096:
            frio.clear()
        frio[pai_hash] = agora + self.RESSUSCITAR_INTERVALO_S
        return True

    def _ressuscitar_do_arquivo(self, pai_hash):
        cadeia = []
        h = pai_hash
        while h in self._arq() and h not in self.blocks and len(cadeia) <= ARQUIVO_MAX_BLOCOS:
            cadeia.append(self._arq()[h])
            h = self._arq()[h]["prev_hash"]
        if h not in self.blocks or not cadeia:
            return
        for b in reversed(cadeia):
            ok, _msg = self.add_block_from_peer(dict(b), ancestral_pedido=True)
            if not ok:
                break

    def _marcar_chegada(self, h):
        # from the template activation the final tie-break is always the arrival order
        if self.TIE_BREAK != "first_seen" and not produtores.molde(self._altura_de_chegada(h)):
            return
        arrival = self.__dict__.setdefault("_arrival", {})
        if h not in arrival:
            arrival[h] = self.__dict__.get("_arrival_seq", 0)
            self.__dict__["_arrival_seq"] = arrival[h] + 1

    def _altura_de_chegada(self, h):
        try:
            return self.blocks[h]["height"]
        except Exception:
            return -1

    def _persistir_ou_reverter(self):
        """Persist the best chain; on failure, reload memory from disk."""
        try:
            self._persist_best_chain()
        except Exception:
            lock = self.lock
            try:
                self.__init__(enforce_genesis_pin=getattr(self, "_enforce_genesis_pin", True))
            finally:
                self.lock = lock
            raise

    def _persist_best_chain(self):
        if self._arm is not None:
            return self._persistir_armazem()
        chain = self.get_best_chain()
        n_persistido = len(self._persisted_hashes)
        n_novo = len(chain)

        prefixo_ainda_valido = (
            n_persistido == 0
            or (
                n_persistido <= n_novo
                and chain[n_persistido - 1]["hash"] == self._persisted_hashes[-1]
            )
        )

        if prefixo_ainda_valido:
            novos_blocos = chain[n_persistido:]
            if novos_blocos:
                with open(CHAIN_FILE, "a") as f:
                    f.write("".join(json.dumps(b) + "\n" for b in novos_blocos))
                    f.flush()
                    os.fsync(f.fileno())
                self._persisted_hashes.extend(b["hash"] for b in novos_blocos)
            return

        ponto_comum = 0
        limite = min(n_persistido, n_novo)
        for i in range(limite - 1, -1, -1):
            if chain[i]["hash"] == self._persisted_hashes[i]:
                ponto_comum = i + 1
                break

        _escrever_arquivo_atomico(CHAIN_FILE, [json.dumps(b) for b in chain])
        self._persisted_hashes = [b["hash"] for b in chain]

    def _persistir_armazem(self):
        chain = self.get_best_chain()
        arm = self._arm
        n_pers = arm.contagem()
        n_novo = len(chain)
        ultimo = arm.hash_em(n_pers - 1) if n_pers else None
        if n_pers == 0 or (n_pers <= n_novo and chain[n_pers - 1]["hash"] == ultimo):
            ponto = n_pers
        else:
            ponto = 0
            for i in range(min(n_pers, n_novo) - 1, -1, -1):
                if chain[i]["hash"] == arm.hash_em(i):
                    ponto = i + 1
                    break
        novos = chain[ponto:]
        if ponto == n_pers:
            if not novos:
                self._evicao()
                return
            off = arquivo_cadeia.tamanho(self._caminho)
            linhas = []
            pos = off
            ac = arm.acum_de(ultimo) if ultimo else (0, 0, 0, 0)
            partes = []
            for b in novos:
                texto = json.dumps(b) + "\n"
                dados = texto.encode()
                ac = self._acumular_linha(b, ac)
                linhas.append((b["height"], b["hash"], pos, ac))
                pos += len(dados)
                partes.append(dados)
            with open(self._caminho, "ab") as f:
                f.write(b"".join(partes))
                f.flush()
                os.fsync(f.fileno())
            arm.acrescentar(linhas, pos)
            self._evicao()
            return
        pos = arm.posicao_de(ponto) if ponto > 0 else 0
        if ponto > 0 and pos is None:
            pos = 0
            ponto = 0
            novos = chain[0:]
        est_arq = arquivo_cadeia.carregar_estado(self._caminho)
        base_arq = 0 if est_arq is None else est_arq["base_off"]
        if pos < base_arq:
            raise RuntimeError(
                "reorganization deeper than the compressed part of the chain (height %d, compressed up to %d): "
                "run `python3 ledger/chain_file.py restaurar` with the node stopped, then restart it"
                % (ponto, est_arq["base_altura"]))
        ac = arm.acum_de(arm.hash_em(ponto - 1)) if ponto > 0 else (0, 0, 0, 0)
        tmp = self._caminho + ".tmp"
        linhas = []
        with open(tmp, "wb") as out:
            if pos:
                with open(self._caminho, "rb") as src:
                    restante = pos - base_arq
                    while restante > 0:
                        bloco = src.read(min(1 << 20, restante))
                        if not bloco:
                            raise RuntimeError("blocks.jsonl shorter than the index")
                        out.write(bloco)
                        restante -= len(bloco)
            p = pos
            for b in novos:
                dados = (json.dumps(b) + "\n").encode()
                ac = self._acumular_linha(b, ac)
                linhas.append((b["height"], b["hash"], p, ac))
                out.write(dados)
                p += len(dados)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, self._caminho)
        arm.cortar(ponto)
        arm.acrescentar(linhas, p)
        self._evicao()


    def _chave_de_ordem(self, blk):
        """Total order between competing blocks (lower is better)."""
        txs = blk.get("txs", [])
        if produtores.molde(blk.get("height", 0)):
            # siblings: the same order as _sementes_decidem (seeds compared as a whole; none = worst)
            return (-molde.peso_novo(blk), tuple(molde.sementes(blk)) + (1 << 256,), 0, blk["hash"])
        n_mints = sum(1 for t in txs if isinstance(t, dict) and t.get("type") in ("mint", "mint2"))
        return (-peso_do_bloco(blk), -produtores.prioridade_bloco(blk.get("producer"), txs, blk.get("height")),
                -n_mints, blk["hash"])

    def _remover_folha(self, h):
        blk = self.blocks.pop(h, None)
        if blk is None:
            return
        self._esquecer_marco(h)
        self.children.pop(h, None)
        pai = self.children.get(blk["prev_hash"])
        if pai and h in pai:
            pai.remove(h)
        self.tips.discard(h)
        getattr(self, "_arrival", {}).pop(h, None)
        self.__dict__.get("_acum_memo", {}).pop(h, None)

    def descartar_excecoes_sem_filho(self):
        """A block let in above the per-parent limit because a child was announced keeps that place only
        if the child was accepted. When the download that announced the child ends without it, the limit
        applies again as on a normal arrival: the worst unprotected leaf of that parent leaves."""
        with self.lock:
            pendentes = self.__dict__.get("_por_excecao")
            if not pendentes:
                return 0
            removidos = 0
            for h in list(pendentes):
                pendentes.discard(h)
                blk = self.blocks.get(h)
                if blk is None or self.children.get(h):
                    continue
                pai = blk["prev_hash"]
                while True:
                    folhas = [x for x in self.children.get(pai, []) if not self.children.get(x)]
                    if len(folhas) <= MAX_CHILDREN_PER_PARENT:
                        break
                    protegidos = {self._state_tip_hash}
                    protegidos |= {o.get("prev_hash") for o in self.orphans.values() if isinstance(o, dict)}
                    try:
                        bc = self.get_best_chain()
                        if bc:
                            protegidos.add(bc[-1]["hash"])
                    except Exception:
                        pass
                    candidatos = [x for x in folhas if x not in protegidos]
                    if not candidatos:
                        break
                    pior = max(candidatos, key=lambda x: self._chave_de_ordem(self.blocks[x]))
                    self._arquivar(self.blocks[pior], mesmo_na_arvore=True)
                    self._remover_folha(pior)
                    removidos += 1
            return removidos

    def _podar_forks_excedentes(self):
        """Drop the weakest branches when there are more than MAX_FORK_TIPS tips."""
        excesso_de_pontas = len(self.tips) > MAX_FORK_TIPS
        excesso_de_blocos = len(self.blocks) - len(self.get_best_chain()) > MAX_BLOCOS_LATERAIS
        if not (excesso_de_pontas or excesso_de_blocos):
            return

        # Same rule as get_best_chain, best first: the tip it would choose always survives.
        melhor_primeiro = self._pontas_em_ordem()
        if melhor_primeiro and melhor_primeiro[0] != self._melhor_ponta():
            melhor_primeiro.remove(self._melhor_ponta())
            melhor_primeiro.insert(0, self._melhor_ponta())
        pontuados = [(None, h, None) for h in melhor_primeiro]

        sobreviventes = pontuados[:MAX_FORK_TIPS]
        podados = pontuados[MAX_FORK_TIPS:]
        if excesso_de_blocos and not podados:
            podados = sobreviventes[-1:] if len(sobreviventes) > 1 else []
            sobreviventes = sobreviventes[:-1] if len(sobreviventes) > 1 else sobreviventes

        melhor = self.get_best_chain()

        def na_melhor(blk):
            hg = blk["height"]
            return hg < len(melhor) and melhor[hg]["hash"] == blk["hash"]

        preservar = set()
        pais_de_orfaos = []
        for o in self.orphans.values():
            ph = o.get("prev_hash") if isinstance(o, dict) else None
            if ph in self.blocks and ph not in pais_de_orfaos:
                pais_de_orfaos.append(ph)
                if len(pais_de_orfaos) >= MAX_RAMOS_COM_ORFAO:
                    break
        for _, tip_hash, _p in sobreviventes + [(0, h, None) for h in pais_de_orfaos]:
            cur = tip_hash
            while cur and cur not in preservar:
                blk = self.blocks.get(cur)
                if blk is None or na_melhor(blk):
                    break
                preservar.add(cur)
                if blk["height"] == 0:
                    break
                cur = blk["prev_hash"]

        for _, tip_hash, _p in podados:
            if tip_hash in pais_de_orfaos:
                continue
            self.tips.discard(tip_hash)
            cur = tip_hash
            while cur and cur not in preservar and cur in self.blocks and not na_melhor(self.blocks[cur]):
                prev_hash = self.blocks[cur]["prev_hash"]
                self._arquivar(self.blocks[cur], mesmo_na_arvore=True)
                del self.blocks[cur]
                self.__dict__.get("_acum_memo", {}).pop(cur, None)
                self._esquecer_marco(cur)
                self.children.pop(cur, None)
                irmãos = self.children.get(prev_hash)
                if irmãos is not None and cur in irmãos:
                    irmãos.remove(cur)
                cur = prev_hash

    def _reconstruct_branch(self, tip_hash):
        branch = []
        cur = tip_hash

        while cur:
            blk = self.blocks[cur]
            branch.append(blk)

            if blk["height"] == 0:
                break

            cur = blk["prev_hash"]

        branch.reverse()
        return branch


    @staticmethod
    def _prioridade_do_bloco(blk):
        txs = blk.get("txs", [])
        n_mints = sum(1 for t in txs if isinstance(t, dict) and t.get("type") in ("mint", "mint2"))
        return (produtores.prioridade_bloco(blk.get("producer"), txs, blk.get("height")), n_mints)

    def _acumulado(self, h):
        """Accumulated (work, host priority, mints, template weight) of a branch."""
        memo = self.__dict__.setdefault("_acum_memo", {})
        r = memo.get(h)
        if r is not None:
            return r
        pilha = []
        cur = h
        while cur not in memo:
            if self._arm is not None and cur not in self.blocks.quentes:
                frio = self._arm.acum_de(cur)
                if frio is not None:
                    memo[cur] = frio
                    break
            blk = self.blocks[cur]
            pilha.append(blk)
            if blk["height"] == 0:
                break
            cur = blk["prev_hash"]
        base = memo.get(cur, (0, 0, 0, 0))
        for blk in reversed(pilha):
            base = self._acumular_linha(blk, base)
            memo[blk["hash"]] = base
        return memo[h]

    def _prioridade_do_ramo(self, branch):
        a = b = 0
        for blk in branch:
            p, n = self._prioridade_do_bloco(blk)
            a += p
            b += n
        return (a, b)

    def _desempata(self, tip, atual, prio_tip=(0, 0), prio_atual=(0, 0)):
        """Tie-break between tips with equal accumulated work."""
        if self.TIE_BREAK == "hospedado":
            if prio_tip != prio_atual:
                return prio_tip > prio_atual
        elif self.TIE_BREAK == "first_seen":
            arrival = getattr(self, "_arrival", {})
            a = arrival.get(tip, 1 << 60)
            b = arrival.get(atual, 1 << 60)
            if a != b:
                return a < b
        return tip < atual

    def _sementes_do_bloco(self, blk):
        """molde.sementes of the block, computed once per hash (a block's content does not change for the
        same hash). Keeps only the seeds, never the block; emptied when it passes the cap."""
        memo = self.__dict__.setdefault("_sementes_memo", {})
        r = memo.get(blk["hash"])
        if r is None:
            if len(memo) >= MAX_SEMENTES_MEMO:
                memo.clear()
            r = memo[blk["hash"]] = tuple(molde.sementes(blk))
        return r

    def _sementes_decidem(self, a, b):
        """Breaks a tie between tips `a` and `b` by the seeds of the wins that weigh above the common ancestor.
        The lowest seed that appears more times on one side than on the other decides (a win repeated in
        sibling blocks cancels out); the side that has it wins. Returns True (a), False (b) or None (equal).
        This equals comparing the whole sets of seeds of each tip, so it is an order."""
        conta = collections.Counter()
        while a != b:
            ba, bb = self.blocks[a], self.blocks[b]
            if ba["height"] >= bb["height"]:
                for s_ in self._sementes_do_bloco(ba):
                    conta[s_] += 1
                if ba["height"] == 0:
                    break
                a = ba["prev_hash"]
            else:
                for s_ in self._sementes_do_bloco(bb):
                    conta[s_] -= 1
                if bb["height"] == 0:
                    break
                b = bb["prev_hash"]
        difere = [s_ for s_, n in conta.items() if n]
        if not difere:
            return None
        return conta[min(difere)] > 0

    def _ganha(self, a, b):
        """True if tip `a` beats tip `b`.

        With both tips at or above the template activation: higher template weight; then the seeds of
        the weighing wins above the common ancestor (_sementes_decidem); when they are equal, the one
        that reached this node first. Otherwise the previous rule: accumulated work, host
        priority, lowest hash."""
        if a == b:
            return False
        ha, hb = self.blocks[a]["height"], self.blocks[b]["height"]
        acum_a, acum_b = self._acumulado(a), self._acumulado(b)
        if produtores.molde(ha) and produtores.molde(hb):
            if acum_a[3] != acum_b[3]:
                return acum_a[3] > acum_b[3]
            decide = self._sementes_decidem(a, b)
            if decide is not None:
                return decide
            arrival = getattr(self, "_arrival", {})
            ca, cb = arrival.get(a, 1 << 60), arrival.get(b, 1 << 60)
            if ca != cb:
                return ca < cb
            return a < b
        if acum_a[0] != acum_b[0]:
            return acum_a[0] > acum_b[0]
        hosp = self.TIE_BREAK == "hospedado"
        return self._desempata(a, b, (acum_a[1], acum_a[2]) if hosp else (0, 0),
                               (acum_b[1], acum_b[2]) if hosp else (0, 0))

    def _grupos_de_pontas(self):
        """Tips at or above the template activation and tips below it. Inside each group the comparison
        of _ganha is an order; between the groups the previous rule applies, only to the best of each, so
        the result does not depend on the order in which the tips are read."""
        novas, antigas = [], []
        for t in self.tips:
            (novas if produtores.molde(self.blocks[t]["height"]) else antigas).append(t)
        return novas, antigas

    def _melhor_do_grupo(self, grupo):
        melhor = None
        for t in sorted(grupo):
            if melhor is None or self._ganha(t, melhor):
                melhor = t
        return melhor

    def _pontas_em_ordem(self):
        """Tips from best to worst: each group by the rule in _ganha; the group of the best one first."""
        import functools
        chave = functools.cmp_to_key(lambda x, y: -1 if self._ganha(x, y) else (1 if self._ganha(y, x) else 0))
        novas, antigas = (sorted(g, key=chave) for g in self._grupos_de_pontas())
        if novas and antigas and self._ganha(antigas[0], novas[0]):
            return antigas + novas
        return novas + antigas

    def _melhor_ponta(self):
        """Best tip: the best of each group (_grupos_de_pontas) and, with both, the one that wins by the
        previous rule. Cost grows with the number of tips (few), not the height."""
        novas, antigas = self._grupos_de_pontas()
        mn, ma = self._melhor_do_grupo(novas), self._melhor_do_grupo(antigas)
        if mn is None or ma is None:
            return mn if mn is not None else ma
        return ma if self._ganha(ma, mn) else mn

    def _cadeia_ate(self, tip):
        cache = self.__dict__.get("_cc")
        if cache is not None and cache[0] == tip:
            return _Vista(cache[1], len(cache[1]))
        lista = cache[1] if cache is not None else None
        novos = []
        cur = tip
        while True:
            blk = self.blocks[cur]
            hgt = blk["height"]
            if lista is not None and hgt < len(lista) and lista[hgt]["hash"] == cur:
                break
            novos.append(blk)
            if hgt == 0:
                break
            cur = blk["prev_hash"]
        novos.reverse()
        lazy = isinstance(lista, ListaCadeia)
        if lazy:
            corte = self.blocks[tip]["height"] + 1 if not novos else novos[0]["height"]
            if corte < lista.base:
                self._rehidratar(corte, lista.base)
        if lista is not None and not novos:
            n = self.blocks[tip]["height"] + 1
            lista = lista.cortada(n) if lazy else lista[:n]
        elif lista is not None and novos and novos[0]["height"] == len(lista):
            lista.extend(novos)
        elif lista is not None and novos and novos[0]["height"] > 0:
            h0 = novos[0]["height"]
            lista = lista.cortada(h0).com(novos) if lazy else lista[:h0] + novos
        else:
            lista = ListaCadeia(self._arm, 0, novos) if lazy else novos
        self.__dict__["_cc"] = (tip, lista)
        return _Vista(lista, len(lista))

    def _rehidratar(self, ini, fim):
        ant = None
        for b in self._arm.sequencia(ini, fim):
            h = b["hash"]
            if h in self.blocks.quentes:
                continue
            self.blocks.quentes[h] = b
            self.blocks.n_frios = max(0, self.blocks.n_frios - 1)
            self._marcar_chegada(h)
            self.children.setdefault(h, [])
            pai = b["prev_hash"]
            if b["height"] > 0 and h not in self.children.setdefault(pai, []):
                self.children[pai].append(h)

    def _acumular_linha(self, blk, ant):
        p, n = self._prioridade_do_bloco(blk)
        return (ant[0] + peso_do_bloco(blk), ant[1] + p, ant[2] + n, ant[3] + molde.peso_novo(blk))

    def _inicio_da_janela(self, n):
        """First height of the in-memory window when the file holds `n` blocks of the best chain: at most
        JANELA_QUENTE blocks and JANELA_QUENTE_BYTES bytes in the file (at least JANELA_QUENTE_MIN)."""
        ini = max(0, n - self.JANELA_QUENTE)
        fim_minimo = max(ini, n - self.JANELA_QUENTE_MIN)
        if n <= 0 or self._arm is None:
            return ini
        ultimo = self._arm.posicao_de(n - 1)
        if ultimo is None:
            return ini
        lo, hi = ini, fim_minimo      # lowest height with [height, n) inside the byte cap
        while lo < hi:
            meio = (lo + hi) // 2
            p = self._arm.posicao_de(meio)
            if p is not None and ultimo - p <= self.JANELA_QUENTE_BYTES:
                hi = meio
            else:
                lo = meio + 1
        return lo

    def _evicao(self):
        """Release old best-chain blocks from memory once they are safely on disk."""
        if self._arm is None or not isinstance(self.blocks, Blocos):
            return
        n_arq = self._arm.contagem()
        melhor = self.get_best_chain()
        cc = self.__dict__.get("_cc")
        if cc is None or not isinstance(cc[1], ListaCadeia):
            return
        lista = cc[1]
        limite = self._inicio_da_janela(min(n_arq, len(melhor)))
        if limite - lista.base < max(64, self.JANELA_QUENTE // 4):
            # small batch: only worth evicting now if it already takes too many bytes
            pa, pb = self._arm.posicao_de(lista.base), self._arm.posicao_de(limite)
            if limite - lista.base < 1 or pa is None or pb is None or pb - pa < self.JANELA_QUENTE_BYTES // 4:
                return
        memo = self.__dict__.get("_acum_memo", {})
        _base, q = lista._bq
        n = 0
        for blk in q[:limite - lista.base]:
            h = blk["hash"]
            if self._arm.hash_em(blk["height"]) != h:
                break
            self.blocks.quentes.pop(h, None)
            self.children.pop(h, None)
            getattr(self, "_arrival", {}).pop(h, None)
            memo.pop(h, None)
            self.blocks.n_frios += 1
            n += 1
        if n:
            lista.recolher(lista.base + n)

    def get_best_chain(self):
        with self.lock:
            return self._cadeia_ate(self._melhor_ponta())


    @property
    def height(self):
        with self.lock:
            return self.blocks[self._melhor_ponta()]["height"]

    def tip(self):
        with self.lock:
            return self.blocks[self._melhor_ponta()]

    def estado_atual(self):
        """(tip, state) of the best chain; the state is read-only."""
        with self.lock:
            tip = self.tip()
            if self._state_tip_hash != tip["hash"]:
                self._state = self._build_state_from_chain(
                    self.get_best_chain(),
                    enforce_genesis_pin=getattr(self, "_enforce_genesis_pin", True),
                )
                self._state_tip_hash = tip["hash"]
            return tip, self._state

    def get_mining_target(self):
        _tip, phase, bits, _rec = self.parametros_de_mineracao()
        return phase, bits

    def parametros_de_mineracao(self):
        """(tip, phase, effective bits, use_recycled) from one consistent state."""
        tip, state = self.estado_atual()
        phase = get_phase_for_mined(state["total_mined"])
        gaps = state["win_gaps_by_phase"][phase["phase"]]
        reciclada = (state["total_emitted"] >= MAX_SUPPLY and state["recycled_available"] > 0
                     and not produtores.reciclagem_imediata(tip["height"] + 1))
        v2 = produtores.regras_v2(tip["height"] + 1)
        bits = (self._bits_exigidos(state, phase, tip["height"] + 1, time.time()) if v2
                else effective_pow_bits(phase, gaps, v2=False))
        return tip, phase, bits, reciclada

    def parametros_de_mineracao_janela(self):
        tip, state = self.estado_atual()
        phase = get_phase_for_mined(state["total_mined"])
        gaps = state["win_gaps_by_phase"][phase["phase"]]
        prox = tip["height"] + 1
        reciclada = (state["total_emitted"] >= MAX_SUPPLY and state["recycled_available"] > 0
                     and not produtores.reciclagem_imediata(prox))
        bits = (self._bits_exigidos(state, phase, prox, time.time()) if produtores.regras_v2(prox)
                else effective_pow_bits(phase, gaps, v2=False))
        return (tip, phase, bits, reciclada, produtores.usa_janela_ref(prox), tuple(state["recent"]))

    def parametros_de_mineracao_completos(self):
        """parametros_de_mineracao_janela plus bits_da_janela, all read from one copy of the state, so a
        block arriving in between cannot pair the hashes of one tip with the bits of another."""
        with self.lock:
            return self._parametros_completos()

    def _parametros_completos(self):
        tip, state = self.estado_atual()
        phase = get_phase_for_mined(state["total_mined"])
        gaps = state["win_gaps_by_phase"][phase["phase"]]
        prox = tip["height"] + 1
        reciclada = (state["total_emitted"] >= MAX_SUPPLY and state["recycled_available"] > 0
                     and not produtores.reciclagem_imediata(prox))
        bits = (self._bits_exigidos(state, phase, prox, time.time()) if produtores.regras_v2(prox)
                else effective_pow_bits(phase, gaps, v2=False))
        janela = produtores.usa_janela_ref(prox)
        recentes = tuple(state["recent"])
        janela_bits = None
        if janela and produtores.dif_tempo(prox):
            janela_bits = (FOLGA_REF_BITS, [list(x) for x in state["recent_bits"]])
        return tip, phase, bits, reciclada, janela, recentes, janela_bits

    def bits_da_janela(self):
        """(slack in bits, [(phase, bits)] of each hash of the window, in the same order) when the
        difficulty rule of producers.dif_tempo applies to the next block, otherwise None: with it a
        miner computes, as consensus does, the bits of a win on any base of the window."""
        tip, state = self.estado_atual()
        if not produtores.dif_tempo(tip["height"] + 1):
            return None
        return FOLGA_REF_BITS, [list(x) for x in state["recent_bits"]]

    def vagas_ate_virada(self):
        """Wins left in the current phase before the next one starts."""
        _tip, state = self.estado_atual()
        fase = get_phase_for_mined(state["total_mined"])
        # the last phase has no next phase: wins go on (paid from recycled coins) with no slot limit
        if fase is PHASES[-1]:
            return MAX_MINTS_PENDENTES_SEM_VIRADA
        return max(0, fase["max_emitted"] - state["total_mined"])

    def janela_de_referencia(self):
        """Reference window for the next block and the recent block hashes."""
        tip, state = self.estado_atual()
        return produtores.usa_janela_ref(tip["height"] + 1), tuple(state["recent"])

    def consulta_mint(self, dst):
        tip, state = self.estado_atual()
        phase = get_phase_for_mined(state["total_mined"])
        prox = tip["height"] + 1
        bits = (self._bits_exigidos(state, phase, prox, time.time()) if produtores.regras_v2(prox)
                else effective_pow_bits(phase, state["win_gaps_by_phase"][phase["phase"]], v2=False))
        return tip["hash"], phase, bits, state["last_mint_ts"].get(dst, 0)

    def consulta_mint_janela(self, dst):
        tip, state = self.estado_atual()
        phase = get_phase_for_mined(state["total_mined"])
        prox = tip["height"] + 1
        bits = (self._bits_exigidos(state, phase, prox, time.time()) if produtores.regras_v2(prox)
                else effective_pow_bits(phase, state["win_gaps_by_phase"][phase["phase"]], v2=False))
        return (tip["hash"], tuple(state["recent"]), produtores.usa_janela_ref(prox), phase, bits,
                state["last_mint_ts"].get(dst, 0), dict(state["seeds_recentes"]))

    def endereco_existe(self, addr):
        _tip, state = self.estado_atual()
        return addr in state["balances"]

    def chaves_registradas(self, addr):
        _tip, state = self.estado_atual()
        return state["chaves_v2"].get(addr)

    def saldo_e_nonce(self, addr):
        _tip, state = self.estado_atual()
        return state["balances"].get(addr, 0), state["nonces"].get(addr, 0)


    def get_difficulty_for_height(self, height: int) -> int:
        if height < 50:
            return 1
        elif height < 200:
            return 2
        elif height < 500:
            return 3
        else:
            return 4


    @staticmethod
    def _new_empty_state():
        return {
            "balances": {},
            "nonces": {},
            "total_emitted": 0,
            "total_mined": 0,
            "last_mint_ts": {},
            "fee_pool_micro": 0,
            "recycled_available": 0,
            "win_gaps_by_phase": {p["phase"]: [] for p in PHASES},
            "last_win_ts_by_phase": {p["phase"]: None for p in PHASES},
            "dif_mb_by_phase": {p["phase"]: None for p in PHASES},
            "prod_last": {},
            "recent": [],
            "recent_bits": [],
            "seeds_recentes": {},
            "chaves_v2": {},
            "muhash": None,
            "peso_total": 0,
        }

    @staticmethod
    def _copy_state(state):
        return {
            "balances": dict(state["balances"]),
            "nonces": dict(state["nonces"]),
            "total_emitted": state["total_emitted"],
            "total_mined": state["total_mined"],
            "last_mint_ts": dict(state["last_mint_ts"]),
            "fee_pool_micro": state["fee_pool_micro"],
            "recycled_available": state["recycled_available"],
            "win_gaps_by_phase": {k: list(v) for k, v in state["win_gaps_by_phase"].items()},
            "last_win_ts_by_phase": dict(state["last_win_ts_by_phase"]),
            "dif_mb_by_phase": dict(state.get("dif_mb_by_phase") or {p["phase"]: None for p in PHASES}),
            "prod_last": dict(state["prod_last"]),
            "recent": list(state["recent"]),
            "recent_bits": list(state["recent_bits"]),
            "seeds_recentes": dict(state["seeds_recentes"]),
            "chaves_v2": dict(state["chaves_v2"]),
            "peso_total": state.get("peso_total", 0),
            **({"template_weight_total": state["template_weight_total"]} if "template_weight_total" in state else {}),
            "muhash": state["muhash"].copy() if state["muhash"] is not None else None,
        }

    @staticmethod
    def _bits_da_base(state, ref, phase, bits_do_bloco, altura=None):
        """Bits required for a win that uses `ref` as its base: the easier of the block's and those in
        force when `ref` was the tip (same phase only). With the difficulty rule of
        producers.dif_tempo, at most FOLGA_REF_BITS easier than the block."""
        try:
            i = state["recent"].index(ref)
            fase_ref, bits_ref = state["recent_bits"][i]
        except (ValueError, IndexError):
            return bits_do_bloco
        if fase_ref == phase["phase"] and bits_ref < bits_do_bloco:
            if altura is not None and produtores.dif_tempo(altura):
                return max(bits_ref, bits_do_bloco - FOLGA_REF_BITS)
            return bits_ref
        return bits_do_bloco

    @staticmethod
    def _dif_mb(state, phase, altura=None):
        """v22: difficulty in force for the phase (thousandths of a bit), also before its first win."""
        dif = state["dif_mb_by_phase"]
        mb = dif.get(phase["phase"])
        if mb is None:
            mb = dif_inicial_mb(phase, state["win_gaps_by_phase"][phase["phase"]], dif.get(phase["phase"] - 1),
                                altura is not None and produtores.dif_tempo(altura))
        return mb

    @staticmethod
    def _ultima_vitoria_ts(state):
        vistos = [t for t in state["last_win_ts_by_phase"].values() if t is not None]
        return max(vistos) if vistos else None

    @classmethod
    def _bits_exigidos(cls, state, phase, altura, ts=None):
        """Difficulty bits of a win in a block at that height, from the state of the previous block. With
        the difficulty rule of producers.dif_tempo and the block time `ts`, the time without wins
        lowers it (phases.bits_com_queda)."""
        if produtores.v22(altura):
            mb = cls._dif_mb(state, phase, altura)
            if ts is not None and produtores.dif_tempo(altura):
                ultima = cls._ultima_vitoria_ts(state)
                if ultima is not None:
                    return bits_com_queda(mb, int(ts) - ultima)
            return mb // 1000
        return effective_pow_bits(phase, state["win_gaps_by_phase"][phase["phase"]], v2=True)

    def bits_da_vitoria(self, ref, fase, bits_atuais):
        """Bits a win must meet, exactly as consensus will check them."""
        prox = self.estado_atual()[0]["height"] + 1
        if ref is None or not produtores.usa_janela_ref(prox):
            return bits_atuais
        _tip, state = self.estado_atual()
        return self._bits_da_base(state, ref, fase, bits_atuais, prox)

    @staticmethod
    def _fim_de_bloco(state, block_hash, height):
        recent = state["recent"]
        recent.append(block_hash)
        _f = get_phase_for_mined(state["total_mined"])
        state["recent_bits"].append((_f["phase"], Blockchain._bits_exigidos(state, _f, height + 1)))
        if len(recent) > produtores.JANELA_REF:
            del recent[:-produtores.JANELA_REF]
            del state["recent_bits"][:-produtores.JANELA_REF]
        seeds = state["seeds_recentes"]
        if seeds:
            for sd in [k for k, h in seeds.items() if h <= height - produtores.JANELA_REF]:
                del seeds[sd]

    def _build_state_from_chain(self, chain, enforce_genesis_pin=False, checar_futuro=False):
        """Rebuild the full state from a chain, validating every transaction."""
        state = self._new_empty_state()

        ate_checkpoint = -1
        if enforce_genesis_pin:
            for _h in sorted(protocol.CHECKPOINTS, reverse=True):
                if _h < len(chain) and chain[_h].get("hash") == protocol.CHECKPOINTS[_h]:
                    ate_checkpoint = _h
                    break
        state["_assume_valido_ate"] = ate_checkpoint

        _hash_ant = None
        _tss = collections.deque(maxlen=MTP_JANELA)
        base = None
        peso_prefixo = 0
        peso_prefixo_novo = 0   # the same for the template weight
        for i, blk in enumerate(chain):

            podado = blk.get("pruned") is True
            if podado and (i == 0 or (i > 1 and chain[i - 1].get("pruned") is not True)):
                raise RuntimeError(f"pruned header at position {i} outside the base prefix")
            if not podado and base is not None and state.get("_base") is None:
                state = self._estado_da_base(base, ate_checkpoint, peso_prefixo, peso_prefixo_novo)
            if base is None or podado:
                peso_prefixo += peso_do_bloco(blk)
                peso_prefixo_novo += molde.peso_novo(blk)

            if podado:
                if not cabecalho_com_campos_conhecidos(blk):
                    raise RuntimeError(f"block at position {i} has unknown or conflicting fields")
            elif not block_within_limits(blk):
                raise RuntimeError(f"block at position {i} exceeds size limits")
            elif not bloco_com_campos_conhecidos(blk):
                raise RuntimeError(f"block at position {i} has unknown or conflicting fields")

            if len(blk.get("txs", [])) > MAX_TX_PER_BLOCK:
                raise RuntimeError("too many tx in block")

            if enforce_genesis_pin:
                _cp = protocol.CHECKPOINTS.get(i)
                if _cp is not None and blk.get("hash") != _cp:
                    raise RuntimeError(f"block at height {i} does not match the known checkpoint")

            if blk.get("height") != i:
                raise RuntimeError(f"block at position {i} declares wrong height ({blk.get('height')})")

            if i == 0:
                prev_hash = "0" * 64
            else:
                prev_hash = _hash_ant

            try:
                bloco_obj = Block.from_dict(blk)
            except Exception as e:
                raise RuntimeError(f"invalid block at height {i}: {e}")

            if not bloco_obj.verify(checar_futuro=checar_futuro):
                raise RuntimeError(f"block at height {i} failed verify() (pow/hash/network/version/merkle)")

            if i == 0 and enforce_genesis_pin and protocol.GENESIS_HASH and blk["hash"] != protocol.GENESIS_HASH:
                raise RuntimeError("genesis hash does not match the known official genesis")

            if blk["prev_hash"] != prev_hash:
                raise RuntimeError(f"block at height {i} has wrong prev_hash (broken chain link)")

            expected_difficulty = 0 if i == 0 else self.get_difficulty_for_height(i)
            if blk["difficulty"] != expected_difficulty:
                raise RuntimeError(f"block at height {i} has wrong difficulty")

            if i > 0:
                _anteriores = list(_tss)
                if blk.get("timestamp", 0) <= self._mediana(_anteriores):
                    raise RuntimeError(f"block at height {i} timestamp not after the median of the previous blocks")

            block_ts = blk.get("timestamp", 0)
            if podado:
                base = blk
                _hash_ant = blk["hash"]
                _tss.append(block_ts)
                continue
            state["_height_sendo_processada"] = blk.get("height", i)

            self._checar_bloco(blk)
            self._checar_molde(state, blk)

            velhos = self._abrir_estado(state, blk)
            for tx in blk.get("txs", []):
                self._apply_tx(state, tx, prev_hash, block_ts)

            self._registrar_produtor(state, blk)
            self._fechar_estado(state, blk, velhos)
            if protocol.CHECKPOINTS.get(i) == blk["hash"]:
                # a node that validated this checkpoint keeps its snapshot, for new nodes
                self._guardar_retrato(state, i, blk["hash"])
            self._fim_de_bloco(state, blk["hash"], blk.get("height", i))
            if self._lugar_de_marco(blk["hash"]):
                # marks also come back when the node starts, so a branch forking below the tip
                # never has to be re-applied from the fixed state
                self._guardar_marco(blk["hash"], self._copy_state(state))
            if i == ate_checkpoint and len(state["balances"]) <= self.ESTADOS_RECENTES_MAX_CONTAS:
                # no new branch starts below the checkpoint: with this state at hand, validating a branch
                # never costs more than the blocks above it
                self._estado_fixo = (blk["hash"], self._copy_state(state))
            _hash_ant = blk["hash"]
            _tss.append(blk.get("timestamp", 0))

        if base is not None and state.get("_base") is None:
            state = self._estado_da_base(base, ate_checkpoint, peso_prefixo, peso_prefixo_novo)
        return state

    _cache_base = {}

    def _estado_da_base(self, cabecalho, ate_checkpoint, peso_prefixo, peso_prefixo_novo=None):
        """State at the local base (the node started from a verified snapshot instead of replaying
        history below it). The snapshot must match the state_root of the base header."""
        h = cabecalho["hash"]
        if self._cache_base.get("hash") != h:
            r = retrato.ler_base()
            if r is None:
                raise RuntimeError("the node has pruned history but no base snapshot")
            try:
                st = retrato.importar(r, cabecalho, self._new_empty_state, self._fim_de_bloco)
            except ValueError as e:
                raise RuntimeError("base snapshot rejected: %s" % e)
            Blockchain._cache_base = {"hash": h, "estado": st}
        st = self._copy_state(self._cache_base["estado"])
        if st["peso_total"] != peso_prefixo:
            raise RuntimeError("stored headers do not carry the weight committed by the base snapshot")
        # template weight: the snapshot's from the activation on, 1 per block before it
        novo = st.get("template_weight_total", cabecalho["height"] + 1)
        if peso_prefixo_novo is not None and novo != peso_prefixo_novo:
            raise RuntimeError("stored headers do not carry the template weight committed by the base snapshot")
        st["_assume_valido_ate"] = ate_checkpoint
        st["_base"] = cabecalho["height"]
        return st

    def _validate_full_chain(self, chain, enforce_genesis_pin=False):
        self._build_state_from_chain(chain, enforce_genesis_pin=enforce_genesis_pin, checar_futuro=True)
        return True

    @staticmethod
    def _mediana(valores):
        v = sorted(valores)
        return v[len(v) // 2]

    def _mediana_do_ramo(self, parent_hash):
        """Median timestamp of up to MTP_JANELA blocks ending at parent_hash."""
        tss = []
        cur = parent_hash
        while cur is not None and len(tss) < MTP_JANELA:
            blk = self.blocks.get(cur)
            if blk is None:
                break
            tss.append(blk.get("timestamp", 0))
            cur = blk["prev_hash"] if blk["height"] > 0 else None
        return self._mediana(tss) if tss else 0

    @staticmethod
    def _checar_bloco(blk):
        """Block rules that do not depend on state (producer and signature)."""
        Blockchain._checar_produtor(blk)
        if blk["height"] > 0 and produtores.regras_estritas(blk["height"]):
            txs = blk.get("txs")
            if not isinstance(txs, list) or not txs:
                raise RuntimeError("block without transactions")

    @classmethod
    def _unidade_do_bloco(cls, state, altura, ts):
        """W = R << b for the block at the given height, from the state of the previous block."""
        fase = get_phase_for_mined(state["total_mined"])
        return molde.unidade(fase["range"], cls._bits_exigidos(state, fase, altura, ts))

    @classmethod
    def _checar_molde(cls, state, blk):
        """From the template activation: the block declares the right W and orders its transactions by the rule."""
        h = blk["height"]
        if h <= 0 or not produtores.molde(h):
            return
        if blk.get("weight_unit") != cls._unidade_do_bloco(state, h, blk.get("timestamp", 0)):
            raise RuntimeError("weight_unit does not match the difficulty of this block")
        if not molde.ordem_valida(blk):
            raise RuntimeError("transactions are not in the block template order")

    @staticmethod
    def _checar_produtor(blk):
        """A valid producer is required from the activation height."""
        h = blk["height"]
        p = blk.get("producer")
        if produtores.exige_produtor(h):
            if not isinstance(p, str) or not is_valid_address_format(p):
                raise RuntimeError("block must declare a valid producer")
            if not produtores.assinatura_valida(blk):
                raise RuntimeError("producer signature missing or invalid")
        elif p is not None or blk.get("producer_sig") is not None or blk.get("producer_pub") is not None:
            raise RuntimeError("producer not allowed before activation height")

    @staticmethod
    def _abrir_estado(state, blk):
        """v22: records of the accounts this block can touch, taken before its transactions."""
        if not produtores.v22(blk["height"]):
            return None
        estado_v22.iniciar(state)
        return estado_v22.registros(state, estado_v22.tocadas(blk.get("txs"), blk.get("producer")))

    @staticmethod
    def _fechar_estado(state, blk, velhos):
        """v22: the block must commit to exactly the state its transactions produce."""
        if velhos is None:
            return
        if estado_v22.fechar(state, velhos) != blk.get("state_root"):
            raise RuntimeError("state_root does not match the state after the block")

    @staticmethod
    def _guardar_retrato(state, altura, block_hash):
        if not retrato.deve_guardar(altura):
            return
        try:
            retrato.guardar(state, altura, block_hash)
        except Exception as e:
            print("could not keep the state snapshot at height %s: %s" % (altura, e))

    @staticmethod
    def _registrar_produtor(state, blk):
        """End of a block's own effects: producer eligibility and the chain weight up to it."""
        produtores.registrar_bloco(state["prod_last"], blk["height"], blk.get("timestamp", 0), blk.get("producer"), blk.get("txs", []))
        state["peso_total"] = state.get("peso_total", 0) + peso_do_bloco(blk)
        if produtores.molde(blk["height"]):
            # weight by the template rule, accumulated from genesis (each block before the activation weighs 1)
            state["template_weight_total"] = state.get("template_weight_total", blk["height"]) + molde.peso_novo(blk)

    def _apply_tx(self, state, tx, prev_hash, block_ts):
        """Validate one transaction against the state and apply it."""
        altura_tx = state.get("_height_sendo_processada", 0)
        v22 = produtores.v22(altura_tx)
        ja_conferido = state.get("_ja_conferido") is True
        registro_novo = None
        if regras_v2.eh_v2(tx):
            if not v22:
                raise RuntimeError("v22 transactions are not allowed before the activation height")
            if not regras_v2.canonica(tx):
                raise RuntimeError("transaction fields are not canonical")
            registro_novo = regras_v2.autorizar(tx, state["chaves_v2"].get(regras_v2.dono(tx)), altura_tx,
                                                ja_conferida=ja_conferido)
            estrito = True
        else:
            if not tx_within_limits(tx):
                raise RuntimeError("transaction exceeds size limits")

            estrito = produtores.regras_estritas(altura_tx)
            if estrito and not tx_canonica(tx):
                raise RuntimeError("transaction fields are not canonical")
            if v22:
                regras_v2.checar_destino(tx, altura_tx)
        endereco_ok = (regras_v2.endereco_valido if v22
                       else is_valid_address_format if estrito else is_valid_address_format_legado)

        balances = state["balances"]
        nonces = state["nonces"]
        last_mint_ts = state["last_mint_ts"]
        win_gaps_by_phase = state["win_gaps_by_phase"]
        last_win_ts_by_phase = state["last_win_ts_by_phase"]

        t = tx["type"]

        altura_bloco = state.get("_height_sendo_processada", 0)
        v2 = produtores.regras_v2(altura_bloco)
        ref_fase = ref_bits = None
        if v2 and t in ("mint", "transfer", "mint2", "transfer2"):
            ref = state.get("_ref_bloco")
            if ref is None or ref[0] != altura_bloco:
                _f = get_phase_for_mined(state["total_mined"])
                ref = (altura_bloco, _f, self._bits_exigidos(state, _f, altura_bloco, block_ts))
                state["_ref_bloco"] = ref
            _, ref_fase, ref_bits = ref


        if t == "genesis":

            if state.get("_height_sendo_processada", -1) != 0:
                raise RuntimeError("genesis only allowed at height 0")

            addr = tx["dst"]
            if not isinstance(addr, str):
                raise RuntimeError("dst must be a string")

            amount = tx["amount"]
            if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
                raise RuntimeError("invalid genesis amount")

            state["total_emitted"] += amount

            if state["total_emitted"] > MAX_SUPPLY:
                raise RuntimeError("max supply exceeded")

            balances[addr] = balances.get(addr, 0) + amount * MICRO_PER_COIN


        elif t in ("mint", "mint2"):

            required = (("numbers", "seed", "nonce", "dst", "amount") if t == "mint2"
                        else ("numbers", "seed", "nonce", "dst", "amount", "pub", "sig", "msg"))
            for r in required:
                if r not in tx:
                    raise RuntimeError("invalid mint format")

            addr = tx["dst"]
            if not isinstance(addr, str):
                raise RuntimeError("dst must be a string")
            amount = tx["amount"]
            numbers = tx["numbers"]
            seed = tx["seed"]
            nonce = tx["nonce"]
            if not isinstance(nonce, str):
                raise RuntimeError("mint nonce must be a string")

            ref = tx.get("ref")
            base_hash = prev_hash
            usa_ref = produtores.usa_janela_ref(altura_bloco)
            if ref is not None:
                if not usa_ref:
                    raise RuntimeError("ref not allowed before activation height")
                if not isinstance(ref, str) or ref not in state["recent"]:
                    raise RuntimeError("ref is not one of the recent blocks of this chain")
                base_hash = ref
            # from the template activation every mint2 says which block it was mined for and the seed is
            # computed over that template id; before it the fields do not exist
            if produtores.molde(altura_bloco) and t == "mint2":
                if not molde.campos_validos(tx):
                    raise RuntimeError("mint2 must carry the block template (ref, template_height, template_producer, commons_root)")
                recentes = state["recent"]
                if tx["template_height"] != altura_bloco - (len(recentes) - recentes.index(ref)) + 1:
                    raise RuntimeError("template height does not match its parent")
                base_hash = molde.molde_id_hex(tx)
            elif molde.tem_algum_campo(tx):
                raise RuntimeError("block template fields not allowed before activation height")
            if usa_ref and tx.get("seed") in state["seeds_recentes"]:
                raise RuntimeError("seed already used in the recent window")

            host = tx.get("host")
            if host is not None and not isinstance(host, str):
                raise RuntimeError("host must be a string")
            host_no_msg = host if host else ""
            if produtores.tem_campos_de_recibo(tx) and (
                    not host or not produtores.exige_recibo_host(state.get("_height_sendo_processada", 0))):
                raise RuntimeError("host receipt not allowed")

            recycled_flag = tx.get("recycled", False)
            if not isinstance(recycled_flag, bool):
                raise RuntimeError("recycled must be a boolean")

            if t == "mint":
                with CRYPTO_LOCK:
                    derived_addr = pubkey_to_address(tx["pub"])
                    if derived_addr != addr:
                        raise RuntimeError("mint pubkey does not match dst")

                    pub_mint = _require_hex(tx["pub"], "mint pub")
                    expected_msg = (
                        f"mint:{addr}:{seed}:{nonce}:{host_no_msg}:"
                        f"{1 if recycled_flag else 0}"
                        + (f":ref:{ref}" if ref is not None else "")
                    ).encode()
                    msg_recebida = _require_hex(tx["msg"], "mint msg")

                    if msg_recebida != expected_msg:
                        expected_msg_antigo = f"mint:{addr}:{seed}:{nonce}".encode()
                        formato_antigo_valido = (
                            msg_recebida == expected_msg_antigo
                            and not host
                            and not recycled_flag
                            and ref is None
                        )
                        if not formato_antigo_valido:
                            raise RuntimeError("mint msg does not match tx content")
                        expected_msg = expected_msg_antigo

                    sig_mint = _require_hex(tx["sig"], "mint sig")
                    if not ja_conferido and not _ecdsa_legado_ok(pub_mint, sig_mint, expected_msg):
                        raise RuntimeError("invalid mint signature")
                    if v2 and not assinatura_baixo_s(sig_mint):
                        raise RuntimeError("signature is not canonical (low-s)")

            phase = ref_fase if v2 else get_phase_for_mined(state["total_mined"])

            if not isinstance(numbers, list) or len(numbers) != 1:
                raise RuntimeError("must choose exactly 1 number")

            n = numbers[0]
            if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > phase["range"]:
                raise RuntimeError("number out of phase range")

            if not isinstance(amount, int) or isinstance(amount, bool) or amount != MINT_REWARD:
                raise RuntimeError("invalid reward")

            if altura_bloco > state.get("_assume_valido_ate", -1) and not ja_conferido:
                data = base_hash + addr + json.dumps(numbers, sort_keys=True) + str(nonce)
                expected_seed = memory_hard_hexdigest(data.encode())

                if seed != expected_seed:
                    raise RuntimeError("invalid seed")

            gaps_so_far = win_gaps_by_phase[phase["phase"]]
            effective_bits = ref_bits if v2 else effective_pow_bits(phase, gaps_so_far)
            if v2 and usa_ref and ref is not None:
                effective_bits = self._bits_da_base(state, ref, phase, effective_bits, altura_bloco)

            seed_int = int(seed, 16)
            if seed_int >= (1 << (256 - effective_bits)):
                raise RuntimeError("mint does not satisfy mini-PoW target")

            draw = sorteio_do_seed(seed, phase)

            if draw != n:
                raise RuntimeError("not a winning tx")

            prev_ts = last_mint_ts.get(addr, 0)
            if block_ts - prev_ts < phase["cooldown_seconds"]:
                raise RuntimeError("cooldown not satisfied for address")

            if produtores.reciclagem_imediata(state.get("_height_sendo_processada", 0)):
                recycled_flag = state["recycled_available"] >= amount
            if recycled_flag:
                if state["recycled_available"] < amount:
                    raise RuntimeError("no recycled coin available")
            elif state["total_emitted"] + amount > MAX_SUPPLY:
                raise RuntimeError("max supply exceeded")

            if host and not endereco_ok(host):
                raise RuntimeError("host must be a valid Ameixa address")

            last_mint_ts[addr] = block_ts
            if usa_ref:
                state["seeds_recentes"][seed] = altura_bloco

            last_ts_phase = last_win_ts_by_phase[phase["phase"]]
            if produtores.v22(altura_bloco):
                _mb = self._dif_mb(state, phase, altura_bloco)
                _intervalo = ALVO_REDE_S if last_ts_phase is None else max(0, block_ts - last_ts_phase)
                state["dif_mb_by_phase"][phase["phase"]] = ajustar_mb(phase, _mb, _intervalo,
                                                                      produtores.dif_tempo(altura_bloco))
            if last_ts_phase is not None:
                _gaps = win_gaps_by_phase[phase["phase"]]
                _gaps.append(max(0 if v2 else 1, block_ts - last_ts_phase))
                if len(_gaps) > RETARGET_WINDOW:
                    del _gaps[:-RETARGET_WINDOW]
            last_win_ts_by_phase[phase["phase"]] = (
                max(last_ts_phase, block_ts) if (v2 and last_ts_phase is not None) else block_ts)

            if recycled_flag:
                state["recycled_available"] -= amount
            else:
                state["total_emitted"] += amount

            state["total_mined"] += amount
            amount_micro = amount * MICRO_PER_COIN

            if host:
                bonus_bps = phase["host_bonus_bps"]
                if not produtores.host_recebe_bonus(
                    state["prod_last"], host, state.get("_height_sendo_processada", 0), block_ts
                ) or not produtores.hospedagem_conta(tx, state.get("_height_sendo_processada", 0)):
                    bonus_bps = 0
                bonus_micro = (amount_micro * bonus_bps) // 10_000
                if bonus_micro:
                    balances[host] = balances.get(host, 0) + bonus_micro
                balances[addr] = balances.get(addr, 0) + (amount_micro - bonus_micro)
            else:
                balances[addr] = balances.get(addr, 0) + amount_micro


        elif t in ("transfer", "transfer2"):

            required = (["src", "dst", "amount", "nonce"] if t == "transfer2"
                        else ["src", "dst", "amount", "nonce", "sig", "pub", "msg"])
            for r in required:
                if r not in tx:
                    raise RuntimeError("transfer missing fields")

            src = tx["src"]
            dst = tx["dst"]
            if not isinstance(src, str) or not isinstance(dst, str):
                raise RuntimeError("src/dst must be strings")
            if not endereco_ok(dst):
                raise RuntimeError("dst is not a valid Ameixa address")
            if estrito and src == dst:
                raise RuntimeError("transfer to the same address is not allowed")
            amount_micro = tx["amount"]
            nonce = tx["nonce"]

            if not isinstance(amount_micro, int) or isinstance(amount_micro, bool) or amount_micro <= 0:
                raise RuntimeError("invalid amount")

            if not isinstance(nonce, int) or isinstance(nonce, bool) or nonce < 0:
                raise RuntimeError("invalid nonce type")

            tip_micro = regras_v2.gorjeta(tx)
            if "tip" in tx and (t != "transfer2" or not produtores.gorjeta(state.get("_height_sendo_processada", 0))):
                raise RuntimeError("tip not allowed here")

            if t == "transfer":
                with CRYPTO_LOCK:
                    derived = pubkey_to_address(tx["pub"])
                    if derived != src:
                        raise RuntimeError("pubkey mismatch")

                    pub_transf = _require_hex(tx["pub"], "transfer pub")

                    msg = _require_hex(tx["msg"], "transfer msg")
                    sig = _require_hex(tx["sig"], "transfer sig")

                    expected_msg = f"{src}->{dst}:{amount_micro}:{nonce}".encode()
                    if msg != expected_msg:
                        raise RuntimeError("signed message does not match transaction fields")

                    if not ja_conferido and not _ecdsa_legado_ok(pub_transf, sig, msg):
                        raise RuntimeError("invalid signature")
                    if v2 and not assinatura_baixo_s(sig):
                        raise RuntimeError("signature is not canonical (low-s)")

            expected_nonce = nonces.get(src, 0)
            if nonce != expected_nonce:
                raise RuntimeError("invalid nonce")

            if balances.get(src, 0) < amount_micro + tip_micro:
                raise RuntimeError("insufficient funds")

            fee_bps = (ref_fase if v2 else get_phase_for_mined(state["total_mined"]))["fee_bps"]
            fee_micro = (amount_micro * fee_bps) // 10_000
            piso_micro = produtores.taxa_minima_micro(state.get("_height_sendo_processada", 0))
            if piso_micro:
                fee_micro = max(fee_micro, piso_micro)
                if amount_micro <= fee_micro:
                    raise RuntimeError("amount must be greater than the transfer fee")
            net_micro = amount_micro - fee_micro

            balances[src] -= amount_micro + tip_micro
            balances[dst] = balances.get(dst, 0) + net_micro
            nonces[src] = expected_nonce + 1

            state["fee_pool_micro"] += fee_micro + tip_micro
            while state["fee_pool_micro"] >= RECYCLE_THRESHOLD_MICRO:
                state["fee_pool_micro"] -= RECYCLE_THRESHOLD_MICRO
                state["recycled_available"] += 1

        else:
            raise RuntimeError("unknown tx type")

        if registro_novo is not None:
            state["chaves_v2"][regras_v2.dono(tx)] = registro_novo


    MARGEM_PRODUCAO_S = 30
    FOLGA_CABECALHO_BYTES = 4096   # space kept for the header when building a block
    ESTADOS_RECENTES = 4
    ESTADOS_RECENTES_MAX_CONTAS = 50_000

    def _lembrar_estado(self, h, estado):
        if len(estado["balances"]) > self.ESTADOS_RECENTES_MAX_CONTAS:
            return
        lru = self.__dict__.setdefault("_estados_rec", collections.OrderedDict())
        lru[h] = estado
        lru.move_to_end(h)
        while len(lru) > self.ESTADOS_RECENTES:
            lru.popitem(last=False)
        self._guardar_marco(h, estado)

    # ---- marks: states kept every MARCO_INTERVALO blocks, on any branch, by the exact block hash. A block whose
    # parent has no state at hand re-applies at most the blocks since the nearest mark. A kept state is never
    # changed (whoever applies on top always copies first). All under self.lock.
    @staticmethod
    def _tamanho_estado(estado):
        n = sum(len(v) for v in estado.values() if isinstance(v, (dict, list)))
        n += sum(len(v) for v in (estado.get("win_gaps_by_phase") or {}).values())
        return 4096 + 48 * n

    def _marcos(self):
        return self.__dict__.setdefault("_estados_marco", collections.OrderedDict())

    def _lugar_de_marco(self, h):
        """True when block h is at a mark height, above the fixed state."""
        blocos = self.__dict__.get("blocks")
        blk = blocos.get(h) if blocos else None
        altura = blk.get("height", 0) if blk is not None else 0
        if blk is None or blk.get("pruned") is True or altura < MARCO_INTERVALO or altura % MARCO_INTERVALO:
            return False
        fixo = self.__dict__.get("_estado_fixo")
        if fixo is not None and fixo[0] in self.blocks and blk["height"] <= self.blocks[fixo[0]]["height"]:
            return False
        return True

    def _guardar_marco(self, h, estado):
        if not self._lugar_de_marco(h):
            return
        marcos = self._marcos()
        if h in marcos:
            marcos.move_to_end(h)
            return
        tam = self._tamanho_estado(estado)
        if tam > MARCOS_ORCAMENTO_BYTES - MARCOS_RESERVA_PONTAS_BYTES:
            return
        marcos[h] = (estado, tam)
        self._marcos_bytes = self.__dict__.get("_marcos_bytes", 0) + tam
        self._conter_marcos()

    def _marcos_protegidos(self):
        """The newest mark on the path of each tip (best chain first), up to the reserve."""
        marcos = self._marcos()
        pontas = [self._state_tip_hash] + sorted(self.tips)
        livres, prot = MARCOS_RESERVA_PONTAS_BYTES, set()
        for ponta in pontas:
            cur, passos = ponta, 0
            while cur in self.blocks and passos <= 2 * MARCO_INTERVALO:
                if cur in marcos:
                    if cur not in prot and marcos[cur][1] <= livres:
                        prot.add(cur)
                        livres -= marcos[cur][1]
                    break
                cur = self.blocks[cur].get("prev_hash")
                passos += 1
        return prot

    def _conter_marcos(self):
        marcos = self._marcos()
        if self.__dict__.get("_marcos_bytes", 0) <= MARCOS_ORCAMENTO_BYTES:
            return
        prot = self._marcos_protegidos()
        for h in list(marcos):
            if self._marcos_bytes <= MARCOS_ORCAMENTO_BYTES:
                break
            if h in prot:
                continue
            self._marcos_bytes -= marcos.pop(h)[1]

    def _esquecer_marco(self, h):
        item = self.__dict__.get("_estados_marco", {}).pop(h, None)
        if item is not None:
            self._marcos_bytes -= item[1]

    def _gastar_reaplicacao(self, n):
        """Budget of re-applied branch blocks (all sources together). False when it ran out."""
        agora = time.time()
        b = self.__dict__.get("_orc_reaplicar")
        if b is None:
            b = self.__dict__["_orc_reaplicar"] = [REAPLICAR_RAJADA, agora]
        b[0] = min(REAPLICAR_RAJADA, b[0] + (agora - b[1]) * REAPLICAR_POR_S)
        b[1] = agora
        if b[0] < n:
            return False
        b[0] -= n
        return True


    def _estado_em(self, h):
        if h == self._state_tip_hash:
            return self._state
        fixo = self.__dict__.get("_estado_fixo")
        if fixo is not None and fixo[0] == h:
            return fixo[1]
        e = self.__dict__.get("_estados_rec", {}).get(h)
        if e is not None:
            return e
        marcos = self.__dict__.get("_estados_marco")
        if marcos and h in marcos:
            marcos.move_to_end(h)
            return marcos[h][0]
        return None

    def _aplicar_sobre(self, estado_pai, raw, da_arvore=False):
        """Checks block `raw` on top of its parent's state and returns the new state (or raises).
        `da_arvore`: a block already in the tree, so fully checked when it entered; its hash covers the
        signatures and the seeds, so only those are not checked again (everything else is)."""
        novo = self._copy_state(estado_pai)
        if da_arvore:
            novo["_ja_conferido"] = True
        altura = raw["height"]
        novo["_height_sendo_processada"] = altura
        block_ts = raw.get("timestamp", 0)
        self._checar_bloco(raw)
        self._checar_molde(novo, raw)
        velhos = self._abrir_estado(novo, raw)
        for tx in raw.get("txs", []):
            self._apply_tx(novo, tx, raw["prev_hash"], block_ts)
        self._registrar_produtor(novo, raw)
        self._fechar_estado(novo, raw, velhos)
        self._guardar_retrato(novo, altura, raw["hash"])
        self._fim_de_bloco(novo, raw["hash"], altura)
        novo.pop("_ja_conferido", None)
        return novo

    def _validar_bloco_no_ramo(self, raw, block, parent_hash):
        """Full validation of a block on top of parent_hash."""
        estado_pai = self._estado_em(parent_hash)
        if estado_pai is not None:
            return self._aplicar_sobre(estado_pai, raw)
        # without the parent's state: start from the nearest kept state among its ancestors and re-apply only
        # the blocks above it (all validated when they came in); the whole chain only if there is none
        caminho, cur = [], parent_hash
        while len(caminho) < MAX_REAPLICAR and self._estado_em(cur) is None:
            blk = self.blocks[cur]
            if blk["height"] == 0 or blk.get("pruned") is True:
                break
            caminho.append(blk)
            cur = blk["prev_hash"]
        partida = self._estado_em(cur)
        if partida is not None:
            if caminho and not self._gastar_reaplicacao(
                    min(sum(len(b.get("txs") or ()) + 1 for b in caminho), REAPLICAR_RAJADA)):
                raise RuntimeError(MSG_BLOCO_OCUPADO)
            for blk in reversed(caminho):
                partida = self._aplicar_sobre(partida, blk, da_arvore=True)
                self._guardar_marco(blk["hash"], partida)
            self._lembrar_estado(parent_hash, partida)
            return self._aplicar_sobre(partida, raw)
        temp_branch = self._reconstruct_branch(parent_hash) + [raw]
        if not self._gastar_reaplicacao(min(sum(len(b.get("txs") or ()) + 1 for b in temp_branch), REAPLICAR_RAJADA)):
            raise RuntimeError(MSG_BLOCO_OCUPADO)
        return self._build_state_from_chain(
            temp_branch, enforce_genesis_pin=getattr(self, "_enforce_genesis_pin", True))

    def add_block(self, candidate_txs, producer=None, producer_wallet=None):
        """Build a block from candidate transactions, including only those that validate."""
        with self.lock:

            parent = self.tip()
            next_height = parent["height"] + 1
            difficulty = self.get_difficulty_for_height(next_height)
            agora = int(time.time())
            timestamp = max(agora, self._mediana_do_ramo(parent["hash"]) + 1)
            if timestamp > agora + MAX_TIMESTAMP_FUTURO_SEGUNDOS - self.MARGEM_PRODUCAO_S:
                return None, []

            if produtores.exige_produtor(next_height) and producer_wallet is None:
                raise ValueError("this node needs its producer key to build blocks")

            if self._state_tip_hash != parent["hash"]:
                best_chain_so_far = self.get_best_chain()
                self._state = self._build_state_from_chain(best_chain_so_far, enforce_genesis_pin=getattr(self, "_enforce_genesis_pin", True))
                self._state_tip_hash = parent["hash"]

            working_state = self._copy_state(self._state)
            working_state["_height_sendo_processada"] = next_height
            v22 = produtores.v22(next_height)
            if v22:
                estado_v22.iniciar(working_state)

            accepted = []
            rejected = []

            # Room for transactions: the block size limit minus space for the header.
            espaco = (regras_v2.MAX_BLOCK_BYTES_V2 if v22 else MAX_BLOCK_BYTES) - self.FOLGA_CABECALHO_BYTES
            ocupado = 0

            peso_unidade = None
            com_molde = produtores.molde(next_height)
            if com_molde:
                # the ordinary transactions of the template published for this parent (the wins were mined
                # on it), then the wins in rule order
                peso_unidade = self._unidade_do_bloco(self._state, next_height, timestamp)
                prod_bloco = producer_wallet.address if producer_wallet is not None else producer
                vitorias = [t for t in candidate_txs if molde.eh_vitoria(t)]
                comuns_cand = [t for t in candidate_txs if not molde.eh_vitoria(t)]
                salvo = self.__dict__.get("_molde_atual")
                if vitorias and salvo and salvo["ref"] == parent["hash"] and salvo["template_producer"] == prod_bloco:
                    comuns_cand = list(salvo["txs"])
                candidate_txs = comuns_cand + vitorias

            _vitorias_ordenadas = False
            for tx in candidate_txs:
                if com_molde and molde.eh_vitoria(tx) and not _vitorias_ordenadas:
                    break
                if len(accepted) >= MAX_TXS_PER_BLOCK:
                    break
                try:
                    tamanho = len(json.dumps(tx)) + 2
                except (TypeError, ValueError) as e:
                    rejected.append((tx, str(e)))
                    continue
                if ocupado + tamanho > espaco:
                    break
                try:
                    self._apply_tx(working_state, tx, parent["hash"], timestamp)
                    accepted.append(tx)
                    ocupado += tamanho
                except Exception as e:
                    rejected.append((tx, str(e)))

            if com_molde:
                cabeca = {"prev_hash": parent["hash"], "height": next_height, "producer": prod_bloco}
                raiz = molde.raiz_comuns(accepted)
                fila = sorted((t for t in candidate_txs if molde.eh_vitoria(t)),
                              key=lambda t: molde.chave_ordem(t, cabeca, raiz))
                for tx in fila:
                    if len(accepted) >= MAX_TXS_PER_BLOCK:
                        break
                    try:
                        tamanho = len(json.dumps(tx)) + 2
                    except (TypeError, ValueError) as e:
                        rejected.append((tx, str(e)))
                        continue
                    if ocupado + tamanho > espaco:
                        break
                    try:
                        self._apply_tx(working_state, tx, parent["hash"], timestamp)
                        accepted.append(tx)
                        ocupado += tamanho
                    except Exception as e:
                        rejected.append((tx, str(e)))

            if not accepted:
                return None, rejected

            producer_pub = None
            if produtores.exige_produtor(next_height):
                producer = producer_wallet.address
                producer_pub = producer_wallet.pub_hex()
            else:
                producer = None

            produtores.registrar_bloco(working_state["prod_last"], next_height, timestamp, producer, accepted)
            working_state["peso_total"] += peso_do_bloco({"txs": accepted})
            if com_molde:
                working_state["template_weight_total"] = working_state.get("template_weight_total", next_height) + molde.peso_novo(
                    {"height": next_height, "prev_hash": parent["hash"], "producer": producer,
                     "weight_unit": peso_unidade, "txs": accepted})

            state_root = None
            if v22:
                velhos = estado_v22.registros(self._state, estado_v22.tocadas(accepted, producer))
                state_root = estado_v22.fechar(working_state, velhos)

            block = Block(
                height=next_height,
                prev_hash=parent["hash"],
                difficulty=difficulty,
                txs=accepted,
                timestamp=timestamp,
                producer=producer,
                producer_pub=producer_pub,
                state_root=state_root,
                peso_unidade=peso_unidade,
            )

            block.mine()
            if producer_pub is not None:
                block.producer_sig = producer_wallet.sign(
                    produtores.mensagem_assinatura({"hash": block.block_hash})).hex()
            raw = block.to_dict()

            if not block.verify() or not block_within_limits(raw) or (
                    producer_pub is not None and not produtores.assinatura_valida(raw)):
                raise RuntimeError("the block just built does not pass the network rules")

            _cp_local = protocol.CHECKPOINTS.get(next_height)
            if _cp_local is not None and raw["hash"] != _cp_local:
                return None, []

            self.blocks[raw["hash"]] = raw
            self._marcar_chegada(raw["hash"])
            self.children.setdefault(raw["hash"], [])
            self.children.setdefault(parent["hash"], []).append(raw["hash"])
            self.tips.discard(parent["hash"])
            self.tips.add(raw["hash"])

            self._guardar_retrato(working_state, next_height, raw["hash"])
            self._fim_de_bloco(working_state, raw["hash"], next_height)
            self._lembrar_estado(self._state_tip_hash, self._state)
            self._state = working_state
            self._state_tip_hash = raw["hash"]

            self._persistir_ou_reverter()

            return block, rejected


    PRODUTOR_SEM_CHAVE = "AMEIXA" + "0" * 40   # node without a producer key: the win pays but does not weigh

    def molde_para_mineracao(self, producer, candidatos):
        """Template of the next height, fixed while the tip stays the same: parent, height, producer and
        the ordinary transactions (validated in order on the current state, up to half the block space,
        leaving room for the wins). None before the template activation."""
        with self.lock:
            parent = self.tip()
            altura = parent["height"] + 1
            if not produtores.molde(altura):
                return None
            producer = producer or self.PRODUTOR_SEM_CHAVE
            m = self.__dict__.get("_molde_atual")
            if m and m["ref"] == parent["hash"] and m["template_producer"] == producer:
                return m
            if self._state_tip_hash != parent["hash"]:
                self._state = self._build_state_from_chain(
                    self.get_best_chain(), enforce_genesis_pin=getattr(self, "_enforce_genesis_pin", True))
                self._state_tip_hash = parent["hash"]
            trabalho = self._copy_state(self._state)
            trabalho["_height_sendo_processada"] = altura
            if produtores.v22(altura):
                estado_v22.iniciar(trabalho)
            agora = max(int(time.time()), self._mediana_do_ramo(parent["hash"]) + 1)
            espaco = (regras_v2.MAX_BLOCK_BYTES_V2 // 2) if produtores.v22(altura) else (MAX_BLOCK_BYTES // 2)
            ocupado, txs = 0, []
            for tx in candidatos or ():
                if molde.eh_vitoria(tx) or not isinstance(tx, dict):
                    continue
                if len(txs) >= MAX_TXS_PER_BLOCK // 2:
                    break
                try:
                    tamanho = len(json.dumps(tx)) + 2
                    if ocupado + tamanho > espaco:
                        break
                    self._apply_tx(trabalho, tx, parent["hash"], agora)
                except Exception:
                    continue
                txs.append(tx)
                ocupado += tamanho
            raiz = molde.raiz_comuns(txs)
            m = {"ref": parent["hash"], "template_height": altura, "template_producer": producer, "commons_root": raiz,
                 "txs": txs, "wtxids": [regras_v2.wtxid(t) for t in txs],
                 "template_id": molde.molde_id(parent["hash"], altura, producer, raiz).hex()}
            self._molde_atual = m
            return m

    def _gastar_verificacoes(self, n):
        """Signature-check budget for validating rejected side blocks."""
        agora = time.time()
        b = self.__dict__.get("_orc_arq")
        if b is None:
            b = self.__dict__["_orc_arq"] = [ARQUIVO_VERIFICACOES_RAJADA, agora]
        b[0] = min(ARQUIVO_VERIFICACOES_RAJADA, b[0] + (agora - b[1]) * ARQUIVO_VERIFICACOES_POR_S)
        b[1] = agora
        if b[0] < n:
            return False
        b[0] -= n
        return True

    def _arquivar_se_valido(self, raw, block, parent_hash):
        if not self.ARQUIVO_ATIVO or raw["hash"] in self._arq():
            return
        if self._estado_em(parent_hash) is None:
            return
        if not self._gastar_verificacoes(len(raw.get("txs", [])) + 1):
            return
        try:
            self._validar_bloco_no_ramo(raw, block, parent_hash)
        except Exception:
            return
        self._arquivar(raw)

    _orf_bytes = 0

    @property
    def _orf_info(self):
        return self.__dict__.setdefault("_orf_info_d", {})

    def _orfao_remover(self, h):
        orfao = self.orphans.pop(h, None)
        info = self._orf_info.pop(h, None)
        if info is not None:
            self._orf_bytes -= info[1]
        return orfao

    def _orfao_guardar(self, raw, origem):
        """Keep an orphan block within per-source, count and byte limits."""
        h = raw["hash"]
        if h in self.orphans:
            return
        origem = origem or "interno"
        tam = len(json.dumps(raw, sort_keys=True, separators=(",", ":")))
        minhas = [x for x, (o, _) in self._orf_info.items() if o == origem]
        while len(minhas) >= MAX_ORFAOS_POR_ORIGEM:
            self._orfao_remover(minhas.pop(0))
        while self.orphans and (len(self.orphans) >= MAX_ORPHANS or self._orf_bytes + tam > MAX_ORPHAN_BYTES):
            por_origem = {}
            for x, (o, b) in self._orf_info.items():
                por_origem.setdefault(o, []).append(x)
            maior = max(por_origem.values(), key=len)
            self._orfao_remover(maior[0])
        self.orphans[h] = raw
        self._orf_info[h] = (origem, tam)
        self._orf_bytes += tam

    def add_block_from_peer(self, raw, ancestral_pedido=False, origem=None):
        """Validate and insert a block received from a peer."""
        if not block_within_limits(raw):
            return False, "block exceeds size limits"
        if not bloco_com_campos_conhecidos(raw):
            return False, "block has unknown or conflicting fields"

        try:
            block = Block.from_dict(raw)
        except Exception as e:
            return False, str(e)

        if block.height > 0 and block.timestamp > time.time() + FUTURO_ACEITO_DE_PEERS_S:
            return False, MSG_BLOCO_FUTURO

        if not block.verify():
            return False, "invalid pow or merkle"

        _cp = protocol.CHECKPOINTS.get(block.height)
        if _cp is not None and block.block_hash != _cp:
            return False, "block does not match the known checkpoint"

        with self.lock:

            if raw["hash"] in self.blocks:
                return True, MSG_BLOCO_JA_CONHECIDO

            if block.height == 0:
                return False, "genesis block does not match the official one"

            parent_hash = raw["prev_hash"]

            if not isinstance(parent_hash, str) or not _HASH_HEX_MINUSCULO.fullmatch(parent_hash):
                return False, "invalid parent hash"

            if parent_hash not in self.blocks:
                if block.height < 1:
                    return False, "invalid height"
                if not ancestral_pedido and block.height > self.tip()["height"] + MAX_ORFAO_ADIANTE:
                    return False, MSG_BLOCO_LONGE
                if block.difficulty != self.get_difficulty_for_height(block.height):
                    return False, "invalid difficulty"
                if block.height == 1:
                    return False, "invalid parent hash"
                try:
                    self._checar_produtor(raw)
                except RuntimeError as e:
                    return False, str(e)
                self._orfao_guardar(raw, origem)
                if parent_hash in self._arq() and self._vale_ressuscitar(raw, parent_hash):
                    self._ressuscitar_do_arquivo(parent_hash)
                    self.descartar_excecoes_sem_filho()
                    if raw["hash"] in self.blocks:
                        return True, "ok"
                return False, MSG_BLOCO_ORFAO

            parent = self.blocks[parent_hash]

            if block.height != parent["height"] + 1:
                return False, "invalid height sequence"

            if raw.get("timestamp", 0) <= self._mediana_do_ramo(parent_hash):
                return False, "timestamp not after the median of the previous blocks"

            expected = self.get_difficulty_for_height(block.height)
            if block.difficulty != expected:
                return False, "invalid difficulty"

            a_remover = None
            tem_filho_orfao = ancestral_pedido or any(o.get("prev_hash") == raw["hash"] for o in self.orphans.values())
            folhas = [h for h in self.children.get(parent_hash, []) if not self.children.get(h)]
            por_excecao = len(folhas) >= MAX_CHILDREN_PER_PARENT and tem_filho_orfao
            if len(folhas) >= MAX_CHILDREN_PER_PARENT and not tem_filho_orfao:
                protegidos = {self._state_tip_hash}
                protegidos |= {o.get("prev_hash") for o in self.orphans.values() if isinstance(o, dict)}
                try:
                    bc = self.get_best_chain()
                    if bc:
                        protegidos.add(bc[-1]["hash"])
                except Exception:
                    pass
                candidatos = [h for h in folhas if h not in protegidos]
                if not candidatos:
                    self._arquivar_se_valido(raw, block, parent_hash)
                    return False, MSG_BLOCO_SEM_ESPACO
                pior = max(candidatos, key=lambda h: self._chave_de_ordem(self.blocks[h]))
                if not self._chave_de_ordem(raw) < self._chave_de_ordem(self.blocks[pior]):
                    self._arquivar_se_valido(raw, block, parent_hash)
                    return False, MSG_BLOCO_SEM_ESPACO
                a_remover = pior

            try:
                candidate_state = self._validar_bloco_no_ramo(raw, block, parent_hash)
            except Exception as e:
                return False, str(e)

            if a_remover is not None:
                self._arquivar(self.blocks[a_remover], mesmo_na_arvore=True)
                self._remover_folha(a_remover)

            self.blocks[raw["hash"]] = raw
            if por_excecao:
                self.__dict__.setdefault("_por_excecao", set()).add(raw["hash"])
            self._marcar_chegada(raw["hash"])
            self.children.setdefault(raw["hash"], [])
            self.children.setdefault(parent_hash, []).append(raw["hash"])
            self.tips.discard(parent_hash)
            self.tips.add(raw["hash"])
            self._lembrar_estado(raw["hash"], candidate_state)
            self._podar_forks_excedentes()

            best_chain = self.get_best_chain()
            if not (len(best_chain) > raw["height"] and best_chain[raw["height"]]["hash"] == raw["hash"]):
                self._arquivar(raw, mesmo_na_arvore=True)
            cur = self._state_tip_hash
            while cur in self.blocks:
                b_old = self.blocks[cur]
                if len(best_chain) > b_old["height"] and best_chain[b_old["height"]]["hash"] == cur:
                    break
                self._arquivar(b_old, mesmo_na_arvore=True)
                cur = b_old["prev_hash"]
            if best_chain and best_chain[-1]["hash"] == raw["hash"]:
                self._lembrar_estado(self._state_tip_hash, self._state)
                self._state = candidate_state
                self._state_tip_hash = raw["hash"]

            try:
                self._persistir_ou_reverter()
            except Exception:
                return False, "could not persist the block"

            filhos_orfaos = [h for h, o in self.orphans.items() if o.get("prev_hash") == raw["hash"]]
            for h in filhos_orfaos:
                orfao = self._orfao_remover(h)
                if orfao is not None:
                    ok_orfao, msg_orfao = self.add_block_from_peer(orfao)
                    if ok_orfao and msg_orfao != MSG_BLOCO_JA_CONHECIDO:
                        _lista = self.__dict__.setdefault("_promovidos", [])
                        _lista.append(orfao)
                        del _lista[:-MAX_PROMOVIDOS_PENDENTES]

            return True, "ok"

    def coletar_promovidos(self):
        with self.lock:
            lista = self.__dict__.get("_promovidos", [])
            self._promovidos = []
        return sorted(lista, key=lambda b: b.get("height", 0))


    def get_block_by_height(self, h):
        chain = self.get_best_chain()

        if h < 0 or h >= len(chain):
            return None

        return chain[h]
