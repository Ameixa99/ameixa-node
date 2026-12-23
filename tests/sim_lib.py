"""Shared helpers for the tests. They build synthetic chains inside a temporary copy of the node
(see run.py), never in your node folder."""
import sys, os, json, time, hashlib, random
if not os.environ.get("AMEIXA_TEST_COPY"):
    sys.exit("Run the tests with: python tests/run.py")
sys.path.insert(0, ".")
from wallet.wallet import Wallet
from ledger import producers as produtores
import protocol as _protocol
# the tests build synthetic chains: the checkpoints of the real network do not apply to them
_protocol.CHECKPOINTS.clear()
from ledger.block import Block
from ledger import chain as chain_mod
from ledger.chain import Blockchain
from ledger.ledger import Ledger
from ledger.phases import PHASES, sorteio_do_seed, MICRO_PER_COIN

# A cheap hash in the tests only (the real memory-hard hash takes ~3 ms per try). The chain and the
# test miner use the same function, so the rule exercised is the same; only the cost changes.
chain_mod.memory_hard_hexdigest = lambda b: hashlib.sha256(b).hexdigest()

# keys of the test producers (to sign blocks)
CHAVES = {}
_gen_original = Wallet.generate


def _gen_registrando():
    w = _gen_original()
    CHAVES[w.address] = w
    return w


Wallet.generate = staticmethod(_gen_registrando)

PH1 = PHASES[0]
T0 = int(time.time()) - 200000
random.seed(7)
FALHAS = []


def checa(nome, cond, detalhe=""):
    print(("  ok    " if cond else "  FAIL  ") + nome + (f"  [{detalhe}]" if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


def forge_mint(w, prev_hash, host=None, bits=None, recycled=False, ref=None):
    pre = prev_hash + w.address
    nonce = random.randrange(2 ** 32)
    nj = json.dumps([1], sort_keys=True)
    alvo = 1 << (256 - (bits if bits else PH1["pow_bits"]))
    while True:
        seed = hashlib.sha256((pre + nj + str(nonce)).encode()).hexdigest()
        if int(seed, 16) < alvo and sorteio_do_seed(seed, PH1) == 1:
            break
        nonce += 1
    host_no_msg = host if host else ""
    msg = (f"mint:{w.address}:{seed}:{nonce}:{host_no_msg}:{1 if recycled else 0}"
           + (f":ref:{ref}" if ref is not None else "")).encode()
    tx = {"type": "mint", "dst": w.address, "amount": 1, "numbers": [1], "seed": seed,
          "nonce": str(nonce), "pub": w.pub_hex(), "sig": w.sign(msg).hex(), "msg": msg.hex()}
    if ref is not None:
        tx["ref"] = ref
    if host:
        tx["host"] = host
    if recycled:
        tx["recycled"] = True
    return tx


def novo_ambiente(ativacao=3, janela=30 * 24 * 3600):
    produtores.PRODUTOR_OBRIGATORIO_A_PARTIR_DA_ALTURA = ativacao
    produtores.JANELA_ELEGIBILIDADE_SEGUNDOS = janela
    criador = Wallet.generate()
    g = Block(height=0, prev_hash="0" * 64, difficulty=0,
              txs=[{"type": "genesis", "dst": criador.address, "amount": 1000, "timestamp": T0}], timestamp=T0)
    with open("ledger/blocks.jsonl", "w") as f:
        f.write(json.dumps(g.to_dict()) + "\n")
    if os.path.exists("ledger/state.json"):
        os.remove("ledger/state.json")
    ch = Blockchain(enforce_genesis_pin=False)
    lg = Ledger()
    return ch, lg, g


def dif_da_altura(h):
    return 0 if h == 0 else (1 if h < 50 else 2 if h < 200 else 3 if h < 500 else 4)


def minerar(h, prev, ts, txs=(), producer=None, difficulty=None, perder_para=None, ganhar_de=None, assinante=None):
    """Builds a block. perder_para: only returns a block whose hash is GREATER than that one (by trying
    timestamps). ganhar_de: only returns one with a SMALLER hash."""
    if difficulty is None:
        difficulty = dif_da_altura(h)
    from ledger.block import merkle_root_from_txs
    quem = assinante or CHAVES.get(producer)
    delta = 0
    while True:
        n = 0
        pub = quem.pub_hex() if (producer is not None and quem is not None) else None
        while True:
            b = Block(height=h, prev_hash=prev, difficulty=difficulty, txs=list(txs), nonce=n,
                      timestamp=ts + delta, producer=producer, producer_pub=pub)
            if b.block_hash.startswith("0" * difficulty):
                break
            n += 1
        if pub is not None:
            # the signature covers the final hash (nonce included) and is not part of it
            b.producer_sig = quem.sign(produtores.mensagem_assinatura({"hash": b.block_hash})).hex()
        if perder_para is not None and not (b.block_hash > perder_para):
            delta += 1
            continue
        if ganhar_de is not None and not (b.block_hash < ganhar_de):
            delta += 1
            continue
        return b


def preencher_ate(ch, altura, ts_base=None):
    """Empty blocks (no producer) up to the given height."""
    prev = ch.tip()
    ts = prev["timestamp"]
    while prev["height"] < altura:
        ts += 10
        b = minerar(prev["height"] + 1, prev["hash"], ts, [], producer=None)
        ok, msg = ch.add_block_from_peer(b.to_dict())
        assert ok, msg
        prev = b.to_dict()
    return prev


