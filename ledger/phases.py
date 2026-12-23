"""Mining phases: the single source of the rules for each phase.

Each phase defines:
  range             a win draws one number from 1 to range
  pow_bits          base difficulty of the mini-PoW (leading zero bits)
  cooldown_seconds  minimum time between two wins of the same address
  fee_bps           transfer fee in basis points (100 bps = 1%)
  host_bonus_bps    share of a win paid to an eligible host

Expected time to win = 2**pow_bits * range / hash calls per second.
"""

MAX_SUPPLY = 100_000_000

MICRO_PER_COIN = 1_000_000

CREATOR_PREMINE = 1_000_000

MINEABLE_SUPPLY = MAX_SUPPLY - CREATOR_PREMINE

# A phase is selected by the amount mined so far.
PHASES = [
    {
        "phase": 1,
        "min_emitted": 0,
        "max_emitted": 1_000_000,
        "range": 50,
        "pow_bits": 12,
        "cooldown_seconds": 60,
        "fee_bps": 0,
        "host_bonus_bps": 100,
    },
    {
        "phase": 2,
        "min_emitted": 1_000_000,
        "max_emitted": 5_000_000,
        "range": 60,
        "pow_bits": 16,
        "cooldown_seconds": 120,
        "fee_bps": 10,
        "host_bonus_bps": 70,
    },
    {
        "phase": 3,
        "min_emitted": 5_000_000,
        "max_emitted": 10_000_000,
        "range": 75,
        "pow_bits": 17,
        "cooldown_seconds": 300,
        "fee_bps": 20,
        "host_bonus_bps": 50,
    },
    {
        "phase": 4,
        "min_emitted": 10_000_000,
        "max_emitted": 20_000_000,
        "range": 90,
        "pow_bits": 19,
        "cooldown_seconds": 900,
        "fee_bps": 30,
        "host_bonus_bps": 30,
    },
    {
        "phase": 5,
        "min_emitted": 20_000_000,
        "max_emitted": 30_000_000,
        "range": 100,
        "pow_bits": 20,
        "cooldown_seconds": 1500,
        "fee_bps": 50,
        "host_bonus_bps": 20,
    },
    {
        "phase": 6,
        "min_emitted": 30_000_000,
        "max_emitted": 50_000_000,
        "range": 125,
        "pow_bits": 21,
        "cooldown_seconds": 3600,
        "fee_bps": 70,
        "host_bonus_bps": 15,
    },
    {
        "phase": 7,
        "min_emitted": 50_000_000,
        "max_emitted": MAX_SUPPLY,
        "range": 4000,
        "pow_bits": 24,
        "cooldown_seconds": 21600,
        "fee_bps": 100,
        "host_bonus_bps": 10,
    },
]

# Retarget used before the v2 rules.
MAX_DIFFICULTY_MULTIPLIER_BITS = 3

RETARGET_WINDOW = 20


def get_phase_for_mined(total_mined: int) -> dict:
    """Phase for the amount mined so far (genesis excluded)."""
    for p in PHASES:
        if total_mined < p["max_emitted"] or p["phase"] == len(PHASES):
            if total_mined >= p["min_emitted"]:
                return p
    return PHASES[-1]


def get_phase_by_number(n: int) -> dict:
    for p in PHASES:
        if p["phase"] == n:
            return p
    raise ValueError(f"phase {n} does not exist")


# v2 retarget: target one win per ALVO_REDE_S seconds, recalculated every
# RETARGET_WINDOW wins of a phase, within these limits.
ALVO_REDE_S = 60
AJUSTE_MAX_ACIMA_BITS = 10
AJUSTE_MAX_ABAIXO_BITS = 10
BITS_MINIMO_ABSOLUTO = 10


def _piso_log2_razao(num: int, den: int) -> int:
    """floor(log2(num / den)) using integers only."""
    k = num.bit_length() - den.bit_length()
    if k >= 0:
        if (den << k) > num:
            k -= 1
    else:
        if den > (num << -k):
            k -= 1
    return k


def effective_pow_bits_v2(phase: dict, recent_win_gaps: list) -> int:
    """Retarget: whole-bit steps toward one win per ALVO_REDE_S seconds."""
    base = phase["pow_bits"]
    if len(recent_win_gaps) < RETARGET_WINDOW:
        return base
    janela = recent_win_gaps[-RETARGET_WINDOW:]
    gasto = max(1, sum(janela))
    esperado = RETARGET_WINDOW * ALVO_REDE_S
    k = _piso_log2_razao(esperado, gasto)
    k = max(-AJUSTE_MAX_ABAIXO_BITS, min(AJUSTE_MAX_ACIMA_BITS, k))
    return max(BITS_MINIMO_ABSOLUTO, base + k)


