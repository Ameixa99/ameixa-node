"""Key generation, addresses and transaction signing."""

import hashlib
import json
import os

from ecdsa import SigningKey, SECP256k1, VerifyingKey

from ledger.crypto_lock import CRYPTO_LOCK
from ledger.limits import normalizar_baixo_s

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
os.makedirs(DATA_DIR, exist_ok=True)
try:
    os.chmod(DATA_DIR, 0o700)
except OSError:
    pass


class Wallet:
    def __init__(self, sk: SigningKey):
        self.signing_key = sk
        with CRYPTO_LOCK:
            self.verifying_key = sk.verifying_key
            last_err = None
            pub_bytes = None
            for _ in range(5):
                try:
                    raw = self.verifying_key.to_string()
                except Exception as e:
                    last_err = e
                    continue
                if len(raw) == 64:
                    pub_bytes = raw
                    break
            if pub_bytes is None:
                raise RuntimeError(f"failed to get public key after retries: {last_err!r}")
        self.address = self.address_from_pubkey_bytes(pub_bytes)


    @staticmethod
    def create(name: str):
        with CRYPTO_LOCK:
            sk = SigningKey.generate(curve=SECP256k1, hashfunc=hashlib.sha256)
        wallet = Wallet(sk)

        path = os.path.join(DATA_DIR, f"{name}.json")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w") as f:
            json.dump(
                {"seed": wallet.export_seed(), "address": wallet.address},
                f,
                indent=2,
            )

        return wallet


    @staticmethod
    def generate():
        with CRYPTO_LOCK:
            sk = SigningKey.generate(curve=SECP256k1, hashfunc=hashlib.sha256)
        return Wallet(sk)


    @staticmethod
    def from_seed(seed_hex: str):
        seed_hex = seed_hex.strip().lower()
        if len(seed_hex) != 64 or any(c not in "0123456789abcdef" for c in seed_hex):
            raise ValueError("the seed must be exactly 64 hexadecimal characters")
        with CRYPTO_LOCK:
            sk = SigningKey.from_string(bytes.fromhex(seed_hex), curve=SECP256k1, hashfunc=hashlib.sha256)
        return Wallet(sk)


    def export_seed(self):
        with CRYPTO_LOCK:
            return self.signing_key.to_string().hex().zfill(64)


    def sign(self, msg: bytes):
        with CRYPTO_LOCK:
            last_err = None
            for _ in range(5):
                try:
                    sig = self.signing_key.sign_deterministic(msg)
                except Exception as e:
                    last_err = e
                    continue
                if len(sig) == 64:
                    return normalizar_baixo_s(sig)
            raise RuntimeError(f"failed to sign after retries: {last_err!r}")


    def pub_hex(self):
        with CRYPTO_LOCK:
            last_err = None
            for _ in range(5):
                try:
                    raw = self.verifying_key.to_string()
                except Exception as e:
                    last_err = e
                    continue
                if len(raw) == 64:
                    return raw.hex()
            raise RuntimeError(f"failed to get public key after retries: {last_err!r}")


    @staticmethod
    def address_from_pubkey_bytes(pub_bytes: bytes):
        h = hashlib.sha256(pub_bytes).hexdigest()
        return "AMEIXA" + h[:40]
