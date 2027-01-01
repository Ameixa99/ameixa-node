"""A long branch after a restart is never refused as "busy" forever.

A rival branch whose re-application costs more than the whole budget (transactions plus blocks) is built,
then the node "restarts": kept states and marks are gone and the budget is full. A block sent on top of
that branch must be checked (re-applying from the fixed state), not refused as busy, because a cost above
the budget is charged as the budget itself. Marks also come back when the node rebuilds its state."""
import os
import sys
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_v22_chain.py")).read()
exec(_s[:_s.index('produtores.V22_A_PARTIR_DA_ALTURA = ATIVA')])
import protocol
from ledger import chain as chain_mod
from ledger import state_v22 as estado_v22
from ledger.block import Block
from p2p import node as node_mod

produtores.V22_A_PARTIR_DA_ALTURA = ATIVA
preencher_ate(ch, ATIVA - 1)
ok1 = entra([transf(criador, A.address, 9 * 10 ** 6)])[0]
base = ch.get_best_chain()
cp = base[-1]
protocol.CHECKPOINTS.clear()
protocol.CHECKPOINTS[cp["height"]] = cp["hash"]
protocol.GENESIS_HASH = base[0]["hash"]
ch._build_state_from_chain(base, enforce_genesis_pin=True)
checa("chain with a checkpoint and its state kept", ok1 and ch._estado_fixo[0] == cp["hash"])
for i in range(3):
    ok, m, _r = entra([mint2(C, ch.tip()["hash"], i > 0)])
    assert ok, m
ponta0, saldos0 = ch.tip()["hash"], dict(ch._state["balances"])
n0 = ch._state["nonces"].get(criador.address, 0)


def envio(i):
    msg = f"{criador.address}->{B.address}:2000:{n0 + i}".encode()
    return {"type": "transfer", "src": criador.address, "dst": B.address, "amount": 2000, "nonce": n0 + i,
            "pub": criador.pub_hex(), "sig": baixo_s(criador.sign(msg)).hex(), "msg": msg.hex()}


def no_ramo(prev, txs):
    st = ch._copy_state(ch._estado_em(prev["hash"]))
    hh, ts = prev["height"] + 1, prev["timestamp"] + 10
    st["_height_sendo_processada"] = hh
    blk = {"height": hh, "txs": txs, "producer": None, "timestamp": ts}
    v = ch._abrir_estado(st, blk)
    for tx in txs:
        ch._apply_tx(st, tx, prev["hash"], ts)
    ch._registrar_produtor(st, blk)
    b = Block(height=hh, prev_hash=prev["hash"], difficulty=dif_da_altura(hh), txs=txs, nonce=0, timestamp=ts,
              state_root=estado_v22.fechar(st, v))
    b.mine()
    return b.to_dict()



print("a rival branch whose re-application costs more than the whole budget")
POR_BLOCO = 90
ramo = [cp]
k = 0
while sum(len(b.get("txs") or ()) + 1 for b in ramo[1:]) <= chain_mod.REAPLICAR_RAJADA + 200:
    r = no_ramo(ramo[-1], [envio(k + j) for j in range(POR_BLOCO)])
    k += POR_BLOCO
    ok, m = ch.add_block_from_peer(r)
    assert ok, m
    ramo.append(r)
custo = sum(len(b.get("txs") or ()) + 1 for b in ramo[1:])
checa("branch cost above the budget", custo > chain_mod.REAPLICAR_RAJADA, custo)
checa("the best chain is untouched", ch.tip()["hash"] == ponta0 and ch._state["balances"] == saldos0)

nxt = no_ramo(ramo[-1], [envio(k)])
print("the node restarts: no kept states, no marks, full budget")
ch.__dict__.pop("_orc_reaplicar", None)
ch.__dict__["_estados_rec"].clear()
ch.__dict__["_estados_marco"].clear()
ch._marcos_bytes = 0
ok, msg = ch.add_block_from_peer(nxt)
checa("the next block of that branch is checked and accepted, not refused as busy", ok, msg)
depois = no_ramo(nxt, [envio(k + 1)])
ok, msg = ch.add_block_from_peer(depois)
checa("...and the block after it too", ok, msg)
checa("the best chain is still untouched", ch.tip()["hash"] == ponta0)

print("marks come back when the node rebuilds its state")
ch.__dict__["_estados_marco"].clear()
ch._marcos_bytes = 0
guarda = ch._estado_fixo
ch._estado_fixo = None
try:
    ch._build_state_from_chain(ch._reconstruct_branch(nxt["hash"]), enforce_genesis_pin=True)
finally:
    ch._estado_fixo = guarda
m = ch.__dict__.get("_estados_marco", {})
alturas = sorted(ch.blocks[h]["height"] for h in m)
checa("a mark at each mark height of the rebuilt chain", alturas and all(a % chain_mod.MARCO_INTERVALO == 0 for a in alturas), alturas)

print()
print("RESULT: " + ("all OK" if not FALHAS else "FAILURES: " + ", ".join(FALHAS)))
sys.exit(1 if FALHAS else 0)
