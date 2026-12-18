"""Install the official genesis block.

The official genesis block is defined in protocol.py (OFFICIAL_GENESIS_BLOCK)
and its hash is fixed in protocol.GENESIS_HASH.

Usage:
    python3 -m ledger.genesis_snapshot
        Install the official genesis into ledger/blocks.jsonl.

    python3 -m ledger.genesis_snapshot --verify
        Write nothing; recompute the genesis hash and compare it with
        protocol.GENESIS_HASH and the local blocks.jsonl.

    python3 -m ledger.genesis_snapshot --new-network
        Create a different genesis for a separate test network. It does not
        sync with the main network. Keep any seed it creates private.
"""

import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

import json
import time
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(ROOT))

import protocol
from ledger.phases import CREATOR_PREMINE, MAX_SUPPLY
from ledger.block import Block

BLOCKS = BASE / "blocks.jsonl"
CREATOR_WALLET_PATH = ROOT / "wallet" / "data" / "creator.json"


def _official_block() -> Block:
    raw = protocol.OFFICIAL_GENESIS_BLOCK
    block = Block.from_dict(raw)
    if not block.verify():
        raise RuntimeError("OFFICIAL_GENESIS_BLOCK failed Block.verify()")
    if block.block_hash != protocol.GENESIS_HASH:
        raise RuntimeError(
            "OFFICIAL_GENESIS_BLOCK and GENESIS_HASH do not match: "
            f"{block.block_hash} != {protocol.GENESIS_HASH}"
        )
    return block


def cmd_install():
    if BLOCKS.exists():
        print(f"⚠️  {BLOCKS} already exists. The history will not be overwritten.")
        print("   Delete blocks.jsonl manually if you are sure.")
        return 1

    block = _official_block()

    with open(BLOCKS, "w") as f:
        f.write(json.dumps(block.to_dict()) + "\n")

    creator = block.txs[0]["dst"]
    print("✅ OFFICIAL GENESIS INSTALLED")
    print(f"   Hash:              {block.block_hash}")
    print(f"   Creator address:   {creator}")
    print(f"   Creator reserve:   {CREATOR_PREMINE:,} AMEIXA")
    print(f"   Maximum supply:    {MAX_SUPPLY:,} AMEIXA")
    return 0


def cmd_verify():
    block = _official_block()
    print("✅ Official genesis (protocol.py) is internally consistent")
    print(f"   Hash recomputed from content: {block.block_hash}")
    print(f"   protocol.GENESIS_HASH:        {protocol.GENESIS_HASH}")

    if BLOCKS.exists():
        with open(BLOCKS) as f:
            first = json.loads(f.readline())
        if first.get("hash") == protocol.GENESIS_HASH:
            print(f"✅ local {BLOCKS.name} has the official genesis")
        else:
            print(f"❌ local {BLOCKS.name} has a DIFFERENT genesis: {first.get('hash')}")
            return 1
    else:
        print(f"(no local {BLOCKS.name} yet -- run without flags to install it)")
    return 0


def cmd_new_network():
    from wallet.wallet import Wallet

    print("⚠️  Creates a genesis DIFFERENT from the official one, for study only. This node version")
    print("   does not start with it: protocol.NETWORK_ID, GENESIS_HASH and the data folder are fixed.")
    print("   A separate network requires editing protocol.py (in a separate copy of the project).")

    if BLOCKS.exists():
        print(f"⚠️  {BLOCKS} already exists. Stopping to keep it safe.")
        print("   Delete blocks.jsonl manually if you are sure.")
        return 1

    if CREATOR_WALLET_PATH.exists():
        with open(CREATOR_WALLET_PATH) as f:
            data = json.load(f)
        print(f"Using the existing creator wallet: {data['address']}")
        creator = Wallet.from_seed(data["seed"])
    else:
        print("No creator wallet found. Creating a new one.")
        print("⚠️  The seed saved in wallet/data/creator.json controls the")
        print("   reserve. Back it up NOW, outside this machine.")
        creator = Wallet.create("creator")

    genesis_tx = {
        "type": "genesis",
        "dst": creator.address,
        "amount": CREATOR_PREMINE,
        "timestamp": int(time.time()),
    }

    block = Block(height=0, prev_hash="0" * 64, difficulty=0, txs=[genesis_tx])

    with open(BLOCKS, "w") as f:
        f.write(json.dumps(block.to_dict()) + "\n")

    print()
    print("✅ NEW GENESIS CREATED (separate test network)")
    print(f"   Creator address:   {creator.address}")
    print(f"   Hash:              {block.block_hash}")
    print()
    print("⚠️  This is NOT the official mainnet genesis and will NOT sync")
    print("   with it. To run a mainnet node, delete")
    print("   blocks.jsonl and run without flags (installs the official genesis).")
    if protocol.GENESIS_HASH and block.block_hash == protocol.GENESIS_HASH:
        print("   (practically impossible coincidence: the hash equals the official one)")
    print()
    print("   Use: this file is for tests that create the node with")
    print("   Blockchain(enforce_genesis_pin=False). The standard node (web/app.py) pins the")
    print("   official genesis and rejects this file by design.")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv

    if "--verify" in argv:
        return cmd_verify()
    if "--new-network" in argv:
        return cmd_new_network()
    if argv:
        print(f"Unknown argument: {' '.join(argv)}")
        print("Use no arguments, --verify or --new-network.")
        return 2
    return cmd_install()


if __name__ == "__main__":
    sys.exit(main())
