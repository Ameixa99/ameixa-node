"""Block template and weight by expected work.

From producers.MOLDE_A_PARTIR_DA_ALTURA every win (mint2) carries the template of the block it was mined
for: parent (`ref`), `template_height`, `template_producer` and `commons_root` (the transactions that are
not wins, in block order). The seed is computed over the template id. Two independent checks:

- payment: the template is recent (parent inside the reference window) and the seed and draw match;
- weight: the template is exactly the one of the block holding the win. Only then it adds W = R << b.

The weight of a block depends only on its content: the block declares `weight_unit` (W), which consensus
checks against the state during validation, and which wins weigh is decided from the block's own fields.
"""

import collections
import hashlib
import json
import re

import protocol
from ledger import producers as produtores

DOMINIO_COMUNS = b"AMEIXA-COMMONS-1"
DOMINIO_MOLDE = b"AMEIXA-TEMPLATE-1"
DOMINIO_ASSINATURA = b"AMEIXA-TEMPLATE-SIG-1"

CAMPOS = ("ref", "template_height", "template_producer", "commons_root")
TIPOS_VITORIA = ("mint", "mint2")

# largest possible W: range of the last phase (4000) with the cap on counted bits (48)
W_MAX = 4000 << 48

_RE_HASH = re.compile(r"[0-9a-f]{64}")
_RE_ENDERECO = re.compile(r"[0-9A-Za-z]{1,64}")


def eh_vitoria(tx):
    return isinstance(tx, dict) and tx.get("type") in TIPOS_VITORIA


def comuns(txs):
    """The block transactions that are not wins, in their order."""
    return [t for t in (txs or ()) if isinstance(t, dict) and not eh_vitoria(t)]


def _wtxid_bytes(tx):
    # the same text as rules_v2.wtxid: json.dumps with the default CPython separators
    return hashlib.sha256(json.dumps(tx, sort_keys=True).encode()).digest()


def raiz_comuns(txs_comuns):
    """sha256(b"AMEIXA-COMMONS-1" || u32(n) || wtxid(t1) || ... || wtxid(tn)), in hex."""
    h = hashlib.sha256()
    h.update(DOMINIO_COMUNS)
    h.update(len(txs_comuns).to_bytes(4, "big"))
    for tx in txs_comuns:
        h.update(_wtxid_bytes(tx))
    return h.hexdigest()


def molde_id(pai, altura, produtor, raiz):
    """Template id (32 bytes). `pai` and `raiz` in hex, `produtor` in ASCII."""
    rede = protocol.NETWORK_ID.encode("ascii")
    prod = produtor.encode("ascii")
    if not (1 <= len(rede) <= 64 and 1 <= len(prod) <= 64):
        raise ValueError("network or producer length outside the template format")
    if not (isinstance(altura, int) and not isinstance(altura, bool) and 0 <= altura < (1 << 64)):
        raise ValueError("height outside the template format")
    dados = (DOMINIO_MOLDE + bytes([len(rede)]) + rede + bytes.fromhex(protocol.GENESIS_HASH)
             + bytes.fromhex(pai) + altura.to_bytes(8, "big") + bytes([len(prod)]) + prod
             + bytes.fromhex(raiz))
    return hashlib.sha256(dados).digest()


def molde_id_hex(tx_ou_campos):
    c = tx_ou_campos
    return molde_id(c["ref"], c["template_height"], c["template_producer"], c["commons_root"]).hex()


def entrada_semente(id_hex, addr, numbers, nonce):
    """Seed input: molde_id_hex + addr + json.dumps(numbers, sort_keys=True) + nonce."""
    return id_hex + addr + json.dumps(numbers, sort_keys=True) + str(nonce)


def campos_validos(tx):
    """The 4 template fields are present and well formed (without checking that the template is recent)."""
    ref, alt, prod, raiz = (tx.get(k) for k in CAMPOS)
    return (isinstance(ref, str) and _RE_HASH.fullmatch(ref) is not None
            and isinstance(alt, int) and not isinstance(alt, bool) and 1 <= alt < (1 << 64)
            and isinstance(prod, str) and _RE_ENDERECO.fullmatch(prod) is not None
            and isinstance(raiz, str) and _RE_HASH.fullmatch(raiz) is not None)


def tem_algum_campo(tx):
    return any(k in tx for k in CAMPOS[1:])


def pesa(tx, blk, raiz_do_bloco):
    """The win weighs in this block: its template is exactly the block's."""
    return (tx.get("type") == "mint2" and tx.get("ref") == blk.get("prev_hash")
            and tx.get("template_height") == blk.get("height") and tx.get("template_producer") == blk.get("producer")
            and tx.get("commons_root") == raiz_do_bloco)


def semente_int(tx):
    try:
        v = int(tx.get("seed"), 16)
    except (TypeError, ValueError):
        return None
    return v if 0 <= v < (1 << 256) else None


