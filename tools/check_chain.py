"""Check an existing chain (blocks.jsonl or the /api/v1/snapshot JSON) against
the strict format rules. Read-only.

Usage:
    python3 tools/check_chain.py ledger/blocks.jsonl
    python3 tools/check_chain.py snapshot.json

Reports, per height: non-canonical addresses or transaction fields, empty
blocks, timestamps not above the median of the previous 11, and merkle roots
that do not match. Exit code 0 if nothing was found, 1 otherwise.
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hashlib
from ledger.block import merkle_root_from_txs
from ledger.limits import tx_canonica
from ledger import producers as produtores
from ledger.producers import regras_estritas

ENDERECO = re.compile(r"AMEIXA[0-9a-f]{40}")


def carregar(caminho):
    try:
        from ledger import chain_file as arquivo_cadeia
        comprimido = arquivo_cadeia.tem_prefixo(str(caminho))
    except ImportError:
        comprimido = False
    if comprimido:
        with arquivo_cadeia.abrir(str(caminho), "r") as f:
            texto = f.read()
    else:
        texto = Path(caminho).read_text()
    texto_s = texto.lstrip()
    if texto_s.startswith("{") and '"blocks"' in texto_s[:200]:
        return json.loads(texto)["blocks"]
    if texto_s.startswith("["):
        return json.loads(texto)
    return [json.loads(l) for l in texto.splitlines() if l.strip()]


def _merkle_esperado(b):
    txs = b.get("txs")
    if txs:
        return merkle_root_from_txs(txs)
    return hashlib.sha256("".join(b.get("txids") or []).encode()).hexdigest()


def verificar(blocos):
    achados = []
    for i, b in enumerate(blocos):
        h = b.get("height", i)
        for tx in b.get("txs") or []:
            for campo in ("src", "dst", "host"):
                v = tx.get(campo)
                if v is not None and not (isinstance(v, str) and ENDERECO.fullmatch(v)):
                    achados.append((h, f"non-canonical address in {campo}: {v!r}"))
            if not tx_canonica(tx):
                achados.append((h, f"transaction with non-canonical fields: {sorted(tx)}"))
        p = b.get("producer")
        if p is not None and not (isinstance(p, str) and ENDERECO.fullmatch(p)):
            achados.append((h, f"non-canonical producer: {p!r}"))
        if h > 0 and produtores.exige_produtor(h):
            if not isinstance(p, str) or not produtores.assinatura_valida(b):
                achados.append((h, "block without producer or producer signature"))
        elif h > 0 and (p is not None or b.get("producer_sig") is not None
                        or b.get("producer_pub") is not None):
            achados.append((h, "producer fields before the activation height (rejected by consensus)"))
        if h > 0 and not (b.get("txs") or b.get("txids")):
            achados.append((h, "empty block"))
        if i >= 1:
            janela = [x["timestamp"] for x in blocos[max(0, i - 11):i]]
            if b["timestamp"] <= sorted(janela)[len(janela) // 2]:
                achados.append((h, "timestamp not above the median of the previous blocks"))
        if "merkle_root" in b and b["merkle_root"] != _merkle_esperado(b):
            achados.append((h, "declared merkle_root differs from the recomputed one"))
    return achados


def main(argv):
    if len(argv) == 2 and argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    if len(argv) != 2:
        print(__doc__)
        return 2
    blocos = carregar(argv[1])
    achados = verificar(blocos)
    print(f"{len(blocos)} blocks read (heights 0..{blocos[-1].get('height') if blocos else '-'}).")
    graves = 0
    for h, msg in achados:
        if msg.startswith("producer fields before"):
            graves += 1
            print(f"  height {h}: {msg}  <-- ALREADY INVALID under current consensus")
        elif regras_estritas(h):
            graves += 1
            print(f"  height {h}: {msg}  <-- WOULD INVALIDATE this block (height under strict rules)")
        else:
            print(f"  height {h}: {msg}  (before activation: no effect)")
    if not achados:
        print("Nothing outside the strict format: activation does not invalidate any existing block.")
        return 0
    print(f"{len(achados)} finding(s), {graves} under strict rules. Findings below the activation height "
          "invalidate nothing.")
    return 1 if graves else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
