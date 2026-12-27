"""Host bonus eligibility and rule activation heights.

From PRODUTOR_OBRIGATORIO_A_PARTIR_DA_ALTURA every block declares a producer.
A mint pays the host bonus only if the host address produced, within
JANELA_ELEGIBILIDADE_SEGUNDOS (block time), a block containing a mint from
another address that named it as host. Otherwise the miner receives the full
reward; total issuance does not change.
"""

# Activation heights. A rule applies to blocks at or above its height.
PRODUTOR_OBRIGATORIO_A_PARTIR_DA_ALTURA = 8
JANELA_ELEGIBILIDADE_SEGUNDOS = 30 * 24 * 3600

# v2 rules: phase, difficulty, fee and bonus come from the state of the previous
# block; difficulty retargets in both directions; low-s signatures inside blocks.
REGRAS_V2_A_PARTIR_DA_ALTURA = 27

# Host receipt signed by the host (host_pub, host_sig). 10**9 means not active.
RECIBO_HOST_A_PARTIR_DA_ALTURA = 1000000000


# A mint may carry `ref`, the hash of one of the last JANELA_REF blocks, and is
# computed on top of it instead of the parent.
JANELA_REF_A_PARTIR_DA_ALTURA = 31
JANELA_REF = 32

# Minimum transfer fee (the larger of the phase fee and TAXA_MINIMA_MICRO, taken
# from the amount sent). A mint uses a recycled coin whenever one is available,
# and new coins only within the supply cap.
TAXA_MINIMA_A_PARTIR_DA_ALTURA = 61
TAXA_MINIMA_MICRO = 1_000

V22_A_PARTIR_DA_ALTURA = 1158
ML_DSA_DESLIGADO_A_PARTIR_DA_ALTURA = 10 ** 9
SO_V2_RECEBE_VITORIA_A_PARTIR_DA_ALTURA = 10 ** 9
LEGADO_SO_PARA_V2_A_PARTIR_DA_ALTURA = 10 ** 9


# Difficulty rule: an older base of the window counts at most FOLGA_REF_BITS easier than the block,
# the difficulty drops after a long time without wins, and every phase has the absolute floor.
DIF_TEMPO_A_PARTIR_DA_ALTURA = 1180


def dif_tempo(height):
    return height >= DIF_TEMPO_A_PARTIR_DA_ALTURA

# Block template and weight by expected work: each win is bound to a template (parent, height,
# producer, ordinary transactions) and only weighs in the block built from that template.
MOLDE_A_PARTIR_DA_ALTURA = 1200


def molde(height):
    return height >= MOLDE_A_PARTIR_DA_ALTURA

# Priority tip: optional "tip" field (micro-AMEIXA) in a transfer2; it leaves the sender's balance together
# with the amount and goes to the recycling pool, like the fee.
GORJETA_A_PARTIR_DA_ALTURA = 1220


def gorjeta(height):
    return height >= GORJETA_A_PARTIR_DA_ALTURA



def v22(height):
    return height >= V22_A_PARTIR_DA_ALTURA


def ml_dsa_desligado(height):
    return height >= ML_DSA_DESLIGADO_A_PARTIR_DA_ALTURA


def so_v2_recebe_vitoria(height):
    return height >= SO_V2_RECEBE_VITORIA_A_PARTIR_DA_ALTURA


def legado_so_para_v2(height):
    return height >= LEGADO_SO_PARA_V2_A_PARTIR_DA_ALTURA


def taxa_minima_micro(height):
    return TAXA_MINIMA_MICRO if height >= TAXA_MINIMA_A_PARTIR_DA_ALTURA else 0


def reciclagem_imediata(height):
    return height >= TAXA_MINIMA_A_PARTIR_DA_ALTURA


def usa_janela_ref(height):
    return height >= JANELA_REF_A_PARTIR_DA_ALTURA


def exige_produtor(height):
    return height >= PRODUTOR_OBRIGATORIO_A_PARTIR_DA_ALTURA


def regras_v2(height):
    return height >= REGRAS_V2_A_PARTIR_DA_ALTURA


