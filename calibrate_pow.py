"""Measure mining speed on this machine.

The unit is one full call of memory_hard_hash(), which is what a miner runs per attempt.

  expected time to find a valid hash:  2**pow_bits / calls_per_second
  expected time to win:                2**pow_bits * range / calls_per_second

Usage:
    python calibrate_pow.py            table for the current phases
    python calibrate_pow.py --alvo     also suggest pow_bits for target times
"""

import math
import sys
import time

from ledger.phases import PHASES
from ledger.pow_hash import memory_hard_hash

TARGET_SECONDS = {
    1: 10,
    2: 120,
    3: 300,
    4: 900,
    5: 1500,
    6: 3600,
    7: 21600,
}


def measure_hashrate(duration=3.0):
    count = 0
    start = time.time()
    data = b"calibracao ameixa"
    while time.time() - start < duration:
        memory_hard_hash(data + str(count).encode())
        count += 1
    elapsed = time.time() - start
    return count / elapsed


def tempo_para_achar_hash(pow_bits, taxa):
    return (2 ** pow_bits) / taxa


def tempo_para_ganhar(pow_bits, range_sorteio, taxa):
    return (2 ** pow_bits) * range_sorteio / taxa


def bits_para_tempo_de_vitoria(taxa, segundos, range_sorteio):
    tentativas = segundos * taxa / range_sorteio
    if tentativas < 1:
        return 0
    return round(math.log2(tentativas))


def medir_taxa_de_vitorias(range_sorteio, pow_bits, tentativas_validas):
    from ledger.phases import sorteio_do_seed
    from ledger.pow_hash import memory_hard_hexdigest
    fase = {"range": range_sorteio, "phase": 2}
    alvo = 1 << (256 - pow_bits)
    ganhou = 0
    chamadas = 0
    nonce = 0
    for _ in range(tentativas_validas):
        while True:
            seed = memory_hard_hexdigest(f"medida{nonce}".encode())
            nonce += 1
            chamadas += 1
            if int(seed, 16) < alvo:
                break
        if sorteio_do_seed(seed, fase) == 1:
            ganhou += 1
    return ganhou / tentativas_validas, (chamadas / ganhou if ganhou else float("inf"))


def main():
    print("Measuring full memory_hard_hash() calls per second (3 s)...")
    taxa = measure_hashrate()
    print(f"Speed: {taxa:,.1f} full calls per second\n")

    print(f"{'Phase':<6}{'range':<8}{'pow_bits':<10}{'find hash':<16}{'win'}")
    for p in PHASES:
        achar = tempo_para_achar_hash(p["pow_bits"], taxa)
        ganhar = tempo_para_ganhar(p["pow_bits"], p["range"], taxa)
        print(f"{p['phase']:<6}{p['range']:<8}{p['pow_bits']:<10}{_fmt(achar):<16}{_fmt(ganhar)}")

    if "--alvo" in sys.argv:
        print("\nSuggested pow_bits for each target time TO WIN:\n")
        print(f"{'Phase':<6}{'target':<14}{'suggested pow_bits'}")
        for p in PHASES:
            seg = TARGET_SECONDS.get(p["phase"])
            if seg is None:
                continue
            bits = bits_para_tempo_de_vitoria(taxa, seg, p["range"])
            print(f"{p['phase']:<6}{_fmt(seg):<14}{bits}")

    print("\nThis measures THIS computer only. Slower hardware takes longer than the time")
    print("shown; faster hardware, less. Changing the pow_bits of a phase is a consensus")
    print("change and needs an activation height.")


def _fmt(seg):
    if seg < 90:
        return f"{seg:.1f} s"
    if seg < 5400:
        return f"{seg / 60:.1f} min"
    if seg < 172800:
        return f"{seg / 3600:.1f} h"
    return f"{seg / 86400:.1f} days"


if __name__ == "__main__":
    main()
