"""Rebuild the state from the chain with the full validation rules and compare it
with the stored state.json.

Usage:
    python3 -m ledger.replay
"""

import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

import json
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parent
sys.path.insert(0, str(ROOT))

STATE_FILE = BASE_DIR / "state.json"


def main():
    print("\n🔎 AMEIXA CHAIN AUDIT\n")

    from ledger.ledger import Ledger, BLOCKS_FILE
    from ledger.chain import Blockchain

    try:
        from ledger import chain_file as arquivo_cadeia
        with arquivo_cadeia.abrir(BLOCKS_FILE, "r") as f:
            cadeia = [json.loads(l) for l in f if l.strip()]
        Blockchain.__new__(Blockchain)._validate_full_chain(cadeia, enforce_genesis_pin=True)
    except Exception as e:
        print("❌ THE CHAIN FAILS CONSENSUS VALIDATION:", e)
        sys.exit(1)
    print("✅ chain valid under consensus validation:", len(cadeia), "blocks")

    if not STATE_FILE.exists():
        print("⚠️  state.json does not exist yet -- running the rebuild only.")
        persisted = None
    else:
        with open(STATE_FILE) as f:
            persisted = json.load(f)

    ledger = Ledger()

    print("CHAIN HEIGHT (blocks):", "ok, rebuilt without errors")
    print("SUPPLY (rebuilt):", f"{ledger.total_emitted:,} AMEIXA")
    print("CURRENT PHASE:", ledger.get_phase())
    print("ACCUMULATED FEE POOL:", ledger.fee_pool_micro, "micro-ameixa")
    print("RECYCLED COINS AVAILABLE:", ledger.recycled_available)

    if persisted is None:
        print("\n(no stored state.json to compare yet)")
        return

    print("\n----- COMPARING WITH STORED state.json -----")

    mismatch = False

    escalares = {
        "total_emitted": ledger.total_emitted,
        "fee_pool_micro": ledger.fee_pool_micro,
        "recycled_available": ledger.recycled_available,
        "phase": ledger.get_phase(),
        "total_mined": ledger.total_mined,
    }
    for campo, esperado in escalares.items():
        if campo == "total_mined" and campo not in persisted:
            continue
        if persisted.get(campo) != esperado:
            mismatch = True
            print(f"❌ {campo} differs: stored={persisted.get(campo)!r} rebuilt={esperado!r}")

    mapas = {
        "balances": ledger.balances,
        "nonces": ledger.nonces,
        "last_mint_ts": ledger.last_mint_ts,
    }
    for campo, reconstruido in mapas.items():
        guardado = persisted.get(campo, {})
        for addr in sorted(set(guardado) | set(reconstruido)):
            r1 = guardado.get(addr, 0)
            r2 = reconstruido.get(addr, 0)
            if r1 != r2:
                mismatch = True
                print(f"❌ {campo}[{addr}]")
                print(f"   state.json (stored):     {r1}")
                print(f"   rebuilt now:             {r2}")

    if not mismatch:
        print("\n✅ ALL MATCH -- state.json equals the rebuild from the chain\n")
    else:
        print("\n❌ DIFFERENCE FOUND -- see above\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
