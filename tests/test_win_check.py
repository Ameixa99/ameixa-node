"""Public win verifier (/api/v1/win and `wallet_cli verify-win`).

For every win of a chain with the block template on, the verifier must agree with consensus: a win in the
best chain shows a valid seed, the drawn number equal to the picked one and the phase the rules used; it
weighs only in the block of its own template. A changed win (number, nonce, seed, template) that consensus
refuses is shown with an invalid seed or no match. The command line recomputes the same values on its own
and reports a node that answers something else."""
import os
import sys
import io
import json
import contextlib
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_block_template.py")).read()
exec(_s[:_s.index("# ------------------------------------------------------------------ chain up to the activation")])
from ledger import win_check
from ledger.rules_v2 import txid

prev = preencher_ate(ch, 2)
while ch.tip()["height"] < H - 1:
    t = ch.tip()["hash"]
    ok, msg = entra(montar(t, P1, [transf(t)]))
    assert ok, msg

print("wins in the best chain")
X = ch.tip()["hash"]
b = bits_para(X)
c1 = [transf(X)]
w_pesa = vitoria(campos(X, P1, c1), b)
raw1 = montar(X, P1, c1 + [w_pesa])
ok, msg = entra(raw1)
checa("block with a win on its own template accepted", ok, msg)
Y = raw1["hash"]
b = bits_para(Y)
c2 = [transf(Y)]
w_outro = vitoria(campos(Y, P2, c2), b)          # template of another producer: pays, does not weigh
w_velho = vitoria(campos(X, P1, c1), bits_para(X))  # template of the previous block: pays, does not weigh
raw2 = montar(Y, P1, c2 + [w_outro, w_velho])
ok, msg = entra(raw2)
checa("block with a win of another producer and one on an older template accepted", ok, msg)
for _ in range(2):
    t = ch.tip()["hash"]
    ok, msg = entra(montar(t, P1, [transf(t)]))
    assert ok, msg

r1 = win_check.check(ch, raw1["height"], txid(w_pesa))
checa("win on its own template: found", r1 is not None)
checa("...seed valid, drawn = picked", r1["seed_valid"] and r1["match"] and r1["drawn_number"] == w_pesa["numbers"][0])
checa("...counts toward the chain weight with the block's W", r1["counts_toward_weight"] and r1["weight"] == raw1["weight_unit"])
checa("...template shown as in the win", r1["template"] == {k: w_pesa[k] for k in molde.CAMPOS})
checa("...producer signature valid", r1["producer_signature_valid"] is True)
checa("...paid, with its block and confirmations", r1["paid"] and r1["block_hash"] == raw1["hash"]
      and r1["confirmations"] == ch.height - raw1["height"] + 1)
r2 = win_check.check(ch, raw2["height"], txid(w_outro))
r3 = win_check.check(ch, raw2["height"], txid(w_velho))
checa("win on another producer's template: valid, does not weigh", r2["seed_valid"] and r2["match"]
      and not r2["counts_toward_weight"] and r2["weight"] == 0)
checa("win on an older template: valid, does not weigh", r3["seed_valid"] and r3["match"]
      and not r3["counts_toward_weight"])
checa("weight of the block = 1 + W x wins that weigh", molde.peso_novo(raw1) == 1 + raw1["weight_unit"]
      and molde.peso_novo(raw2) == 1)
pos = raw2["txs"].index(w_velho)
checa("by block and position: the same answer", win_check.check(ch, raw2["height"], index=pos) == r3)
checa("an ordinary transaction is not a win", win_check.check(ch, raw2["height"], index=0) is None)
checa("unknown id: none", win_check.check(ch, raw2["height"], "0" * 64) is None)
checa("height above the tip: none", win_check.check(ch, ch.height + 1, txid(w_pesa)) is None)

