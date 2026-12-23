"""Format, identity and authorization of the AMEIXA1 transactions transfer2 and mint2 (ledger/rules_v2.py)."""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ledger import pq, producers as produtores, rules_v2 as r2  # noqa: E402

falhas = []


def checa(nome, cond):
    print(("  ok    " if cond else "  FAIL  ") + nome)
    if not cond:
        falhas.append(nome)


def recusa(nome, f):
    try:
        f()
        checa(nome, False)
    except RuntimeError:
        checa(nome, True)


A = pq.ChavesV2(hashlib.sha256(b"carteira-a").digest())
B = pq.ChavesV2(hashlib.sha256(b"carteira-b").digest())
V1 = "AMEIXA" + "ab" * 20


def conteudo(src=A, dst=None, amount=1_500_000, nonce=0):
    return {"type": "transfer2", "src": src.address, "dst": dst or B.address, "amount": amount, "nonce": nonce}


print("1) canonical format")
t1 = r2.montar(A, conteudo(), registrado=False)
t2 = r2.montar(A, conteudo(nonce=1), registrado=True)
checa("first spend (with keys) is canonical", r2.canonica(t1))
checa("next spend (without keys) is canonical", r2.canonica(t2))
checa("transfer to an old address is accepted by the format", r2.canonica(r2.montar(A, conteudo(dst=V1), True)))
for campo in ("ec_sig", "ml_sig", "dst", "nonce"):
    x = dict(t1)
    del x[campo]
    checa(f"without the field {campo}: refused", not r2.canonica(x))
x = dict(t2)
x["extra"] = "1"
checa("extra field: refused", not r2.canonica(x))
x = dict(t2)
x["ec_pub"] = t1["ec_pub"]
checa("only part of the registration keys: refused", not r2.canonica(x))
x = dict(t2)
x["src"] = x["src"].lower()
checa("address in lower case: refused", not r2.canonica(x))
x = dict(t2)
x["ec_sig"] = x["ec_sig"][:-4]
checa("base64 of wrong length: refused", not r2.canonica(x))
x = dict(t2)
assert x["ec_sig"].endswith("==")
c = x["ec_sig"][-3]
x["ec_sig"] = x["ec_sig"][:-3] + ("B" if c == "A" else chr(ord(c) + 1) if c not in "Z9+/" else "A") + "=="
checa("base64 with leftover bits (non-canonical): refused",
      pq.b64d(x["ec_sig"], pq.ECDSA_SIG_BYTES) is None and not r2.canonica(x))
x = dict(t2)
x["amount"] = True
checa("boolean amount: refused", not r2.canonica(x))
x = dict(t2)
x["amount"] = 0
checa("zero amount: refused", not r2.canonica(x))
checa("sending to itself: refused", not r2.canonica(r2.montar(A, conteudo(dst=A.address), True)))
x = r2.montar(A, conteudo(), True)
x.update(slh_pub=pq.b64e(A.slh_pub), h_daily=A.h_daily.hex())
checa("daily signatures mixed with rescue: refused", not r2.canonica(x))

print("2) identity without signatures")
o1 = r2.montar(A, conteudo(nonce=7), registrado=True)
o2 = r2.montar(A, conteudo(nonce=7), registrado=False)
checa("same content with and without keys: same txid", r2.txid(o1) == r2.txid(o2))
checa("... but a different wtxid", r2.wtxid(o1) != r2.wtxid(o2))
checa("different content: different txid", r2.txid(o1) != r2.txid(r2.montar(A, conteudo(nonce=8), True)))
checa("core holds only the content fields", set(__import__("json").loads(r2.nucleo(o2))) == set(r2._NUCLEO_TRANSFER2))

print("3) daily authorization and key registration")
reg = r2.autorizar(t1, None, 100)
checa("valid first spend returns the registration", reg == (A.ecdsa_pub, A.mldsa_pub, A.h_rescue))
checa("next spend with the registered key accepted", r2.autorizar(t2, reg, 101) is None)
recusa("next spend without registration: refused", lambda: r2.autorizar(t2, None, 101))
recusa("keys repeated after registration: refused", lambda: r2.autorizar(t1, reg, 101))
alterada = dict(t2)
alterada["amount"] += 1
recusa("amount changed after signing: refused", lambda: r2.autorizar(alterada, reg, 101))
alterada = dict(t2)
alterada["dst"] = V1
recusa("destination changed after signing: refused", lambda: r2.autorizar(alterada, reg, 101))
regB = (B.ecdsa_pub, B.mldsa_pub, B.h_rescue)
recusa("registered key of another wallet: refused", lambda: r2.autorizar(t2, regB, 101))
ladrao = dict(t1)
ladrao.update(ec_pub=pq.b64e(B.ecdsa_pub), ml_pub=pq.b64e(B.mldsa_pub), h_rescue=B.h_rescue.hex())
recusa("keys of another wallet in the first spend: refused", lambda: r2.autorizar(ladrao, None, 100))
so_ecdsa = dict(t2)
so_ecdsa["ml_sig"] = r2.montar(B, conteudo(src=B, dst=A.address, nonce=1), True)["ml_sig"]
recusa("only the ECDSA right (ML-DSA replaced): refused", lambda: r2.autorizar(so_ecdsa, reg, 101))

