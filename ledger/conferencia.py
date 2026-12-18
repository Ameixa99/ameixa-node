"""Startup check: the ledger state read from the block file must equal the state
computed by consensus (chain.py) for the current tip.
"""

class EstadoDivergente(RuntimeError):
    pass


def _sem_zeros(d):
    return {k: v for k, v in d.items() if v}


_CAMPOS = (
    ("total_emitted", None),
    ("total_mined", None),
    ("fee_pool_micro", None),
    ("recycled_available", None),
    ("balances", _sem_zeros),
    ("nonces", _sem_zeros),
    ("last_mint_ts", dict),
    ("prod_last", dict),
)


def conferir(ledger, chain):
    ledger._rebuild_from_chain()
    consenso = chain._state
    for nome, norm in _CAMPOS:
        a = getattr(ledger, nome)
        b = consenso[nome]
        if norm is not None:
            a, b = norm(a), norm(b)
        if a != b:
            raise EstadoDivergente(
                f"ledger {nome} differs from consensus: check ledger/blocks.jsonl")
    return None
