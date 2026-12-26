"""Block template and weight by expected work, with the rule ON.

A win from another producer or a sibling block pays and does not weigh; changed ordinary transactions
remove the weight; a win on an older template pays and does not weigh; tie-break by lowest seed (the
header nonce does not change the winner); the same weight in replay, on disk and in Python/JavaScript; an
old node stops at the activation; many branches with copied wins; order inside the block; the two
eras; convergence; template signature; a wrong weight_unit is refused."""
import sys, os, json, hashlib, random, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sim_lib import *
from ledger import phases, pq
from ledger import producers as produtores, rules_v2 as regras_v2, state_v22 as estado_v22
from ledger import template as molde
from ledger.limits import _ORDEM_SECP256K1

P = phases.PHASES
P[0].update(range=4, pow_bits=2, cooldown_seconds=0, fee_bps=100, host_bonus_bps=100)
P[0]["max_emitted"] = 10 ** 9

V22, H = 6, 14
ch, lg, g = novo_ambiente(ativacao=3)
criador = CHAVES[g.txs[0]["dst"]]
P1, P2 = Wallet.generate(), Wallet.generate()
produtores.V22_A_PARTIR_DA_ALTURA = V22
produtores.MOLDE_A_PARTIR_DA_ALTURA = H
produtores.JANELA_REF_A_PARTIR_DA_ALTURA = V22
_prox = [0]


def chave():
    _prox[0] += 1
    return pq.ChavesV2(hashlib.sha256(b"k%d" % _prox[0]).digest())


def baixo_s(sig):
    s = int.from_bytes(sig[32:], "big")
    return sig[:32] + (_ORDEM_SECP256K1 - s).to_bytes(32, "big") if s > _ORDEM_SECP256K1 // 2 else sig


def estado_ate(h):
    return ch._build_state_from_chain(ch._reconstruct_branch(h), enforce_genesis_pin=False)


_nonce_criador = {}
_DESTINOS = [Wallet.generate() for _ in range(7)]


def transf(parent, off=0, micro=1000):
    st = estado_ate(parent)
    n = st["nonces"].get(criador.address, 0) + off
    dst = _DESTINOS[n % len(_DESTINOS)].address
    msg = f"{criador.address}->{dst}:{micro}:{n}".encode()
    return {"type": "transfer", "src": criador.address, "dst": dst, "amount": micro, "nonce": n,
            "pub": criador.pub_hex(), "sig": baixo_s(criador.sign(msg)).hex(), "msg": msg.hex()}


def bits_para(parent, ts=None):
    st = estado_ate(parent)
    par = ch.blocks[parent]
    f = phases.get_phase_for_mined(st["total_mined"])
    return ch._bits_exigidos(st, f, par["height"] + 1, ts or par["timestamp"] + 10)


def campos(parent, prod, comuns_):
    par = ch.blocks[parent]
    return {"ref": parent, "template_height": par["height"] + 1, "template_producer": prod.address,
            "commons_root": molde.raiz_comuns(comuns_)}


def vitoria(m, bits, k=None, numero=1):
    k = k or chave()
    id_hex = molde.molde_id_hex(m)
    nonce = random.randrange(2 ** 31)
    while True:
        seed = hashlib.sha256(molde.entrada_semente(id_hex, k.address, [numero], nonce).encode()).hexdigest()
        if int(seed, 16) < (1 << (256 - bits)) and phases.sorteio_do_seed(seed, P[0]) == numero:
            break
        nonce += 1
    c = {"type": "mint2", "dst": k.address, "amount": 1, "numbers": [numero], "seed": seed, "nonce": str(nonce)}
    c.update(m)
    return regras_v2.montar(k, c, False)