def exige_recibo_host(height):
    return height >= RECIBO_HOST_A_PARTIR_DA_ALTURA


def mensagem_recibo(host, dst, seed, nonce):
    return f"ameixa-recibo-host:{host}:{dst}:{seed}:{nonce}".encode()


def assinar_recibo(carteira_do_host, dst, seed, nonce):
    msg = mensagem_recibo(carteira_do_host.address, dst, seed, nonce)
    return carteira_do_host.pub_hex(), carteira_do_host.sign(msg).hex()


def tem_campos_de_recibo(tx):
    return isinstance(tx, dict) and ("host_pub" in tx or "host_sig" in tx)


def recibo_valido(tx):
    try:
        import hashlib
        from ecdsa import VerifyingKey, SECP256k1
        from ledger.limits import assinatura_baixo_s
        host, pub, sig = tx.get("host"), tx.get("host_pub"), tx.get("host_sig")
        if not (isinstance(host, str) and host and isinstance(pub, str) and isinstance(sig, str)):
            return False
        pub_b, sig_b = bytes.fromhex(pub), bytes.fromhex(sig)
        if len(pub_b) != 64 or len(sig_b) != 64:
            return False
        if "AMEIXA" + hashlib.sha256(pub_b).hexdigest()[:40] != host:
            return False
        if not assinatura_baixo_s(sig_b):
            return False
        if not (isinstance(tx.get("dst"), str) and isinstance(tx.get("seed"), str) and isinstance(tx.get("nonce"), str)):
            return False
        vk = VerifyingKey.from_string(pub_b, curve=SECP256k1, hashfunc=hashlib.sha256)
        vk.verify(sig_b, mensagem_recibo(host, tx["dst"], tx["seed"], tx["nonce"]))
        return True
    except Exception:
        return False


def hospedagem_conta(tx, height):
    if height is None or not exige_recibo_host(height):
        return True
    return recibo_valido(tx)


def regras_estritas(height):
    return exige_produtor(height)


def prioridade_bloco(producer, txs, height=None):
    if not isinstance(producer, str):
        return 0
    n = 0
    for tx in txs or []:
        if (isinstance(tx, dict) and tx.get("type") in ("mint", "mint2")
                and tx.get("host") == producer and tx.get("dst") != producer
                and hospedagem_conta(tx, height)):
            n += 1
    return n


def bloco_conta_para_elegibilidade(producer, txs, height=None):
    return prioridade_bloco(producer, txs, height) > 0


def registrar_bloco(prod_last, height, block_ts, producer, txs):
    if exige_produtor(height) and bloco_conta_para_elegibilidade(producer, txs, height):
        prod_last[producer] = block_ts


def host_recebe_bonus(prod_last, host, height, block_ts):
    """True if the host produced an eligible block within the eligibility window."""
    if not exige_produtor(height):
        return True
    ultimo = prod_last.get(host)
    return ultimo is not None and 0 <= (block_ts - ultimo) <= JANELA_ELEGIBILIDADE_SEGUNDOS


def mensagem_assinatura(blk):
    return f"ameixa-bloco:{blk['hash']}".encode()


def assinatura_valida(blk):
    """Check the producer signature of a block."""
    from ecdsa import VerifyingKey, SECP256k1, BadSignatureError
    import hashlib
    producer = blk.get("producer")
    pub, sig = blk.get("producer_pub"), blk.get("producer_sig")
    if not (isinstance(producer, str) and isinstance(pub, str) and isinstance(sig, str)):
        return False
    try:
        pub_b = bytes.fromhex(pub)
        sig_b = bytes.fromhex(sig)
        if len(pub_b) != 64 or len(sig_b) != 64:
            return False
        if "AMEIXA" + hashlib.sha256(pub_b).hexdigest()[:40] != producer:
            return False
        vk = VerifyingKey.from_string(pub_b, curve=SECP256k1, hashfunc=hashlib.sha256)
        msg = mensagem_assinatura(blk)
        vk.verify(sig_b, msg)
        return True
    except Exception:
        return False
