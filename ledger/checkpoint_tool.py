"""Print a CHECKPOINTS block for protocol.py.

    python3 -m ledger.checkpoint_tool 1000
    python3 -m ledger.checkpoint_tool 100 500 1000 --min-depth 200

Read-only. It selects the best chain with the node rule, validates it in full,
accepts only heights with enough blocks on top, and keeps the checkpoints that
already exist. Output goes to stdout, warnings to stderr.
"""

import argparse
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(ROOT))

import protocol
from ledger.chain import Blockchain
from ledger import producers as produtores
from ledger.weight import peso_do_bloco

DEFAULT_MIN_DEPTH = 100
DEFAULT_FILE = BASE / "blocks.jsonl"


def _erro(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    return 1


def melhor_chain(caminho):
    from ledger import chain_file as arquivo_cadeia
    with arquivo_cadeia.abrir(str(caminho), "r") as f:
        blocos = [json.loads(linha) for linha in f if linha.strip()]

    if not blocos:
        raise RuntimeError("blocks.jsonl is empty")

    por_hash = {b["hash"]: b for b in blocos}
    pais = {b["prev_hash"] for b in blocos}
    pontas = [h for h in por_hash if h not in pais]

    def ramo(ponta):
        cadeia, b, vistos = [], por_hash[ponta], set()
        while True:
            if b["hash"] in vistos:
                raise RuntimeError("cycle in the block links")
            vistos.add(b["hash"])
            cadeia.append(b)
            pai = b["prev_hash"]
            if pai not in por_hash:
                break
            b = por_hash[pai]
        cadeia.reverse()
        return cadeia

    def chave(par):
        cadeia, ponta = par
        peso = prio = mints = 0
        for b in cadeia:
            txs = b.get("txs", [])
            peso += peso_do_bloco(b)
            prio += produtores.prioridade_bloco(b.get("producer"), txs, b.get("height"))
            mints += sum(1 for t in txs if isinstance(t, dict) and t.get("type") in ("mint", "mint2"))
        return (-peso, -prio, -mints, ponta)

    candidatos = [(ramo(p), p) for p in pontas]
    candidatos.sort(key=chave)
    return candidatos[0][0]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Print a CHECKPOINTS block for protocol.py")
    ap.add_argument("alturas", nargs="*", type=int, help="height(s) to pin as checkpoints")
    ap.add_argument("--auto", action="store_true",
                    help="propose the highest multiple of --passo with at least --min-depth blocks on top")
    ap.add_argument("--passo", type=int, default=1000, help="multiple used by --auto (default 1000)")
    ap.add_argument("--json", action="store_true",
                    help="print in config/checkpoints.json format (nothing is applied automatically)")
    ap.add_argument("--min-depth", type=int, default=DEFAULT_MIN_DEPTH,
                    help=f"minimum blocks on top of each height (default {DEFAULT_MIN_DEPTH}; "
                         "use 0 only for tests)")
    ap.add_argument("--file", default=str(DEFAULT_FILE), help="path to blocks.jsonl")
    args = ap.parse_args(argv)

    try:
        chain = melhor_chain(args.file)
    except Exception as e:
        return _erro(f"could not read the chain: {e}")

    try:
        Blockchain.__new__(Blockchain)._validate_full_chain(chain, enforce_genesis_pin=True)
    except Exception as e:
        return _erro(f"the local chain did NOT pass strict validation: {e}")

    por_altura = {b["height"]: b for b in chain}
    ponta = chain[-1]["height"]
    print(f"Best chain: height 0 to {ponta} ({len(chain)} blocks), validated.", file=sys.stderr)

    alturas = list(args.alturas)
    if args.auto:
        candidata = ((ponta - args.min_depth) // args.passo) * args.passo
        if candidata <= 0:
            return _erro("the chain is not high enough yet for an automatic proposal.")
        alturas.append(candidata)
    if not alturas:
        return _erro("give a height or use --auto.")

    novos = {}
    for h in sorted(set(alturas)):
        if h < 0 or h not in por_altura:
            return _erro(f"height {h} is not in the best chain (it ends at {ponta}).")
        profundidade = ponta - h
        if profundidade < args.min_depth:
            return _erro(
                f"height {h} has only {profundidade} block(s) on top; the minimum is "
                f"{args.min_depth}. Choose a height <= {max(ponta - args.min_depth, 0)} "
                "or wait for the chain to grow."
            )
        novos[h] = por_altura[h]["hash"]

    finais = dict(protocol.CHECKPOINTS)
    for h, hash_ in novos.items():
        if h in finais and finais[h] != hash_:
            return _erro(f"a different checkpoint already exists at height {h}: {finais[h]}")
        finais[h] = hash_

    if args.json:
        print(json.dumps({str(h): finais[h] for h in sorted(finais)}, indent=2))
        print("", file=sys.stderr)
        print("Proposal for config/checkpoints.json: check the hash against ANOTHER source before", file=sys.stderr)
        print("saving it. The node never writes a checkpoint by itself.", file=sys.stderr)
        return 0

    print("CHECKPOINTS = {")
    for h in sorted(finais):
        print(f'    {h}: "{finais[h]}",')
    print("}")

    print("", file=sys.stderr)
    print("Next steps: paste the block above into protocol.py (it replaces the", file=sys.stderr)
    print("CHECKPOINTS = {} line), validate blocks.jsonl", file=sys.stderr)
    print("BEFORE restarting, and only then restart.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
