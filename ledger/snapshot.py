"""State snapshots for fast start.

A full node keeps, every INTERVALO blocks (v22), the state exactly as the block's state_root commits to
it: after the block's transactions and producer registration, before the block's own hash joins the
recent window. A new node only starts from a snapshot whose block is a checkpoint of the release it runs
(block headers carry little work of their own, so the header chain alone cannot vouch for a state): it
downloads the snapshot, checks it against that header's state_root, applies the end-of-block step and
continues from there, validating every block after it."""

import json
import os
import re

import protocol
from ledger import state_v22 as estado_v22, producers as produtores
from ledger.muhash import MuHash3072

INTERVALO = 1000
GUARDAR = 3
PASTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "estados")
POR_PAGINA = 1000
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def deve_guardar(altura):
    return altura > 0 and altura % INTERVALO == 0 and produtores.v22(altura)


def montar(state, altura, block_hash):
    """Snapshot of a state (as committed by the block's state_root)."""
    contas = []
    for addr in sorted(estado_v22.contas(state)):
        r = estado_v22.registro(state, addr)
        if r is not None:
            contas.append(json.loads(r))
    glob = {k: state[k] for k in estado_v22._CAMPOS_GLOBAIS}
    if "template_weight_total" in state:
        glob["template_weight_total"] = state["template_weight_total"]
    return {"height": altura, "hash": block_hash, "global": glob, "accounts": contas}


def guardar(state, altura, block_hash, pasta=None):
    pasta = pasta or PASTA
    os.makedirs(pasta, exist_ok=True)
    final = os.path.join(pasta, "%d-%s.json" % (altura, block_hash))
    if os.path.exists(final):
        return final
    tmp = final + ".tmp"
    with open(tmp, "w") as f:
        json.dump(montar(state, altura, block_hash), f, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, final)
    existentes = sorted((int(n.split("-")[0]), n) for n in os.listdir(pasta) if re.match(r"^\d+-[0-9a-f]{64}\.json$", n))
    alturas = sorted({a for a, _n in existentes})
    for a, n in existentes:
        if a not in alturas[-GUARDAR:] and a not in protocol.CHECKPOINTS:
            try:
                os.remove(os.path.join(pasta, n))
            except OSError:
                pass
    return final


def disponiveis(pasta=None):
    pasta = pasta or PASTA
    try:
        nomes = os.listdir(pasta)
    except OSError:
        return []
    out = []
    for n in nomes:
        m = re.match(r"^(\d+)-([0-9a-f]{64})\.json$", n)
        if m:
            out.append({"height": int(m.group(1)), "hash": m.group(2)})
    b = ler_base(pasta)
    if isinstance(b, dict) and isinstance(b.get("height"), int) and _HEX64.match(str(b.get("hash"))) \
            and all(d["hash"] != b["hash"] for d in out):
        out.append({"height": b["height"], "hash": b["hash"]})
    return sorted(out, key=lambda x: x["height"])


def fixado(d):
    """True if the snapshot's block is a checkpoint of this release (or of the operator's own file)."""
    return isinstance(d, dict) and protocol.CHECKPOINTS.get(d.get("height")) == d.get("hash")


_cache = {}


def ler(block_hash, pasta=None):
    """The snapshot at that block (kept in memory while it is the last one read)."""
    pasta = pasta or PASTA
    if not isinstance(block_hash, str) or not _HEX64.match(block_hash):
        return None
    for d in disponiveis(pasta):
        if d["hash"] == block_hash:
            caminho = os.path.join(pasta, "%d-%s.json" % (d["height"], d["hash"]))
            if not os.path.exists(caminho):
                caminho = os.path.join(pasta, "base.json")
            try:
                chave = (caminho, os.stat(caminho).st_mtime_ns)
                if _cache.get("chave") != chave:
                    with open(caminho) as f:
                        _cache.update(chave=chave, valor=json.load(f))
                return _cache["valor"]
            except (OSError, ValueError):
                return None
    return None