print("4) win (mint2)")
m = {"type": "mint2", "dst": A.address, "amount": 1, "numbers": [7], "seed": "0" * 64, "nonce": "123"}
m1 = r2.montar(A, m, registrado=False)
checa("mint2 canonical", r2.canonica(m1))
checa("mint2 authorizes and registers", r2.autorizar(m1, None, 100) == reg)
mt = r2.montar(A, dict(m, host=V1, ref="1" * 64), registrado=True)
checa("mint2 with host and ref canonical and authorized", r2.canonica(mt) and r2.autorizar(mt, reg, 100) is None)
x = dict(mt)
x["host"] = B.address
recusa("mint2 with host changed after signing: refused", lambda: r2.autorizar(x, reg, 100))
mres = r2.montar_resgate(A, m)
checa("mint2 by the rescue key has a canonical format", r2.canonica(mres))
recusa("mint2 by the rescue key while daily signatures are on: refused", lambda: r2.autorizar(mres, reg, 100))
cruz = dict(t2)
cruz["type"] = "mint2"
checa("a transfer2 signature does not fit a mint2 (format)", not r2.canonica(cruz))

print("5) rescue by hash only")
res = r2.montar_resgate(A, conteudo(nonce=2))
checa("rescue canonical", r2.canonica(res))
checa("rescue accepted without registration", r2.autorizar(res, None, 100) is None)
checa("rescue accepted with the right registration", r2.autorizar(res, reg, 100) is None)
recusa("rescue with the registration of another key: refused", lambda: r2.autorizar(res, regB, 100))
x = dict(res)
x["amount"] += 1
recusa("changed rescue: refused", lambda: r2.autorizar(x, reg, 100))

print("6) switches")
antigo = (produtores.ML_DSA_DESLIGADO_A_PARTIR_DA_ALTURA, produtores.LEGADO_SO_PARA_V2_A_PARTIR_DA_ALTURA,
          produtores.SO_V2_RECEBE_VITORIA_A_PARTIR_DA_ALTURA)
produtores.ML_DSA_DESLIGADO_A_PARTIR_DA_ALTURA = 200
checa("before the switch height: daily signatures valid", r2.autorizar(t2, reg, 199) is None)
recusa("ML-DSA off: daily signatures refused", lambda: r2.autorizar(t2, reg, 200))
checa("ML-DSA off: rescue still valid", r2.autorizar(res, reg, 200) is None)
recusa("ML-DSA off: mint2 by daily signatures refused", lambda: r2.autorizar(m1, None, 200))
checa("ML-DSA off: mint2 by the rescue key accepted (issuance does not stop)", r2.autorizar(mres, reg, 200) is None)
checa("ML-DSA off: mint2 by the rescue key accepted without registration", r2.autorizar(mres, None, 200) is None)
xm = dict(mres)
xm["host"] = V1
recusa("ML-DSA off: mint2 by the rescue key with a field changed after signing: refused", lambda: r2.autorizar(xm, reg, 200))
produtores.LEGADO_SO_PARA_V2_A_PARTIR_DA_ALTURA = 300
legado = {"type": "transfer", "src": V1, "dst": "AMEIXA" + "cd" * 20}
r2.checar_destino(legado, 299)
recusa("old only to AMEIXA1: old to old refused", lambda: r2.checar_destino(legado, 300))
r2.checar_destino(dict(legado, dst=A.address), 300)
checa("old only to AMEIXA1: old to AMEIXA1 accepted (no balance is frozen)", True)
produtores.SO_V2_RECEBE_VITORIA_A_PARTIR_DA_ALTURA = 400
recusa("wins only to AMEIXA1: old mint refused", lambda: r2.checar_destino({"type": "mint"}, 400))
(produtores.ML_DSA_DESLIGADO_A_PARTIR_DA_ALTURA, produtores.LEGADO_SO_PARA_V2_A_PARTIR_DA_ALTURA,
 produtores.SO_V2_RECEBE_VITORIA_A_PARTIR_DA_ALTURA) = antigo
checa("switches back off", not produtores.ml_dsa_desligado(10 ** 8))

print("7) merkle")
txs = [t1, t2, res]
checa("merkle_root uses the txid (without signatures)",
      r2.merkle_root(txs) == r2.merkle_root([r2.montar(A, conteudo(), True), t2, res]))
checa("witness_root changes with the signatures",
      r2.witness_root(txs) != r2.witness_root([r2.montar(A, conteudo(), True), t2, res]))
print("8) odd inputs do not break the rule")
estranhas = [{"type": []}, {"type": [1, 2]}, {"type": {}}, {"type": None}, {"type": 5}, [], None, "x"]
ok_estranhas = True
for e in estranhas:
    try:
        ok_estranhas &= (r2.eh_v2(e) is False and r2.canonica(e) is False)
    except Exception:
        ok_estranhas = False
checa("a type that is not text (list, dict, number) is just refused, without an error", ok_estranhas)
print(f"\nRESULT: {falhas if falhas else 'all OK'}")
sys.exit(1 if falhas else 0)
