"""Size and format limits for transactions and blocks, checked before any
expensive work.
"""

import json
import re

MAX_TXS_PER_BLOCK = 100

# Limit for the whole JSON of one transaction.
MAX_TX_BYTES = 2048

# Limit for the whole JSON of one block.
MAX_BLOCK_BYTES = MAX_TXS_PER_BLOCK * MAX_TX_BYTES + 8192

# HTTP request body limits (web/bodylimit.py).
MAX_BODY_BYTES_DEFAULT = 32 * 1024
MAX_BLOCK_BYTES_V22 = 1024 * 1024
MAX_BODY_BYTES_BLOCK = max(MAX_BLOCK_BYTES, MAX_BLOCK_BYTES_V22) + 4096

MAX_TX_FIELDS = 24
MAX_KEY_CHARS = 32
MAX_LIST_ITEMS = 8
MAX_LIST_ITEM_CHARS = 64
MAX_INT_ABS = 2 ** 64

# Maximum characters per known text field; unknown fields use the default.
FIELD_MAX_CHARS = {
    "type": 16,
    "src": 66,
    "dst": 66,
    "host": 66,
    "pub": 130,
    "sig": 130,
    "seed": 130,
    "msg": 600,
    "nonce": 24,
}
DEFAULT_FIELD_MAX_CHARS = 128

BLOCK_HEADER_TEXT_MAX_CHARS = 128


def _int_ok(v) -> bool:
    return -MAX_INT_ABS <= v <= MAX_INT_ABS


def _value_ok(key: str, v) -> bool:
    if key == "recycled":
        return v is None or isinstance(v, bool)
    if v is None:
        return True
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return _int_ok(v)
    if isinstance(v, float):
        return False
    if isinstance(v, str):
        return len(v) <= FIELD_MAX_CHARS.get(key, DEFAULT_FIELD_MAX_CHARS)
    if isinstance(v, list):
        if len(v) > MAX_LIST_ITEMS:
            return False
        for item in v:
            if isinstance(item, bool):
                continue
            if isinstance(item, int):
                if not _int_ok(item):
                    return False
            elif isinstance(item, str):
                if len(item) > MAX_LIST_ITEM_CHARS:
                    return False
            else:
                return False
        return True
    return False


CAMPOS_TRANSFER = frozenset({"type", "src", "dst", "amount", "nonce", "sig", "pub", "msg"})
CAMPOS_MINT_OBRIGATORIOS = frozenset({"type", "dst", "amount", "numbers", "seed", "nonce", "pub", "sig", "msg"})
CAMPOS_MINT_OPCIONAIS = frozenset({"host", "recycled", "host_pub", "host_sig", "ref"})
CAMPOS_GENESIS = frozenset({"type", "dst", "amount", "timestamp"})


_RE_HEX_CHAVE = re.compile(r"[0-9a-f]{128}")
_RE_HEX_HASH = re.compile(r"[0-9a-f]{64}")
_RE_HEX_MSG = re.compile(r"(?:[0-9a-f]{2})*")


def _hex_canonico(tx) -> bool:
    pub, sig, msg = tx.get("pub"), tx.get("sig"), tx.get("msg")
    return (isinstance(pub, str) and _RE_HEX_CHAVE.fullmatch(pub) is not None
            and isinstance(sig, str) and _RE_HEX_CHAVE.fullmatch(sig) is not None
            and isinstance(msg, str) and _RE_HEX_MSG.fullmatch(msg) is not None)


def tx_canonica(tx) -> bool:
    """Canonical transaction format (strict rules)."""
    if not isinstance(tx, dict):
        return False
    campos = set(tx)
    t = tx.get("type")
    if t == "transfer":
        return campos == CAMPOS_TRANSFER and _hex_canonico(tx)
    if t == "mint":
        if not (CAMPOS_MINT_OBRIGATORIOS <= campos <= (CAMPOS_MINT_OBRIGATORIOS | CAMPOS_MINT_OPCIONAIS)):
            return False
        if not _hex_canonico(tx):
            return False
        if "host" in tx and not (isinstance(tx["host"], str) and tx["host"]):
            return False
        if "recycled" in tx and tx["recycled"] is not True:
            return False
        if "ref" in tx and not (isinstance(tx["ref"], str) and _RE_HEX_HASH.fullmatch(tx["ref"]) is not None):
            return False
        if "host_pub" in tx or "host_sig" in tx:
            if "host" not in tx:
                return False
            for k in ("host_pub", "host_sig"):
                if not (isinstance(tx.get(k), str) and _RE_HEX_CHAVE.fullmatch(tx[k]) is not None):
                    return False
        return True
    if t == "genesis":
        return campos == CAMPOS_GENESIS
    return False


