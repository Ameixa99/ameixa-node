"""Export a public, verifiable snapshot of balances, supply and height, built
with the full validation rules.

Usage:
    python3 -m ledger.export_snapshot
"""

import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

import json
import time
import hashlib
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parent
sys.path.insert(0, str(ROOT))

BLOCKS_FILE = BASE_DIR / "blocks.jsonl"
OUT_FILE = BASE_DIR / "snapshot.json"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def export_snapshot():
    from ledger.ledger import Ledger

    if not BLOCKS_FILE.exists():
        raise RuntimeError("blocks.json missing")

    from ledger.chain import Blockchain
    from ledger import chain_file as arquivo_cadeia
    with arquivo_cadeia.abrir(BLOCKS_FILE, "r") as f:
        cadeia = [json.loads(l) for l in f if l.strip()]
    if not cadeia:
        raise RuntimeError("blocks.jsonl is empty")
    Blockchain.__new__(Blockchain)._validate_full_chain(cadeia, enforce_genesis_pin=True)
    head = cadeia[-1]

    ledger = Ledger()

    if ledger._last_synced_hash != head["hash"] or ledger._last_synced_height != head["height"]:
        raise RuntimeError("the rebuilt tip does not match the validated tip")

    snapshot = {
        "generated_at": int(time.time()),
        "height": head["height"],
        "head_hash": head["hash"],
        "supply_total_emitted": ledger.total_emitted,
        "supply_total_mined": ledger.total_mined,
        "phase": ledger.get_phase(),
        "fee_pool_micro": ledger.fee_pool_micro,
        "recycled_available": ledger.recycled_available,
        "balances_micro": ledger.balances,
    }

    raw = json.dumps(snapshot, sort_keys=True).encode()
    snapshot["checksum"] = sha256(raw)

    with open(OUT_FILE, "w") as f:
        json.dump(snapshot, f, indent=2)

    print("✅ SNAPSHOT CREATED")
    print("HEIGHT:", snapshot["height"])
    print("SUPPLY (issued):", f"{snapshot['supply_total_emitted']:,} AMEIXA")
    print("PHASE:", snapshot["phase"])
    print("HEAD:", snapshot["head_hash"])
    print("FILE:", OUT_FILE)


if __name__ == "__main__":
    export_snapshot()
