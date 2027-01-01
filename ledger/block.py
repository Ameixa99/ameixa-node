"""Block structure, hashing, merkle root and stateless block checks."""

import hashlib
import json
import time
from typing import List, Optional

import protocol


GENESIS_PREV_HASH = "0" * 64

# How far ahead of the local clock a block timestamp may be.
MAX_TIMESTAMP_FUTURO_SEGUNDOS = 15 * 60

# Upper bound for block difficulty.
MAX_BLOCK_DIFFICULTY = 64


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _v22(height) -> bool:
    from ledger import producers as produtores
    return produtores.v22(height)


def _molde(height) -> bool:
    from ledger import producers as produtores
    return produtores.molde(height)


def _hash_hex(v) -> bool:
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)


def merkle_root_from_txs(txs: List[dict]) -> str:
    if not txs:
        return sha256(b"")

    ids = [
        sha256(json.dumps(tx, sort_keys=True).encode())
        for tx in txs
    ]

    level = ids[:]

    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            l = level[i]
            r = level[i + 1] if i + 1 < len(level) else l
            nxt.append(sha256((l + r).encode()))
        level = nxt

    return level[0]


class Block:
    def __init__(
        self,
        height: int,
        prev_hash: str,
        difficulty: int,
        txs: Optional[List[dict]] = None,
        txids: Optional[List[str]] = None,
        nonce: int = 0,
        timestamp: Optional[int] = None,
        network: Optional[str] = None,
        version: Optional[int] = None,
        producer: Optional[str] = None,
        producer_pub: Optional[str] = None,
        producer_sig: Optional[str] = None,
        witness_root: Optional[str] = None,
        state_root: Optional[str] = None,
        peso_unidade: Optional[int] = None,
    ):

        self.height = height
        self.prev_hash = prev_hash
        self.timestamp = timestamp or int(time.time())
        if not isinstance(self.timestamp, int) or isinstance(self.timestamp, bool) or self.timestamp < 0:
            raise ValueError("timestamp must be a non-negative integer")
        self.difficulty = difficulty

        self.network = network or protocol.NETWORK_ID
        self.version = version or protocol.PROTOCOL_VERSION

        if producer is not None and not isinstance(producer, str):
            raise ValueError("producer must be a string")
        self.producer = producer
        for _campo in (producer_pub, producer_sig):
            if _campo is not None and (not isinstance(_campo, str) or len(_campo) > 256):
                raise ValueError("producer proof must be a short string")
        self.producer_pub = producer_pub
        self.producer_sig = producer_sig

        self.txs = txs or []
        self.txids = txids or []

        if height > 0 and difficulty < 1:
            raise ValueError("difficulty must be >=1 for non-genesis")

        if difficulty > MAX_BLOCK_DIFFICULTY:
            raise ValueError(f"difficulty must be <= {MAX_BLOCK_DIFFICULTY}")

        self.nonce = nonce

        self.v22 = height > 0 and _v22(height)
        if self.v22:
            from ledger import rules_v2 as regras_v2
            self.merkle_root = regras_v2.merkle_root(self.txs)
            self.witness_root = regras_v2.witness_root(self.txs) if witness_root is None else witness_root
            self.state_root = state_root
        else:
            if witness_root is not None or state_root is not None:
                raise ValueError("witness_root/state_root only exist from the v22 activation height")
            self.witness_root = self.state_root = None
            if self.txs:
                self.merkle_root = merkle_root_from_txs(self.txs)
            else:
                self.merkle_root = sha256("".join(self.txids).encode())

        # From the template activation the block declares W = R << b, the weight of each win that weighs
        # in it; consensus checks the value against the state and the block hash covers it.
        if height > 0 and _molde(height):
            if peso_unidade is not None and (not isinstance(peso_unidade, int) or isinstance(peso_unidade, bool)
                                             or peso_unidade < 1):
                raise ValueError("weight_unit must be a positive integer")
            self.peso_unidade = peso_unidade
        else:
            if peso_unidade is not None:
                raise ValueError("weight_unit only exists from the template activation height")
            self.peso_unidade = None

        self.block_hash = self.compute_hash()


    def header_dict(self):
        d = {
            "height": self.height,
            "prev_hash": self.prev_hash,
            "timestamp": self.timestamp,
            "difficulty": self.difficulty,
            "nonce": self.nonce,
            "merkle_root": self.merkle_root,
            "network": self.network,
            "version": self.version,
        }
        if self.producer is not None:
            d["producer"] = self.producer
        if self.producer_pub is not None:
            d["producer_pub"] = self.producer_pub
        if self.witness_root is not None:
            d["witness_root"] = self.witness_root
        if self.state_root is not None:
            d["state_root"] = self.state_root
        if self.peso_unidade is not None:
            d["weight_unit"] = self.peso_unidade
        return d

    def compute_hash(self):
        raw = json.dumps(self.header_dict(), sort_keys=True).encode()
        return sha256(raw)


    def mine(self):
        if self.height == 0 and self.difficulty == 0:
            return

        prefix = "0" * self.difficulty

        nonce = 0
        while True:
            self.nonce = nonce
            self.block_hash = self.compute_hash()

            if self.block_hash.startswith(prefix):
                break

            nonce += 1


    def verify(self, checar_futuro=True):
        if self.network != protocol.NETWORK_ID:
            return False

        if self.version != protocol.PROTOCOL_VERSION:
            return False

        if not isinstance(self.timestamp, int) or isinstance(self.timestamp, bool) or self.timestamp < 0:
            return False

        if self.height == 0:
            if self.prev_hash != "0" * 64:
                return False
            if self.difficulty != 0:
                return False
            return self.compute_hash() == self.block_hash

        if checar_futuro and self.timestamp > time.time() + MAX_TIMESTAMP_FUTURO_SEGUNDOS:
            return False

        if self.difficulty < 1:
            return False

        if not self.block_hash.startswith("0" * self.difficulty):
            return False

        if self.compute_hash() != self.block_hash:
            return False

        if getattr(self, "pruned", False):
            return not self.v22 or (_hash_hex(self.witness_root) and _hash_hex(self.state_root))

        if self.v22:
            from ledger import rules_v2 as regras_v2
            if not (_hash_hex(self.witness_root) and _hash_hex(self.state_root)):
                return False
            ids = [regras_v2.txid(t) for t in self.txs]
            if len(set(ids)) != len(ids):
                # the same transaction twice is never valid, and repeating the last ones keeps the merkle root:
                # refuse it here, so a copy with repeated transactions can never stand for the real block
                return False
            if regras_v2.merkle_root(self.txs) != self.merkle_root:
                return False
            return regras_v2.witness_root(self.txs) == self.witness_root

        if self.txs:
            ids = [json.dumps(t, sort_keys=True) for t in self.txs]
            if len(set(ids)) != len(ids):
                return False
            if merkle_root_from_txs(self.txs) != self.merkle_root:
                return False

        return True


    def to_dict(self):
        d = {
            "height": self.height,
            "prev_hash": self.prev_hash,
            "timestamp": self.timestamp,
            "difficulty": self.difficulty,
            "nonce": self.nonce,
            "merkle_root": self.merkle_root,
            "hash": self.block_hash,
            "network": self.network,
            "version": self.version,
        }
        if self.producer is not None:
            d["producer"] = self.producer
        if self.producer_pub is not None:
            d["producer_pub"] = self.producer_pub
        if self.producer_sig is not None:
            d["producer_sig"] = self.producer_sig
        if self.witness_root is not None:
            d["witness_root"] = self.witness_root
        if self.state_root is not None:
            d["state_root"] = self.state_root
        if self.peso_unidade is not None:
            d["weight_unit"] = self.peso_unidade

        if self.txs:
            d["txs"] = self.txs
        else:
            d["txids"] = self.txids

        return d

    @classmethod
    def from_dict(cls, data):
        if data.get("pruned") is True:
            return cls.de_cabecalho(data)
        return cls._de_dict(data)

    @classmethod
    def de_cabecalho(cls, data):
        """A block stored without its transactions (below a node's base). Only the header: the hash
        still covers merkle_root/witness_root/state_root, so the header cannot be changed."""
        if any(k in data for k in ("txs", "txids")) or not isinstance(data.get("merkle_root"), str):
            raise ValueError("a pruned block has a header only")
        copia = {k: v for k, v in data.items() if k != "pruned"}
        copia["txs"] = []
        merkle = copia.pop("merkle_root")
        block = cls._de_dict(copia, conferir_merkle=False)
        block.merkle_root = merkle
        block.pruned = True
        block.block_hash = block.compute_hash()
        if block.block_hash != data["hash"]:
            raise ValueError("hash mismatch")
        return block

    def cabecalho_podado(self):
        """The same block as a stored header (no transactions)."""
        d = self.to_dict()
        d.pop("txs", None)
        d.pop("txids", None)
        d["pruned"] = True
        return d

    @classmethod
    def _de_dict(cls, data, conferir_merkle=True):
        if not isinstance(data.get("height"), int) or isinstance(data.get("height"), bool):
            raise ValueError("height must be an integer")
        if data["height"] < 0:
            raise ValueError("height must not be negative")
        if not isinstance(data.get("prev_hash"), str):
            raise ValueError("prev_hash must be a string")
        if not isinstance(data.get("difficulty"), int) or isinstance(data.get("difficulty"), bool):
            raise ValueError("difficulty must be an integer")
        if not isinstance(data.get("nonce"), int) or isinstance(data.get("nonce"), bool):
            raise ValueError("nonce must be an integer")
        _ts = data.get("timestamp")
        if not isinstance(_ts, int) or isinstance(_ts, bool) or _ts < 0:
            raise ValueError("timestamp must be a non-negative integer")
        if not isinstance(data.get("hash"), str):
            raise ValueError("hash must be a string")
        if data.get("network") is not None and not isinstance(data.get("network"), str):
            raise ValueError("network must be a string")
        if data.get("version") is not None and (
            not isinstance(data.get("version"), int) or isinstance(data.get("version"), bool)
        ):
            raise ValueError("version must be an integer")
        if data.get("producer") is not None and not isinstance(data.get("producer"), str):
            raise ValueError("producer must be a string")
        if data["height"] > 0 and _v22(data["height"]):
            if not (_hash_hex(data.get("witness_root")) and _hash_hex(data.get("state_root"))):
                raise ValueError("a v22 block must carry witness_root and state_root")
        if data["height"] > 0 and _molde(data["height"]):
            _w = data.get("weight_unit")
            if not isinstance(_w, int) or isinstance(_w, bool) or _w < 1:
                raise ValueError("a block from the template activation must carry weight_unit")

        block = cls(
            height=data["height"],
            prev_hash=data["prev_hash"],
            difficulty=data["difficulty"],
            nonce=data["nonce"],
            timestamp=data["timestamp"],
            txs=data.get("txs"),
            txids=data.get("txids"),
            network=data.get("network"),
            version=data.get("version"),
            producer=data.get("producer"),
            producer_pub=data.get("producer_pub"),
            producer_sig=data.get("producer_sig"),
            witness_root=data.get("witness_root"),
            state_root=data.get("state_root"),
            peso_unidade=data.get("weight_unit"),
        )

        if not conferir_merkle:
            return block
        if "merkle_root" in data:
            if not isinstance(data["merkle_root"], str) or data["merkle_root"] != block.merkle_root:
                raise ValueError("merkle_root does not match the transactions")
        elif data.get("producer") is not None or data.get("producer_sig") is not None:
            raise ValueError("merkle_root is required in a block with a producer")

        if block.block_hash != data["hash"]:
            raise ValueError("hash mismatch")

        return block
