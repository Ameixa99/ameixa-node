"""Load the node configuration file."""

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / "config" / "config.toml"


DEFAULT_CONFIG = {
    "node_id": "node-1",
    "network_id": "ameixa-mainnet",
    "port": 8000,
    "data_dir": "./ledger",
    "auto_mine": True,
    "seed_nodes": [],
    "snapshot_url": "",
    "enable_rate_limit": True,
    "mempool_ttl_seconds": 600,
    "web_mining_enabled": False,
}


CHAVES_NAO_APLICADAS = ("network_id", "port", "data_dir", "auto_mine", "seed_nodes",
                        "snapshot_url", "mempool_ttl_seconds")


class NodeConfig:
    def __init__(self, data: dict):
        self.data = DEFAULT_CONFIG.copy()
        self.data.update(data)

    @classmethod
    def load(cls):
        if not CONFIG_FILE.exists():
            return cls({})

        with open(CONFIG_FILE, "rb") as f:
            parsed = tomllib.load(f)

        for k in CHAVES_NAO_APLICADAS:
            if k in parsed and parsed[k] != DEFAULT_CONFIG[k]:
                import sys
                print(f"WARNING: config.toml sets '{k}', but this node version does not use that key; "
                      "the value stays fixed in the code.", file=sys.stderr)
        return cls(parsed)

    def to_public_dict(self):
        return {
            "node_id": self.data["node_id"],
            "network_id": self.data["network_id"],
            "port": self.data["port"],
            "auto_mine": self.data["auto_mine"],
            "seed_nodes": self.data["seed_nodes"],
        }
