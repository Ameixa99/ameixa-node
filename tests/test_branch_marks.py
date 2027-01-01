"""States kept at marks on every branch, and the budget of re-applied branch blocks.

A rival branch that never wins is built block by block. A block sent on top of a deep block of that branch
re-applies at most MARCO_INTERVALO blocks (from the nearest mark), and reaches the same state as the
branch rebuilt from the genesis block. Past the budget, a branch block that needs re-applying is refused
as "busy" (a benign refusal: no strike for the peer), and the best chain is never touched. Marks respect
their memory cap, keep the newest mark of each tip, and leave when their block leaves the node."""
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


print("a rival branch of 130 blocks that never wins")
K = 130
ramo = [cp]
for k in range(K):
    r = no_ramo(ramo[-1], [envio(k)])
    ok, m = ch.add_block_from_peer(r)
    assert ok, m
    ramo.append(r)
checa("the best chain is untouched", ch.tip()["hash"] == ponta0 and ch._state["balances"] == saldos0)
marcos = ch.__dict__.get("_estados_marco", {})
alturas = sorted(ch.blocks[h]["height"] for h in marcos)
checa("marks kept on the branch, every %d blocks" % chain_mod.MARCO_INTERVALO,
      alturas and all(a % chain_mod.MARCO_INTERVALO == 0 for a in alturas), alturas)

contagem = [0]
_orig = ch._aplicar_sobre


def contando(est, raw, **kw):
    contagem[0] += 1
    return _orig(est, raw, **kw)


ch._aplicar_sobre = contando
pai = ramo[-8]                          # far from the tip and from the 4 recent states
w = Wallet.generate()
ruim = Block(height=pai["height"] + 1, prev_hash=pai["hash"], difficulty=dif_da_altura(pai["height"] + 1),
             txs=[transf(w, B.address, 10 ** 6)], nonce=0, timestamp=pai["timestamp"] + 11, state_root="0" * 64)
ruim.mine()
ok, msg = ch.add_block_from_peer(ruim.to_dict())
checa("an invalid block on a deep branch block is refused", not ok and msg != chain_mod.MSG_BLOCO_OCUPADO, msg)
checa("...re-applying at most %d blocks (from the nearest mark)" % chain_mod.MARCO_INTERVALO,
      0 < contagem[0] <= chain_mod.MARCO_INTERVALO + 1, contagem[0])
ch._aplicar_sobre = _orig

print("the state reached from a mark is the state rebuilt from the genesis block")
alvo = ramo[-8]
ch.__dict__["_estados_rec"].clear()
guarda = ch._state_tip_hash
ch._state_tip_hash = None
try:
    via_marco = ch._validar_bloco_no_ramo(ramo[-7], Block.from_dict(ramo[-7]), alvo["hash"])
finally:
    ch._state_tip_hash = guarda
inteiro = ch._build_state_from_chain(ch._reconstruct_branch(ramo[-7]["hash"]), enforce_genesis_pin=True)


def limpo(s):
    d = {k: v for k, v in s.items() if not k.startswith("_")}
    d["muhash"] = s["muhash"].digest() if s.get("muhash") is not None else None
    return d


checa("same state", limpo(via_marco) == limpo(inteiro))

print("the budget of re-applied branch blocks")
ch.__dict__["_estados_marco"].clear()
ch._marcos_bytes = 0
ch.__dict__["_estados_rec"].clear()
ch._orc_reaplicar = [5.0, __import__("time").time()]
_por_s = chain_mod.REAPLICAR_POR_S
chain_mod.REAPLICAR_POR_S = 0.0
ok, msg = ch.add_block_from_peer(ruim.to_dict())
checa("past the budget a branch block that needs many re-applied blocks is refused as busy",
      not ok and msg == chain_mod.MSG_BLOCO_OCUPADO, msg)
checa("...a benign refusal: no strike for the peer that sent it", not node_mod._rejeicao_maliciosa(msg))
ok, m, _r = entra([mint2(C, ch.tip()["hash"], True)])
checa("...and a block on the best tip still goes in", ok, m)
chain_mod.REAPLICAR_POR_S = _por_s
ch.__dict__.pop("_orc_reaplicar", None)

print("memory cap, newest mark of each tip, marks leave with their block")
_orc, _res = chain_mod.MARCOS_ORCAMENTO_BYTES, chain_mod.MARCOS_RESERVA_PONTAS_BYTES
um = ch._tamanho_estado(ch._state)
chain_mod.MARCOS_ORCAMENTO_BYTES = int(um * 2.5)
chain_mod.MARCOS_RESERVA_PONTAS_BYTES = int(um * 1.2)
for r in ramo[1:]:
    if r["height"] % chain_mod.MARCO_INTERVALO == 0:
        ch._guardar_marco(r["hash"], ch._state)
m = ch.__dict__["_estados_marco"]
checa("the cap is kept", ch._marcos_bytes <= chain_mod.MARCOS_ORCAMENTO_BYTES and ch._marcos_bytes == sum(v[1] for v in m.values()))
ultimo = max((r for r in ramo if r["hash"] in ch.blocks and r["height"] % chain_mod.MARCO_INTERVALO == 0
              and r["height"] >= chain_mod.MARCO_INTERVALO), key=lambda r: r["height"])
checa("the newest mark on the branch tip's path is kept", ultimo["hash"] in m)
chain_mod.MARCOS_ORCAMENTO_BYTES, chain_mod.MARCOS_RESERVA_PONTAS_BYTES = _orc, _res
h = next(iter(m))
folha_antes = len(m)
ch._esquecer_marco(h)
checa("a mark leaves when its block leaves the node", h not in m and len(m) == folha_antes - 1
      and ch._marcos_bytes == sum(v[1] for v in m.values()))

print()
print("RESULT: " + ("all OK" if not FALHAS else "FAILURES: " + ", ".join(FALHAS)))
sys.exit(1 if FALHAS else 0)
