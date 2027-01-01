"""v22 transactions: format, identity and authorization (ESPEC-v22.md).

The single implementation of these rules: chain.py (consensus), ledger.py and p2p/node.py all call it.
Balance, nonce, fee and mining rules are the same as for the current transaction types and stay where
they are; this module only decides whether a v22 transaction is well formed and authorized.
"""

import hashlib
import json
import re

import protocol
from ledger import pq, producers as produtores

TRANSFER2 = "transfer2"
MINT2 = "mint2"
TIPOS = frozenset({TRANSFER2, MINT2})

MAX_TX_BYTES_V2 = 16 * 1024
MAX_BLOCK_BYTES_V2 = 1024 * 1024

_NUCLEO_TRANSFER2 = ("type", "src", "dst", "amount", "nonce")
_NUCLEO_MINT2 = ("type", "dst", "amount", "numbers", "seed", "nonce")
_MINT2_OPCIONAIS = ("host", "recycled", "ref", "template_height", "template_producer", "commons_root")   # the last 3: block template
_TRANSFER2_OPCIONAIS = ("tip",)
_DIA = frozenset({"ec_sig", "ml_sig"})
_REGISTRO = frozenset({"ec_pub", "ml_pub", "h_rescue"})
_RESGATE = frozenset({"slh_pub", "slh_sig", "h_daily"})

_B64 = {
    "ec_sig": pq.ECDSA_SIG_BYTES, "ml_sig": pq.MLDSA_SIG_BYTES,
    "ec_pub": pq.ECDSA_PUB_BYTES, "ml_pub": pq.MLDSA_PUB_BYTES,
    "slh_pub": pq.SLH_PUB_BYTES, "slh_sig": pq.SLH_SIG_BYTES,
}
_RE_HASH = re.compile(r"[0-9a-f]{64}")
_RE_ENDERECO_V1 = re.compile(r"AMEIXA[0-9a-f]{40}")
_RE_NONCE_MINT = re.compile(r"[0-9a-zA-Z_-]{1,24}")


def eh_v2(tx) -> bool:
    return isinstance(tx, dict) and isinstance(tx.get("type"), str) and tx["type"] in TIPOS


def endereco_valido(addr) -> bool:
    """Any address that can receive coins: the current format or v2."""
    return isinstance(addr, str) and (_RE_ENDERECO_V1.fullmatch(addr) is not None or pq.is_v2_address(addr))


def _campos_nucleo(tx):
    if tx["type"] == TRANSFER2:
        return list(_NUCLEO_TRANSFER2) + [k for k in _TRANSFER2_OPCIONAIS if k in tx]
    return list(_NUCLEO_MINT2) + [k for k in _MINT2_OPCIONAIS if k in tx]


def nucleo(tx) -> bytes:
    """The bytes that are signed and identify a v22 transaction: content fields only."""
    return json.dumps({k: tx[k] for k in _campos_nucleo(tx)}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True).encode("ascii")


def txid(tx) -> str:
    """Identity without signatures (v22). Current types keep the hash of the whole transaction."""
    if eh_v2(tx):
        return hashlib.sha256(nucleo(tx)).hexdigest()
    return hashlib.sha256(json.dumps(tx, sort_keys=True).encode()).hexdigest()


def wtxid(tx) -> str:
    """Identity with signatures."""
    return hashlib.sha256(json.dumps(tx, sort_keys=True).encode()).hexdigest()


def contexto(tipo: str) -> bytes:
    return pq.contexto(protocol.NETWORK_ID, protocol.GENESIS_HASH, tipo)


def _int(v, minimo):
    return isinstance(v, int) and not isinstance(v, bool) and minimo <= v < 2 ** 63


