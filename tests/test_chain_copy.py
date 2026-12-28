"""Daily chain copy: a node with no chain and no answering node takes the newest copy from the copies
repository, only after checking the signed manifest, the file and every block. A copy that is changed,
signed by an unknown key, for another network, cut short or older than the checkpoints is refused, and
nothing is written."""
import gzip
import hashlib
import io
import json
import os
import sys
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_v22_chain.py")).read()
exec(_s[:_s.index('produtores.V22_A_PARTIR_DA_ALTURA = ATIVA')])
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from network import bootstrap as bs
import protocol

N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def chave(d):
    k = ec.derive_private_key(d, ec.SECP256K1())
    pub = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)[1:]
    return k, hashlib.sha256(pub).hexdigest()[:32], pub.hex()


def copia(blocos, k, key_id, **mudar):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as g:
        for b in blocos:
            g.write(json.dumps(b, sort_keys=True, separators=(",", ":")).encode() + b"\n")
    dados = buf.getvalue()
    m = {"format": "ameixa-chain-copy-1", "network": protocol.NETWORK_ID, "genesis_hash": protocol.GENESIS_HASH,
         "height": blocos[-1]["height"], "tip_hash": blocos[-1]["hash"], "file": "chain.jsonl.gz",
         "bytes": len(dados), "sha256": hashlib.sha256(dados).hexdigest(), "created_utc": "2026-12-28T03:17:00Z"}
    m.update(mudar)
    r, s = utils.decode_dss_signature(k.sign(bs.mensagem_do_manifesto(m), ec.ECDSA(hashes.SHA256())))
    s = min(s, N - s)
    m["signature"] = {"key_id": key_id, "sig": "%064x%064x" % (r, s)}
    return dados, json.dumps(m).encode()


def servidor(dados, man):
    arquivos = {"https://github.com/T/C/releases/latest/download/manifest.json": man,
                "https://github.com/T/C/releases/latest/download/chain.jsonl.gz": dados}

    def baixar(url, max_bytes, accept=None):
        d = arquivos[url]
        if len(d) > max_bytes:
            raise ValueError("too large")
        return d
    return baixar


def tenta(dados, man):
    if os.path.exists(bs.CHAIN_FILE):
        os.remove(bs.CHAIN_FILE)
    ok = bs.bootstrap_from_copy(repo="T/C", baixar=servidor(dados, man))
    return ok, os.path.exists(bs.CHAIN_FILE)


print("a real chain to copy")
preencher_ate(ch, 12)
blocos = ch.get_best_chain()
checa("chain of 13 blocks", len(blocos) == 13)
k, kid, pub = chave(12345)
outra, kid2, _ = chave(67890)
protocol.CHAIN_COPY_KEYS.clear()
protocol.CHAIN_COPY_KEYS[kid] = pub

print("the official genesis is required")
dados, man = copia(blocos, k, kid)
ok, gravou = tenta(dados, man)
checa("a chain with another genesis block is refused", not ok and not gravou)
# from here on the synthetic chain of the tests stands in for the official one
_validar = Blockchain._validate_full_chain
Blockchain._validate_full_chain = lambda self, c, enforce_genesis_pin=False: _validar(self, c, enforce_genesis_pin=False)

print("a good copy is used")
dados, man = copia(blocos, k, kid)
ok, gravou = tenta(dados, man)
checa("accepted and written", ok and gravou)
with open(bs.CHAIN_FILE) as f:
    lidos = [json.loads(x) for x in f if x.strip()]
checa("the saved chain is the copied chain", [b["hash"] for b in lidos] == [b["hash"] for b in blocos])
checa("the manifest check passes", bs.conferir_manifesto(json.loads(man)))

print("bad copies are refused and nothing is written")
casos = [
    ("signed by an unknown key", copia(blocos, outra, kid2)),
    ("signature of another manifest", (dados, json.dumps(dict(json.loads(man), height=11)).encode())),
    ("for another network", copia(blocos, k, kid, network="other-net")),
    ("cut short (tip not in the file)", copia(blocos[:-1], k, kid, height=12, tip_hash=blocos[-1]["hash"])),
]
d2 = bytearray(dados)
d2[len(d2) // 2] ^= 1
casos.append(("file changed after signing", (bytes(d2), man)))
mexidos = [dict(b) for b in blocos]
mexidos[5]["timestamp"] = mexidos[5]["timestamp"] + 1
casos.append(("a block changed (re-signed manifest)", copia(mexidos, k, kid)))
for nome, (d, m) in casos:
    ok, gravou = tenta(d, m)
    checa(nome, not ok and not gravou)

protocol.CHECKPOINTS[20] = "00" * 32
ok, gravou = tenta(dados, man)
checa("older than the checkpoint of the release", not ok and not gravou)
protocol.CHECKPOINTS.clear()

protocol.CHAIN_COPY_KEYS.clear()
ok, gravou = tenta(dados, man)
checa("no known key in the release: not used", not ok and not gravou)

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