def unidade_valida(w):
    return isinstance(w, int) and not isinstance(w, bool) and 1 <= w <= W_MAX


def unidade(phase_range, bits):
    """W = R << b (exact integer)."""
    return int(phase_range) << int(bits)


def vitorias_que_pesam(blk):
    raiz = raiz_comuns(comuns(blk.get("txs")))
    return [t for t in blk.get("txs") or () if isinstance(t, dict) and pesa(t, blk, raiz)]


def peso_novo(blk):
    """Block weight in the template comparison: 1 before the activation (two branches have one block per
    height, so that part cancels), 1 + k * W after it. A pruned header carries it (`template_weight`)."""
    h = blk.get("height", 0)
    if not produtores.molde(h):
        return 1
    if blk.get("pruned") is True:
        w = blk.get("template_weight", 1)
        return w if isinstance(w, int) and not isinstance(w, bool) and w >= 1 else 1
    w = blk.get("weight_unit")
    if not unidade_valida(w):
        return 1
    return 1 + len(vitorias_que_pesam(blk)) * w


def menor_semente(blk):
    """Lowest seed (256-bit integer) among the wins that weigh in the block, or None."""
    if not produtores.molde(blk.get("height", 0)) or blk.get("pruned") is True:
        return None
    vs = [semente_int(t) for t in vitorias_que_pesam(blk)]
    vs = [v for v in vs if v is not None]
    return min(vs) if vs else None


def sementes(blk):
    """Seeds (256-bit integers) of the wins that weigh in the block, in ascending order."""
    if not produtores.molde(blk.get("height", 0)) or blk.get("pruned") is True:
        return []
    vs = [semente_int(t) for t in vitorias_que_pesam(blk)]
    return sorted(v for v in vs if v is not None)


def comparar_sementes(a, b):
    """Compares two lists of seeds as multisets: the lowest seed that appears more times on one side than on
    the other decides. True (a), False (b) or None (equal). The same rule as Blockchain._sementes_decidem."""
    conta = collections.Counter(a)
    conta.subtract(b)
    difere = [s for s, n in conta.items() if n]
    if not difere:
        return None
    return conta[min(difere)] > 0


def chave_ordem(tx, blk, raiz):
    """Order of the wins in a block: first those that weigh, then those that only pay, each group by
    ascending seed."""
    return (0 if pesa(tx, blk, raiz) else 1, semente_int(tx) if semente_int(tx) is not None else 1 << 256)


def ordem_valida(blk):
    """Ordinary transactions first, then the wins in that order."""
    txs = blk.get("txs") or []
    raiz = raiz_comuns(comuns(txs))
    viu_vitoria = False
    ultima = None
    for t in txs:
        if eh_vitoria(t):
            viu_vitoria = True
            k = chave_ordem(t, blk, raiz)
            if ultima is not None and k < ultima:
                return False
            ultima = k
        elif viu_vitoria:
            return False
    return True


# ------------------------------------------------------------ template signature (outside consensus)

def mensagem_assinatura(id_bytes):
    return DOMINIO_ASSINATURA + id_bytes


def assinar(sk, id_bytes):
    """r || s (64 bytes) in lowercase hex, RFC 6979 nonce, low s. `sk` is an ecdsa.SigningKey or a Wallet."""
    from ledger import ecdsa_signer
    chave = getattr(sk, "_assinador", None) or ecdsa_signer.chave_privada(sk.privkey.secret_multiplier)
    return ecdsa_signer.assinar(chave, mensagem_assinatura(id_bytes)).hex()


_RE_128 = re.compile(r"[0-9a-f]{128}")
_N_SECP256K1 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def conferir_assinatura(molde):
    """Checks a published template: formats, key address, template id, low s and signature."""
    from ecdsa import VerifyingKey, SECP256k1, BadSignatureError
    pub, sig = molde.get("template_pub"), molde.get("template_sig")
    if not (isinstance(pub, str) and _RE_128.fullmatch(pub) and isinstance(sig, str) and _RE_128.fullmatch(sig)):
        return False
    if molde.get("template_producer") != "AMEIXA" + hashlib.sha256(bytes.fromhex(pub)).hexdigest()[:40]:
        return False
    try:
        if not campos_validos(molde):
            return False
        id_b = molde_id(molde["ref"], molde["template_height"], molde["template_producer"], molde["commons_root"])
    except (KeyError, ValueError):
        return False
    if molde.get("template_id") != id_b.hex():
        return False
    if int(sig[64:], 16) > _N_SECP256K1 // 2:
        return False
    try:
        vk = VerifyingKey.from_string(bytes.fromhex(pub), curve=SECP256k1, hashfunc=hashlib.sha256)
        return bool(vk.verify(bytes.fromhex(sig), mensagem_assinatura(id_b)))
    except (BadSignatureError, ValueError):
        return False
