"""State commitment (state_root) carried by every block from the v22 activation height.

accounts   = MuHash3072 over one record per account:
             [address, balance, nonce, last win, last produced block, registered keys]
global     = sorted JSON of the chain-wide fields
state_root = SHA-256("AMEIXA-STATE-v1" || SHA-256(global) || MuHash digest)

The root covers the state after the block's transactions and producer registration, before the
block's own hash joins the window of recent blocks (the header cannot commit to its own hash).
Only the accounts touched by a block are removed and re-inserted, so the cost follows the size of
the block, not the size of the state.
"""

import hashlib
import json

from ledger.muhash import MuHash3072

DOMINIO = b"AMEIXA-STATE-v1"

_CAMPOS_GLOBAIS = (
    "total_emitted", "total_mined", "fee_pool_micro", "recycled_available",
    "win_gaps_by_phase", "last_win_ts_by_phase", "seeds_recentes", "recent", "recent_bits",
    "peso_total", "dif_mb_by_phase",
)


def _json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def registro(state, addr):
    """Canonical record of one account, or None when every field is at its default."""
    balance = state["balances"].get(addr, 0)
    nonce = state["nonces"].get(addr, 0)
    vitoria = state["last_mint_ts"].get(addr)
    produziu = state["prod_last"].get(addr)
    chaves = state["chaves_v2"].get(addr)
    if not balance and not nonce and vitoria is None and produziu is None and chaves is None:
        return None
    if chaves is not None:
        chaves = [chaves[0].hex(), chaves[1].hex(), chaves[2].hex()]
    return _json([addr, balance, nonce, vitoria, produziu, chaves])


def contas(state):
    return (set(state["balances"]) | set(state["nonces"]) | set(state["last_mint_ts"])
            | set(state["prod_last"]) | set(state["chaves_v2"]))


def do_zero(state) -> MuHash3072:
    mh = MuHash3072()
    for addr in sorted(contas(state)):
        r = registro(state, addr)
        if r is not None:
            mh.insert(r)
    return mh


def tocadas(txs, producer):
    """Every account a block can change: sender, receiver and host of each transaction, and the
    block producer."""
    out = set()
    for tx in txs or ():
        for campo in ("src", "dst", "host"):
            v = tx.get(campo)
            if isinstance(v, str) and v:
                out.add(v)
    if isinstance(producer, str) and producer:
        out.add(producer)
    return out


def iniciar(state):
    """Called on the state before a v22 block: builds the account set once, at the first v22 block."""
    if state.get("muhash") is None:
        state["muhash"] = do_zero(state)


def registros(state, addrs):
    return {a: registro(state, a) for a in addrs}


def fechar(state, velhos) -> str:
    """Updates the account set with the touched accounts and returns the state_root (hex)."""
    mh = state["muhash"]
    for addr in sorted(velhos):
        antes = velhos[addr]
        depois = registro(state, addr)
        if antes == depois:
            continue
        if antes is not None:
            mh.remove(antes)
        if depois is not None:
            mh.insert(depois)
    return raiz(state)


def raiz(state) -> str:
    glob = {k: state[k] for k in _CAMPOS_GLOBAIS}
    if "template_weight_total" in state:
        # only from the block template activation: roots before it stay the same
        glob["template_weight_total"] = state["template_weight_total"]
    g = hashlib.sha256(_json(glob)).digest()
    return hashlib.sha256(DOMINIO + g + state["muhash"].digest()).hexdigest()
