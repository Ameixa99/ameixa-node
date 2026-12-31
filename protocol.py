"""Network identity, protocol version, genesis block and checkpoints.

NETWORK_ID is enforced: blocks with a different network field are rejected.
Freeze flags are informational and exposed through the status API.
"""

NETWORK_ID = "ameixa-mainnet"

PROTOCOL_VERSION = 1

GENESIS_HASH = "0a25a3ba4f9c6d7d5c73ebd74df7c962658032b09aa0a75210be7dc4c04796ce"

OFFICIAL_GENESIS_BLOCK = {
    "height": 0,
    "prev_hash": "0000000000000000000000000000000000000000000000000000000000000000",
    "timestamp": 1790115687,
    "difficulty": 0,
    "nonce": 0,
    "merkle_root": "ca389dec2ecc2e6267b3e12895617c5ff38acecf303c6a5a053859df9e23fcc2",
    "hash": "0a25a3ba4f9c6d7d5c73ebd74df7c962658032b09aa0a75210be7dc4c04796ce",
    "network": "ameixa-mainnet",
    "version": 1,
    "txs": [
        {
            "type": "genesis",
            "dst": "AMEIXAa9a75b829ef9a9e4644fb44fee9c5263c925c5fe",
            "amount": 1000000,
            "timestamp": 1790115687,
        }
    ],
}

# Known blocks of the main network: height -> block hash.
CHECKPOINTS = {
    7: "03dd6a6ad848787e7b66d313a21fa2dac38c47dd97b54ec6513a1f1a495d4c84",
    1000: "0000d9199c7ab5bc287e71fca021213da4556372d0f3351a8d7d096bf63d8c21",
    1148: "00008019754e46a37699b469a60ed34fe306de32a5e4ca702db64757211e2784",
    1159: "000000ec0a56fa8167c566065a26920c95d6d39c4a030331481d4e19c83a80cc",
    1161: "00009d7eb8ff5db465886e3f2959d2664f068fc864e53f0d19516f6fc58ab241",
    1163: "0000512180287456ac9d658acab9018720e19acc2983b825f8a91ac6fa9aec11",
    1205: "00002989bb65d9cd31d9bd2b72812439279d2dbdb7d75338bb511d66f7093e84",
    1222: "0000fc08fccaae5243dbe330641732a7a868b7b11e84f04a8ae38941c1bb04ca",
}

FROZEN = False
FREEZE_HEIGHT = None


def _carregar_checkpoints_do_operador():
    import json
    import os
    import re
    import sys
    explicito = os.environ.get("AMEIXA_CHECKPOINTS_FILE")
    caminho = explicito or os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "checkpoints.json")
    if not explicito and not os.path.exists(caminho):
        print("Checkpoints: %s (built-in)."
              % (", ".join("height %d" % h for h in sorted(CHECKPOINTS)) or "none besides genesis"),
              file=sys.stderr)
        return
    try:
        with open(caminho) as f:
            dados = json.load(f)
    except (OSError, ValueError) as e:
        raise RuntimeError(f"checkpoints file {caminho} cannot be read: {e}")
    if not isinstance(dados, dict):
        raise RuntimeError(f"checkpoints file {caminho} must be a JSON object")
    novos = {}
    for h, hh in dados.items():
        try:
            altura = int(h)
        except (TypeError, ValueError):
            raise RuntimeError(f"checkpoints file {caminho}: invalid height {h!r}")
        if altura < 0 or not isinstance(hh, str) or not re.fullmatch(r"[0-9a-f]{64}", hh):
            raise RuntimeError(f"checkpoints file {caminho}: invalid entry for height {h!r}")
        embutido = CHECKPOINTS.get(altura)
        if embutido is not None and embutido != hh:
            raise RuntimeError(f"checkpoints file {caminho}: height {altura} conflicts with the built-in checkpoint")
        novos[altura] = hh
    CHECKPOINTS.update(novos)


_carregar_checkpoints_do_operador()

# Daily copy of the chain: public repository where the whole chain is published every day with a signed
# manifest; a node uses it only when no node answers (network/bootstrap.py, bootstrap_from_copy).
CHAIN_COPY_REPO = "Ameixa99/ameixa-chain"
CHAIN_COPY_KEYS = {
    "8ae27728527c76620d8df1028f1373b1": "6b31929228c67d4c6393309cb70b44254e1bc91fb59384546560b09b688c9060da43d4a3b72301fa504e60b9ec75fc12ab1e5af4350eeb818fb2d862c1f9183a",
}
