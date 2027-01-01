"""v2 addresses and signatures.

A v2 address commits to two independent locks:

  daily  = ECDSA secp256k1 public key + ML-DSA-65 public key (FIPS 204); both signatures are required
  rescue = SLH-DSA-SHAKE-128s public key (FIPS 205), hash-based only

  h_daily  = SHA-256("AMEIXA-DAILY"  || ecdsa_pub(64) || mldsa_pub(1952))
  h_rescue = SHA-256("AMEIXA-RESCUE" || slh_pub(32))
  commit   = SHA-256("AMEIXA-ADDR-v2" || h_daily || h_rescue)
  address  = upper(bech32m("ameixa", [1] + commit))          -> "AMEIXA1..."

All three keys come from one 32-byte seed. Every function here is pure and is the single
implementation used by consensus, the node and the wallet tools.
"""

import base64
import collections
import hashlib
import hmac
import threading

from ecdsa import SECP256k1, BadSignatureError, SigningKey, VerifyingKey

from ledger import slh_dsa
from ledger.crypto_lock import CRYPTO_LOCK

try:
    from cryptography.hazmat.primitives.asymmetric import mldsa as _mldsa
except ImportError:
    _mldsa = None

HRP = "ameixa"
VERSAO_ENDERECO = 1
ECDSA_PUB_BYTES = 64
ECDSA_SIG_BYTES = 64
MLDSA_PUB_BYTES = 1952
MLDSA_SIG_BYTES = 3309
SLH = slh_dsa.P128S
SLH_PUB_BYTES = 2 * SLH.n
SLH_SIG_BYTES = SLH.tamanho_assinatura()
SEED_BYTES = 32

_N = SECP256k1.order
_TAG_DAILY = b"AMEIXA-DAILY"
_TAG_RESCUE = b"AMEIXA-RESCUE"
_TAG_ADDR = b"AMEIXA-ADDR-v2"


