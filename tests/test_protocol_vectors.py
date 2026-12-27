"""The wallet test vectors of docs/PROTOCOL.md (tests/vectors/wallet_vectors.json): keys, addresses and
numbered addresses from a seed, the signed content, context and ids of each transaction, and their
signatures. When Node.js is installed, the browser library derives the same addresses."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import protocol  # noqa: E402
from ledger import pq, rules_v2 as regras_v2  # noqa: E402

FALHAS = []


def checa(nome, cond, detalhe=""):
    print(("  ok    " if cond else "  FAIL  ") + nome + (f"  [{detalhe}]" if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


AQUI = os.path.dirname(os.path.abspath(__file__))
V = json.load(open(os.path.join(AQUI, "vectors", "wallet_vectors.json")))
checa("vectors are for this network", V["network"] == protocol.NETWORK_ID and V["genesis_hash"] == protocol.GENESIS_HASH)

print("keys and addresses")
chaves = {}
for w in V["wallets"]:
    k = pq.ChavesV2(bytes.fromhex(w["seed"]))
    chaves[k.address] = k
    checa("address of seed %s..." % w["seed"][:8], k.address == w["address"])
    checa("  keys and hashes", k.ecdsa_pub.hex() == w["ecdsa_pub"] and k.slh_pub.hex() == w["slh_pub"]
          and hashlib.sha256(k.mldsa_pub).hexdigest() == w["mldsa_pub_sha256"]
          and k.h_daily.hex() == w["h_daily"] and k.h_rescue.hex() == w["h_rescue"])
    for n in w["numbered"]:
        s = pq.semente_indice(bytes.fromhex(w["seed"]), n["index"])
        checa("  numbered address %d" % n["index"], s.hex() == n["seed"] and pq.ChavesV2(s).address == n["address"])

print("transactions")
for t in V["transactions"]:
    tx = t["tx"]
    checa(t["description"] + ": canonical", regras_v2.canonica(tx))
    checa("  signed content and context", regras_v2.nucleo(tx).decode() == t["signed_content"]
          and regras_v2.contexto(tx["type"]).decode() == t["context"])
    checa("  txid and wtxid", regras_v2.txid(tx) == t["txid"] and regras_v2.wtxid(tx) == t["wtxid"])
    k = chaves[tx["src"]]
    registro = None if "ec_pub" in tx or "slh_sig" in tx else (k.ecdsa_pub, k.mldsa_pub, k.h_rescue)
    try:
        regras_v2.autorizar(tx, registro, 10 ** 6)
        checa("  signatures verify", True)
    except RuntimeError as e:
        checa("  signatures verify", False, e)
    mexida = dict(tx, amount=tx["amount"] + 1)
    try:
        regras_v2.autorizar(mexida, registro, 10 ** 6)
        checa("  a changed amount does not verify", False)
    except RuntimeError:
        checa("  a changed amount does not verify", True)

node = shutil.which("node")
if node:
    print("browser library")
    lib = os.path.join(os.path.dirname(AQUI), "web", "static", "pq", "ameixa-pq.min.js")
    js = """const fs=require('fs'),vm=require('vm');
const c={crypto:globalThis.crypto,btoa,TextEncoder,Uint8Array,DataView,BigInt,console};c.globalThis=c;
vm.createContext(c);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),c);
const v=JSON.parse(fs.readFileSync(process.argv[3]));
console.log(JSON.stringify(v.wallets.flatMap(w=>[w.seed].concat(w.numbered.map(n=>n.seed))).map(s=>c.AmeixaPQ.chaves(s).address)));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(js)
    try:
        r = subprocess.run([node, f.name, lib, os.path.join(AQUI, "vectors", "wallet_vectors.json")],
                           capture_output=True, text=True, timeout=120)
        esperado = [a for w in V["wallets"] for a in [w["address"]] + [n["address"] for n in w["numbered"]]]
        checa("the browser library derives the same addresses", r.returncode == 0 and json.loads(r.stdout) == esperado,
              r.stderr[-300:])
    finally:
        os.unlink(f.name)
else:
    print("(Node.js not installed: browser library check skipped)")

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
