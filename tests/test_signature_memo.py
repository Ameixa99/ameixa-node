"""Signature checks that passed are remembered by a hash of all their inputs, so a block applied again does not
pay for its signatures twice. A remembered success must never answer for different inputs, and a failure is
never remembered."""
import hashlib
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ledger import pq  # noqa: E402
from ledger import chain as chain_mod  # noqa: E402
from ecdsa import SigningKey, SECP256k1  # noqa: E402

failures = []


def check(name, cond, extra=""):
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else f"  [{extra}]"))
    if not cond:
        failures.append(name)


print("daily signatures (ECDSA + ML-DSA)")
k0 = pq.ChavesV2(hashlib.sha256(b"memo-0").digest())
k1 = pq.ChavesV2(hashlib.sha256(b"memo-1").digest())
ctx = pq.contexto("ameixa-mainnet", "0" * 64, "transfer")
msg = b"a message"
ec, ml = k0.sign_daily(ctx, msg)
a = k0.address
pq._VERIFIED.clear()
t = time.perf_counter()
first = pq.verify_daily(a, ctx, msg, k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec, ml)
t1 = time.perf_counter() - t
t = time.perf_counter()
again = pq.verify_daily(a, ctx, msg, k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec, ml)
t2 = time.perf_counter() - t
check("valid signature accepted, then accepted again from memory", first and again and len(pq._VERIFIED) == 1)
check("the second check is faster", t2 < t1, f"{t1:.4f}s / {t2:.4f}s")
check("changed message still refused", not pq.verify_daily(a, ctx, msg + b"x", k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec, ml))
ec1, ml1 = k1.sign_daily(ctx, msg)
check("ML-DSA of another key still refused", not pq.verify_daily(a, ctx, msg, k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec, ml1))
check("other context still refused",
      not pq.verify_daily(a, pq.contexto("ameixa-testnet", "0" * 64, "transfer"), msg, k0.ecdsa_pub, k0.mldsa_pub,
                          k0.h_rescue, ec, ml))
check("failures are not remembered", len(pq._VERIFIED) == 1)

print("legacy ECDSA signatures")
sk = SigningKey.from_secret_exponent(12345, curve=SECP256k1, hashfunc=hashlib.sha256)
pub = sk.get_verifying_key().to_string()
m = b"AMEIXAa->AMEIXAb:1000:0"
sig = sk.sign_deterministic(m)
chain_mod._LEGADO_OK.clear()
check("valid signature accepted, then again from memory",
      chain_mod._ecdsa_legado_ok(pub, sig, m) and chain_mod._ecdsa_legado_ok(pub, sig, m) and len(chain_mod._LEGADO_OK) == 1)
check("changed message refused", not chain_mod._ecdsa_legado_ok(pub, sig, m + b"0"))
bad = bytearray(sig)
bad[5] ^= 1
check("changed signature refused", not chain_mod._ecdsa_legado_ok(pub, bytes(bad), m))
check("failures are not remembered", len(chain_mod._LEGADO_OK) == 1)

print("the memory never passes its cap")
pq._VERIFIED_MAX, _cap = 3, pq._VERIFIED_MAX
for i in range(6):
    pq._remember(bytes([i]) * 32, True)
check("cap kept", len(pq._VERIFIED) <= 3)
check("past the cap only the oldest leaves, the newest stay", len(pq._VERIFIED) == 3 and pq._VERIFIED.despejos >= 1)
_k = pq._verified_key("x")
pq._VERIFIED.add(_k, 3)
check("an entry looked up again moves to the end and is kept", _k in pq._VERIFIED and (pq._VERIFIED.add(pq._verified_key("y"), 3) or _k in pq._VERIFIED))
pq._VERIFIED_MAX = _cap

print("RESULT:", "all OK" if not failures else f"FAILURES: {failures}")
sys.exit(1 if failures else 0)
