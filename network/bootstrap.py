"""Initial chain download from peers."""

import requests
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import os
from ledger.chain import Blockchain, _escrever_arquivo_atomico
from ledger import snapshot as retrato

_RETRATOS = {}


def _apagar_base():
    try:
        os.remove(os.path.join(retrato.PASTA, "base.json"))
    except OSError:
        pass
from ledger.weight import peso_do_bloco
from ledger import template as molde, producers as produtores
from ledger.limits import bloco_com_campos_conhecidos
import ipaddress
import time
import protocol
from urllib.parse import urlparse

from network.safety import (
    is_safe_peer_url, get_limitado,
    MAX_RESP_BYTES_PEQUENA, MAX_RESP_BYTES_SNAPSHOT, MAX_RESP_BYTES_LOTE,
)

CHAIN_FILE = str(Path(__file__).resolve().parent.parent / "ledger" / "blocks.jsonl")

MIN_BLOCKS_BEFORE_BOOTSTRAP = 1
BOOTSTRAP_TIMEOUT = 5


MAX_CANDIDATES = 6
MAX_PEERS_PER_GROUP = 2
MAX_PEERS_POR_REDE = 2
PRAZO_CONSULTA_TOTAL_S = 90
MAX_BYTES_UM_BLOCO = 2 * 1024 * 1024
LOTE_BLOCOS = 200
MAX_BYTES_BOOTSTRAP = 8 * 1024 ** 3
FATOR_MEMORIA_JSON = 6
MAX_TEMPO_BOOTSTRAP_S = 6 * 3600
MAX_ALTURA_BOOTSTRAP = 100_000_000


