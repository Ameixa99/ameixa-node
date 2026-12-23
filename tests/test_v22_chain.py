"""v22 inside the chain: transfer2/mint2 in blocks, key registration, rescue, witness_root/state_root
in the header, the switches, both block paths (peer block and locally built block), replay, Ledger
and a reopened Blockchain agreeing, and the incremental state commitment matching one built from
scratch."""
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
print("before activation")
prev = preencher_ate(ch, 2)
ok, msg, _ = entra([mint2(A, prev["hash"], False)])
checa("AMEIXA1 transaction refused before activation", not ok, msg)
_st = ch._copy_state(ch._state); _st["_height_sendo_processada"] = ch.tip()["height"] + 1
try:
    ch._apply_tx(_st, mint2(A, ch.tip()["hash"], False), ch.tip()["hash"], ch.tip()["timestamp"] + 10)
    checa("the consensus rule itself refuses AMEIXA1 transactions before activation", False)
except RuntimeError as e:
    checa("the consensus rule itself refuses AMEIXA1 transactions before activation", "activation height" in str(e), e)
raw = bloco([transf(criador, A.address, 10**6)])
raw2 = dict(raw); raw2["state_root"] = "ab" * 32
checa("old block with state_root refused", not ch.add_block_from_peer(raw2)[0])
ok, msg, _ = entra([transf(criador, A.address, 5 * 10**6)])
checa("before activation: AMEIXA1 addresses do not exist for the network yet", not ok, msg)
checa("old header without the new fields", "state_root" not in ch.tip() and "witness_root" not in ch.tip())
preencher_ate(ch, ATIVA - 1)

print("at activation")
t = ch.tip()
ok, msg, _ = entra([mint2(A, t["hash"], False)], raiz="cd" * 32)
checa("wrong state_root refuses the block", not ok and "state_root" in msg, msg)
ok, msg, raw = entra([mint2(A, t["hash"], False)])

checa("first AMEIXA1 win is accepted and registers the keys", ok and A.address in ch._state["chaves_v2"], msg)
ok, msg, raw0 = entra([transf(criador, A.address, 5 * 10**6)])
checa("old transfer to an AMEIXA1 address accepted", ok, msg)
checa("v22 block carries witness_root and state_root", len(raw.get("witness_root", "")) == 64 and len(raw.get("state_root", "")) == 64)
checa("merkle root of a v22 block uses the txid without signatures", raw["merkle_root"] == regras_v2.merkle_root(raw["txs"]))
sem = dict(raw); del sem["witness_root"]
try:
    Block.from_dict(sem); checa("v22 block without witness_root refused", False)
except ValueError:
    checa("v22 block without witness_root refused", True)
errado = dict(raw); errado["witness_root"] = "ab" * 32
try:
    checa("wrong witness_root refused", not Block.from_dict(errado).verify(checar_futuro=False))
except ValueError:
    checa("wrong witness_root refused", True)
# a block whose header (and hash) is consistent but whose witness_root does not match its signatures
t = ch.tip()
mal = Block(height=t["height"] + 1, prev_hash=t["hash"], difficulty=dif_da_altura(t["height"] + 1),
            txs=[transf(criador, A.address, 10**6)], timestamp=t["timestamp"] + 10,
            witness_root="ab" * 32, state_root=raiz_esperada(t, t["height"] + 1, t["timestamp"] + 10, [transf(criador, A.address, 10**6)]))
while not mal.block_hash.startswith("0" * mal.difficulty):
    mal.nonce += 1
    mal.block_hash = mal.compute_hash()
