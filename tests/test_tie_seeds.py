"""Choice between tips of equal template weight: the seeds of the weighing wins above the common ancestor.

The same win in two sibling blocks of its producer weighs on both sides and cancels out, so the choice is
an order: with three tips it never goes around in a circle, and the best tip does not depend on the order
in which the tips are read or arrive."""
import itertools
import os
import sys
_s = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_block_template.py")).read()
exec(_s[:_s.index('print("before the activation")')])


def ordem_ok(pontas):
    """_ganha is a strict order on these tips: never both ways, and transitive."""
    for a, b in itertools.permutations(pontas, 2):
        if ch._ganha(a, b) and ch._ganha(b, a):
            return False
    for a, b, c in itertools.permutations(pontas, 3):
        if ch._ganha(a, b) and ch._ganha(b, c) and not ch._ganha(a, c):
            return False
    return True


def antiga(a, b):
    """The previous comparison (lowest seed on each side), to show the case it could not order."""
    ma = mb = None
    x, y = a, b
    while x != y:
        bx, by = ch.blocks[x], ch.blocks[y]
        if bx["height"] >= by["height"]:
            for s_ in molde.sementes(bx):
                ma = s_ if ma is None else min(ma, s_)
            x = bx["prev_hash"]
        else:
            for s_ in molde.sementes(by):
                mb = s_ if mb is None else min(mb, s_)
            y = by["prev_hash"]
    if ma != mb:
        return ma is not None and (mb is None or ma < mb)
    arr = ch._arrival
    return arr.get(a, 1 << 60) < arr.get(b, 1 << 60)


print("three tips over a win repeated in sibling blocks")
X = ch.tip()["hash"]
b = bits_para(X)
c0 = [transf(X)]
m0 = campos(X, P1, c0)
cands = [vitoria(m0, b) for _ in range(12)]
w0 = min(cands, key=lambda t: int(t["seed"], 16))          # the repeated win: the lowest seed of all
irmao1 = montar(X, P1, c0 + [w0])
irmao2 = montar(X, P1, c0 + [w0], ts=ch.blocks[X]["timestamp"] + 11)
for r in (irmao1, irmao2):
    ok, msg = entra(r)
    checa("sibling with the same win is accepted", ok, msg)
checa("the repeated win weighs in both siblings",
      molde.peso_novo(irmao1) == molde.peso_novo(irmao2) == 1 + irmao1["weight_unit"])

A1 = irmao1["hash"]
bA = bits_para(A1)
cA = [transf(A1)]
mA = campos(A1, P1, cA)
ws = sorted((vitoria(mA, bA) for _ in range(2)), key=lambda t: int(t["seed"], 16))
while int(ws[0]["seed"], 16) <= int(w0["seed"], 16):
    ws = sorted((vitoria(mA, bA) for _ in range(2)), key=lambda t: int(t["seed"], 16))
alto = montar(A1, P1, cA + [ws[1]])                        # higher seed
baixo = montar(A1, P1, cA + [ws[0]], ts=ch.blocks[A1]["timestamp"] + 11)   # lower seed

V = irmao2["hash"]
bV = bits_para(V)
cV = [transf(V)]
mV = campos(V, P1, cV)
while True:
    wv = vitoria(mV, bV)
    if int(w0["seed"], 16) < int(wv["seed"], 16):
        break
longo = montar(V, P1, cV + [wv])

for r in (alto, longo, baixo):                              # arrival: alto, longo, baixo
    ok, msg = entra(r)
    checa("tip accepted", ok, msg)
pontas = [alto["hash"], baixo["hash"], longo["hash"]]
pesos = {ch._acumulado(t)[3] for t in pontas}
checa("the three tips have the same template weight", len(pesos) == 1, pesos)

ciclo = any(antiga(x, y) and antiga(y, z) and antiga(z, x) for x, y, z in itertools.permutations(pontas, 3))
checa("with the lowest seed alone the three tips could go around in a circle", ciclo)
checa("with the seeds compared as a whole the choice is an order", ordem_ok(pontas))

esperado = min(pontas, key=lambda t: {alto["hash"]: int(ws[1]["seed"], 16), baixo["hash"]: int(ws[0]["seed"], 16),
                                      longo["hash"]: int(wv["seed"], 16)}[t])
checa("the best tip is the one with the lowest seed besides the repeated win", ch._melhor_ponta() == esperado)
resultados = set()
for perm in itertools.permutations(pontas):
    melhor = None
    for t in perm:
        if melhor is None or ch._ganha(t, melhor):
            melhor = t
    resultados.add(melhor)
checa("the best tip does not depend on the order in which the tips are read", resultados == {esperado}, resultados)
ordenadas = ch._pontas_em_ordem()
checa("the ordered tips start with the best one", ordenadas[0] == esperado)

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