def canonica(tx) -> bool:
    """Exact field set and exact encoding: one meaning has one spelling (one txid, one wtxid)."""
    try:
        if not eh_v2(tx) or not all(isinstance(k, str) for k in tx):
            return False
        if len(json.dumps(tx, sort_keys=True)) > MAX_TX_BYTES_V2:
            return False
        campos = set(tx)
        base = set(_campos_nucleo(tx))
        auth = campos - base
        if tx["type"] == TRANSFER2:
            if auth not in (_DIA, _DIA | _REGISTRO, _RESGATE):
                return False
            if not pq.is_v2_address(tx["src"]) or not endereco_valido(tx["dst"]) or tx["src"] == tx["dst"]:
                return False
            if not _int(tx["amount"], 1) or not _int(tx["nonce"], 0):
                return False
            if "tip" in tx and not _int(tx["tip"], 1):
                return False
        else:
            if auth not in (_DIA, _DIA | _REGISTRO, _RESGATE):
                return False
            if not pq.is_v2_address(tx["dst"]):
                return False
            if not _int(tx["amount"], 1) or not isinstance(tx["nonce"], str) or not _RE_NONCE_MINT.fullmatch(tx["nonce"]):
                return False
            nums = tx["numbers"]
            if not (isinstance(nums, list) and len(nums) == 1 and _int(nums[0], 1)):
                return False
            if not (isinstance(tx["seed"], str) and _RE_HASH.fullmatch(tx["seed"])):
                return False
            if "host" in tx and not endereco_valido(tx["host"]):
                return False
            if "recycled" in tx and tx["recycled"] is not True:
                return False
            if "ref" in tx and not (isinstance(tx["ref"], str) and _RE_HASH.fullmatch(tx["ref"])):
                return False
            if any(k in tx for k in ("template_height", "template_producer", "commons_root")):
                from ledger import template as molde
                if not molde.campos_validos(tx):
                    return False
        for k in auth:
            if k in _B64:
                if pq.b64d(tx[k], _B64[k]) is None:
                    return False
            elif not (isinstance(tx[k], str) and _RE_HASH.fullmatch(tx[k])):
                return False
        return True
    except Exception:
        return False


def gorjeta(tx) -> int:
    """Priority tip in micro-AMEIXA (0 when there is none)."""
    if isinstance(tx, dict) and tx.get("type") == TRANSFER2:
        v = tx.get("tip", 0)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            return v
    return 0


def dono(tx) -> str:
    return tx["src"] if tx["type"] == TRANSFER2 else tx["dst"]


def _chaves_iguais(tx, registro):
    try:
        return (pq.b64d(tx["ec_pub"], pq.ECDSA_PUB_BYTES) == registro[0]
                and pq.b64d(tx["ml_pub"], pq.MLDSA_PUB_BYTES) == registro[1]
                and bytes.fromhex(tx["h_rescue"]) == registro[2])
    except Exception:
        return False


