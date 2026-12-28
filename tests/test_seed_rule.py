"""Seed rule in every place that compares competing blocks: the fork choice, the order of sibling blocks and
the chain picked at bootstrap all use the same multiset comparison of seeds (the lowest seed that appears more
times on one side decides), so they never disagree."""
import itertools
import os
import random
import sys
sys.path.insert(0, os.getcwd())
from ledger import template as molde
from network import bootstrap as bs
from ledger import producers as produtores

FALHAS = []


def checa(nome, cond):
    print(("  OK   " if cond else "  FAIL ") + nome)
    if not cond:
        FALHAS.append(nome)


print("multiset comparison")
checa("lowest differing seed decides, not the lowest seed", molde.comparar_sementes([1, 3], [1, 5]) is True)
checa("a seed repeated in both sides cancels out", molde.comparar_sementes([2, 9], [2, 4]) is False)
checa("more of the same seed wins", molde.comparar_sementes([7, 7], [7]) is True)
checa("equal multisets tie", molde.comparar_sementes([4, 1], [1, 4]) is None)
checa("no seeds loses to any seed", molde.comparar_sementes([], [99]) is False)

print("the sibling order agrees with the comparison")
# the order key of a block with the same weight: seeds ascending + a sentinel above any seed
rng = random.Random(7)
falhou = 0
for _ in range(3000):
    a = sorted(rng.randrange(6) for _ in range(rng.randrange(4)))
    b = sorted(rng.randrange(6) for _ in range(rng.randrange(4)))
    ka, kb = tuple(a) + (1 << 256,), tuple(b) + (1 << 256,)
    c = molde.comparar_sementes(a, b)
    esperado = None if ka == kb else ka < kb
    falhou += c != esperado
checa("3000 random pairs: lower key == winning seeds", falhou == 0)

print("bootstrap picks by the same rule")
peso_real, sementes_real, molde_real = molde.peso_novo, molde.sementes, produtores.molde
SEM = {}
molde.peso_novo = lambda blk: 1
molde.sementes = lambda blk: SEM.get(blk["hash"], [])
produtores.molde = lambda h: True
try:
    base = [{"height": i, "hash": "c%d" % i} for i in range(3)]
    a = base + [{"height": 3, "hash": "a3"}]
    b = base + [{"height": 3, "hash": "b3"}]
    SEM.update({"a3": [1, 3], "b3": [1, 5], "c2": [0]})
    checa("the chain with the lowest differing seed wins", bs.cadeia_vence(a, (0, b)) and not bs.cadeia_vence(b, (0, a)))
    SEM.update({"a3": [1, 5], "b3": [1, 5]})
    checa("equal seeds: the current chain stays", not bs.cadeia_vence(a, (0, b)) and not bs.cadeia_vence(b, (0, a)))
    SEM.update({"a3": [2], "b3": [2, 8]})
    checa("an extra seed on one side wins", bs.cadeia_vence(b, (0, a)) and not bs.cadeia_vence(a, (0, b)))
    for x, y in itertools.permutations([[1, 3], [1, 5], [3], []], 2):
        SEM.update({"a3": x, "b3": y})
        if bs.cadeia_vence(a, (0, b)) != (molde.comparar_sementes(x, y) is True):
            FALHAS.append("bootstrap %s vs %s" % (x, y))
    checa("bootstrap agrees with the comparison on every pair", not any(f.startswith("bootstrap") for f in FALHAS))
finally:
    molde.peso_novo, molde.sementes, produtores.molde = peso_real, sementes_real, molde_real

print("RESULT:", "all OK" if not FALHAS else f"FAILURES: {FALHAS}")
sys.exit(1 if FALHAS else 0)