def vitoria_antiga(parent, bits, k=None):
    """Win by the previous rule (before the activation): seed over the parent."""
    k = k or chave()
    nonce = random.randrange(2 ** 31)
    while True:
        seed = hashlib.sha256((parent + k.address + json.dumps([1]) + str(nonce)).encode()).hexdigest()
        if int(seed, 16) < (1 << (256 - bits)) and phases.sorteio_do_seed(seed, P[0]) == 1:
            break
        nonce += 1
    c = {"type": "mint2", "dst": k.address, "amount": 1, "numbers": [1], "seed": seed, "nonce": str(nonce)}
    return regras_v2.montar(k, c, False)


def montar(parent, prod, txs, ts=None, ordenar=True, w=None, nonce_ini=0):
    par = ch.blocks[parent]
    h = par["height"] + 1
    ts = ts or par["timestamp"] + 10
    st = estado_ate(parent)
    txs = list(txs)
    if ordenar and produtores.molde(h):
        cab = {"prev_hash": parent, "height": h, "producer": prod.address}
        com = molde.comuns(txs)
        raiz = molde.raiz_comuns(com)
        txs = com + sorted((t for t in txs if molde.eh_vitoria(t)), key=lambda t: molde.chave_ordem(t, cab, raiz))
    W = None
    if produtores.molde(h):
        W = ch._unidade_do_bloco(st, h, ts) if w is None else w
    st2 = ch._copy_state(st)
    st2["_height_sendo_processada"] = h
    blk = {"height": h, "prev_hash": parent, "txs": txs, "producer": prod.address, "timestamp": ts, "weight_unit": W}
    raiz_st = None
    if produtores.v22(h):
        try:
            velhos = ch._abrir_estado(st2, blk)
            for tx in txs:
                ch._apply_tx(st2, tx, parent, ts)
            ch._registrar_produtor(st2, blk)
            raiz_st = estado_v22.fechar(st2, velhos)
        except Exception:
            raiz_st = "0" * 64
    n = nonce_ini
    while True:
        b = Block(height=h, prev_hash=parent, difficulty=dif_da_altura(h), txs=txs, nonce=n, timestamp=ts,
                  producer=prod.address, producer_pub=prod.pub_hex(), state_root=raiz_st, peso_unidade=W)
        if b.block_hash.startswith("0" * b.difficulty):
            break
        n += 1
    b.producer_sig = prod.sign(produtores.mensagem_assinatura({"hash": b.block_hash})).hex()
    return b.to_dict()


def consistente(ch, lg):
    """Ledger and Blockchain must agree, and the incremental state must equal a full replay."""
    lg._rebuild_from_chain()
    replay = ch._build_state_from_chain(ch.get_best_chain(), enforce_genesis_pin=False)
    ok_cache = replay["balances"] == ch._state["balances"] and replay["prod_last"] == ch._state["prod_last"]
    ok_ledger = {k: v for k, v in lg.balances.items() if v} == {k: v for k, v in ch._state["balances"].items() if v}
    ok_prod = lg.prod_last == ch._state["prod_last"]
    return ok_cache, ok_ledger, ok_prod


def entra(raw):
    return ch.add_block_from_peer(raw)


def peso_ac(h):
    return ch._acumulado(h)[3]


# ------------------------------------------------------------------ chain up to the activation
prev = preencher_ate(ch, 2)
while ch.tip()["height"] < H - 1:
    t = ch.tip()["hash"]
    ok, msg = entra(montar(t, P1, [transf(t)]))
    assert ok, msg
print("before the activation")
X = ch.tip()["hash"]
checa("before the activation: block without weight_unit", "weight_unit" not in ch.tip())
m_ant = campos(X, P1, [])
try:
    ch._apply_tx(dict(ch._copy_state(ch._state), _height_sendo_processada=H - 1),
                 vitoria(m_ant, bits_para(X)), ch.blocks[X]["prev_hash"], ch.tip()["timestamp"])
    checa("template fields refused before the activation", False)
except RuntimeError as e:
    checa("template fields refused before the activation", "not allowed before activation" in str(e), e)