def pagina(retrato, n):
    contas = retrato["accounts"]
    ini = n * POR_PAGINA
    return {"height": retrato["height"], "hash": retrato["hash"], "page": n,
            "pages": max(1, -(-len(contas) // POR_PAGINA)),
            "global": retrato["global"] if n == 0 else None, "accounts": contas[ini:ini + POR_PAGINA]}


# ----------------------------------------------------------------- import (new node)

def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _conta_ok(c):
    if not (isinstance(c, list) and len(c) == 6 and isinstance(c[0], str) and 0 < len(c[0]) <= 66):
        return False
    _addr, saldo, nonce, vitoria, produziu, chaves = c
    if not (_int(saldo) and saldo >= 0 and _int(nonce) and nonce >= 0):
        return False
    if not all(v is None or (_int(v) and v >= 0) for v in (vitoria, produziu)):
        return False
    if chaves is not None and not (isinstance(chaves, list) and len(chaves) == 3
                                   and all(isinstance(x, str) and re.match(r"^([0-9a-f]{2})+$", x) for x in chaves)):
        return False
    return True


def importar(retrato, cabecalho, estado_vazio, fim_de_bloco):
    """Builds the state from a snapshot ONLY if it matches the header's state_root, then applies the
    end-of-block step. Raises ValueError otherwise. `cabecalho` must come from a verified header chain."""
    if not isinstance(retrato, dict) or not isinstance(cabecalho, dict):
        raise ValueError("malformed snapshot")
    altura, h = cabecalho.get("height"), cabecalho.get("hash")
    if retrato.get("height") != altura or retrato.get("hash") != h or not _HEX64.match(cabecalho.get("state_root") or ""):
        raise ValueError("snapshot does not belong to this header")
    contas = retrato.get("accounts")
    g = retrato.get("global")
    from ledger import producers as produtores
    campos = set(estado_v22._CAMPOS_GLOBAIS) | ({"template_weight_total"} if produtores.molde(altura) else set())
    if not isinstance(contas, list) or not isinstance(g, dict) or set(g) != campos:
        raise ValueError("malformed snapshot")
    state = estado_vazio()
    mh = MuHash3072()
    vistos = set()
    for c in contas:
        if not _conta_ok(c) or c[0] in vistos:
            raise ValueError("malformed account in snapshot")
        vistos.add(c[0])
        addr, saldo, nonce, vitoria, produziu, chaves = c
        if saldo:
            state["balances"][addr] = saldo
        if nonce:
            state["nonces"][addr] = nonce
        if vitoria is not None:
            state["last_mint_ts"][addr] = vitoria
        if produziu is not None:
            state["prod_last"][addr] = produziu
        if chaves is not None:
            state["chaves_v2"][addr] = tuple(bytes.fromhex(x) for x in chaves)
        r = estado_v22.registro(state, addr)
        if r is None or r != estado_v22._json(c):
            raise ValueError("account record is not canonical")
        mh.insert(r)
    try:
        for k in ("total_emitted", "total_mined", "fee_pool_micro", "recycled_available", "peso_total") + (
                ("template_weight_total",) if "template_weight_total" in g else ()):
            if not _int(g[k]) or g[k] < 0:
                raise ValueError(k)
            state[k] = g[k]
        state["win_gaps_by_phase"] = {int(k): list(v) for k, v in g["win_gaps_by_phase"].items()}
        state["last_win_ts_by_phase"] = {int(k): v for k, v in g["last_win_ts_by_phase"].items()}
        state["dif_mb_by_phase"] = {int(k): v for k, v in g["dif_mb_by_phase"].items()}
        if set(state["dif_mb_by_phase"]) != set(state["win_gaps_by_phase"]) or not all(
                v is None or _int(v) for v in state["dif_mb_by_phase"].values()):
            raise ValueError("dif_mb_by_phase")
        state["seeds_recentes"] = dict(g["seeds_recentes"])
        state["recent"] = list(g["recent"])
        state["recent_bits"] = [tuple(x) for x in g["recent_bits"]]
    except (ValueError, TypeError, AttributeError) as e:
        raise ValueError("malformed global fields in snapshot") from e
    state["muhash"] = mh
    if estado_v22.raiz(state) != cabecalho["state_root"]:
        raise ValueError("snapshot does not match the header's state_root")
    fim_de_bloco(state, h, altura)
    return state


# ----------------------------------------------------------------- the local base

def cabecalhos_com_peso(genese, cabecalhos, r):
    """Headers as a node keeps them below its base: the weight of the whole prefix (committed by
    the snapshot as peso_total) goes on the base header, 1 on every other header."""
    from ledger.weight import peso_do_bloco
    out = [{k: v for k, v in c.items() if k not in ("weight", "template_weight")} for c in cabecalhos]
    resto = r["global"]["peso_total"] - peso_do_bloco(genese) - (len(out) - 1)
    if not out or resto < 1:
        raise ValueError("snapshot weight does not fit the headers")
    out[-1]["weight"] = resto
    if "template_weight_total" in r["global"]:
        # same for the weight of the block template rule: 1 per block before its
        # activation, so what the prefix weighs above that goes on the base header too
        resto_novo = r["global"]["template_weight_total"] - (len(out) - 1) - 1
        if resto_novo < 1:
            raise ValueError("snapshot weight does not fit the headers")
        out[-1]["template_weight"] = resto_novo
    return out


def guardar_base(r, pasta=None):
    """The snapshot this node started from (kept while the node has pruned history)."""
    pasta = pasta or PASTA
    os.makedirs(pasta, exist_ok=True)
    final = os.path.join(pasta, "base.json")
    tmp = final + ".tmp"
    with open(tmp, "w") as f:
        json.dump(r, f, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, final)


def ler_base(pasta=None):
    try:
        with open(os.path.join(pasta or PASTA, "base.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