def autorizar(tx, registro, altura, ja_conferida=False):
    """Check that the owner authorized this transaction.

    `registro` is the (ec_pub, ml_pub, h_rescue) already registered for the owner, or None.
    Returns the registration to store (first daily spend) or None. Raises RuntimeError otherwise.
    The transaction must already be canonical. `ja_conferida`: it comes from a block of the tree, whose
    signatures were checked when it entered; every other rule is still applied.
    """
    addr = dono(tx)
    ctx = contexto(tx["type"])
    msg = nucleo(tx)
    if _RESGATE <= set(tx):
        # A win signed by the rescue key only while daily signatures are switched off: otherwise the
        # daily path is the only one for wins, so the switch never stops issuance.
        if tx["type"] == MINT2 and not produtores.ml_dsa_desligado(altura):
            raise RuntimeError("wins use the daily signatures while they are on")
        slh_pub = pq.b64d(tx["slh_pub"], pq.SLH_PUB_BYTES)
        hd = bytes.fromhex(tx["h_daily"])
        if registro is not None and pq.h_daily(registro[0], registro[1]) != hd:
            raise RuntimeError("rescue does not match the registered keys")
        if not ja_conferida and not pq.verify_rescue(addr, ctx, msg, slh_pub, hd, pq.b64d(tx["slh_sig"], pq.SLH_SIG_BYTES)):
            raise RuntimeError("invalid rescue signature")
        return None
    if produtores.ml_dsa_desligado(altura):
        raise RuntimeError("daily signatures are disabled: use the rescue path")
    traz_chaves = _REGISTRO <= set(tx)
    if registro is None and not traz_chaves:
        raise RuntimeError("first daily spend must carry the public keys")
    if registro is not None and traz_chaves:
        # from the template activation the same keys again are accepted (a spend and a win of the same
        # new address in one block both carry them); different keys are still refused
        if not (produtores.molde(altura) and _chaves_iguais(tx, registro)):
            raise RuntimeError("public keys already registered for this address")
        traz_chaves = False
    if traz_chaves:
        ec_pub = pq.b64d(tx["ec_pub"], pq.ECDSA_PUB_BYTES)
        ml_pub = pq.b64d(tx["ml_pub"], pq.MLDSA_PUB_BYTES)
        hr = bytes.fromhex(tx["h_rescue"])
    else:
        ec_pub, ml_pub, hr = registro
    ok = ja_conferida or pq.verify_daily(addr, ctx, msg, ec_pub, ml_pub, hr,
                         pq.b64d(tx["ec_sig"], pq.ECDSA_SIG_BYTES), pq.b64d(tx["ml_sig"], pq.MLDSA_SIG_BYTES))
    if not ok:
        raise RuntimeError("invalid daily signatures")
    return (ec_pub, ml_pub, hr) if traz_chaves else None


def checar_destino(tx, altura):
    """Switches that limit where coins may go (none of them freezes a balance)."""
    if tx.get("type") == "transfer" and produtores.legado_so_para_v2(altura) and not pq.is_v2_address(tx.get("dst")):
        raise RuntimeError("legacy addresses may only send to v2 addresses")
    if tx.get("type") == "mint" and produtores.so_v2_recebe_vitoria(altura):
        raise RuntimeError("wins are paid to v2 addresses only")


def merkle(hashes) -> str:
    """Merkle root over hex hashes (same pairing rule as the current merkle_root)."""
    if not hashes:
        return hashlib.sha256(b"").hexdigest()
    nivel = list(hashes)
    while len(nivel) > 1:
        nivel = [hashlib.sha256((nivel[i] + (nivel[i + 1] if i + 1 < len(nivel) else nivel[i])).encode()).hexdigest()
                 for i in range(0, len(nivel), 2)]
    return nivel[0]


def merkle_root(txs) -> str:
    return merkle([txid(t) for t in txs])


def witness_root(txs) -> str:
    return merkle([wtxid(t) for t in txs])


# ----------------------------------------------------------------- wallet side

def montar(chaves: "pq.ChavesV2", tx_conteudo: dict, registrado: bool) -> dict:
    """Sign content fields with the daily path; add the keys when not yet registered."""
    tx = dict(tx_conteudo)
    ec, ml = chaves.sign_daily(contexto(tx["type"]), nucleo(tx))
    tx["ec_sig"], tx["ml_sig"] = pq.b64e(ec), pq.b64e(ml)
    if not registrado:
        tx["ec_pub"], tx["ml_pub"] = pq.b64e(chaves.ecdsa_pub), pq.b64e(chaves.mldsa_pub)
        tx["h_rescue"] = chaves.h_rescue.hex()
    return tx


def montar_resgate(chaves: "pq.ChavesV2", tx_conteudo: dict) -> dict:
    tx = dict(tx_conteudo)
    tx["slh_sig"] = pq.b64e(chaves.sign_rescue(contexto(tx["type"]), nucleo(tx)))
    tx["slh_pub"] = pq.b64e(chaves.slh_pub)
    tx["h_daily"] = chaves.h_daily.hex()
    return tx


def _confere_limites():
    from ledger import limits
    assert limits.MAX_BLOCK_BYTES_V22 == MAX_BLOCK_BYTES_V2


_confere_limites()
