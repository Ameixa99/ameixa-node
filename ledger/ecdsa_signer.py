"""ECDSA secp256k1 signatures made with the `cryptography` library (OpenSSL, constant time).

Deterministic nonce (RFC 6979, SHA-256) and low s: the bytes are exactly those of the previous signer,
so nothing changes for the network; only the signing itself no longer leaks timing."""
import hashlib

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def chave_privada(d):
    """`d` as an integer (1 <= d < n) or 32 bytes."""
    if isinstance(d, (bytes, bytearray)):
        d = int.from_bytes(d, "big")
    if not 1 <= d < _N:
        raise ValueError("invalid secp256k1 private key")
    return ec.derive_private_key(d, ec.SECP256K1())


def assinar(chave, msg: bytes) -> bytes:
    """r || s (64 bytes) over SHA-256(msg), RFC 6979 nonce, low s. `chave` from chave_privada()."""
    der = chave.sign(bytes(msg), ec.ECDSA(hashes.SHA256(), deterministic_signing=True))
    r, s = utils.decode_dss_signature(der)
    if s > _N // 2:
        s = _N - s
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")