print("1-2) other producer and sibling block: pays, does not weigh")
b = bits_para(X)
c1 = [transf(X)]
m1 = campos(X, P1, c1)
w1 = vitoria(m1, b)
dono = w1["dst"]
raw_p1 = montar(X, P1, c1 + [w1])
ok, msg = entra(raw_p1)
W = raw_p1["weight_unit"]
checa("template block: the win weighs (1 + W)", ok and molde.peso_novo(raw_p1) == 1 + W, msg)
checa("W = R << b (R of the phase, b required)", W == (4 << b), (W, b))
raw_p2 = montar(X, P2, c1 + [w1])
ok, msg = entra(raw_p2)
checa("same win in a block of ANOTHER producer: accepted and pays", ok, msg)
checa("...but weighs 0 (block weighs 1)", molde.peso_novo(raw_p2) == 1)
c_out = [transf(X, 0, micro=2000)]
raw_irmao = montar(X, P1, c_out + [w1])
ok, msg = entra(raw_irmao)
checa("sibling block of the same producer with other ordinary transactions: pays", ok, msg)
checa("...but the win does not weigh", molde.peso_novo(raw_irmao) == 1)
checa("the best tip is the one of the win's template", ch.tip()["hash"] == raw_p1["hash"])
st_p2 = estado_ate(raw_p2["hash"])
checa("on the other producer's branch the win paid the miner", st_p2["balances"].get(dono, 0) > 0)

print("3) changed ordinary transactions remove the weight")
Y = raw_p1["hash"]
b = bits_para(Y)
ca, cb = transf(Y, 0), transf(Y, 1)
m = campos(Y, P1, [ca, cb])
w = vitoria(m, b)
for nome, com in (("swap the order", [cb, ca]), ("remove one", [ca]), ("add one", [ca, cb, transf(Y, 2)])):
    r = montar(Y, P1, com + [w])
    checa("%s: root changes and the win does not weigh" % nome, molde.peso_novo(r) == 1 and molde.raiz_comuns(com) != m["commons_root"])
r_ok = montar(Y, P1, [ca, cb, w])
checa("with exactly the template's transactions: weighs", molde.peso_novo(r_ok) == 1 + r_ok["weight_unit"])
ok, msg = entra(r_ok)
checa("and is accepted", ok, msg)

print("4) a win on an older template pays and does not weigh")
Z = ch.tip()["hash"]
m_velho = campos(Y, P1, [ca, cb])        # template of the previous block (parent still inside the window)
w_velho = vitoria(m_velho, bits_para(Y))
c4 = [transf(Z)]
r4 = montar(Z, P1, c4 + [w_velho])
ok, msg = entra(r4)
checa("win on an older template is accepted and pays", ok and estado_ate(r4["hash"])["balances"].get(w_velho["dst"], 0) > 0, msg)
checa("...and weighs 0", molde.peso_novo(r4) == 1)

print("5) tie-break: lowest seed; the header nonce does not change the winner")
Q = ch.tip()["hash"]
b = bits_para(Q)
cq1, cq2 = [transf(Q)], [transf(Q)]
wa = vitoria(campos(Q, P1, cq1), b)
wb = vitoria(campos(Q, P2, cq2), b)
ra, rb = montar(Q, P1, cq1 + [wa]), montar(Q, P2, cq2 + [wb])
checa("both siblings have the same weight", molde.peso_novo(ra) == molde.peso_novo(rb))
entra(rb); entra(ra)
menor = ra if molde.semente_int(wa) < molde.semente_int(wb) else rb
checa("the lowest seed wins (arrival order does not matter)", ch.tip()["hash"] == menor["hash"])
maior = rb if menor is ra else ra
prod_maior = P2 if maior is rb else P1
for k in range(5):
    outro = montar(Q, prod_maior, maior["txs"], nonce_ini=maior["nonce"] + 1 + k * 1000)
    entra(outro)
checa("redoing the loser's header with other nonces does not change the winner", ch.tip()["hash"] == menor["hash"])

