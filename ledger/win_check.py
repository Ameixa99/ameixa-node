"""Public win verifier: recomputes, for a win in the best chain, every value the rules check.

Read only. It uses the same functions as consensus (seed input and memory-hard hash, phase and draw, block
template id, weight rule, producer signature) and adds no rule of its own. A win found in a block of the
best chain was accepted by every node that validated that block; the values below let anyone see why."""
import json

from ledger import producers as produtores
from ledger import template as molde
from ledger.phases import get_phase_for_mined, sorteio_do_seed
from ledger.rules_v2 import txid as _txid

TIPOS = molde.TIPOS_VITORIA


def _hex64(v):
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)


def seed_base(tx, blk):
    """The hash the seed is computed over: the template id (mint2 from the template activation), else the
    declared ref, else the parent of the block. Second value: the template fields, or None."""
    h = blk.get("height", 0)
    if tx.get("type") == "mint2" and produtores.molde(h) and molde.campos_validos(tx):
        campos = {k: tx[k] for k in molde.CAMPOS}
        return molde.molde_id_hex(tx), campos
    ref = tx.get("ref")
    if isinstance(ref, str):
        return ref, None
    return blk.get("prev_hash"), None


def details(tx, blk, phase):
    """Every value of the win `tx` in block `blk`, with `phase` the phase the rules use for it."""
    numbers = tx.get("numbers")
    picked = numbers[0] if isinstance(numbers, list) and len(numbers) == 1 else None
    if isinstance(picked, bool) or not isinstance(picked, int):
        picked = None
    seed = tx.get("seed")
    base, campos = seed_base(tx, blk)
    seed_ok = False
    if _hex64(seed) and isinstance(base, str) and isinstance(tx.get("dst"), str) and isinstance(numbers, list):
        dados = base + tx["dst"] + json.dumps(numbers, sort_keys=True) + str(tx.get("nonce"))
        from ledger import chain as consenso   # the very hash function consensus uses
        seed_ok = consenso.memory_hard_hexdigest(dados.encode()) == seed
    drawn = sorteio_do_seed(seed, phase) if _hex64(seed) else None
    h = blk.get("height", 0)
    pesa = bool(produtores.molde(h) and molde.pesa(tx, blk, molde.raiz_comuns(molde.comuns(blk.get("txs")))))
    w = blk.get("weight_unit")
    peso = w if (pesa and molde.unidade_valida(w)) else 0
    if blk.get("producer") is None:
        assinatura = None
    else:
        assinatura = bool(produtores.assinatura_valida(blk))
    return {
        "type": tx.get("type"),
        "address": tx.get("dst"),
        "template": campos,
        "producer": blk.get("producer"),
        "producer_signature_valid": assinatura,
        "seed": seed,
        "seed_valid": seed_ok,
        "phase": phase["phase"],
        "range": phase["range"],
        "picked_number": picked,
        "drawn_number": drawn,
        "match": picked is not None and drawn == picked,
        "counts_toward_weight": pesa,
        "weight": peso,
    }


def _vitorias(blk):
    return sum(1 for t in blk.get("txs") or () if isinstance(t, dict) and t.get("type") in TIPOS)


def check(chain, height, txid=None, index=None):
    """The win `txid` (or the transaction at position `index`) in the block at `height` of the best chain, or
    None (no such win, or a header kept without its transactions). The phase comes from the coins mined before
    it, counted down from the tip."""
    from ledger.chain import MINT_REWARD
    with chain.lock:
        cadeia = chain.get_best_chain()
        topo = len(cadeia) - 1
        if not isinstance(height, int) or height < 1 or height > topo:
            return None
        blk = cadeia[height]
        if blk.get("pruned") is True:
            return None
        txs = blk.get("txs") or []
        if index is not None:
            pos = index if (isinstance(index, int) and 0 <= index < len(txs) and isinstance(txs[index], dict)
                            and txs[index].get("type") in TIPOS) else None
        else:
            pos = next((i for i, t in enumerate(txs) if isinstance(t, dict) and t.get("type") in TIPOS
                        and _txid(t) == txid), None)
        if pos is None:
            return None
        txid = _txid(txs[pos])
        _, estado = chain.estado_atual()
        minerado = estado["total_mined"]
        for h in range(topo, height - 1, -1):
            minerado -= MINT_REWARD * _vitorias(cadeia[h])
        if not produtores.regras_v2(height):
            # before rules v2 the phase moved inside the block too
            minerado += MINT_REWARD * sum(1 for t in txs[:pos] if isinstance(t, dict) and t.get("type") in TIPOS)
        fase = get_phase_for_mined(minerado)
        out = {"txid": txid, "height": height, "block_hash": blk["hash"],
               "confirmations": topo - height + 1, "paid": True, "reward": MINT_REWARD}
        out.update(details(txs[pos], blk, fase))
        return out
