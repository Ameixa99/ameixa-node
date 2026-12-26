"""Block template fixes before the activation (rule ON): the first sync picks the chain by the node's rule;
the choice between tips on both sides of the activation does not depend on order; a spend and a win of the
same new address fit in one block; a second pruning keeps the template weight; a win of an old address pays
and does not weigh; the stored tip stays after a restart."""
import sys, os, itertools
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_block_template.py")).read()
exec(_s[:_s.index('print("before the activation")')])
from network import bootstrap as bs

def cad(h): return ch._reconstruct_branch(h)
def sorte_molde(m, bits, z, ruim=False):
    while True:
        t = vitoria(m, bits)
        zz = 256 - int(t["seed"], 16).bit_length()
        if (zz <= z) if ruim else (zz >= z): return t

if True:
    print("1) the first sync uses the node's rule")
    X = ch.tip()["hash"]; b = bits_para(X)
    # honest branch (P1): 2 wins bound to the template. Rival branch (P2): COPIES both and mines nothing
    c1 = [transf(X)]; ws = [sorte_molde(campos(X, P1, c1), b, b + 2, True) for _ in range(2)]
    hon = montar(X, P1, c1 + ws)
    # the rival does not mine: it copies the wins and adds one more block without wins on top
    riv = montar(X, P2, [transf(X)] + ws)
    entra(hon); entra(riv)
    riv2 = montar(riv["hash"], P2, [transf(riv["hash"])]); entra(riv2)
    A, B = cad(hon["hash"]), cad(riv2["hash"])
    no = "honesto" if ch._melhor_ponta() == hon["hash"] else "RIVAL"
    r = []
    for ordem in ((A, B), (B, A)):
        m = None
        for c in ordem:
            if bs.cadeia_vence(c, m): m = (bs.trabalho_da_cadeia(c), c, "p")
        r.append("honesto" if m[1] is A else "RIVAL")
    checa("bootstrap and node choose the same chain", r == [no, no])

if True:
    print("2) choice between tips on both sides of the activation")
    # back to height H-2 to create tips on both sides of the activation
    P0 = ch.get_best_chain()[H - 2]["hash"]
    X = ch.tip()["hash"]
    b0 = bits_para(P0); bx = bits_para(X)
    def antiga(z):
        while True:
            t = vitoria_antiga(P0, b0)
            if 256 - int(t["seed"], 16).bit_length() == z: return t
    a = montar(P0, P2, [transf(P0), antiga(b0 + 5)])                 # altura H-1, um pouco de sorte
    c = [transf(X)]
    B = montar(X, P1, c + [sorte_molde(campos(X, P1, c), bx, bx + 1, True) for _ in range(2)])   # H, 2 ordinary wins
    C = montar(X, P2, c + [sorte_molde(campos(X, P2, c), bx, bx + 7)])                          # H, 1 lucky win
    for r in (a, B, C): entra(r)
    nome = {a["hash"]: "A", B["hash"]: "B", C["hash"]: "C"}
    tips = ch.tips; res = {}
    for perm in itertools.permutations(nome):
        ch.tips = list(perm); res["".join(nome[t] for t in perm)] = nome[ch._melhor_ponta()]
    ch.tips = tips
    checa("the tip does not depend on the order", len(set(res.values())) == 1)
    # two steps: the winner of each side of the activation, then the two against each other
    def proposta(ts):
        g = []
        for lado in (True, False):
            m = None
            for t in ts:
                if produtores.molde(ch.blocks[t]["height"]) == lado and (m is None or ch._ganha(t, m)): m = t
            if m: g.append(m)
        return g[0] if len(g) == 1 or ch._ganha(g[0], g[1]) else g[1]
    checa("with the two-step choice, a single tip", len({proposta(p) for p in itertools.permutations(nome)}) == 1)
    certa = proposta(list(nome))
    checa("the node picks the tip of the two-step choice", set(res.values()) == {nome[certa]}, (res, nome[certa]))
    checa("the tip order (branch pruning) starts with it", ch._pontas_em_ordem()[0] == ch._melhor_ponta() == certa)