def _sha(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


# ----------------------------------------------------------------- bech32m (BIP-350)

_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_BECH32M_CONST = 0x2BC830A3


def _polymod(values):
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in values:
        b = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if ((b >> i) & 1) else 0
    return chk


def _hrp_expand(hrp):
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _convertbits(data, frombits, tobits, pad):
    acc = bits = 0
    ret = []
    maxv = (1 << tobits) - 1
    for value in data:
        if value < 0 or value >> frombits:
            return None
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad:
        if bits:
            ret.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        return None
    return ret


def bech32m_encode(hrp: str, data5) -> str:
    values = _hrp_expand(hrp) + list(data5)
    pm = _polymod(values + [0] * 6) ^ _BECH32M_CONST
    checksum = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(_CHARSET[d] for d in list(data5) + checksum)


def bech32m_decode(s: str):
    """(hrp, data5) or None. Mixed case is rejected."""
    if not isinstance(s, str) or len(s) > 90 or any(ord(c) < 33 or ord(c) > 126 for c in s):
        return None
    if s.lower() != s and s.upper() != s:
        return None
    s = s.lower()
    pos = s.rfind("1")
    if pos < 1 or pos + 7 > len(s):
        return None
    hrp, rest = s[:pos], s[pos + 1:]
    if any(c not in _CHARSET for c in rest):
        return None
    data = [_CHARSET.find(c) for c in rest]
    if _polymod(_hrp_expand(hrp) + data) != _BECH32M_CONST:
        return None
    return hrp, data[:-6]


# ----------------------------------------------------------------- addresses

def h_daily(ecdsa_pub: bytes, mldsa_pub: bytes) -> bytes:
    return _sha(_TAG_DAILY + ecdsa_pub + mldsa_pub)


def h_rescue(slh_pub: bytes) -> bytes:
    return _sha(_TAG_RESCUE + slh_pub)


def commitment(hd: bytes, hr: bytes) -> bytes:
    return _sha(_TAG_ADDR + hd + hr)


def address_from_commitment(commit: bytes) -> str:
    return bech32m_encode(HRP, [VERSAO_ENDERECO] + _convertbits(commit, 8, 5, True)).upper()


def commitment_from_address(addr: str):
    """32-byte commitment of a canonical v2 address, or None.

    Only the upper-case form is canonical, so one address has exactly one spelling.
    """
    if not isinstance(addr, str) or addr != addr.upper() or not addr.startswith("AMEIXA1"):
        return None
    dec = bech32m_decode(addr)
    if dec is None or dec[0] != HRP or not dec[1] or dec[1][0] != VERSAO_ENDERECO:
        return None
    raw = _convertbits(dec[1][1:], 5, 8, False)
    if raw is None or len(raw) != 32:
        return None
    return bytes(raw)


def is_v2_address(addr) -> bool:
    return commitment_from_address(addr) is not None


def address_from_keys(ecdsa_pub: bytes, mldsa_pub: bytes, slh_pub: bytes) -> str:
    return address_from_commitment(commitment(h_daily(ecdsa_pub, mldsa_pub), h_rescue(slh_pub)))


# ----------------------------------------------------------------- canonical base64

def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def b64d(s, size: int):
    """Strict base64: exact size and canonical text, otherwise None."""
    if not isinstance(s, str) or len(s) != 4 * ((size + 2) // 3):
        return None
    try:
        b = base64.b64decode(s, validate=True)
    except Exception:
        return None
    if len(b) != size or b64e(b) != s:
        return None
    return b


# ----------------------------------------------------------------- signing context

def contexto(network_id: str, genesis_hash: str, tipo: str) -> bytes:
    """Domain separation: a signature is valid only for one network, one genesis and one kind."""
    ctx = f"AMEIXA|{network_id}|{genesis_hash}|{tipo}".encode("ascii")
    if len(ctx) > 255:
        raise ValueError("context too long")
    return ctx


def _mensagem_ecdsa(ctx: bytes, msg: bytes) -> bytes:
    return b"\x00" + bytes([len(ctx)]) + ctx + msg


# ----------------------------------------------------------------- verification

def _ecdsa_ok(pub: bytes, sig: bytes, ctx: bytes, msg: bytes) -> bool:
    from ledger.limits import assinatura_baixo_s
    if len(pub) != ECDSA_PUB_BYTES or len(sig) != ECDSA_SIG_BYTES or not assinatura_baixo_s(sig):
        return False
    try:
        with CRYPTO_LOCK:
            vk = VerifyingKey.from_string(pub, curve=SECP256k1, hashfunc=hashlib.sha256)
            return bool(vk.verify(sig, _mensagem_ecdsa(ctx, msg)))
    except (BadSignatureError, Exception):
        return False


def _mldsa_ok(pub: bytes, sig: bytes, ctx: bytes, msg: bytes) -> bool:
    if _mldsa is None or len(pub) != MLDSA_PUB_BYTES or len(sig) != MLDSA_SIG_BYTES:
        return False
    try:
        _mldsa.MLDSA65PublicKey.from_public_bytes(pub).verify(sig, msg, ctx)
        return True
    except Exception:
        return False


def _slh_ok(pub: bytes, sig: bytes, ctx: bytes, msg: bytes) -> bool:
    if len(pub) != SLH_PUB_BYTES or len(sig) != SLH_SIG_BYTES:
        return False
    try:
        partes = slh_dsa.desserializa(SLH, sig)
        return bool(slh_dsa.verify(SLH, _mensagem_ecdsa(ctx, msg), partes, (pub[:SLH.n], pub[SLH.n:])))
    except Exception:
        return False


# Checks that passed, remembered by a hash of everything they depend on: the answer for the same inputs never
# changes, so a block that is applied again (another branch, a rebuilt state) does not pay for its signatures
# twice. Only successes are kept; emptied when it passes the cap.
class _Lembradas:
    """Signature checks that passed, oldest first. Past the cap only the oldest leaves (never all at once);
    an entry looked up again moves to the end. Safe across threads."""

    def __init__(self):
        self._d = collections.OrderedDict()
        self._lock = threading.Lock()
        self.despejos = 0

    def __contains__(self, chave):
        with self._lock:
            if chave in self._d:
                self._d.move_to_end(chave)
                return True
            return False

    def add(self, chave, teto):
        with self._lock:
            self._d[chave] = True
            self._d.move_to_end(chave)
            while len(self._d) > teto:
                self._d.popitem(last=False)
                self.despejos += 1

    def __len__(self):
        return len(self._d)

    def clear(self):
        with self._lock:
            self._d.clear()


_VERIFIED = _Lembradas()
_VERIFIED_MAX = 50000


def _verified_key(*parts) -> bytes:
    h = hashlib.sha256()
    for p in parts:
        b = p.encode() if isinstance(p, str) else bytes(p)
        h.update(len(b).to_bytes(4, "big"))
        h.update(b)
    return h.digest()


def _remember(key: bytes, ok: bool) -> bool:
    if ok:
        _VERIFIED.add(key, _VERIFIED_MAX)
    return ok


def verify_daily(addr: str, ctx: bytes, msg: bytes, ecdsa_pub: bytes, mldsa_pub: bytes,
                 hr: bytes, ecdsa_sig: bytes, mldsa_sig: bytes) -> bool:
    """Daily path: the keys open the address and BOTH signatures are valid."""
    key = _verified_key(b"daily", addr, ctx, msg, ecdsa_pub, mldsa_pub, hr, ecdsa_sig, mldsa_sig)
    if key in _VERIFIED:
        return True
    return _remember(key, _verify_daily(addr, ctx, msg, ecdsa_pub, mldsa_pub, hr, ecdsa_sig, mldsa_sig))


def _verify_daily(addr, ctx, msg, ecdsa_pub, mldsa_pub, hr, ecdsa_sig, mldsa_sig) -> bool:
    commit = commitment_from_address(addr)
    if commit is None or len(hr) != 32:
        return False
    if not hmac.compare_digest(commitment(h_daily(ecdsa_pub, mldsa_pub), hr), commit):
        return False
    return _ecdsa_ok(ecdsa_pub, ecdsa_sig, ctx, msg) and _mldsa_ok(mldsa_pub, mldsa_sig, ctx, msg)


def verify_rescue(addr: str, ctx: bytes, msg: bytes, slh_pub: bytes, hd: bytes, slh_sig: bytes) -> bool:
    """Rescue path: the hash-based key opens the address and its signature is valid."""
    key = _verified_key(b"rescue", addr, ctx, msg, slh_pub, hd, slh_sig)
    if key in _VERIFIED:
        return True
    return _remember(key, _verify_rescue(addr, ctx, msg, slh_pub, hd, slh_sig))


def _verify_rescue(addr, ctx, msg, slh_pub, hd, slh_sig) -> bool:
    commit = commitment_from_address(addr)
    if commit is None or len(hd) != 32:
        return False
    if not hmac.compare_digest(commitment(hd, h_rescue(slh_pub)), commit):
        return False
    return _slh_ok(slh_pub, slh_sig, ctx, msg)


# ----------------------------------------------------------------- keys from one seed

def semente_indice(seed: bytes, indice: int) -> bytes:
    """Seed of address number `indice` (1, 2, ...) of a wallet: SHA-256("AMEIXA-INDEX" || seed || index as
    4 bytes, big-endian). Address 0 is the wallet's own seed. One seed and one backup hold every address."""
    if not isinstance(seed, (bytes, bytearray)) or len(seed) != SEED_BYTES:
        raise ValueError("the seed must be 32 bytes")
    if not isinstance(indice, int) or isinstance(indice, bool) or not 1 <= indice < 2 ** 31:
        raise ValueError("the index must be between 1 and 2147483647")
    return _sha(b"AMEIXA-INDEX" + bytes(seed) + indice.to_bytes(4, "big"))


class ChavesV2:
    """The three key pairs of a v2 wallet, all derived from one 32-byte seed."""

    def __init__(self, seed: bytes):
        if not isinstance(seed, (bytes, bytearray)) or len(seed) != SEED_BYTES:
            raise ValueError("the seed must be 32 bytes")
        if _mldsa is None:
            raise RuntimeError("ML-DSA is not available: install cryptography >= 48")
        self.seed = bytes(seed)
        contador = 0
        while True:
            d = int.from_bytes(_sha(b"AMEIXA-ECDSA" + self.seed + contador.to_bytes(4, "big")), "big")
            if 1 <= d < _N:
                break
            contador += 1
        with CRYPTO_LOCK:
            self._ec = SigningKey.from_secret_exponent(d, curve=SECP256k1, hashfunc=hashlib.sha256)
            self.ecdsa_pub = self._ec.verifying_key.to_string()
        from ledger import ecdsa_signer
        self._ec_assinador = ecdsa_signer.chave_privada(d)
        self._ml = _mldsa.MLDSA65PrivateKey.from_seed_bytes(_sha(b"AMEIXA-MLDSA" + self.seed))
        self.mldsa_pub = self._ml.public_key().public_bytes_raw()
        slh_seed = hashlib.shake_256(b"AMEIXA-SLHDSA" + self.seed).digest(3 * SLH.n)
        self._slh_sk, pk = slh_dsa.keygen(SLH, slh_seed)
        self.slh_pub = pk[0] + pk[1]
        self.h_daily = h_daily(self.ecdsa_pub, self.mldsa_pub)
        self.h_rescue = h_rescue(self.slh_pub)
        self.address = address_from_commitment(commitment(self.h_daily, self.h_rescue))

    def sign_daily(self, ctx: bytes, msg: bytes):
        """(ecdsa_sig, mldsa_sig) over the same context and message."""
        from ledger import ecdsa_signer
        ec = ecdsa_signer.assinar(self._ec_assinador, _mensagem_ecdsa(ctx, msg))
        return ec, self._ml.sign(msg, ctx)

    def sign_rescue(self, ctx: bytes, msg: bytes) -> bytes:
        """Hash-based signature (slow: meant for emergencies only)."""
        return slh_dsa.serializa(SLH, slh_dsa.sign(SLH, _mensagem_ecdsa(ctx, msg), self._slh_sk))