print("8) many branches with copied wins: weight only comes from wins bound to the block")
random.seed(11)
ok_copia = True
base_fuzz = ch.tip()["hash"]
pontas = [base_fuzz]
for rodada in range(25):
    pai = random.choice(pontas)
    if ch.blocks[pai]["height"] < H:
        continue
    prod = random.choice([P1, P2])
    com = [transf(pai)]
    bb = bits_para(pai)
    proprias = [vitoria(campos(pai, prod, com), bb) for _ in range(random.randint(0, 2))]
    # wins copied from other blocks (same parent or not, other producer or other ordinary transactions)
    alheias = []
    for outro_pai in random.sample(pontas, min(2, len(pontas))):
        alheias.append(vitoria(campos(outro_pai, random.choice([P1, P2]), [transf(outro_pai, 0, micro=1001 + rodada)]),
                                  bits_para(outro_pai)))
    r = montar(pai, prod, com + proprias + alheias)
    okb, _m = entra(r)
    if okb:
        esperado = 1 + len(proprias) * r["weight_unit"]
        if molde.peso_novo(r) != esperado or peso_ac(r["hash"]) != peso_ac(pai) + esperado:
            ok_copia = False
            print("     ", rodada, molde.peso_novo(r), esperado, peso_ac(r["hash"]), peso_ac(pai))
        pontas.append(r["hash"])
checa("in 25 random blocks each block weighs only the wins of its own template", ok_copia)

print("9) order inside the block")
O = ch.tip()["hash"]
b = bits_para(O)
co = [transf(O)]
wo1, wo2 = vitoria(campos(O, P1, co), b), vitoria(campos(O, P1, co), b)
cab = {"prev_hash": O, "height": ch.blocks[O]["height"] + 1, "producer": P1.address}
asc = sorted([wo1, wo2], key=lambda t: molde.semente_int(t))
ok, msg = entra(montar(O, P1, [asc[0]] + co + [asc[1]], ordenar=False))
checa("ordinary transaction after a win: refused", not ok and "order" in msg, msg)
ok, msg = entra(montar(O, P1, co + [asc[1], asc[0]], ordenar=False))
checa("weighing wins out of seed order: refused", not ok and "order" in msg, msg)
wso = vitoria(campos(ch.blocks[O]["prev_hash"], P1, []), bits_para(ch.blocks[O]["prev_hash"]))
ok, msg = entra(montar(O, P1, co + [wso, asc[0]], ordenar=False))
checa("pay-only win before a weighing one: refused", not ok and "order" in msg, msg)
ok, msg = entra(montar(O, P1, co + asc + [wso], ordenar=False))
checa("in the right order: accepted", ok, msg)

print("weight_unit checked and covered by the hash")
U = ch.tip()["hash"]
cu = [transf(U)]
wu = vitoria(campos(U, P1, cu), bits_para(U))
r_w = montar(U, P1, cu + [wu], w=(4 << bits_para(U)) * 2)
ok, msg = entra(r_w)
checa("weight_unit larger than the right one: refused", not ok and "weight_unit" in msg, msg)
r_bom = montar(U, P1, cu + [wu])
falso = dict(r_bom); falso["weight_unit"] = r_bom["weight_unit"] * 1000
try:
    Block.from_dict(falso)
    checa("changing weight_unit without redoing the hash: refused", False)
except ValueError:
    checa("changing weight_unit without redoing the hash: refused", True)
sem = dict(r_bom); del sem["weight_unit"]
try:
    Block.from_dict(sem)
    checa("block after the activation without weight_unit: refused", False)
except ValueError:
    checa("block after the activation without weight_unit: refused", True)
entra(r_bom)