ok_mal, msg_mal = ch.add_block_from_peer(mal.to_dict())
checa("block with a consistent hash but a witness_root that does not match its signatures: refused", not ok_mal, msg_mal)
saldo_A = ch._state["balances"][A.address]
checa("balance of A = 1 win + 5 coins minus the 1% fee", saldo_A == MICRO_PER_COIN + 5 * MICRO_PER_COIN * 99 // 100, saldo_A)

t = ch.tip()
ok, msg, _ = entra([mint2(A, t["hash"], False)], ts=t["timestamp"] + 10)
checa("keys sent again: refused", not ok, msg)
ok, msg, _ = entra([transfer2(B, A.address, 10, False)])
checa("account without balance and without registered keys: refused", not ok, msg)
ok, msg, _ = entra([transfer2(A, B.address, 2 * 10**6, True)])
checa("transfer2 (daily, keys already registered) accepted", ok, msg)
ok, msg, _ = entra([transfer2(B, C.address, 10**5, True)])
checa("first spend of B without keys: refused", not ok, msg)
ok, msg, _ = entra([transfer2(B, C.address, 10**5, False)])
checa("first spend of B with keys accepted", ok and B.address in ch._state["chaves_v2"], msg)
ok, msg, _ = entra([transfer2(A, C.address, 10**5, True, resgate=True)])
checa("rescue (SLH-DSA) accepted", ok, msg)
ok, msg, _ = entra([transf(criador, B.address, 10**6)])
checa("old transfer to AMEIXA1 after activation accepted", ok, msg)
outro = Wallet.generate()
ok, msg, _ = entra([transf(criador, outro.address, 10**6)])
checa("old to old still accepted (switch off)", ok, msg)

print("block built by the node itself")
txs = [transfer2(A, C.address, 3 * 10**5, True)]
blk, rej = ch.add_block(txs)
checa("add_block builds a valid v22 block", blk is not None and not rej and blk.state_root is not None, rej)

print("switches")
produtores.LEGADO_SO_PARA_V2_A_PARTIR_DA_ALTURA = ch.tip()["height"] + 1
ok, msg, _ = entra([transf(criador, outro.address, 10**6)])
checa("old to old refused", not ok, msg)
ok, msg, _ = entra([transf(criador, C.address, 10**6)])
checa("old to AMEIXA1 still accepted (nothing is frozen)", ok, msg)
produtores.SO_V2_RECEBE_VITORIA_A_PARTIR_DA_ALTURA = ch.tip()["height"] + 1
ok, msg, _ = entra([forge_mint(outro, ch.tip()["hash"], bits=2)])
checa("win to an old address refused", not ok, msg)
produtores.ML_DSA_DESLIGADO_A_PARTIR_DA_ALTURA = ch.tip()["height"] + 1
ok, msg, _ = entra([transfer2(B, A.address, 10**5, True)])
checa("daily signature refused with ML-DSA off", not ok, msg)
ok, msg, _ = entra([transfer2(B, A.address, 10**5, True, resgate=True)])
checa("rescue still accepted", ok, msg)
t = ch.tip()
ok, msg, _ = entra([mint2(A, t["hash"], True)], ts=t["timestamp"] + 10)
checa("win by daily signatures refused with ML-DSA off", not ok, msg)
emitido = ch._state["total_emitted"]
ok, msg, _ = entra([mint2(A, t["hash"], True, resgate=True)], ts=t["timestamp"] + 10)
checa("with both switches on, a win by the rescue key is accepted (issuance does not stop)",
      ok and ch._state["total_emitted"] == emitido + 1, msg)

print("agreement")
cad = ch.get_best_chain()
rep = ch._build_state_from_chain(cad, enforce_genesis_pin=False)
st = ch._state
checa("replay = incremental state (balances, nonces, keys)",
      rep["balances"] == st["balances"] and rep["nonces"] == st["nonces"] and rep["chaves_v2"] == st["chaves_v2"])
checa("incremental MuHash = MuHash from scratch", st["muhash"].digest() == estado_v22.do_zero(st).digest())
lg._rebuild_from_chain()
lg2 = lm.Ledger()
for nome, o in (("incremental Ledger", lg), ("new Ledger", lg2)):
    checa(f"{nome} = Blockchain",
          {k: v for k, v in o.balances.items() if v} == {k: v for k, v in st["balances"].items() if v}
          and {k: v for k, v in o.nonces.items() if v} == {k: v for k, v in st["nonces"].items() if v}
          and o.chaves_v2 == st["chaves_v2"] and o.total_mined == st["total_mined"])
ch3 = Blockchain(enforce_genesis_pin=False)
checa("Blockchain reopened from disk: same tip and same state root",
      ch3.tip()["hash"] == ch.tip()["hash"] and ch3._state["muhash"].digest() == st["muhash"].digest())
tx2 = [tx for b in cad for tx in b.get("txs", []) if regras_v2.eh_v2(tx)][0]
checa("address history uses the txid without signatures", lg.get_tx_height(regras_v2.txid(tx2)) is not None)
soma = sum(st["balances"].values()) + st["fee_pool_micro"] + st["recycled_available"] * MICRO_PER_COIN
checa("no coin created or lost", soma == st["total_emitted"] * MICRO_PER_COIN)

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
