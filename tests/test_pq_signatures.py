"""AMEIXA1 addresses and signatures (ledger/pq.py).

1) bech32m: official BIP-350 vectors (valid, invalid, and a 32-byte version 1 address)
2) ML-DSA-65: official NIST ACVP vectors (key generation, verification including tampered cases)
3) cross vectors with the browser: same seed -> same address and keys; signatures made in the
   browser are accepted here (daily and rescue)
4) refusals: changed character, lower case, wrong key, wrong signature, wrong rescue hash, high s,
   other network, keys of another wallet
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ledger import pq  # noqa: E402

failures = []


def check(name, cond, extra=""):
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else f"  [{extra}]"))
    if not cond:
        failures.append(name)


H = bytes.fromhex
HERE = os.path.dirname(os.path.abspath(__file__))

print("1) bech32m (BIP-350)")
VALID = ["A1LQFN3A", "a1lqfn3a",
           "an83characterlonghumanreadablepartthatcontainsthetheexcludedcharactersbioandnumber11sg7hg6",
           "abcdef1l7aum6echk45nj3s0wdvt2fg8x9yrzpqzd3ryx",
           "11llllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllllludsr8",
           "split1checkupstagehandshakeupstreamerranterredcaperredlc445v", "?1v759aa"]
INVALID = ["\x201xj0phk", "\x7f1g6xzxy", "\x801vctc34",
             "an84characterslonghumanreadablepartthatcontainsthetheexcludedcharactersbioandnumber11d6pts4",
             "qyrz8wqd2c9m", "1qyrz8wqd2c9m", "y1b0jsk6g", "lt1igcx5c0", "in1muywd", "mm1crxm3i",
             "au1s5cgom", "M1VUXWEZ", "16plkw9", "1p2gdwpf"]
check("7 valid strings accepted", all(pq.bech32m_decode(v) for v in VALID))
check("14 invalid strings refused", not any(pq.bech32m_decode(v) for v in INVALID))
prog = "79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
end = "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0"
check("32-byte version 1 address: encodes as in BIP-350",
      pq.bech32m_encode("bc", [1] + pq._convertbits(H(prog), 8, 5, True)) == end)
hrp, d = pq.bech32m_decode(end)
check("32-byte version 1 address: decodes as in BIP-350", bytes(pq._convertbits(d[1:], 5, 8, False)).hex() == prog)

print("2) ML-DSA-65 (NIST ACVP)")
from cryptography.hazmat.primitives.asymmetric import mldsa  # noqa: E402
nist = json.load(open(os.path.join(HERE, "vectors", "nist_mldsa65.json")))
check(f"key generation: {len(nist['keygen'])} cases equal to NIST",
      all(mldsa.MLDSA65PrivateKey.from_seed_bytes(H(t["seed"])).public_key().public_bytes_raw().hex().upper()
          == t["pk"].upper() for t in nist["keygen"]))
check(f"verification: {len(nist['sigver'])} cases ({sum(not t['testPassed'] for t in nist['sigver'])} tampered) "
      "with the same result as NIST",
      all(pq._mldsa_ok(H(t["pk"]), H(t["signature"]), H(t["context"]), H(t["message"])) == t["testPassed"]
          for t in nist["sigver"]))
check(f"official sigGen signatures accepted ({len(nist['siggen'])})",
      all(pq._mldsa_ok(H(t["pk"]), H(t["signature"]), H(t["context"]), H(t["message"])) for t in nist["siggen"]))

print("2b) SLH-DSA-SHAKE-128s/128f (NIST ACVP)")
from ledger import slh_dsa  # noqa: E402
_SLH = {"SLH-DSA-SHAKE-128s": slh_dsa.P128S, "SLH-DSA-SHAKE-128f": slh_dsa.P128F}
slh = json.load(open(os.path.join(HERE, "vectors", "nist_slhdsa_shake128.json")))


def _slh_par(t):
    p = _SLH[t["set"]]
    sk, pk = slh_dsa.keygen(p, H(t["skSeed"] + t["skPrf"] + t["pkSeed"]))
    return b"".join(sk).hex().upper() == t["sk"].upper() and b"".join(pk).hex().upper() == t["pk"].upper()


def _slh_confere(t):
    p, pk, sig = _SLH[t["set"]], H(t["pk"]), H(t["signature"])
    try:
        return (len(sig) == p.tamanho_assinatura()
                and bool(slh_dsa.verify(p, H(t["message"]), slh_dsa.desserializa(p, sig), (pk[:p.n], pk[p.n:]))))
    except Exception:
        return False


def _slh_assina(t):
    p, sk = _SLH[t["set"]], H(t["sk"])
    n = p.n
    extra = H(t["additionalRandomness"]) if "additionalRandomness" in t else None
    sig = slh_dsa.sign(p, H(t["message"]), (sk[:n], sk[n:2 * n], sk[2 * n:3 * n], sk[3 * n:]), extra)
    return slh_dsa.serializa(p, sig).hex().upper() == t["signature"].upper()


check(f"key generation: {len(slh['keygen'])} cases equal to NIST", all(_slh_par(t) for t in slh["keygen"]))
check(f"verification: {len(slh['sigver'])} cases ({sum(not t['testPassed'] for t in slh['sigver'])} tampered) with the same result as NIST",
      all(_slh_confere(t) == t["testPassed"] for t in slh["sigver"]))
check(f"signing: {len(slh['siggen'])} official signatures reproduced byte for byte (with and without extra randomness)", all(_slh_assina(t) for t in slh["siggen"]))

print("3) cross vectors with the browser")
v = json.load(open(os.path.join(HERE, "vectors", "browser_cross_vectors.json")))
ctx, msg = H(v["ctx"]), H(v["msg"])
check("transaction context = network|genesis|type",
      ctx == pq.contexto("ameixa-mainnet", "0a25a3ba4f9c6d7d5c73ebd74df7c962658032b09aa0a75210be7dc4c04796ce", "transfer"))
for i, (c, s) in enumerate(zip(v["wallets"], v["signed_in_browser"])):
    k = pq.ChavesV2(H(c["seed"]))
    check(f"wallet {i}: address {k.address[:14]}... equal to the browser one", k.address == c["address"])
    check(f"wallet {i}: the three keys equal to the browser ones",
          k.ecdsa_pub.hex() == c["ecdsa_pub"] and hashlib.sha256(k.mldsa_pub).hexdigest() == c["mldsa_pub_sha256"]
          and k.slh_pub.hex() == c["slh_pub"])
    ec, ml = k.sign_daily(ctx, msg)
    check(f"wallet {i}: ECDSA signature identical to the browser one", ec.hex() == s["ecdsa_sig"] == c["ecdsa_sig"])
    check(f"wallet {i}: dual signature made in the browser accepted",
          pq.verify_daily(k.address, ctx, msg, k.ecdsa_pub, k.mldsa_pub, k.h_rescue, H(s["ecdsa_sig"]), H(s["mldsa_sig"])))
    if s.get("slh_sig"):
        check(f"wallet {i}: SLH-DSA rescue made in the browser accepted",
              pq.verify_rescue(k.address, ctx, msg, k.slh_pub, k.h_daily, H(s["slh_sig"])))

print("4) refusals")
k0 = pq.ChavesV2(H(v["wallets"][0]["seed"]))
k1 = pq.ChavesV2(H(v["wallets"][1]["seed"]))
ec, ml = k0.sign_daily(ctx, msg)
a = k0.address
check("valid dual signature accepted", pq.verify_daily(a, ctx, msg, k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec, ml))
changed = a[:-3] + ("Q" if a[-3] != "Q" else "P") + a[-2:]
check("address with one character changed refused", pq.commitment_from_address(changed) is None)
check("address in lower case refused (only the canonical form is valid)", pq.commitment_from_address(a.lower()) is None)
check("old address (AMEIXA + 40 hex) is not an AMEIXA1 address", not pq.is_v2_address("AMEIXA" + "a" * 40))
check("changed message refused", not pq.verify_daily(a, ctx, msg + b"x", k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec, ml))
check("other network or type refused",
      not pq.verify_daily(a, pq.contexto("ameixa-testnet", "0" * 64, "transfer"), msg, k0.ecdsa_pub, k0.mldsa_pub,
                          k0.h_rescue, ec, ml))
ec1, ml1 = k1.sign_daily(ctx, msg)
check("only the ECDSA right (ML-DSA of another key) refused",
      not pq.verify_daily(a, ctx, msg, k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec, ml1))
check("only the ML-DSA right (ECDSA of another key) refused",
      not pq.verify_daily(a, ctx, msg, k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec1, ml))
check("keys of another wallet on this address refused",
      not pq.verify_daily(a, ctx, msg, k1.ecdsa_pub, k1.mldsa_pub, k1.h_rescue, ec1, ml1))
check("wrong rescue hash refused",
      not pq.verify_daily(a, ctx, msg, k0.ecdsa_pub, k0.mldsa_pub, b"\x00" * 32, ec, ml))
r = int.from_bytes(ec[:32], "big")
s_high = (pq._N - int.from_bytes(ec[32:], "big")).to_bytes(32, "big")
check("ECDSA with high s (malleable) refused",
      not pq.verify_daily(a, ctx, msg, k0.ecdsa_pub, k0.mldsa_pub, k0.h_rescue, ec[:32] + s_high, ml))
resc = k0.sign_rescue(ctx, msg)
check("valid rescue accepted", pq.verify_rescue(a, ctx, msg, k0.slh_pub, k0.h_daily, resc))
check("rescue with changed message refused", not pq.verify_rescue(a, ctx, msg + b"x", k0.slh_pub, k0.h_daily, resc))
check("rescue with the key of another wallet refused",
      not pq.verify_rescue(a, ctx, msg, k1.slh_pub, k0.h_daily, k1.sign_rescue(ctx, msg)))
check("non-canonical base64 refused",
      pq.b64d(pq.b64e(b"\x01\x02") + "=", 2) is None and pq.b64d("AQI=", 2) == b"\x01\x02" and pq.b64d("AQJ=", 2) is None)
try:
    pq.ChavesV2(b"\x00" * 31)
    check("seed of wrong length refused", False)
except ValueError:
    check("seed of wrong length refused", True)

print(f"\nRESULT: {failures if failures else 'all OK'}")
sys.exit(1 if failures else 0)
