"""Re-applying a block that is already in the tree does not check its signatures (nor recompute the seed of its
wins) again, whatever the signature memory holds: its hash covers them and they were checked when it entered. Every
other rule, and everything about the block that is arriving, is still checked."""
import os
import sys
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_v22_chain.py")).read()
exec(_s[:_s.index('print("RESULT')] if 'print("RESULT' in _s else _s[:_s.index('sys.exit(')])
from ledger import chain as chain_mod
from ledger import pq, rules_v2 as regras_v2


def limpo(s):
    d = {k: v for k, v in s.items() if not k.startswith("_")}
    d["muhash"] = s["muhash"].digest() if s.get("muhash") is not None else None
    return d


print("-- blocks of the tree")
cad = ch.get_best_chain()
tipos = {t["type"] for b in cad[1:] for t in b.get("txs", [])}
checa("the chain has legacy and v2 transactions and wins", {"transfer", "transfer2", "mint2"} <= tipos, tipos)
conta = [0]
orig = (chain_mod._ecdsa_legado_ok, pq.verify_daily, pq.verify_rescue, chain_mod.memory_hard_hexdigest)


def espia(f):
    def g(*a, **k):
        conta[0] += 1
        return f(*a, **k)
    return g


chain_mod._ecdsa_legado_ok, pq.verify_daily, pq.verify_rescue, chain_mod.memory_hard_hexdigest = map(espia, orig)
completo = ch._build_state_from_chain(cad)
n_total = conta[0]
checa("the full rebuild checks them all", n_total > 10, n_total)
e1 = ch._build_state_from_chain(cad[:2])
conta[0] = 0
for b in cad[2:]:
    e1 = ch._aplicar_sobre(e1, b, da_arvore=True)
checa("re-applied without checking any signature again", conta[0] == 0, conta[0])
checa("and the state is exactly the same", limpo(e1) == limpo(completo))
checa("the mark does not stay in the state", "_ja_conferido" not in e1)

print("-- the block that arrives is checked in full")
ch.__dict__.setdefault("_estados_rec", {}).clear()
ch._lembrar_estado(cad[2]["hash"], ch._build_state_from_chain(cad[:3]))
pai = cad[-4]
h = pai["height"] + 1
n_certo = ch._build_state_from_chain(cad[:h])["nonces"].get(criador.address, 0)
m = f"{criador.address}->{A.address}:5000:{n_certo}".encode()
falsa = {"type": "transfer", "src": criador.address, "dst": A.address, "amount": 5000, "nonce": n_certo,
         "pub": criador.pub_hex(), "sig": baixo_s(Wallet.generate().sign(m)).hex(), "msg": m.hex()}
b = Block(height=h, prev_hash=pai["hash"], difficulty=dif_da_altura(h), txs=[falsa], nonce=0, timestamp=pai["timestamp"] + 5,
          state_root="0" * 64)
b.mine()
conta[0] = 0
ok, msg = ch.add_block_from_peer(b.to_dict())
checa("a forged signature is refused, for that reason", not ok and "signature" in msg, msg)
checa("only its own signature was checked", conta[0] == 1, conta[0])

print("-- other rules still hold for a re-applied block")
ruim = dict(next(x for x in cad[ATIVA:] if x.get("txs")))
ruim["state_root"] = "0" * 64
try:
    ch._aplicar_sobre(ch._build_state_from_chain(cad[:ruim["height"]]), ruim, da_arvore=True)
    checa("wrong state_root refused", False)
except RuntimeError as e:
    checa("wrong state_root refused", "state_root" in str(e), e)

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
