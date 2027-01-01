"""A block whose parent is not the tip is validated from the nearest kept state among its ancestors (the
recent states or the state at the checkpoint), re-applying only the blocks above it. The state reached that
way must be exactly the state of the chain rebuilt from the genesis block, and no rebuild from the genesis
block may happen while such a state is at hand."""
import os
import sys
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_v22_chain.py")).read()
exec(_s[:_s.index('produtores.V22_A_PARTIR_DA_ALTURA = ATIVA')])
import protocol
from ledger import chain as chain_mod
from ledger import template as molde


def limpo(s):
    d = {k: v for k, v in s.items() if not k.startswith("_")}
    d["muhash"] = s["muhash"].digest() if s.get("muhash") is not None else None
    return d


print("a chain with a checkpoint below the tip")
preencher_ate(ch, 16)
cad = ch.get_best_chain()
checa("chain of 17 blocks", len(cad) == 17)
CP = 6
# the synthetic chain of the tests stands in for the official one: its genesis block and one checkpoint
protocol.CHECKPOINTS.clear()
protocol.CHECKPOINTS[CP] = cad[CP]["hash"]
protocol.GENESIS_HASH = cad[0]["hash"]
ch._build_state_from_chain(cad, enforce_genesis_pin=True)
checa("the state at the checkpoint is kept", getattr(ch, "_estado_fixo", (None,))[0] == cad[CP]["hash"])

refeitas = [0]
_construir = ch._build_state_from_chain


def contando(*a, **kw):
    refeitas[0] += 1
    return _construir(*a, **kw)


def pelo_atalho(h):
    """Validates block h with no recent state at hand (as for a rival block far from the tip)."""
    ch.__dict__.setdefault("_estados_rec", {}).clear()
    guarda = ch._state_tip_hash
    ch._state_tip_hash = None
    ch._build_state_from_chain = contando
    try:
        return ch._validar_bloco_no_ramo(cad[h], Block.from_dict(cad[h]), cad[h]["prev_hash"])
    finally:
        ch._state_tip_hash = guarda
        del ch._build_state_from_chain


print("from the checkpoint state")
iguais = True
for h in range(CP + 1, len(cad)):
    x = pelo_atalho(h)
    y = _construir(cad[:h + 1])
    if limpo(x) != limpo(y):
        iguais = False
        print("    differs at height", h, sorted(k for k in limpo(x) if limpo(x)[k] != limpo(y).get(k)))
checa("every height: the same state as the chain rebuilt from the genesis block", iguais)
checa("and no rebuild from the genesis block", refeitas[0] == 0, refeitas[0])

print("from a recent state")
ch.__dict__.pop("_orc_reaplicar", None)   # a fresh re-apply budget for each part
ch.__dict__.setdefault("_estados_rec", {}).clear()
ch._lembrar_estado(cad[12]["hash"], _construir(cad[:13]))
guarda = ch._state_tip_hash
ch._state_tip_hash = None
ch._build_state_from_chain = contando
try:
    x = ch._validar_bloco_no_ramo(cad[16], Block.from_dict(cad[16]), cad[16]["prev_hash"])
finally:
    ch._state_tip_hash = guarda
    del ch._build_state_from_chain
checa("starts from the nearest kept state and matches", limpo(x) == limpo(_construir(cad)) and refeitas[0] == 0)

print("with no kept state at all it still rebuilds from the genesis block")
ch.__dict__.pop("_orc_reaplicar", None)   # a fresh re-apply budget for each part
fixo = ch.__dict__.pop("_estado_fixo")
x = pelo_atalho(10)
checa("same state, by the old path", limpo(x) == limpo(_construir(cad[:11])) and refeitas[0] == 1, refeitas[0])
ch._estado_fixo = fixo

print("a block that breaks the rules is still refused on the short path")
ruim = dict(cad[12])
ruim["txs"] = [transf(criador, A.address, 10 ** 18)]     # far more than the balance
try:
    ch.__dict__.setdefault("_estados_rec", {}).clear()
    guarda = ch._state_tip_hash
    ch._state_tip_hash = None
    ch._validar_bloco_no_ramo(ruim, Block.from_dict(ruim), ruim["prev_hash"])
    recusado = False
except Exception:
    recusado = True
finally:
    ch._state_tip_hash = guarda
checa("refused", recusado)

print("seeds remembered per block")
iguais = all(ch._sementes_do_bloco(b) == tuple(molde.sementes(b)) for b in cad)
checa("the remembered seeds are the seeds of the block", iguais)
_teto = chain_mod.MAX_SEMENTES_MEMO
chain_mod.MAX_SEMENTES_MEMO = 3
ch._sementes_memo.clear()
for b in cad:
    ch._sementes_do_bloco(b)
checa("the memory never passes its cap", len(ch._sementes_memo) <= 3)
chain_mod.MAX_SEMENTES_MEMO = _teto

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