print("block built by the node itself (add_block) with the published template")
T = ch.tip()["hash"]
com_t = [transf(T, 0), transf(T, 1)]
m_pub = ch.molde_para_mineracao(P1.address, com_t)
checa("template of the next height: parent = tip, right height", m_pub["ref"] == T and m_pub["template_height"] == ch.tip()["height"] + 1)
checa("the template stays fixed while the tip does not change", ch.molde_para_mineracao(P1.address, [transf(T)]) is m_pub)
w_pub = [vitoria({k: m_pub[k] for k in molde.CAMPOS}, bits_para(T)) for _ in range(3)]
blk_local, rej = ch.add_block(w_pub + com_t + [transf(T, 2)], producer_wallet=P1)
checa("add_block: block with the template's ordinary transactions and the 3 wins weighing",
      blk_local is not None and molde.peso_novo(blk_local.to_dict()) == 1 + 3 * blk_local.peso_unidade, rej)
checa("add_block: a transaction that arrived after the template is left for the next one",
      blk_local is not None and len(molde.comuns(blk_local.txs)) == 2)
checa("add_block: valid order", blk_local is not None and molde.ordem_valida(blk_local.to_dict()))

print("6) the same weight everywhere")
replay = ch._build_state_from_chain(ch.get_best_chain(), enforce_genesis_pin=False)
checa("replay from scratch = incremental state (template_weight_total included)",
      replay.get("template_weight_total") == ch._state.get("template_weight_total") and replay["balances"] == ch._state["balances"])
checa("template_weight_total = sum of the chain's template weights",
      ch._state["template_weight_total"] == sum(molde.peso_novo(b) for b in ch.get_best_chain()))
checa("tip accumulated = template_weight_total", peso_ac(ch.tip()["hash"]) == ch._state["template_weight_total"])
ponta = ch.tip()["hash"]
reaberto = Blockchain(enforce_genesis_pin=False)
checa("node reopened from disk: same tip and same template weight",
      reaberto.tip()["hash"] == ponta and reaberto._acumulado(ponta)[3] == peso_ac(ponta))
ok_c, ok_l, ok_p = consistente(ch, lg)
checa("Ledger and Blockchain agree", ok_c and ok_l and ok_p)

# Python = JavaScript (the same function as the widget)
html = open("web/templates/widget.html").read()
def _fun(nome):
    i = html.index("function " + nome)
    j = html.index("\n}\n", i) + 3
    return html[i:j]
_i = html.index("const SHA_K")
_sha = html[_i:html.index("\n}\n", html.index("function sha256Sync")) + 3]
js = "\n".join(["const _DOM_MOLDE = new TextEncoder().encode('AMEIXA-TEMPLATE-1');", _sha]
               + [_fun(n) for n in ("bytesToHex", "hexToBytes", "moldeIdHex")])
casos = [m1, m_pub and {k: m_pub[k] for k in molde.CAMPOS},
         {"ref": "ab" * 32, "template_height": 2 ** 40 + 5, "template_producer": "AMEIXA" + "f" * 40, "commons_root": molde.raiz_comuns([])}]
import protocol
prog = js + "\nconst casos = " + json.dumps(casos) + ";\nconsole.log(JSON.stringify(casos.map(m => moldeIdHex(m, %s, %s))));" % (
    json.dumps(protocol.NETWORK_ID), json.dumps(protocol.GENESIS_HASH))
prog += "\nconsole.log(((4000n << 48n)).toString());"
try:
    out = subprocess.run(["node", "-e", prog], capture_output=True, text=True, timeout=60).stdout.split("\n")
    ids_js = json.loads(out[0])
    checa("template id in JavaScript = Python (3 vectors, including a height above 2^32)",
          ids_js == [molde.molde_id_hex(c) for c in casos], (ids_js, [molde.molde_id_hex(c) for c in casos]))
    checa("largest W: BigInt = int", out[1].strip() == str(molde.W_MAX))
except Exception as e:
    checa("template id in JavaScript = Python", False, e)
checa("json.dumps of [n] equals the browser JSON.stringify", json.dumps([7], sort_keys=True) == "[7]")