print("the phase is the one the rules used")
_, st = ch.estado_atual()
todas = [(blk["height"], t) for blk in ch.get_best_chain() for t in blk.get("txs") or [] if t.get("type") in ("mint", "mint2")]
checa("coins mined = wins in the chain", st["total_mined"] == len(todas))
iguais = True
for altura, tx in todas:
    r = win_check.check(ch, altura, txid(tx))
    antes = estado_ate(ch.get_best_chain()[altura]["prev_hash"])
    if r is None or r["phase"] != phases.get_phase_for_mined(antes["total_mined"])["phase"] or not (r["seed_valid"] and r["match"]):
        iguais = False
checa("every win of the chain: valid, with the phase of the state before its block", iguais)

print("changed wins: the verifier and consensus agree")
estado_pai = estado_ate(raw1["prev_hash"])


def consenso_aceita(tx):
    novo = dict(raw1, txs=c1 + [tx])
    try:
        ch._aplicar_sobre(estado_pai, novo)
        return True
    except RuntimeError:
        return False


fase = phases.get_phase_for_mined(estado_pai["total_mined"])
outro_numero = 2 if w_pesa["numbers"][0] != 2 else 3
casos = {
    "other picked number": dict(w_pesa, numbers=[outro_numero]),
    "other nonce": dict(w_pesa, nonce=str(int(w_pesa["nonce"]) + 1)),
    "other seed": dict(w_pesa, seed="%064x" % (int(w_pesa["seed"], 16) ^ 1)),
    "other template height": dict(w_pesa, template_height=w_pesa["template_height"] + 1),
    "other commons root": dict(w_pesa, commons_root="0" * 64),
}
checa("the real win: consensus accepts and the verifier says valid", consenso_aceita(w_pesa)
      and win_check.details(w_pesa, raw1, fase)["seed_valid"])
for nome, tx in casos.items():
    d = win_check.details(tx, raw1, fase)
    checa(nome + ": consensus refuses and the verifier shows it", not consenso_aceita(tx)
          and not (d["seed_valid"] and d["match"]), d)

print("command line: verify-win")
sys.argv = ["wallet_cli"]
sys.path.insert(0, "tools")
import wallet_cli

RESPOSTA = dict(r1)


def falso_get(no, rota):
    if rota.startswith("/api/v1/tx/"):
        return {"txid": r1["txid"], "height": raw1["height"], "block_hash": raw1["hash"], "tx": w_pesa}
    if rota.startswith("/api/v1/win/"):
        return RESPOSTA
    if rota.startswith("/api/v1/block/"):
        return ch.get_best_chain()[int(rota.rsplit("/", 1)[1])]
    raise AssertionError(rota)


wallet_cli._get = falso_get
local, resp, difere = wallet_cli.verificar_vitoria("http://x", r1["txid"])
checa("the command line recomputes the same values as the node", not difere and local["seed_valid"] and local["match"], difere)
saida = io.StringIO()
with contextlib.redirect_stdout(saida):
    try:
        wallet_cli.main(["wallet_cli", "verify-win", r1["txid"], "--json"])
        codigo = 0
    except SystemExit as e:
        codigo = e.code
j = json.loads(saida.getvalue())
checa("verify-win --json: ok, exit code 0", j["ok"] is True and codigo == 0, (j, codigo))
RESPOSTA = dict(r1, drawn_number=r1["drawn_number"] + 1, counts_toward_weight=False)
local, resp, difere = wallet_cli.verificar_vitoria("http://x", r1["txid"])
checa("a node that answers other values is reported", set(difere) == {"drawn_number", "counts_toward_weight"}, difere)
saida = io.StringIO()
with contextlib.redirect_stdout(saida):
    try:
        wallet_cli.main(["wallet_cli", "verify-win", r1["txid"]])
        codigo = 0
    except SystemExit as e:
        codigo = e.code
checa("...and the command ends with exit code 1", codigo == 1 and "DIFFERENT from the node" in saida.getvalue(), saida.getvalue())

print()
print("RESULT: " + ("all OK" if not FALHAS else "FAILURES: " + ", ".join(FALHAS)))
sys.exit(1 if FALHAS else 0)
