"""MuHash3072: a set hash that is updated one element at a time.

Same construction as Bitcoin Core (used there for AssumeUTXO snapshots): each element is mapped to a
3072-bit number with ChaCha20 keyed by its SHA-256, and the set is the product of those numbers modulo
2**3072 - 1103717. Adding or removing an element costs one multiplication, whatever the set size.
"""

import hashlib

from cryptography.hazmat.primitives.ciphers import Cipher
from cryptography.hazmat.primitives.ciphers.algorithms import ChaCha20

MODULUS = 2 ** 3072 - 1103717


def _num3072(data: bytes) -> int:
    key = hashlib.sha256(data).digest()
    enc = Cipher(ChaCha20(key, bytes(16)), mode=None).encryptor()
    return int.from_bytes(enc.update(bytes(384)), "little")


class MuHash3072:
    __slots__ = ("numerator", "denominator")

    def __init__(self, numerator: int = 1, denominator: int = 1):
        self.numerator = numerator
        self.denominator = denominator

    def copy(self) -> "MuHash3072":
        return MuHash3072(self.numerator, self.denominator)

    def insert(self, data: bytes) -> None:
        self.numerator = (self.numerator * _num3072(data)) % MODULUS

    def remove(self, data: bytes) -> None:
        self.denominator = (self.denominator * _num3072(data)) % MODULUS

    def digest(self) -> bytes:
        val = (self.numerator * pow(self.denominator, -1, MODULUS)) % MODULUS
        return hashlib.sha256(val.to_bytes(384, "little")).digest()