def _memoria_livre():
    """Available memory in bytes, or None when the system does not report it."""
    try:
        with open("/proc/meminfo") as f:
            for linha in f:
                if linha.startswith("MemAvailable:"):
                    return int(linha.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    if os.name == "nt":
        try:
            import ctypes

            class _Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = _Status()
            st.dwLength = ctypes.sizeof(_Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return int(st.ullAvailPhys)
        except Exception:
            pass
    try:
        # systems without /proc (macOS and others): half of the physical memory as the estimate
        total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        if total > 0:
            return total // 2
    except (AttributeError, OSError, ValueError):
        pass
    return None


def orcamento_de_bytes():
    """How much JSON one download may hold: a share of the available memory (JSON becomes Python
    objects several times larger), never above the fixed ceiling."""
    livre = _memoria_livre()
    if livre is None:
        return MAX_BYTES_BOOTSTRAP
    return max(1024 ** 2, min(MAX_BYTES_BOOTSTRAP, livre // FATOR_MEMORIA_JSON))

def _grupo_de_rede(peer):
    try:
        host = urlparse(peer).hostname or peer
        try:
            ip = ipaddress.ip_address(host)
            if ip.version == 4:
                return "v4:" + ".".join(host.split(".")[:2])
            return "v6:" + ip.exploded[:14]
        except ValueError:
            return "dom:" + ".".join(host.lower().split(".")[-2:])
    except Exception:
        return peer


def trabalho_da_cadeia(blocks):
    return sum(peso_do_bloco(b) for b in blocks)


def prioridade_da_cadeia(blocks):
    a = b = 0
    for blk in blocks:
        p, n = Blockchain._prioridade_do_bloco(blk)
        a += p
        b += n
    return (a, b)


def cadeia_vence(blocks, atual):
    """True if `blocks` beats `atual` by the consensus rule."""
    if atual is None:
        return True
    outra = atual[1]
    if produtores.molde(blocks[-1].get("height", 0)) and produtores.molde(outra[-1].get("height", 0)):
        # both tips at or above the template activation: the same rule as Blockchain._ganha
        n, n_atual = sum(map(molde.peso_novo, blocks)), sum(map(molde.peso_novo, outra))
        if n != n_atual:
            return n > n_atual
        comum = 0
        while comum < min(len(blocks), len(outra)) and blocks[comum]["hash"] == outra[comum]["hash"]:
            comum += 1
        s, s_atual = ([x for blk in c[comum:] for x in molde.sementes(blk)] for c in (blocks, outra))
        decide = molde.comparar_sementes(s, s_atual)
        return decide is True
    w, w_atual = trabalho_da_cadeia(blocks), atual[0]
    if w != w_atual:
        return w > w_atual
    if Blockchain.TIE_BREAK == "hospedado":
        p, p_atual = prioridade_da_cadeia(blocks), prioridade_da_cadeia(atual[1])
        if p != p_atual:
            return p > p_atual
    return blocks[-1]["hash"] < atual[1][-1]["hash"]


def bootstrap_from_peers(peers):
    """Download the chain from peers and keep the best valid one."""
    if not peers:
        print("[BOOTSTRAP] No peers available")
        return False

    print("[BOOTSTRAP] Starting...")


    respostas = {}
    trabalho_anunciado = {}

    peers = list(peers)
    random.SystemRandom().shuffle(peers)
    inicio_consulta = time.time()
    for peer in peers:
        if time.time() - inicio_consulta > PRAZO_CONSULTA_TOTAL_S:
            print("[BOOTSTRAP] Query time budget used up; continuing with the peers that answered")
            break

        if not is_safe_peer_url(peer):
            continue

        try:
            r = get_limitado(peer + "/p2p/chain/head", timeout=BOOTSTRAP_TIMEOUT, max_bytes=MAX_RESP_BYTES_PEQUENA)

            if r.status_code != 200:
                continue

            data = r.json()
            altura, hh = data.get("height"), data.get("hash")
            if (not isinstance(altura, int) or isinstance(altura, bool) or altura < 0
                    or altura > MAX_ALTURA_BOOTSTRAP or not isinstance(hh, str)):
                continue
            chave = (altura, hh)
            # from the template activation the claim that orders the candidates is the template weight
            w = data.get("template_work") if produtores.molde(altura) else data.get("work")
            trabalho_anunciado[chave] = max(
                trabalho_anunciado.get(chave, 0),
                w if isinstance(w, int) and not isinstance(w, bool) and w >= 0 else 0)

            respostas.setdefault(chave, []).append(peer)

        except Exception:
            continue

    if not respostas:
        print("[BOOTSTRAP] No valid peer found")
        return False

    total_peers_responderam = sum(len(v) for v in respostas.values())

    grupos = sorted(respostas.items(),
                    key=lambda kv: (trabalho_anunciado.get(kv[0], 0), kv[0][0], len(kv[1])),
                    reverse=True)
    candidatos, por_rede = [], {}
    for (h, hh), lista in grupos:
        for peer in lista[:MAX_PEERS_PER_GROUP]:
            g = _grupo_de_rede(peer)
            if por_rede.get(g, 0) >= MAX_PEERS_POR_REDE:
                continue
            por_rede[g] = por_rede.get(g, 0) + 1
            candidatos.append((peer, h, hh, len(lista)))
    if len(candidatos) > MAX_CANDIDATES:
        fixos = MAX_CANDIDATES - MAX_CANDIDATES // 2
        resto = candidatos[fixos:]
        sorteados = random.SystemRandom().sample(resto, min(len(resto), MAX_CANDIDATES - fixos))
        topo = candidatos[:fixos]
        candidatos = []
        for i in range(max(len(topo), len(sorteados))):
            if i < len(topo):
                candidatos.append(topo[i])
            if i < len(sorteados):
                candidatos.append(sorteados[i])

    melhor = None
    validas = 0
    for peer, altura, hash_declarado, votos in candidatos:
        print(f"[BOOTSTRAP] Trying peer {peer} height={altura} "
              f"({votos}/{total_peers_responderam} peers announce this tip)")
        blocks = _baixar_e_validar(peer, altura, hash_declarado)
        if blocks is None:
            continue
        validas += 1
        w = trabalho_da_cadeia(blocks)
        if cadeia_vence(blocks, melhor):
            melhor = (w, blocks, peer)

    if melhor is None:
        print("[BOOTSTRAP] No peer delivered a valid chain")
        return False

    try:
        ret = _RETRATOS.get(id(melhor[1]))
        if ret is not None:
            retrato.guardar_base(ret)
        else:
            _apagar_base()
        _escrever_arquivo_atomico(CHAIN_FILE, (json.dumps(b) for b in melhor[1]))
        print(f"[BOOTSTRAP] Downloaded {len(melhor[1])} blocks (validated, work {melhor[0]}, from {melhor[2]})")
        return True
    except Exception as e:
        print("[BOOTSTRAP] Save error:", e)
        return False


def _baixar_em_lotes(peer, altura_declarada, inicio=0):
    blocks, usados, t0 = [], 0, time.time()
    while inicio + len(blocks) <= altura_declarada:
        if time.time() - t0 > MAX_TEMPO_BOOTSTRAP_S or usados > orcamento_de_bytes():
            print("[BOOTSTRAP] Batch download exceeded the time/size limit")
            return "falhou"
        de = inicio + len(blocks)
        n = min(LOTE_BLOCOS, altura_declarada + 1 - de)
        try:
            r = get_limitado(peer + f"/p2p/chain/blocks?from={de}&limit={n}",
                             timeout=30, max_bytes=MAX_RESP_BYTES_LOTE)
            if r.status_code != 200:
                print(f"[BOOTSTRAP] {peer}: blocks from height {de} answered HTTP {r.status_code}")
                return None if not blocks else "falhou"
            lote = r.json()
        except Exception as e:
            print(f"[BOOTSTRAP] {peer}: blocks from height {de} not received: {e}")
            return None if not blocks else "falhou"
        if not isinstance(lote, list) or not lote or len(lote) > n or not all(isinstance(b, dict) for b in lote):
            print(f"[BOOTSTRAP] {peer}: malformed block list from height {de}")
            return None if not blocks else "falhou"
        for k, b in enumerate(lote):
            # full blocks only: a header kept without transactions exists only on a node's own disk
            if b.get("height") != de + k or not bloco_com_campos_conhecidos(b):
                print(f"[BOOTSTRAP] {peer}: block at height {de + k} has an unexpected format, rejected")
                return "falhou"
        usados += len(json.dumps(lote))
        blocks.extend(lote)
    return blocks


MARGEM_RETRATO = 100
LOTE_CABECALHOS = 2000


def _baixar_json(url, max_bytes, timeout=30):
    r = get_limitado(url, timeout=timeout, max_bytes=max_bytes)
    if r.status_code != 200:
        raise ValueError("HTTP %d" % r.status_code)
    return r.json()


def _partida_rapida(peer, altura_declarada):
    """Fast start: headers up to a recent state snapshot, the snapshot itself, and only the full
    blocks after it. Returns (blocks, snapshot) or None if the peer offers no usable snapshot.
    The snapshot's block must be a checkpoint; the caller validates the headers against it, the
    snapshot against that header's state_root and every block after it, exactly like a full chain."""
    if os.environ.get("AMEIXA_FULL_SYNC") == "1":
        return None
    try:
        lista = _baixar_json(peer + "/p2p/state", MAX_RESP_BYTES_PEQUENA, BOOTSTRAP_TIMEOUT).get("snapshots", [])
        # only a snapshot pinned by a checkpoint: headers carry little work, so a header chain alone
        # cannot vouch for the state (or the chain weight) a snapshot claims
        lista = [d for d in lista if retrato.fixado(d) and 0 < d["height"] <= altura_declarada - MARGEM_RETRATO]
        if not lista:
            return None
        alvo = max(lista, key=lambda d: d["height"])
        base = alvo["height"]
        genese = _baixar_json(peer + "/p2p/chain/block/0", MAX_BYTES_UM_BLOCO)
        cabecalhos, usados = [], 0
        while len(cabecalhos) < base:
            de = len(cabecalhos) + 1
            n = min(LOTE_CABECALHOS, base - len(cabecalhos))
            lote = _baixar_json(peer + f"/p2p/chain/headers?from={de}&limit={n}", MAX_RESP_BYTES_LOTE)
            if not isinstance(lote, list) or not lote or len(lote) > n:
                return None
            for k, b in enumerate(lote):
                if not isinstance(b, dict) or b.get("height") != de + k or b.get("pruned") is not True:
                    return None
            usados += len(json.dumps(lote))
            if usados > orcamento_de_bytes():
                return None
            cabecalhos.extend(lote)
        if cabecalhos[-1].get("hash") != alvo["hash"]:
            return None
        paginas, total = [], None
        while total is None or len(paginas) < total:
            pg = _baixar_json(peer + f"/p2p/state/{alvo['hash']}?page={len(paginas)}", MAX_RESP_BYTES_LOTE)
            if not isinstance(pg, dict) or pg.get("page") != len(paginas) or not isinstance(pg.get("pages"), int):
                return None
            total = pg["pages"] if total is None else total
            if pg["pages"] != total or total > 100000:
                return None
            paginas.append(pg)
            usados += len(json.dumps(pg))
            if usados > orcamento_de_bytes():
                return None
        ret = {"height": base, "hash": alvo["hash"], "global": paginas[0].get("global"),
               "accounts": [c for p in paginas for c in (p.get("accounts") or [])]}
        depois = _baixar_em_lotes(peer, altura_declarada, inicio=base + 1) if altura_declarada > base else []
        if not isinstance(depois, list):
            return None
        return [genese] + retrato.cabecalhos_com_peso(genese, cabecalhos, ret) + depois, ret
    except Exception as e:
        print(f"[BOOTSTRAP] Fast start not available from {peer}: {e}")
        return None


def _ponta_anunciada_confere(peer, altura, hash_declarado):
    """Check the peer's announced tip before downloading the whole chain."""
    try:
        r = get_limitado(peer + f"/p2p/chain/block/{altura}", timeout=BOOTSTRAP_TIMEOUT,
                         max_bytes=MAX_BYTES_UM_BLOCO)
        if r.status_code == 404:
            return False
        if r.status_code != 200:
            return True
        blk = r.json()
        return isinstance(blk, dict) and blk.get("hash") == hash_declarado and blk.get("height") == altura
    except Exception:
        return True


def _baixar_e_validar(peer, altura_declarada, hash_declarado):
    maior_checkpoint = max(protocol.CHECKPOINTS, default=0)
    if altura_declarada < maior_checkpoint:
        print(f"[BOOTSTRAP] Peer {peer} announced height {altura_declarada}, below checkpoint "
              f"{maior_checkpoint}, rejected")
        return None
    if not _ponta_anunciada_confere(peer, altura_declarada, hash_declarado):
        print(f"[BOOTSTRAP] Peer {peer} does not serve the tip it announced, rejected before download")
        return None

    rapida = _partida_rapida(peer, altura_declarada)
    if rapida is not None:
        blocks, ret = rapida
        if blocks[-1].get("hash") != hash_declarado or blocks[-1].get("height") != altura_declarada:
            print(f"[BOOTSTRAP] Peer {peer} sent another tip during fast start, rejecting")
            return None
        try:
            retrato.guardar_base(ret)
            temp_bc = Blockchain.__new__(Blockchain)
            temp_bc._validate_full_chain(blocks, enforce_genesis_pin=True)
        except Exception as e:
            print(f"[BOOTSTRAP] Peer {peer}: fast start rejected:", e)
            _apagar_base()
            return None
        print(f"[BOOTSTRAP] Fast start verified: state at height {ret['height']} + "
              f"{altura_declarada - ret['height']} full blocks")
        _RETRATOS[id(blocks)] = ret
        return blocks

    try:
        blocks = _baixar_em_lotes(peer, altura_declarada)
        if blocks == "falhou":
            return None
        if blocks is None:
            r = get_limitado(peer + "/api/v1/snapshot", timeout=BOOTSTRAP_TIMEOUT, max_bytes=MAX_RESP_BYTES_SNAPSHOT)

            if r.status_code != 200:
                print("[BOOTSTRAP] Snapshot failed")
                return None

            data = r.json()
            blocks = data.get("blocks")
            if not isinstance(blocks, list) or not all(bloco_com_campos_conhecidos(b) for b in blocks):
                print("[BOOTSTRAP] Snapshot with malformed blocks")
                return None

        if not blocks or len(blocks) < MIN_BLOCKS_BEFORE_BOOTSTRAP:
            print("[BOOTSTRAP] Snapshot too small")
            return None

        ponta = blocks[-1]
        if ponta.get("height", -999) != altura_declarada:
            print(f"[BOOTSTRAP] Peer {peer} declared height {altura_declarada} "
                  f"but delivered only up to height {ponta.get('height')}, rejected")
            return None
        if ponta.get("hash") != hash_declarado:
            print(f"[BOOTSTRAP] Peer {peer} declared one tip and delivered another "
                  f"(different hash), rejected")
            return None

    except Exception as e:
        print("[BOOTSTRAP] Error:", e)
        return None

    try:
        temp_bc = Blockchain.__new__(Blockchain)
        temp_bc._validate_full_chain(blocks, enforce_genesis_pin=True)
    except Exception as e:
        print(f"[BOOTSTRAP] Peer {peer} sent an invalid chain, rejected:", e)
        return None

    return blocks


# ----------------------------------------------------------- Daily copy of the chain (public copies repository)
COPIA_FORMATO = "ameixa-chain-copy-1"
COPIA_MANIFESTO = "manifest.json"
COPIA_ARQUIVO = "chain.jsonl.gz"
COPIA_MAX_MANIFESTO = 64 * 1024
COPIA_TIMEOUT = 60


def _copia_repo():
    return os.environ.get("AMEIXA_CHAIN_COPY_REPO", "").strip() or getattr(protocol, "CHAIN_COPY_REPO", "")


def mensagem_do_manifesto(m):
    sem = {k: v for k, v in m.items() if k != "signature"}
    return b"AMEIXA-CHAIN-COPY-1" + json.dumps(sem, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def conferir_manifesto(m, chaves=None):
    """True when the manifest has the expected format and a valid signature by one of the keys."""
    import hashlib
    from ecdsa import VerifyingKey, SECP256k1, BadSignatureError
    chaves = getattr(protocol, "CHAIN_COPY_KEYS", {}) if chaves is None else chaves
    if not isinstance(m, dict) or m.get("format") != COPIA_FORMATO:
        return False
    if m.get("network") != protocol.NETWORK_ID or m.get("genesis_hash") != protocol.GENESIS_HASH:
        return False
    for k in ("height", "bytes"):
        if not isinstance(m.get(k), int) or isinstance(m.get(k), bool) or m[k] < 0:
            return False
    for k in ("tip_hash", "sha256"):
        v = m.get(k)
        if not (isinstance(v, str) and len(v) == 64 and all(ch in "0123456789abcdef" for ch in v)):
            return False
    if m.get("file") != COPIA_ARQUIVO:
        return False
    s = m.get("signature")
    if not isinstance(s, dict) or s.get("key_id") not in chaves or not isinstance(s.get("sig"), str):
        return False
    try:
        sig = bytes.fromhex(s["sig"])
        if len(sig) != 64 or int.from_bytes(sig[32:], "big") > SECP256k1.order // 2:
            return False
        vk = VerifyingKey.from_string(bytes.fromhex(chaves[s["key_id"]]), curve=SECP256k1, hashfunc=hashlib.sha256)
        return bool(vk.verify(sig, mensagem_do_manifesto(m)))
    except (BadSignatureError, ValueError):
        return False


def _baixar_limitado(url, max_bytes, accept=None):
    if not url.startswith("https://"):
        raise ValueError("not https")
    cab = {"User-Agent": "ameixa-node"}
    if accept:
        cab["Accept"] = accept
    with requests.get(url, headers=cab, timeout=COPIA_TIMEOUT, stream=True, allow_redirects=True) as r:
        if r.status_code != 200 or not r.url.startswith("https://"):
            raise ValueError("HTTP %s" % r.status_code)
        partes, total = [], 0
        for p in r.iter_content(65536):
            total += len(p)
            if total > max_bytes:
                raise ValueError("too large")
            partes.append(p)
        return b"".join(partes)


def bootstrap_from_copy(repo=None, baixar=None):
    """Last resort when no node answers: downloads the newest copy from the copies repository, checks the
    manifest (signature by a key in protocol.CHAIN_COPY_KEYS, network, genesis, size and SHA-256), checks every
    block by the rules and the checkpoints of this release, and only then writes it, in one step. It only runs
    on a node without a chain (the same case as the bootstrap): it never replaces a chain the node already has."""
    import gzip
    import hashlib
    import io
    repo = repo or _copia_repo()
    baixar = baixar or _baixar_limitado
    if not repo:
        return False
    print("[BOOTSTRAP] Trying the daily chain copy at github.com/" + repo)
    try:
        base = "https://github.com/%s/releases/latest/download/" % repo
        m = json.loads(baixar(base + COPIA_MANIFESTO, COPIA_MAX_MANIFESTO))
        if not conferir_manifesto(m):
            print("[BOOTSTRAP] Chain copy: manifest not signed by a known key, or not for this network")
            return False
        maior_checkpoint = max(protocol.CHECKPOINTS, default=0)
        if m["height"] < maior_checkpoint:
            print("[BOOTSTRAP] Chain copy: older than the checkpoint %d of this release" % maior_checkpoint)
            return False
        if m["bytes"] > min(MAX_BYTES_BOOTSTRAP, orcamento_de_bytes()):
            print("[BOOTSTRAP] Chain copy: larger than this machine can load")
            return False
        dados = baixar(base + COPIA_ARQUIVO, m["bytes"])
        if len(dados) != m["bytes"] or hashlib.sha256(dados).hexdigest() != m["sha256"]:
            print("[BOOTSTRAP] Chain copy: the file does not match its manifest")
            return False
        limite = orcamento_de_bytes()
        blocks, lido = [], 0
        with gzip.GzipFile(fileobj=io.BytesIO(dados)) as g:
            for linha in g:
                lido += len(linha)
                if lido > limite:
                    print("[BOOTSTRAP] Chain copy: larger than this machine can load")
                    return False
                if linha.strip():
                    blocks.append(json.loads(linha))
        if not blocks or not all(bloco_com_campos_conhecidos(b) for b in blocks):
            print("[BOOTSTRAP] Chain copy: malformed blocks")
            return False
        if blocks[-1].get("height") != m["height"] or blocks[-1].get("hash") != m["tip_hash"]:
            print("[BOOTSTRAP] Chain copy: the chain does not end at the tip of its manifest")
            return False
        temp_bc = Blockchain.__new__(Blockchain)
        temp_bc._validate_full_chain(blocks, enforce_genesis_pin=True)
    except Exception as e:
        print("[BOOTSTRAP] Chain copy not used:", e)
        return False
    try:
        _apagar_base()
        _escrever_arquivo_atomico(CHAIN_FILE, (json.dumps(b) for b in blocks))
    except Exception as e:
        print("[BOOTSTRAP] Save error:", e)
        return False
    print("[BOOTSTRAP] Chain copy verified and saved: %d blocks up to height %d (copy made %s)"
          % (len(blocks), m["height"], m.get("created_utc", "?")))
    return True