def tx_within_limits(tx) -> bool:
    """Transaction size and field limits."""
    try:
        if not isinstance(tx, dict):
            return False
        if len(tx) > MAX_TX_FIELDS:
            return False
        for k, v in tx.items():
            if not isinstance(k, str) or len(k) > MAX_KEY_CHARS:
                return False
            if not _value_ok(k, v):
                return False
        return len(json.dumps(tx, sort_keys=True)) <= MAX_TX_BYTES
    except Exception:
        return False


def _bloco_v22(height) -> bool:
    if not isinstance(height, int) or isinstance(height, bool):
        return False
    from ledger import producers as produtores
    return produtores.v22(height)


def block_within_limits(raw) -> bool:
    """Block size and field limits."""
    try:
        if not isinstance(raw, dict):
            return False

        txs = raw.get("txs", [])
        if not isinstance(txs, list) or len(txs) > MAX_TXS_PER_BLOCK:
            return False

        for k, v in raw.items():
            if k == "txs":
                continue
            if not isinstance(k, str) or len(k) > MAX_KEY_CHARS:
                return False
            if isinstance(v, str):
                if len(v) > BLOCK_HEADER_TEXT_MAX_CHARS:
                    return False
            elif v is None:
                pass
            elif isinstance(v, bool):
                return False
            elif isinstance(v, float):
                return False
            elif isinstance(v, int):
                if not _int_ok(v):
                    return False
            elif isinstance(v, list):
                if len(v) > MAX_TXS_PER_BLOCK:
                    return False
                for item in v:
                    if not isinstance(item, str) or len(item) > BLOCK_HEADER_TEXT_MAX_CHARS:
                        return False
            else:
                return False

        v22 = _bloco_v22(raw.get("height"))
        for tx in txs:
            if v22 and isinstance(tx, dict) and tx.get("type") in ("transfer2", "mint2"):
                from ledger import rules_v2 as regras_v2
                if len(json.dumps(tx, sort_keys=True)) > regras_v2.MAX_TX_BYTES_V2:
                    return False
            elif not tx_within_limits(tx):
                return False

        if v22:
            from ledger import rules_v2 as regras_v2
            return len(json.dumps(raw)) <= regras_v2.MAX_BLOCK_BYTES_V2
        return len(json.dumps(raw)) <= MAX_BLOCK_BYTES
    except Exception:
        return False


def amount_to_micro(amount_str) -> int:
    """Parse a decimal amount into integer micro-units."""
    from decimal import Decimal, InvalidOperation, localcontext
    from ledger.phases import MAX_SUPPLY, MICRO_PER_COIN
    try:
        texto = str(amount_str).strip().replace(",", ".")
        if len(texto) > 64:
            raise ValueError("invalid amount format")
        value = Decimal(texto)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("invalid amount format")
    if not value.is_finite():
        raise ValueError("invalid amount format")
    if value <= 0:
        raise ValueError("amount must be positive")
    if value > MAX_SUPPLY:
        raise ValueError("amount is above the maximum supply")
    with localcontext() as ctx:
        ctx.prec = 200
        micro = value * MICRO_PER_COIN
        inteiro = micro == micro.to_integral_value()
    if not inteiro:
        raise ValueError("amount has more decimal precision than supported")
    return int(micro)


CAMPOS_DO_BLOCO = frozenset({
    "height", "prev_hash", "timestamp", "difficulty", "nonce", "merkle_root", "hash",
    "network", "version", "producer", "producer_pub", "producer_sig", "txs", "txids",
    "witness_root", "state_root",
    "weight_unit",          # block template: only from its activation, checked by consensus
})


def cabecalho_com_campos_conhecidos(raw) -> bool:
    """A header stored without transactions (below a node's base): only header fields."""
    return (isinstance(raw, dict) and raw.get("pruned") is True and "txs" not in raw and "txids" not in raw
            and all(k in CAMPOS_DO_BLOCO or k in ("pruned", "weight", "template_weight") for k in raw)
            and len(json.dumps(raw)) <= 8192)


def bloco_com_campos_conhecidos(raw) -> bool:
    if not isinstance(raw, dict):
        return False
    if any(k not in CAMPOS_DO_BLOCO for k in raw):
        return False
    if raw.get("txids"):
        return False
    if "txs" in raw and not isinstance(raw["txs"], list):
        return False
    if "txids" in raw and not isinstance(raw["txids"], list):
        return False
    return True


_ORDEM_SECP256K1 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def assinatura_baixo_s(sig) -> bool:
    """Signature uses the low-s form."""
    raw = bytes.fromhex(sig) if isinstance(sig, str) else bytes(sig)
    return len(raw) == 64 and int.from_bytes(raw[32:], "big") <= _ORDEM_SECP256K1 // 2


def normalizar_baixo_s(sig: bytes) -> bytes:
    s_val = int.from_bytes(sig[32:], "big")
    if s_val > _ORDEM_SECP256K1 // 2:
        s_val = _ORDEM_SECP256K1 - s_val
    return sig[:32] + s_val.to_bytes(32, "big")
