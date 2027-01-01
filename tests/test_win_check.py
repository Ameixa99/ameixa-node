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
import protocol
from ledger.block import Block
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
BLOCO = None          # a block the fake node sends instead of the real one


def falso_get(no, rota):
    if rota.startswith("/api/v1/tx/"):
        b = BLOCO or raw1
        return {"txid": r1["txid"], "height": b["height"], "block_hash": b["hash"], "tx": w_pesa}
    if rota.startswith("/api/v1/win/"):
        return dict(RESPOSTA, block_hash=(BLOCO or raw1)["hash"])
    if rota.startswith("/api/v1/block/"):
        h = int(rota.rsplit("/", 1)[1])
        return BLOCO if (BLOCO is not None and h == BLOCO["height"]) else ch.get_best_chain()[h]
    if rota.startswith("/p2p/chain/headers?"):
        q = dict(x.split("=") for x in rota.split("?", 1)[1].split("&"))
        de, n = int(q["from"]), int(q["limit"])
        return [Block.from_dict(b).cabecalho_podado() for b in ch.get_best_chain()[de:de + n]]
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

RESPOSTA = dict(r1)


def rodar(*extra):
    saida = io.StringIO()
    with contextlib.redirect_stdout(saida):
        try:
            wallet_cli.main(["wallet_cli", "verify-win", r1["txid"], "--json"] + list(extra))
            codigo = 0
        except SystemExit as e:
            codigo = e.code
    linhas = [x for x in saida.getvalue().splitlines() if x.startswith("{")]
    return (json.loads(linhas[-1]) if linhas else None), codigo


print("command line: a node that lies")
cp_alt = ch.height
protocol.CHECKPOINTS.clear()
protocol.CHECKPOINTS[cp_alt] = ch.get_best_chain()[cp_alt]["hash"]
j, codigo = rodar()
checa("a real win below a checkpoint: linked to it by the headers", j and j["ok"] and j["anchored_to_checkpoint"] == cp_alt, j)
b = Block.from_dict(raw1)
b.timestamp += 1
b.mine()
BLOCO = b.to_dict()
try:
    wallet_cli.verificar_vitoria("http://x", r1["txid"])
    barrado = False
except wallet_cli.ErroCarteira as e:
    barrado = e.codigo == "not_anchored"
checa("a block made up by the node (same win, own valid hash) is not the one of the checkpointed chain", barrado)
BLOCO = dict(raw1, producer_sig="00" * 64)
j, codigo = rodar()
checa("the same block with a bad producer signature fails the check", j and not j["ok"]
      and j["local"]["producer_signature_valid"] is False and codigo == 1, j)
protocol.CHECKPOINTS.clear()
j, codigo = rodar()
checa("...also above every checkpoint, where the chain part trusts the node",
      j and not j["ok"] and j["anchored_to_checkpoint"] is None and codigo == 1, j)
BLOCO = None
outra_fase = next(f for f in phases.PHASES if f["phase"] == 7)
RESPOSTA = dict(r1, **win_check.details(w_pesa, raw1, outra_fase))
j, codigo = rodar()
checa("a node that answers another phase (and values that agree with it) does not get a valid win",
      j and not j["ok"] and codigo == 1 and j["local"]["phase"] == 7, j)
RESPOSTA = dict(r1, range=r1["range"] + 1)
j, codigo = rodar()
checa("a node that answers a range that is not the phase's is reported", j and not j["ok"] and "range" in j["differs"], j)
RESPOSTA = dict(r1)

print()
print("RESULT: " + ("all OK" if not FALHAS else "FAILURES: " + ", ".join(FALHAS)))
sys.exit(1 if FALHAS else 0)
