"""A block with repeated transactions is refused before anything is stored.

Repeating the last transactions of a block keeps its merkle root, and so its hash. Such a copy is never
valid (the same transaction cannot count twice), and it is refused by the stateless block check, so it
can never take the place of the real block, not even in the orphan store."""
import sys, os, json, hashlib, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sim_lib import *
from ledger import phases, pq
from ledger import producers as produtores, rules_v2 as regras_v2, state_v22 as estado_v22
from ledger import ledger as lm
from ledger.limits import _ORDEM_SECP256K1

P = phases.PHASES
for i, (mx, mn) in enumerate([(10**9, 0)]):
    P[0].update(range=1, pow_bits=2, cooldown_seconds=5, fee_bps=100, host_bonus_bps=100)
    P[0]["max_emitted"] = mx; P[0]["min_emitted"] = mn

ATIVA = 6
ch, lg, g = novo_ambiente(ativacao=10**9)
criador = CHAVES[g.txs[0]["dst"]]

A = pq.ChavesV2(hashlib.sha256(b"a").digest())
B = pq.ChavesV2(hashlib.sha256(b"b").digest())
C = pq.ChavesV2(hashlib.sha256(b"c").digest())


def baixo_s(sig):
    s = int.from_bytes(sig[32:], "big")
    return sig[:32] + (_ORDEM_SECP256K1 - s).to_bytes(32, "big") if s > _ORDEM_SECP256K1 // 2 else sig


def transf(w, dst, micro):
    n = ch._state["nonces"].get(w.address, 0)
    msg = f"{w.address}->{dst}:{micro}:{n}".encode()
    return {"type": "transfer", "src": w.address, "dst": dst, "amount": micro, "nonce": n,
            "pub": w.pub_hex(), "sig": baixo_s(w.sign(msg)).hex(), "msg": msg.hex()}


def mint2(k, base, registrado, host=None, resgate=False):
    nonce = random.randrange(2 ** 32)
    while True:
        seed = hashlib.sha256((base + k.address + json.dumps([1]) + str(nonce)).encode()).hexdigest()
        if int(seed, 16) < (1 << 254) and sorteio_do_seed(seed, P[0]) == 1:
            break
        nonce += 1
    c = {"type": "mint2", "dst": k.address, "amount": 1, "numbers": [1], "seed": seed, "nonce": str(nonce)}
    if host:
        c["host"] = host
    return regras_v2.montar_resgate(k, c) if resgate else regras_v2.montar(k, c, registrado)


def transfer2(k, dst, micro, registrado, resgate=False, nonce=None):
    n = ch._state["nonces"].get(k.address, 0) if nonce is None else nonce
    c = {"type": "transfer2", "src": k.address, "dst": dst, "amount": micro, "nonce": n}
    return regras_v2.montar_resgate(k, c) if resgate else regras_v2.montar(k, c, registrado)


def raiz_esperada(prev, h, ts, txs):
    st = ch._copy_state(ch._state)
    st["_height_sendo_processada"] = h
    blk = {"height": h, "txs": txs, "producer": None, "timestamp": ts}
    try:
        velhos = ch._abrir_estado(st, blk)
        for tx in txs:
            ch._apply_tx(st, tx, prev["hash"], ts)
        ch._registrar_produtor(st, blk)
        return estado_v22.fechar(st, velhos)
    except Exception:
        return "0" * 64


def bloco(txs, raiz=None, ts=None):
    prev = ch.tip()
    h = prev["height"] + 1
    ts = ts or prev["timestamp"] + 10
    v22 = produtores.v22(h)
    if v22 and raiz is None:
        raiz = raiz_esperada(prev, h, ts, txs)
    n = 0
    while True:
        b = Block(height=h, prev_hash=prev["hash"], difficulty=dif_da_altura(h), txs=list(txs), nonce=n,
                  timestamp=ts, state_root=raiz if v22 else None)
        if b.block_hash.startswith("0" * b.difficulty):
            return b.to_dict()
        n += 1


def entra(txs, **kw):
    raw = bloco(txs, **kw)
    ok, msg = ch.add_block_from_peer(raw)
    return ok, msg, raw



produtores.V22_A_PARTIR_DA_ALTURA = ATIVA
preencher_ate(ch, ATIVA - 1)
n0 = ch._state["nonces"].get(criador.address, 0)


def envio(i):
    msg = f"{criador.address}->{B.address}:2000:{n0 + i}".encode()
    return {"type": "transfer", "src": criador.address, "dst": B.address, "amount": 2000, "nonce": n0 + i,
            "pub": criador.pub_hex(), "sig": baixo_s(criador.sign(msg)).hex(), "msg": msg.hex()}


print("a copy of a block with its last transaction repeated")
txs = [envio(0), envio(1), envio(2)]
real = bloco(txs)
copia = dict(real)
copia["txs"] = txs + [txs[-1]]
bc = Block.from_dict(copia)
checa("the copy keeps the same merkle root and block hash", bc.block_hash == real["hash"])
checa("...but it does not verify", not bc.verify())
ok, msg = ch.add_block_from_peer(copia)
checa("the copy is refused before anything is stored", not ok and "merkle" in msg, msg)
ok, msg = ch.add_block_from_peer(real)
checa("the real block still goes in", ok, msg)

print("the copy is checked before the orphan store and the known blocks")
real2 = bloco([envio(3), envio(4), envio(5)])
txs3 = [envio(6), envio(7), envio(8)]
ok, msg = ch.add_block_from_peer(real2)
assert ok, msg
real3 = bloco(txs3)
copia3 = dict(real3)
copia3["txs"] = txs3 + [txs3[-1]]
ch.orphans.clear()
ok, msg = ch.add_block_from_peer(copia3)
checa("the copy is not kept as an orphan or anywhere else", not ok and real3["hash"] not in ch.orphans
      and real3["hash"] not in ch.blocks, msg)
ok, msg = ch.add_block_from_peer(real3)
checa("the real block goes in after the copy", ok, msg)

print()
print("RESULT: " + ("all OK" if not FALHAS else "FAILURES: " + ", ".join(FALHAS)))
sys.exit(1 if FALHAS else 0)