if True:
    print("4) second pruning")
    from ledger import snapshot as retrato
    X = ch.tip()["hash"]
    for _ in range(4):
        X = ch.tip()["hash"]; c = [transf(X)]
        ok, m = entra(montar(X, P1, c + [vitoria(campos(X, P1, c), bits_para(X))])); assert ok, m
    cadeia = [dict(x) for x in ch.get_best_chain()]
    def podar(cad_, k):
        st = estado_ate(cad_[k]["hash"]); r = {"global": {"peso_total": st["peso_total"], "template_weight_total": st["template_weight_total"]}}
        cab = [x if x.get("pruned") else Block.from_dict(x).cabecalho_podado() for x in cad_[1:k + 1]]
        nova = [cad_[0]] + retrato.cabecalhos_com_peso(cad_[0], cab, r) + cad_[k + 1:]
        return nova, sum(molde.peso_novo(x) for x in nova[:k + 1]) == st["template_weight_total"]
    from ledger.weight import peso_do_bloco
    n1, ok1 = podar(cadeia, H + 1); n2, ok2 = podar(n1, H + 3)
    checa("1st pruning: right weight", ok1); checa("2nd pruning: right weight", ok2)

if True:
    print("3) spend and win of the same new address in one block")
    # the address got coins and never spent; it sends a payment and wins for the same block
    k = chave()
    def paga(parent):
        n = estado_ate(parent)["nonces"].get(criador.address, 0)
        msg = f"{criador.address}->{k.address}:5000000:{n}".encode()
        return {"type": "transfer", "src": criador.address, "dst": k.address, "amount": 5000000, "nonce": n, "pub": criador.pub_hex(),
                "sig": baixo_s(criador.sign(msg)).hex(), "msg": msg.hex()}
    def cenario(rotulo):
        t = ch.tip()["hash"]
        env = regras_v2.montar(k, {"type": "transfer2", "src": k.address, "dst": P2.address, "amount": 1000000, "nonce": 0}, False)
        if produtores.molde(ch.tip()["height"] + 1):
            m = ch.molde_para_mineracao(P1.address, [env]); w = vitoria({q: m[q] for q in molde.CAMPOS}, ch._bits_exigidos(ch._state, phases.get_phase_for_mined(ch._state["total_mined"]), ch.tip()["height"] + 1, int(time.time())), k)
        else:
            w = vitoria_antiga(t, bits_para(t), k)
        blk, rej = ch.add_block([w, env], producer_wallet=P1)      # win first, as the block loop does
        return any(x["type"] == "mint2" for x in blk.txs)
    t = ch.tip()["hash"]; ok, m = entra(montar(t, P1, [paga(t)])); assert ok, m
    checa("the win is in the block", cenario("template on"))
    t = ch.tip()["hash"]
    outra = chave()
    falsa = regras_v2.montar(k, {"type": "transfer2", "src": k.address, "dst": P2.address, "amount": 1000, "nonce": estado_ate(t)["nonces"].get(k.address, 0)}, False)
    falsa["ec_pub"] = regras_v2.montar(outra, {"type": "transfer2", "src": outra.address, "dst": P2.address, "amount": 1, "nonce": 0}, False)["ec_pub"]
    try:
        regras_v2.autorizar(falsa, estado_ate(t)["chaves_v2"].get(k.address), ch.tip()["height"] + 1)
        checa("keys different from the registered ones are still refused", False)
    except RuntimeError as e:
        checa("keys different from the registered ones are still refused", "already registered" in str(e), e)
    rep = regras_v2.montar(k, {"type": "transfer2", "src": k.address, "dst": P2.address, "amount": 1000, "nonce": 0}, False)
    try:
        regras_v2.autorizar(rep, estado_ate(t)["chaves_v2"].get(k.address), H - 1)
        checa("before the activation repeated keys are still refused", False)
    except RuntimeError as e:
        checa("before the activation repeated keys are still refused", "already registered" in str(e), e)


if True:
    print("5) win of an old address after the activation: pays, does not weigh")
    X = ch.tip()["hash"]; w = Wallet.generate()
    t = forge_mint(w, X, bits=bits_para(X), ref=X)
    t["sig"] = baixo_s(bytes.fromhex(t["sig"])).hex()
    r = montar(X, P1, [transf(X), t]); ok_, _m = entra(r)
    checa("pays and weighs 1 (the block only)", ok_ and estado_ate(r["hash"])["balances"].get(w.address, 0) > 0 and molde.peso_novo(r) == 1, (ok_, _m))
if True:
    print("6) restart")
    X = ch.tip()["hash"]
    x1, x2 = montar(X, P1, [transf(X)]), montar(X, P2, [transf(X)])
    if x1["hash"] < x2["hash"]: x1, x2 = x2, x1        # the first to arrive has the HIGHER hash: the hash alone would replace it
    entra(x1); ch = Blockchain(enforce_genesis_pin=False)
    entra(x2); checa("after a restart the stored one is still the tip", ch.tip()["hash"] == x1["hash"])

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
