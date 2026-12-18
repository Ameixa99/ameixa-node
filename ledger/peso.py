"""Block weight used to choose the best chain.

    block weight = 1 + sum over each mint of PESO_POR_CHAMADA * 2**z

where z is the number of leading zero bits of the mint seed. The seed is bound
to the previous block hash, so work cannot be copied to another chain. A chain
overtakes another only by spending equivalent hashing work. Weight depends only
on block content and does not affect block validity.
"""

# SHA-256 operations inside one call of the memory-hard hash.
PESO_POR_CHAMADA = 6144
MAX_BITS_CONTADOS = 48


def bits_zero_do_seed(seed):
    try:
        v = int(seed, 16)
    except (TypeError, ValueError):
        return None
    if v < 0 or v >= (1 << 256):
        return None
    return 256 - v.bit_length()


def peso_da_vitoria(tx):
    z = bits_zero_do_seed(tx.get("seed"))
    if z is None:
        return 0
    z = min(z, MAX_BITS_CONTADOS)
    return PESO_POR_CHAMADA * (1 << z)


def peso_do_bloco(blk):
    if blk.get("pruned") is True:
        w = blk.get("weight", 1)
        return w if isinstance(w, int) and not isinstance(w, bool) and w >= 1 else 1
    peso = 1
    for tx in blk.get("txs", []):
        if isinstance(tx, dict) and tx.get("type") in ("mint", "mint2"):
            peso += peso_da_vitoria(tx)
    return peso
