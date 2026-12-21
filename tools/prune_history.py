"""Keeps a full node small: replaces the blocks below its newest checkpoint state snapshot by their
headers.

    python tools/prune_history.py            (with the node stopped)

The node keeps validating everything new and still knows the exact work of the whole chain (the
weight committed by the snapshot). Old transactions are no longer kept: an operator who wants to
serve the whole history (an archive node) simply does not run this."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ledger import snapshot as retrato  # noqa: E402
from ledger.block import Block  # noqa: E402
from ledger.chain import Blockchain, _escrever_arquivo_atomico  # noqa: E402
from ledger.ledger import BLOCKS_FILE  # noqa: E402

MARGEM = 100


def _devolver_base(anterior):
    if anterior is not None:
        retrato.guardar_base(anterior)
        return
    try:
        os.remove(os.path.join(retrato.PASTA, "base.json"))
    except OSError:
        pass


def podar(margem=MARGEM, conferir_genese=True):
    ch = Blockchain(enforce_genesis_pin=conferir_genese)
    cadeia = list(ch.get_best_chain())
    tip = cadeia[-1]["height"]
    hashes = {b["hash"] for b in cadeia}
    opcoes = [d for d in retrato.disponiveis() if d["hash"] in hashes and d["height"] <= tip - margem
              and retrato.fixado(d)]
    if not opcoes:
        return None, "no state snapshot at a checkpoint at least %d blocks below the tip yet" % margem
    alvo = max(opcoes, key=lambda d: d["height"])
    atual = retrato.ler_base()
    feito = atual is not None and atual["height"] < len(cadeia) and cadeia[atual["height"]].get("pruned") is True
    if feito and atual["height"] >= alvo["height"]:
        return None, "already kept as headers up to height %d" % atual["height"]
    ret = retrato.ler(alvo["hash"])
    base = alvo["height"]
    cabecalhos = [b if b.get("pruned") is True else Block.from_dict(b).cabecalho_podado() for b in cadeia[1:base + 1]]
    nova = [cadeia[0]] + retrato.cabecalhos_com_peso(cadeia[0], cabecalhos, ret) + cadeia[base + 1:]
    anterior = atual if feito else None
    retrato.guardar_base(ret)
    try:
        Blockchain.__new__(Blockchain)._validate_full_chain(nova, enforce_genesis_pin=conferir_genese)
    except Exception as e:
        _devolver_base(anterior)
        return None, "the pruned chain did not validate, nothing changed: %s" % e
    ch._arm.fechar()
    _escrever_arquivo_atomico(BLOCKS_FILE, (json.dumps(b) for b in nova))
    try:
        os.remove(BLOCKS_FILE + ".armazem.sqlite")
    except OSError:
        pass
    return base, "kept as headers up to height %d" % base


if __name__ == "__main__":
    antes = os.path.getsize(BLOCKS_FILE)
    base, texto = podar()
    print(texto)
    if base is not None:
        print("blocks file: %d -> %d bytes" % (antes, os.path.getsize(BLOCKS_FILE)))
