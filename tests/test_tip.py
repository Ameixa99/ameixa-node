"""Priority tip: an optional "tip" in a transfer2, signed with the transaction, accepted only from its
activation height; it leaves the sender's balance with the amount and goes to the recycling pool. The
chain, the Ledger and a full replay agree. Nodes build blocks with wins first and then the highest tip
per byte. One wallet file holds many addresses (numbered seeds)."""
import os
import sys
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_v22_chain.py")).read()
exec(_s[:_s.index('produtores.V22_A_PARTIR_DA_ALTURA = ATIVA')])
from ledger.mempool import chave_prioridade

GORJETA = 10
produtores.V22_A_PARTIR_DA_ALTURA = ATIVA
produtores.GORJETA_A_PARTIR_DA_ALTURA = GORJETA


def com_gorjeta(k, dst, micro, tip, registrado, nonce=None):
    n = ch._state["nonces"].get(k.address, 0) if nonce is None else nonce
    c = {"type": "transfer2", "src": k.address, "dst": dst, "amount": micro, "nonce": n, "tip": tip}
    return regras_v2.montar(k, c, registrado)


def recusa_regra(tx):
    st = ch._copy_state(ch._state)
    st["_height_sendo_processada"] = ch.tip()["height"] + 1
    try:
        ch._apply_tx(st, tx, ch.tip()["hash"], ch.tip()["timestamp"] + 10)
        return None
    except RuntimeError as e:
        return str(e)


def iguais():
    lg._rebuild_from_chain()
    replay = ch._build_state_from_chain(ch.get_best_chain(), enforce_genesis_pin=False)
    return (replay["balances"] == ch._state["balances"] and replay["fee_pool_micro"] == ch._state["fee_pool_micro"]
            and {k: v for k, v in lg.balances.items() if v} == {k: v for k, v in ch._state["balances"].items() if v}
            and lg.fee_pool_micro == ch._state["fee_pool_micro"])


print("format")
base = {"type": "transfer2", "src": A.address, "dst": B.address, "amount": 5 * 10**6, "nonce": 0}
t1 = regras_v2.montar(A, dict(base, tip=1000), True)
checa("a tip is part of the signed content", b'"tip":1000' in regras_v2.nucleo(t1))
checa("the tip changes the transaction id", regras_v2.txid(t1) != regras_v2.txid(regras_v2.montar(A, dict(base), True)))
checa("tip 0 is not a valid spelling (no tip = no field)", not regras_v2.canonica(dict(t1, tip=0)))
checa("a tip must be a whole number of micro-AMEIXA", not regras_v2.canonica(dict(t1, tip=1.5)))
checa("a tip cannot be true/false", not regras_v2.canonica(dict(t1, tip=True)))
checa("gorjeta() reads it", regras_v2.gorjeta(t1) == 1000 and regras_v2.gorjeta(dict(base)) == 0)

print("before the tip activation")
prev = preencher_ate(ch, ATIVA - 1)
ok, msg, _ = entra([mint2(A, ch.tip()["hash"], False)])
checa("AMEIXA1 win registers A", ok, msg)
ok, msg, _ = entra([transf(criador, A.address, 50 * 10**6)])
checa("A is funded", ok, msg)
while ch.tip()["height"] < GORJETA - 2:
    entra([transf(criador, C.address, 10**6)])
tx = com_gorjeta(A, B.address, 10**6, 5000, True)
checa("the rule refuses a tip before its activation", recusa_regra(tx) is not None)
ok, msg, _ = entra([tx])
checa("a block with a tip before the activation is refused", not ok, msg)
checa("before the activation a transfer2 without tip still works", entra([transfer2(A, B.address, 10**6, True)])[0])

print("from the tip activation")
checa("next block is at the activation", ch.tip()["height"] + 1 >= GORJETA, ch.tip()["height"])
fase = phases.get_phase_for_mined(ch._state["total_mined"])
saldo_a, saldo_b, pool = ch._state["balances"][A.address], ch._state["balances"].get(B.address, 0), ch._state["fee_pool_micro"]
micro, tip = 2 * 10**6, 7000
tx = com_gorjeta(A, B.address, micro, tip, True)
ok, msg, _ = entra([tx])
checa("a transfer2 with a tip is accepted", ok, msg)
fee = max((micro * P[0]["fee_bps"]) // 10_000, produtores.taxa_minima_micro(ch.tip()["height"]))
checa("the sender pays amount + tip", ch._state["balances"][A.address] == saldo_a - micro - tip,
      (saldo_a - ch._state["balances"][A.address], micro + tip))
checa("the receiver gets the amount minus the fee (the tip is not his)",
      ch._state["balances"][B.address] == saldo_b + micro - fee)
novo_pool = ch._state["fee_pool_micro"] + ch._state["recycled_available"] * 10**6
checa("fee + tip go to the recycling pool", novo_pool - pool - 0 >= fee + tip - 0 and
      (ch._state["fee_pool_micro"] - pool) % 10**6 == (fee + tip) % 10**6)
checa("chain, Ledger and replay agree", iguais())

tx = com_gorjeta(A, B.address, 10**6, 1000, True)
mudada = dict(tx, tip=999999)
checa("a tip changed after signing breaks the signature", recusa_regra(mudada) is not None)
leg = transf(criador, C.address, 10**6)
checa("an old-format transfer cannot carry a tip", recusa_regra(dict(leg, tip=1000)) is not None)
saldo = ch._state["balances"][A.address]
caro = com_gorjeta(A, B.address, saldo - 1000, 2000, True)
checa("amount + tip above the balance is refused", "insufficient" in (recusa_regra(caro) or ""), recusa_regra(caro))
checa("amount + tip exactly the balance is accepted", recusa_regra(com_gorjeta(A, B.address, saldo - 2000, 2000, True)) is None)

print("block building order")
w = mint2(C, ch.tip()["hash"], False)
itens = {
    "t0": {"tx": transfer2(B, C.address, 10**6, False, nonce=0), "added_at": 1.0},
    "t1": {"tx": com_gorjeta(A, C.address, 10**6, 100, True), "added_at": 2.0},
    "t2": {"tx": com_gorjeta(B, C.address, 10**6, 9000, False, nonce=0), "added_at": 3.0},
    "w": {"tx": w, "added_at": 4.0},
}
ordem = [k for k, _ in sorted(itens.items(), key=chave_prioridade)]
checa("wins first, then the highest tip per byte, then arrival", ordem == ["w", "t2", "t1", "t0"], ordem)

print("many addresses in one wallet")
s = hashlib.sha256(b"wallet").digest()
k0 = pq.ChavesV2(s)
k1, k2 = (pq.ChavesV2(pq.semente_indice(s, i)) for i in (1, 2))
checa("numbered addresses are different", len({k0.address, k1.address, k2.address}) == 3)
checa("and always the same for the same seed", pq.ChavesV2(pq.semente_indice(s, 1)).address == k1.address)
try:
    pq.semente_indice(s, 0)
    checa("index 0 is not derived", False)
except ValueError:
    checa("index 0 is not derived", True)
ok, msg, _ = entra([transf(criador, k2.address, 10**6)])
checa("a numbered address receives like any other", ok and ch._state["balances"].get(k2.address, 0) > 0, msg)

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
