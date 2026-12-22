"""Signed releases: a manifest with the SHA-256 of every file of a release, signed with the project
release key using two signatures from different mathematical families (ML-DSA-65, FIPS 204, and
SLH-DSA-SHAKE-128s, FIPS 205). A release is official only if both signatures verify against a key
listed in release/official_keys.py."""

import base64
import hashlib
import json
import os

from cryptography.hazmat.primitives.asymmetric import mldsa
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from ledger import slh_dsa

CONTEXTO = b"AMEIXA-RELEASE-v1"
SLH = slh_dsa.P128S
MANIFESTO = "MANIFEST.json"
ASSINATURA = "MANIFEST.sig"
_SCRYPT = dict(length=32, n=2 ** 17, r=8, p=1)


def _b64(b):
    return base64.b64encode(b).decode()


def _unb64(s):
    if not isinstance(s, str):
        raise ValueError("expected base64 text")
    b = base64.b64decode(s, validate=True)
    if _b64(b) != s:
        raise ValueError("non-canonical base64")
    return b


def json_canonico(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


class ChaveDoProjeto:
    """The release key. Everything derives from one 32-byte seed that never leaves the owner's computer."""

    def __init__(self, seed: bytes):
        if len(seed) != 32:
            raise ValueError("the release seed has 32 bytes")
        self._ml = mldsa.MLDSA65PrivateKey.from_seed_bytes(hashlib.sha256(b"AMEIXA-RELEASE-MLDSA" + seed).digest())
        self._slh_sk, pk = slh_dsa.keygen(SLH, hashlib.shake_256(b"AMEIXA-RELEASE-SLHDSA" + seed).digest(3 * SLH.n))
        self.publica = {"ml_dsa_65": _b64(self._ml.public_key().public_bytes_raw()), "slh_dsa_shake_128s": _b64(pk[0] + pk[1])}
        self.publica["id"] = identificador(self.publica)

    def assinar(self, dados: bytes) -> dict:
        msg = b"\x00" + bytes([len(CONTEXTO)]) + CONTEXTO + dados
        return {
            "key_id": self.publica["id"],
            "ml_dsa_65": _b64(self._ml.sign(dados, CONTEXTO)),
            "slh_dsa_shake_128s": _b64(slh_dsa.serializa(SLH, slh_dsa.sign(SLH, msg, self._slh_sk))),
        }


def identificador(publica: dict) -> str:
    """Short fingerprint of a release key, shown to people who verify a download."""
    return hashlib.sha256(_unb64(publica["ml_dsa_65"]) + _unb64(publica["slh_dsa_shake_128s"])).hexdigest()[:32]


def verificar(dados: bytes, assinatura: dict, chaves: list) -> bool:
    """True only if BOTH signatures verify against one of the official keys."""
    try:
        chave = next((c for c in chaves if c["id"] == assinatura.get("key_id")), None)
        if chave is None or identificador(chave) != chave["id"]:
            return False
        mlpub = _unb64(chave["ml_dsa_65"])
        slhpub = _unb64(chave["slh_dsa_shake_128s"])
        mlsig = _unb64(assinatura["ml_dsa_65"])
        slhsig = _unb64(assinatura["slh_dsa_shake_128s"])
        if len(slhpub) != 2 * SLH.n or len(slhsig) != SLH.tamanho_assinatura():
            return False
        try:
            mldsa.MLDSA65PublicKey.from_public_bytes(mlpub).verify(mlsig, dados, CONTEXTO)
        except Exception:
            return False
        msg = b"\x00" + bytes([len(CONTEXTO)]) + CONTEXTO + dados
        return bool(slh_dsa.verify(SLH, msg, slh_dsa.desserializa(SLH, slhsig), (slhpub[:SLH.n], slhpub[SLH.n:])))
    except Exception:
        return False


def sha256_arquivo(caminho) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def montar_manifesto(raiz, arquivos, versao) -> dict:
    """arquivos: release paths relative to raiz, with '/' separators."""
    return {"name": "ameixa-node", "version": versao,
            "files": {a: sha256_arquivo(os.path.join(raiz, *a.split("/"))) for a in sorted(arquivos)}}


# --- the release seed on disk: encrypted with a passphrase (scrypt + ChaCha20-Poly1305) ---

def gravar_seed(caminho, seed: bytes, senha: str):
    sal = os.urandom(16)
    nonce = os.urandom(12)
    chave = Scrypt(salt=sal, **_SCRYPT).derive(senha.encode())
    cifrado = ChaCha20Poly1305(chave).encrypt(nonce, seed, b"ameixa-release-seed")
    # owner-only file (the mode is ignored on Windows); O_EXCL never overwrites an existing file
    fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"kdf": "scrypt", "n": _SCRYPT["n"], "r": 8, "p": 1, "salt": _b64(sal),
                   "nonce": _b64(nonce), "seed": _b64(cifrado)}, f)


def ler_seed(caminho, senha: str) -> bytes:
    with open(caminho) as f:
        d = json.load(f)
    chave = Scrypt(salt=_unb64(d["salt"]), length=32, n=d["n"], r=d["r"], p=d["p"]).derive(senha.encode())
    return ChaCha20Poly1305(chave).decrypt(_unb64(d["nonce"]), _unb64(d["seed"]), b"ameixa-release-seed")