# v22: the difficulty of each phase is kept in the state in thousandths of a bit. Every accepted win
# moves it by (ALVO_REDE_S - interval) / AJUSTE_S bits, starting from the value in force (not from the
# phase base): wins faster than the target raise it, slower ones lower it. The intervals add up to the
# real elapsed time, so the network returns to one win per minute whatever the number of miners, and
# a block time set ahead moves the difficulty only once. Limits: phase base ± 10 bits, never below
# BITS_MINIMO_ABSOLUTO.
AJUSTE_S = 600
# On a phase change the difficulty continues from where it was, corrected by the size of the new draw
# (1000 × log2(previous range / new range)), so the pace of wins does not change.
VIRADA_MB = {2: -263, 3: -322, 4: -263, 5: -152, 6: -322, 7: -5000}


def limites_mb(phase: dict, nova: bool = False):
    """Limits of the phase difficulty (thousandths of a bit). With the difficulty rule of
    producers.dif_tempo (`nova`) the floor of every phase is BITS_MINIMO_ABSOLUTO, so a phase change
    corrected by the draw never starts above what the correction asks for."""
    base = phase["pow_bits"]
    lo = BITS_MINIMO_ABSOLUTO if nova else max(BITS_MINIMO_ABSOLUTO, base - AJUSTE_MAX_ABAIXO_BITS)
    return lo * 1000, (base + AJUSTE_MAX_ACIMA_BITS) * 1000


def _dentro(phase: dict, mb: int, nova: bool = False) -> int:
    lo, hi = limites_mb(phase, nova)
    return max(lo, min(hi, mb))


def dif_inicial_mb(phase: dict, recent_win_gaps: list, anterior_mb, nova: bool = False) -> int:
    """First value of a phase: the previous phase's value corrected by the draw (phase change with v22
    in force) or, at activation, the value the v2 rule gave at that moment."""
    if anterior_mb is not None and phase["phase"] in VIRADA_MB:
        return _dentro(phase, anterior_mb + VIRADA_MB[phase["phase"]], nova)
    return _dentro(phase, effective_pow_bits_v2(phase, recent_win_gaps) * 1000, nova)


def ajustar_mb(phase: dict, mb: int, intervalo: int, nova: bool = False) -> int:
    """Value after a win that came `intervalo` seconds after the previous one."""
    passo = 1000 * (ALVO_REDE_S - intervalo)
    d = (2 * passo + AJUSTE_S) // (2 * AJUSTE_S)    # rounded to the nearest integer, same for any sign
    return _dentro(phase, mb + d, nova)


# Difficulty rule of producers.dif_tempo:
# 1) a win on an older base of the reference window counts at most FOLGA_REF_BITS easier than the
#    difficulty of the block it enters;
# 2) after QUEDA_ESPERA_S without any win, the required difficulty drops 1 bit every QUEDA_S_POR_BIT
#    (by block time, down to the floor); the stored value does not change, the next win adjusts it by
#    the real interval as always.
FOLGA_REF_BITS = 2
QUEDA_ESPERA_S = 30 * 60
QUEDA_S_POR_BIT = 15 * 60


def queda_mb(parado_s: int) -> int:
    """How much the required difficulty drops (thousandths of a bit) after `parado_s` seconds without a win."""
    if parado_s <= QUEDA_ESPERA_S:
        return 0
    return (parado_s - QUEDA_ESPERA_S) * 1000 // QUEDA_S_POR_BIT


def bits_com_queda(mb: int, parado_s: int) -> int:
    return max(BITS_MINIMO_ABSOLUTO, (mb - queda_mb(parado_s)) // 1000)


def effective_pow_bits(phase: dict, recent_win_gaps: list, v2: bool = False) -> int:
    """Effective mini-PoW bits for the next win."""
    import math

    if v2:
        return effective_pow_bits_v2(phase, recent_win_gaps)

    base_bits = phase["pow_bits"]

    if len(recent_win_gaps) < RETARGET_WINDOW:
        return base_bits

    window = recent_win_gaps[-RETARGET_WINDOW:]
    avg_gap = sum(window) / len(window)
    target_gap = phase["cooldown_seconds"]

    if avg_gap <= 0:
        ratio = float(2 ** MAX_DIFFICULTY_MULTIPLIER_BITS)
    else:
        ratio = target_gap / avg_gap

    if ratio <= 1:
        extra_bits = 0
    else:
        extra_bits = max(0, min(MAX_DIFFICULTY_MULTIPLIER_BITS, math.floor(math.log2(ratio))))

    return base_bits + extra_bits


# From this phase on the draw uses the last 8 hex digits of the seed.
SORTEIO_NOVO_A_PARTIR_DA_FASE = 2


def sorteio_do_seed(seed_hex: str, phase: dict) -> int:
    """Draw a number from 1 to range from the win seed."""
    trecho = seed_hex[-8:] if phase["phase"] >= SORTEIO_NOVO_A_PARTIR_DA_FASE else seed_hex[:8]
    return int(trecho, 16) % phase["range"] + 1