print("10) the two eras")
# old branch: forks before the activation with a very lucky win (high z) under the old rule
A0 = ch.get_best_chain()[H - 3]["hash"]
bA = bits_para(A0)
_rival = ch.get_best_chain()[H - 2]
_z_rival = max([256 - int(t["seed"], 16).bit_length() for t in _rival.get("txs", []) if t.get("type") in ("mint", "mint2")] or [0])
k = chave()
nonce = 0
while True:
    seed = hashlib.sha256((A0 + k.address + json.dumps([1]) + str(nonce)).encode()).hexdigest()
    if phases.sorteio_do_seed(seed, P[0]) == 1 and 256 - int(seed, 16).bit_length() > _z_rival + 1:
        break
    nonce += 1
sorte = regras_v2.montar(k, {"type": "mint2", "dst": k.address, "amount": 1, "numbers": [1], "seed": seed,
                             "nonce": str(nonce)}, False)
lado = [montar(A0, P2, [transf(A0), sorte])]
ok, msg = entra(lado[0])
checa("old branch with a lucky win (high z) is accepted as a side branch", ok, msg)
checa("by the old rule it would weigh more than a normal block", ch._acumulado(lado[0]["hash"])[0] > ch._acumulado(ch.get_best_chain()[H - 2]["hash"])[0])
pai = lado[0]["hash"]
while ch.blocks[pai]["height"] < H:
    r = montar(pai, P2, [transf(pai)])
    entra(r)
    pai = r["hash"]
checa("the old branch passed the activation without weighing wins: the tip stays on the new work",
      ch.tip()["hash"] == ponta, ch.blocks[pai]["height"])
melhor_t = ch._melhor_ponta()
checa("new comparison between both tips: template weight decides", peso_ac(melhor_t) > peso_ac(pai))

print("7) old node and new node")
produtores.MOLDE_A_PARTIR_DA_ALTURA = 10 ** 9
velho_ok, velho_msg = True, ""
try:
    regras_v2.estatico_valido if hasattr(regras_v2, "estatico_valido") else None
except Exception:
    pass
m_h = ch.get_best_chain()[H]
try:
    Block.from_dict(m_h)
    velho_ok = False
except ValueError as e:
    velho_msg = str(e)
checa("an old node (without the rule) refuses the first block after the activation (stops there)", velho_ok, velho_msg)
produtores.MOLDE_A_PARTIR_DA_ALTURA = H
antes = ch.get_best_chain()[H - 1]
checa("before the activation blocks are the same for both (no new field)", "weight_unit" not in antes)

print("11) convergence without a weighing win")
C0 = ch.tip()["hash"]
x1, x2 = montar(C0, P1, [transf(C0)]), montar(C0, P2, [transf(C0)])
entra(x1); entra(x2)
checa("tie without a weighing win: the first one to arrive stays", ch.tip()["hash"] == x1["hash"])
arr = ch._arrival
arr[x1["hash"]], arr[x2["hash"]] = arr[x2["hash"]], arr[x1["hash"]]
checa("another node (reverse arrival order) stays on the other", ch._melhor_ponta() == x2["hash"])
cw = [transf(x1["hash"])]
r_conv = montar(x1["hash"], P1, cw + [vitoria(campos(x1["hash"], P1, cw), bits_para(x1["hash"]))])
entra(r_conv)
checa("a block with a weighing win on one branch: everyone moves to it", ch._melhor_ponta() == r_conv["hash"])
arr[x1["hash"]], arr[x2["hash"]] = arr[x2["hash"]], arr[x1["hash"]]
checa("...with any arrival order", ch._melhor_ponta() == r_conv["hash"])

print("12) template signature")
mp = dict({k: m_pub[k] for k in molde.CAMPOS}, template_id=m_pub["template_id"], template_pub=P1.pub_hex())
mp["template_producer"] = P1.address
mp["template_id"] = molde.molde_id_hex(mp)
mp["template_sig"] = molde.assinar(P1.signing_key, bytes.fromhex(mp["template_id"]))
checa("signed template checks", molde.conferir_assinatura(mp))
checa("deterministic signature (the same template gives the same signature)",
      molde.assinar(P1.signing_key, bytes.fromhex(mp["template_id"])) == mp["template_sig"])
checa("low s", int(mp["template_sig"][64:], 16) <= 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141 // 2)
ruins = {
    "key of another address": dict(mp, template_pub=P2.pub_hex()),
    "template id that does not match": dict(mp, template_id="00" * 32),
    "uppercase hex": dict(mp, template_sig=mp["template_sig"].upper()),
    "wrong length": dict(mp, template_sig=mp["template_sig"][:-2]),
    "other root": dict(mp, commons_root="11" * 32),
}
n_ = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
s_alto = n_ - int(mp["template_sig"][64:], 16)
ruins["high s"] = dict(mp, template_sig=mp["template_sig"][:64] + format(s_alto, "064x"))
for nome, mm in ruins.items():
    checa("refused: " + nome, not molde.conferir_assinatura(mm))

print("13) snapshot, pruning and the same template weight")
import protocol
from ledger import snapshot as retrato
from ledger.chain import Blockchain
from tools import prune_history as podar_historico
retrato.POR_PAGINA = 1000
cad = ch.get_best_chain()
hb = cad[-1]["height"] - 3
checa("pruning base above the activation, with weighing wins below it",
      hb >= H and any(molde.vitorias_que_pesam(b) for b in cad[H:hb + 1]))
ponta, acum, mp_ = ch.tip()["hash"], ch._acumulado(ch.tip()["hash"]), ch._melhor_ponta()
est = ch._copy_state(ch._state)
protocol.CHECKPOINTS[hb] = cad[hb]["hash"]
retrato.INTERVALO = hb          # the node keeps the snapshot of this height when it rebuilds the chain
ch._arm.fechar()
_c = Blockchain(enforce_genesis_pin=False)
_c._arm.fechar()
base, texto = podar_historico.podar(margem=3, conferir_genese=False)
checa("pruned up to the checkpoint snapshot", base == hb, texto)
linhas = [json.loads(x) for x in open("ledger/blocks.jsonl") if x.strip()]
cab_base = [b for b in linhas if b.get("pruned")][-1]
checa("the base header carries the template weight of the prefix",
      cab_base["height"] == hb and cab_base.get("template_weight", 0) > 1)
ch2 = Blockchain(enforce_genesis_pin=False)
a2 = ch2._acumulado(ch2.tip()["hash"])
checa("after pruning: same tip, same template weight and same tip choice",
      ch2.tip()["hash"] == ponta and a2[3] == acum[3] and a2[0] == acum[0] and ch2._melhor_ponta() == ponta)
checa("after pruning: same state (template_weight_total included)",
      ch2._state["balances"] == est["balances"] and ch2._state["nonces"] == est["nonces"]
      and ch2._state.get("template_weight_total") == est.get("template_weight_total"))
ch2._arm.fechar()
for campo, nome in (("template_weight", "template weight"), ("weight", "previous weight")):
    l2 = [dict(b) for b in linhas]
    for b in l2:
        if b.get("pruned") and b["height"] == hb:
            b[campo] += 1000
    with open("ledger/blocks.jsonl", "w") as f_:
        f_.write("\n".join(json.dumps(b) for b in l2) + "\n")
    for arq in os.listdir("ledger"):
        if arq.startswith("blocks.jsonl.") or arq.startswith("blocks.db"):
            os.remove(os.path.join("ledger", arq))
    try:
        ch3 = Blockchain(enforce_genesis_pin=False)
        ok_ = ch3.tip()["height"] < hb
        ch3._arm.fechar()
        checa("%s inflated in a stored header: chain refused" % nome, ok_)
    except Exception as e:
        checa("%s inflated in a stored header: chain refused" % nome, "weight" in str(e), e)
with open("ledger/blocks.jsonl", "w") as f_:
    f_.write("\n".join(json.dumps(b) for b in linhas) + "\n")

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
