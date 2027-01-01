"""Command-line wallet for keys kept outside the browser (large balances, offline backups).

    python tools/wallet_cli.py new <wallet file>
        creates a quantum-resistant wallet (AMEIXA1 address); the file is encrypted with a passphrase
    python tools/wallet_cli.py address <wallet file> [--index N]
    python tools/wallet_cli.py key <wallet file> [--index N]
        shows the key in the same form as the web wallet ("v2-..."), to import it there if wanted
        --index N: one wallet file holds many addresses, numbered 0, 1, 2, ... (0 is the address
        shown by `new`); every command that takes a wallet file accepts --index, so a service can
        give each customer an address of its own from a single file
    python tools/wallet_cli.py balance <address> [--node URL]
    python tools/wallet_cli.py upgrade <wallet file> [--node URL]
        moves the whole balance of an old key (typed, hidden) to the wallet's AMEIXA1 address
    python tools/wallet_cli.py send <wallet file> <to address> <amount> [--tip AMOUNT] [--node URL]
    python tools/wallet_cli.py prepare <from address> <to address> <amount> <request file> [--tip AMOUNT] [--node URL]
        --tip: optional priority tip, paid on top of the amount; when blocks are full, transfers
        with a higher tip per byte go first (default 0)
    python tools/wallet_cli.py sign <wallet file> <request file> <signed file> [--rescue]
    python tools/wallet_cli.py broadcast <signed file> [--node URL]
        a payment from a wallet kept on a computer that never connects: `prepare` (online, no key)
        writes what the payment needs to know from the network, `sign` (offline) signs it,
        `broadcast` (online, no key) sends the signed transaction and waits for its block
        sign uses the daily keys; it signs with the rescue key only when --rescue is given
    python tools/wallet_cli.py mine <wallet file> [--number N] [--wins N] [--node URL]
        mines with this computer: each try picks a number (random, or the one given with --number)
        and wins 1 AMEIXA when it is drawn; stops after --wins wins, or with Ctrl+C
    python tools/wallet_cli.py verify-win <transaction id> [--node URL]
        checks a win on this computer: downloads its block, checks its hash and the producer
        signature, links it through the headers to a checkpoint built into this program, then
        recomputes the seed, the drawn number, the block template and the weight and compares them
        with what the node answers on /api/v1/win (the phase is the node's; for a check that trusts
        no one, ask your own node with --node)

Options for services that run the wallet from their own programs:
    --json   prints the result as one line of JSON (new, address, balance, send, upgrade, prepare,
             sign, broadcast, verify-win)
    --yes    does not ask for confirmation (send, upgrade, sign)
             with --json, errors are also one line of JSON: {"error": <code>, "message": <text>}
             exit codes: 0 done, 1 error, 2 usage, 3 refused by the node, 4 node unreachable
    AMEIXA_WALLET_PASSPHRASE_FILE=<file>   reads the passphrase from the first line of that file
             instead of asking for it (keep the file readable only by its owner)

The key never leaves this computer: only signed transactions are sent to the node."""
import getpass
import http.client
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import protocol  # noqa: E402
from ledger import pq, rules_v2 as regras_v2, win_check  # noqa: E402
from ledger.block import Block  # noqa: E402
from ledger import producers as produtores  # noqa: E402
from ledger.phases import MICRO_PER_COIN, PHASES, sorteio_do_seed  # noqa: E402
from ledger.pow_hash import memory_hard_hexdigest  # noqa: E402
from release import signing as assinatura  # noqa: E402
from wallet.wallet import Wallet  # noqa: E402

NO_PADRAO = "http://127.0.0.1:8000"
MINIMO_PARA_MOVER_MICRO = 10000


class ErroCarteira(SystemExit):
    """A stop with a known reason: a short code for programs, a sentence for people."""

    def __init__(self, codigo, texto, saida=1, **dados):
        super().__init__(texto)
        self.codigo, self.texto, self.saida, self.dados = codigo, texto, saida, dados


def _erro(codigo, texto, saida=1, **dados):
    raise ErroCarteira(codigo, texto, saida, **dados)


def _recusada(r, modelo):
    motivo = r.get("reason") or r.get("motivo") or r
    _erro("rejected", modelo % motivo, 3, reason=str(motivo))


def _no(args):
    if "--node" in args:
        i = args.index("--node")
        url = args[i + 1]
        del args[i:i + 2]
        return url.rstrip("/")
    return NO_PADRAO


def _get(no, rota):
    with urllib.request.urlopen(no + rota, timeout=30) as r:
        return json.load(r)


def _post(no, tx):
    req = urllib.request.Request(no + "/api/v1/mint", data=json.dumps({"tx": tx}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.load(e)
        except ValueError:
            return {"status": False, "reason": "HTTP %d" % e.code}


def _senha(confirmar=False):
    arquivo = os.environ.get("AMEIXA_WALLET_PASSPHRASE_FILE")
    if arquivo:
        try:
            with open(arquivo, encoding="utf-8") as f:
                s = f.readline().rstrip("\r\n")
        except OSError:
            _erro("passphrase_file", "Cannot read the passphrase file.")
        if confirmar and len(s) < 12:
            _erro("short_passphrase", "Use a passphrase with at least 12 characters.")
        return s
    s = getpass.getpass("Wallet passphrase: ")
    if confirmar:
        if len(s) < 12:
            _erro("short_passphrase", "Use a passphrase with at least 12 characters.")
        if getpass.getpass("Passphrase again: ") != s:
            _erro("passphrase_mismatch", "The passphrases do not match.")
    return s


def _abrir(arquivo):
    try:
        return pq.ChavesV2(assinatura.ler_seed(arquivo, _senha()))
    except FileNotFoundError:
        _erro("wallet_not_found", "Wallet file not found.")
    except Exception:
        _erro("wrong_passphrase", "Wrong passphrase or damaged wallet file.")


def _indice(args):
    v = _opcao(args, "--index")
    if v is None:
        return 0
    if not 0 <= v < 2 ** 31:
        _erro("invalid_number", "--index must be between 0 and 2147483647.")
    return v


def _chaves(arquivo, indice):
    """Keys of address number `indice` of a wallet file: 0 is the file's own key; the others are
    derived from it (pq.semente_indice), so one file and one passphrase hold all of them."""
    k = _abrir(arquivo)
    return k if indice == 0 else pq.ChavesV2(pq.semente_indice(k.seed, indice))


def _gorjeta(args):
    if "--tip" in args:
        i = args.index("--tip")
        if i + 1 >= len(args):
            _erro("invalid_amount", "--tip needs an amount.")
        micro = _micro(args[i + 1])
        del args[i:i + 2]
        return micro
    return 0


def _moedas(micro):
    return "%d.%06d" % divmod(micro, MICRO_PER_COIN)


def _micro(texto):
    inteiro, _, frac = texto.strip().partition(".")
    if not inteiro.isdigit() or (frac and (not frac.isdigit() or len(frac) > 6)):
        _erro("invalid_amount", "Invalid amount.")
    return int(inteiro) * MICRO_PER_COIN + int(frac.ljust(6, "0") or 0)


def _acompanhar(no, endereco, txid):
    """Waits until this exact transaction (by its id) is in a block in the address history.
    Returns the block height, or None if it is not there yet."""
    for _ in range(60):
        time.sleep(2)
        for e in _get(no, "/api/v1/address/%s?limit=50" % endereco).get("txs", []):
            if regras_v2.txid(e["tx"]) == txid:
                return e["height"]
    return None


def _rede(no):
    info = _get(no, "/api/v1/mining_info")
    if info.get("v22") is not True:
        _erro("v2_not_active", "The network does not accept AMEIXA1 addresses yet.")
    return info


def _enviar_v2(no, k, conteudo):
    info = _rede(no)
    dados = _get(no, "/api/v1/address/" + k.address)
    if info.get("daily_off") is True:
        print("Signing with the rescue key (takes a few seconds)...")
        tx = regras_v2.montar_resgate(k, conteudo)
    else:
        tx = regras_v2.montar(k, conteudo, dados.get("registered") is True)
    return _post(no, tx), tx


PEDIDO_TIPO = "ameixa-payment-request"
ASSINADA_TIPO = "ameixa-signed-transaction"


def _ler_json(caminho, tipo):
    try:
        with open(caminho) as f:
            d = json.load(f)
    except (OSError, ValueError):
        _erro("bad_file", "Cannot read %s." % caminho)
    if not isinstance(d, dict) or d.get("kind") != tipo:
        _erro("bad_file", "%s is not a %s file." % (caminho, tipo))
    return d


def _gravar_json(caminho, dados):
    if os.path.exists(caminho):
        _erro("file_exists", "The file already exists; nothing was changed.")
    with open(caminho, "x") as f:
        json.dump(dados, f, indent=1, sort_keys=True)
        f.write("\n")


def _opcao(args, nome):
    if nome in args:
        i = args.index(nome)
        try:
            valor = int(args[i + 1])
        except (IndexError, ValueError):
            _erro("invalid_number", "%s needs a whole number." % nome)
        del args[i:i + 2]
        return valor
    return None


def _info_valida(info):
    return isinstance(info, dict) and isinstance(info.get("prev_hash"), str) and isinstance(info.get("pow_bits"), int)


_CAMPOS_DA_REGRA = ("prev_hash", "pow_bits", "phase", "range", "ref_slack_bits", "recent_bits", "recent", "template")


def _molde_de(info):
    """The block template of the next block, with its id recomputed here; None if
    there is none or the id does not match its fields."""
    from ledger import template as molde
    m = info.get("template") if isinstance(info, dict) else None
    if not isinstance(m, dict) or not molde.campos_validos(m) or not molde.conferir_assinatura(m):
        return None
    try:
        id_hex = molde.molde_id_hex(m)
    except (ValueError, KeyError):
        return None
    return dict(m, id_hex=id_hex) if id_hex == m.get("template_id") else None


def _regras_mudaram(a, b):
    """The target can change without a new block (difficulty drops with time without wins)."""
    return any(a.get(c) != b.get(c) for c in _CAMPOS_DA_REGRA)


def _tentar(no, endereco, numero, info):
    """One try, as the web wallet does it: search for a seed under the target, then the draw decides.
    Returns ("win", content to sign, info) or ("lose", drawn number, info)."""
    cur = info
    base, bits_base, fase_base = cur["prev_hash"], cur["pow_bits"], cur["phase"]
    molde_ = _molde_de(cur)
    if molde_:
        base = molde_["ref"]

    def bits(p):
        if not (p.get("window") and p["phase"] == fase_base):
            return p["pow_bits"]
        folga, rb, recent = p.get("ref_slack_bits"), p.get("recent_bits"), p.get("recent")
        if isinstance(folga, int) and isinstance(rb, list) and isinstance(recent, list):
            # same rule as consensus: the bits stored for this base, at most `folga` easier than now
            i = recent.index(base) if base in recent else -1
            par = rb[i] if 0 <= i < len(rb) else None
            if not (isinstance(par, list) and len(par) == 2 and par[0] == p["phase"] and par[1] < p["pow_bits"]):
                return p["pow_bits"]
            return max(par[1], p["pow_bits"] - folga)
        return bits_base

    alvo = 1 << (256 - bits(cur))
    nonce = random.randrange(2 ** 31)
    checado = time.monotonic()
    while True:
        dados = (molde_["id_hex"] if molde_ else base) + endereco + json.dumps([numero]) + str(nonce)
        seed = memory_hard_hexdigest(dados.encode())
        if int(seed, 16) < alvo:
            sorteado = sorteio_do_seed(seed, {"phase": cur["phase"], "range": cur["range"]})
            if sorteado != numero:
                return "lose", sorteado, cur
            try:
                novo = _get(no, "/api/v1/mining_info")
                if _info_valida(novo):
                    cur = novo
            except Exception:
                pass
            base_ok = base in cur.get("recent", []) if cur.get("window") else cur["prev_hash"] == base
            ainda = sorteio_do_seed(seed, {"phase": cur["phase"], "range": cur["range"]}) == numero
            if base_ok and int(seed, 16) < (1 << (256 - bits(cur))) and ainda:
                conteudo = {"type": "mint2", "dst": endereco, "amount": 1, "numbers": [numero],
                            "seed": seed, "nonce": str(nonce)}
                if cur.get("recycled") is True:
                    conteudo["recycled"] = True
                if molde_:
                    conteudo.update({k: molde_[k] for k in ("ref", "template_height", "template_producer", "commons_root")})
                elif cur.get("window"):
                    conteudo["ref"] = base
                return "win", conteudo, cur
            if not base_ok:
                base, bits_base, fase_base = cur["prev_hash"], cur["pow_bits"], cur["phase"]
            if cur.get("template") or molde_:
                molde_ = _molde_de(cur)
                if molde_:
                    base = molde_["ref"]
            if not 1 <= numero <= cur["range"]:
                return "lose", None, cur
            alvo = 1 << (256 - bits(cur))
        nonce += 1
        if time.monotonic() - checado > 1:
            checado = time.monotonic()
            try:
                novo = _get(no, "/api/v1/mining_info")
            except Exception:
                novo = None
            if _info_valida(novo) and _regras_mudaram(novo, cur):
                cur = novo
                if not (cur.get("window") and base in cur.get("recent", [])):
                    base, bits_base, fase_base = cur["prev_hash"], cur["pow_bits"], cur["phase"]
                novo_molde = _molde_de(cur)
                if (novo_molde or molde_) and (not molde_ or not novo_molde or novo_molde["id_hex"] != molde_["id_hex"]):
                    molde_ = novo_molde
                    if molde_:
                        base, bits_base, fase_base = molde_["ref"], cur["pow_bits"], cur["phase"]
                alvo = 1 << (256 - bits(cur))
                if not 1 <= numero <= cur["range"]:
                    return "lose", None, cur


def minerar(no, k, numero_fixo=None, vitorias=None, saida=print):
    info = _rede(no)
    ganhas = tentativa = 0
    saida("Mining to %s. Press Ctrl+C to stop." % k.address)
    try:
        while vitorias is None or ganhas < vitorias:
            numero = numero_fixo if numero_fixo is not None else random.randint(1, info["range"])
            if not 1 <= numero <= info["range"]:
                _erro("number_out_of_range", "In phase %d the number must be between 1 and %d." % (info["phase"], info["range"]))
            tentativa += 1
            resultado, valor, info = _tentar(no, k.address, numero, info)
            if resultado == "lose":
                if valor is not None:
                    saida("Try %d: your number %d, drawn %d." % (tentativa, numero, valor))
                continue
            r, _ = _enviar_v2(no, k, valor)
            if r.get("status"):
                ganhas += 1
                saida("Try %d: your number %d was drawn. You won 1 AMEIXA%s." % (
                    tentativa, numero, "" if r.get("confirmado") else " (waiting for the block)"))
                espera = int(info.get("cooldown_seconds", 60)) + 2
                if vitorias is None or ganhas < vitorias:
                    saida("Next try in %d s (each address waits between wins in this phase)." % espera)
                    time.sleep(espera)
            else:
                saida("Try %d: the win was not accepted (%s). Trying again." % (
                    tentativa, r.get("motivo") or r.get("reason") or r.get("error")))
                time.sleep(5)
            info = _rede(no)
    except KeyboardInterrupt:
        saida("Stopped.")
    saida("Wins this session: %d" % ganhas)
    return ganhas


def _relatar(no, endereco, txid, como_json):
    if not como_json:
        print("Sent. Transaction id: %s\nWaiting for the block..." % txid)
    altura = _acompanhar(no, endereco, txid)
    if altura is None:
        _fim(como_json, "Still waiting; check the transaction id later.", txid=txid, status="pending")
    else:
        _fim(como_json, "Done. In block %d." % altura, txid=txid, status="in_block", height=altura)


def _flag(args, nome):
    if nome in args:
        args.remove(nome)
        return True
    return False


def _fim(como_json, texto, **dados):
    print(json.dumps(dados, sort_keys=True) if como_json else texto)


def _confirmar(sim):
    if not sim and input("Type YES to confirm: ").strip() != "YES":
        _erro("cancelled", "Cancelled; nothing was sent.")


CAMPOS_VITORIA = ("type", "address", "template", "producer", "producer_signature_valid", "seed", "seed_valid",
                  "phase", "range", "picked_number", "drawn_number", "match", "counts_toward_weight", "weight")
LOTE_CABECALHOS = 2000


def ancorar_bloco(no, altura, hash_bloco):
    """Height of the embedded checkpoint the block is linked to through headers the node sends (each header
    checked by its own hash, heights in order, each one pointing to the one before, every checkpoint on the way
    matching); None when the block is above every checkpoint. Raises ErroCarteira when the headers do not
    check out."""
    alvos = sorted(a for a in protocol.CHECKPOINTS if a >= altura)
    if not alvos:
        return None
    alvo, esperado, anterior = alvos[0], altura, None
    while esperado <= alvo:
        lote = _get(no, "/p2p/chain/headers?from=%d&limit=%d" % (esperado, min(LOTE_CABECALHOS, alvo - esperado + 1)))
        if not isinstance(lote, list) or not lote:
            _erro("bad_headers", "The node did not send the headers up to the checkpoint.")
        for c in lote:
            if esperado > alvo:
                break
            try:
                b = Block.from_dict(c)
                certo = b.verify(checar_futuro=False) and b.height == esperado and b.block_hash == c.get("hash")
            except Exception:
                certo = False
            if not certo or (anterior is not None and b.prev_hash != anterior):
                _erro("bad_headers", "A header sent by the node does not check out.")
            if esperado in protocol.CHECKPOINTS and b.block_hash != protocol.CHECKPOINTS[esperado]:
                _erro("not_anchored", "The headers sent by the node do not lead to the checkpoint at height %d." % esperado)
            if esperado == altura and b.block_hash != hash_bloco:
                _erro("not_anchored", "The block of this win is not the one in the checkpointed chain.")
            anterior, esperado = b.block_hash, esperado + 1
    return alvo


def verificar_vitoria(no, txid):
    """(local values, node answer, fields that differ). Raises ErroCarteira when the win cannot be checked."""
    if len(txid) != 64 or any(c not in "0123456789abcdef" for c in txid):
        _erro("invalid_txid", "A transaction id has 64 hex characters (0-9, a-f).")
    try:
        t = _get(no, "/api/v1/tx/" + txid)
        resposta = _get(no, "/api/v1/win/" + txid)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            _erro("not_found", "No win with this id in the node's best chain.")
        raise
    blk = _get(no, "/api/v1/block/%d" % t["height"])
    if blk.get("hash") != t.get("block_hash") or blk.get("hash") != resposta.get("block_hash"):
        _erro("chain_changed", "The node changed its best chain while checking; run it again.")
    try:
        bloco_ok = Block.from_dict(blk).verify()
    except Exception:
        bloco_ok = False
    if not bloco_ok:
        _erro("bad_block", "The block sent by the node does not match its own hash.")
    tx = next((x for x in blk.get("txs") or [] if isinstance(x, dict) and regras_v2.txid(x) == txid), None)
    if tx is None or tx.get("type") not in win_check.TIPOS:
        _erro("not_found", "The block sent by the node does not hold this win.")
    fase = next((f for f in PHASES if f["phase"] == resposta.get("phase")), None)
    if fase is None:
        _erro("bad_answer", "The node answered an unknown phase.")
    local = win_check.details(tx, blk, fase)
    difere = [k for k in CAMPOS_VITORIA if local.get(k) != resposta.get(k)]
    local["anchored_to"] = ancorar_bloco(no, blk["height"], blk["hash"])
    return local, resposta, difere


def assinatura_do_produtor_ok(local, altura):
    """A block that has a producer needs a valid producer signature; from the height where the rule requires a
    producer, a block without one is not valid either."""
    if local["producer_signature_valid"] is None:
        return not produtores.exige_produtor(altura)
    return local["producer_signature_valid"] is True


def main(argv):
    args = list(argv[1:])
    if any(a in ("-h", "--help") for a in args):
        print(__doc__)
        return
    no = _no(args)
    como_json, sim = _flag(args, "--json"), _flag(args, "--yes")
    resgate = _flag(args, "--rescue")
    indice, gorjeta = _indice(args), _gorjeta(args)
    if not args:
        _erro("usage", __doc__, saida=2)
    cmd = args[0]
    if cmd == "new" and len(args) == 2:
        if os.path.exists(args[1]):
            _erro("file_exists", "The file already exists; nothing was changed.")
        seed = os.urandom(32)
        assinatura.gravar_seed(args[1], seed, _senha(True))
        endereco = pq.ChavesV2(seed).address
        _fim(como_json, "Wallet created: %s\nAddress: %s\nKeep a copy of the file and the passphrase in a safe place: "
             "without both the coins cannot be moved." % (args[1], endereco), file=args[1], address=endereco)
    elif cmd == "address" and len(args) == 2:
        endereco = _chaves(args[1], indice).address
        _fim(como_json, endereco, address=endereco, index=indice)
    elif cmd == "key" and len(args) == 2:
        print("v2-" + _chaves(args[1], indice).seed.hex())
    elif cmd == "balance" and len(args) == 2:
        d = _get(no, "/api/v1/address/" + args[1])
        _fim(como_json, "%s AMEIXA (nonce %d)" % (_moedas(d.get("balance_micro", 0)), d.get("nonce", 0)),
             address=args[1], balance_micro=d.get("balance_micro", 0), nonce=d.get("nonce", 0))
    elif cmd == "upgrade" and len(args) == 2:
        k = _chaves(args[1], indice)
        _rede(no)
        texto = getpass.getpass("Old key (64 hex characters, hidden): ").strip()
        try:
            antiga = Wallet.from_seed(texto)
        except Exception:
            _erro("invalid_old_key", "This is not a valid old key.")
        d = _get(no, "/api/v1/address/" + antiga.address)
        saldo, nonce = d.get("balance_micro", 0), d.get("nonce", 0)
        print("Old address %s: %s AMEIXA" % (antiga.address, _moedas(saldo)))
        if saldo < MINIMO_PARA_MOVER_MICRO:
            _erro("nothing_to_move", "Nothing to move (less than 0.01).")
        print("Moving everything to %s" % k.address, file=sys.stderr if como_json else sys.stdout)
        _confirmar(sim)
        msg = ("%s->%s:%d:%d" % (antiga.address, k.address, saldo, nonce)).encode()
        tx = {"type": "transfer", "src": antiga.address, "dst": k.address, "amount": saldo, "nonce": nonce,
              "pub": antiga.pub_hex(), "sig": antiga.sign(msg).hex(), "msg": msg.hex()}
        r = _post(no, tx)
        if not r.get("status"):
            _recusada(r, "Not accepted (%s). Nothing was lost; try again later.")
        _relatar(no, antiga.address, regras_v2.txid(tx), como_json)
    elif cmd == "mine" and len(args) >= 2:
        numero, vitorias = _opcao(args, "--number"), _opcao(args, "--wins")
        if len(args) != 2:
            _erro("usage", __doc__, saida=2)
        minerar(no, _chaves(args[1], indice), numero, vitorias)
    elif cmd == "prepare" and len(args) == 5:
        de, para, micro = args[1], args[2], _micro(args[3])
        if not pq.is_v2_address(de):
            _erro("invalid_address", "The sending address must be an AMEIXA1 address.")
        if not regras_v2.endereco_valido(para) or para == de:
            _erro("invalid_address", "Invalid destination address.")
        info = _rede(no)
        if info.get("network") != protocol.NETWORK_ID or info.get("genesis_hash") != protocol.GENESIS_HASH:
            _erro("wrong_network", "That node is on another network.")
        d = _get(no, "/api/v1/address/" + de)
        pedido = {"kind": PEDIDO_TIPO, "network": protocol.NETWORK_ID, "genesis_hash": protocol.GENESIS_HASH,
                  "tx": dict({"type": "transfer2", "src": de, "dst": para, "amount": micro, "nonce": d.get("nonce", 0)},
                             **({"tip": gorjeta} if gorjeta else {})),
                  "registered": d.get("registered") is True, "rescue": info.get("daily_off") is True}
        _gravar_json(args[4], pedido)
        _fim(como_json, "Request written to %s: %s AMEIXA from %s to %s (nonce %d). Take it to the offline computer "
             "and run sign." % (args[4], _moedas(micro), de, para, pedido["tx"]["nonce"]),
             file=args[4], src=de, dst=para, amount_micro=micro, nonce=pedido["tx"]["nonce"])
    elif cmd == "sign" and len(args) == 4:
        pedido = _ler_json(args[2], PEDIDO_TIPO)
        if pedido.get("network") != protocol.NETWORK_ID or pedido.get("genesis_hash") != protocol.GENESIS_HASH:
            _erro("wrong_network", "The request is for another network.")
        tx = pedido.get("tx")
        if not (isinstance(tx, dict) and set(tx) - {"tip"} == {"type", "src", "dst", "amount", "nonce"} and tx["type"] == "transfer2"
                and ("tip" not in tx or (isinstance(tx["tip"], int) and not isinstance(tx["tip"], bool) and tx["tip"] > 0))
                and regras_v2.endereco_valido(tx["dst"]) and isinstance(tx["amount"], int)
                and not isinstance(tx["amount"], bool) and tx["amount"] > 0
                and isinstance(tx["nonce"], int) and not isinstance(tx["nonce"], bool) and tx["nonce"] >= 0):
            _erro("bad_file", "The request is not a valid payment.")
        k = _chaves(args[1], indice)
        if tx["src"] != k.address:
            _erro("wrong_wallet", "The request is for %s, not for this wallet (%s)." % (tx["src"], k.address))
        if pedido.get("rescue") is True and not resgate:
            _erro("rescue_needed", "The request says the network accepts only the rescue key now. Check this on a "
                  "trusted source and, if it is right, run sign again with --rescue.")
        caminho = "rescue key (SLH-DSA)" if resgate else "daily keys (ECDSA + ML-DSA-65)"
        print("Signing %s AMEIXA to %s%s with the %s" % (_moedas(tx["amount"]), tx["dst"],
              " (tip %s AMEIXA)" % _moedas(tx["tip"]) if tx.get("tip") else "", caminho),
              file=sys.stderr if como_json else sys.stdout)
        _confirmar(sim)
        if resgate:
            assinada = regras_v2.montar_resgate(k, dict(tx))
        else:
            assinada = regras_v2.montar(k, dict(tx), pedido.get("registered") is True)
        if not regras_v2.canonica(assinada):
            _erro("bad_file", "The request is not a valid payment.")
        txid = regras_v2.txid(assinada)
        _gravar_json(args[3], {"kind": ASSINADA_TIPO, "network": protocol.NETWORK_ID, "txid": txid, "tx": assinada})
        _fim(como_json, "Signed transaction written to %s (transaction id %s). Take it to the online computer and "
             "run broadcast." % (args[3], txid), file=args[3], txid=txid)
    elif cmd == "broadcast" and len(args) == 2:
        d = _ler_json(args[1], ASSINADA_TIPO)
        tx = d.get("tx")
        if d.get("network") != protocol.NETWORK_ID or not regras_v2.eh_v2(tx) or not regras_v2.canonica(tx):
            _erro("bad_file", "The file does not hold a valid signed transaction.")
        r = _post(no, tx)
        if not r.get("status"):
            _recusada(r, "Not accepted (%s). Nothing was lost.")
        _relatar(no, regras_v2.dono(tx), regras_v2.txid(tx), como_json)
    elif cmd == "send" and len(args) == 4:
        k = _chaves(args[1], indice)
        para, micro = args[2], _micro(args[3])
        if not regras_v2.endereco_valido(para):
            _erro("invalid_address", "Invalid destination address.")
        nonce = _get(no, "/api/v1/address/" + k.address).get("nonce", 0)
        print("Sending %s AMEIXA to %s%s" % (_moedas(micro), para, " (tip %s AMEIXA)" % _moedas(gorjeta) if gorjeta else ""),
              file=sys.stderr if como_json else sys.stdout)
        _confirmar(sim)
        conteudo = {"type": "transfer2", "src": k.address, "dst": para, "amount": micro, "nonce": nonce}
        if gorjeta:
            conteudo["tip"] = gorjeta
        r, tx = _enviar_v2(no, k, conteudo)
        if not r.get("status"):
            _recusada(r, "Not accepted (%s). Nothing was lost.")
        _relatar(no, k.address, regras_v2.txid(tx), como_json)
    elif cmd == "verify-win" and len(args) == 2:
        local, resposta, difere = verificar_vitoria(no, args[1])
        ok = (not difere and local["seed_valid"] and local["match"]
              and assinatura_do_produtor_ok(local, resposta.get("height")))
        if como_json:
            print(json.dumps({"txid": args[1], "ok": ok, "differs": difere, "local": local,
                              "height": resposta.get("height"), "block_hash": resposta.get("block_hash"),
                              "confirmations": resposta.get("confirmations"),
                              "anchored_to_checkpoint": local["anchored_to"]}, sort_keys=True))
        else:
            tpl = local["template"]
            linhas = [
                ("Block", "#%s %s (hash checked)" % (resposta.get("height"), resposta.get("block_hash"))),
                ("Template", "height %s, producer %s" % (tpl["template_height"], tpl["template_producer"]) if tpl else ""),
                ("Producer signature", "" if local["producer_signature_valid"] is None
                 else "valid" if local["producer_signature_valid"] else "invalid"),
                ("Seed", "%s (%s)" % (local["seed"], "valid" if local["seed_valid"] else "invalid")),
                ("Drawn number", local["drawn_number"]),
                ("Picked number", local["picked_number"]),
                ("Match", "yes" if local["match"] else "no"),
                ("Paid", "yes" if resposta.get("paid") else "no"),
                ("Counts toward chain weight", "yes (weight %d)" % local["weight"] if local["counts_toward_weight"] else "no"),
                ("Phase", "%s (range %s, as the node counts the coins mined)" % (local["phase"], local["range"])),
                ("Chain", "linked by headers to the checkpoint at height %d" % local["anchored_to"]
                 if local["anchored_to"] is not None
                 else "above the last checkpoint: this part trusts the node you asked"),
            ]
            for k, v in linhas:
                print("%-27s %s" % (k + ":", v))
            print("Same result as the node." if not difere else "DIFFERENT from the node: " + ", ".join(difere))
        if not ok:
            sys.exit(1)
    else:
        _erro("usage", __doc__, saida=2)


def principal(argv):
    """Runs a command. With --json every outcome, errors included, is one line of JSON on stdout:
    {"error": <code>, "message": <text>, ...}. Exit codes: 0 done, 1 error, 2 usage, 3 refused by
    the node, 4 node unreachable."""
    como_json = "--json" in argv[1:]
    try:
        main(argv)
    except ErroCarteira as e:
        if como_json:
            texto = "Unknown command or wrong arguments; see --help." if e.codigo == "usage" else e.texto
            print(json.dumps(dict(e.dados, error=e.codigo, message=texto), sort_keys=True))
        else:
            print(e.texto, file=sys.stderr)
        sys.exit(e.saida)
    except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, json.JSONDecodeError) as e:
        texto = "Cannot reach the node or read its answer (%s)." % (getattr(e, "reason", None) or e)
        if como_json:
            print(json.dumps({"error": "node_unreachable", "message": texto}, sort_keys=True))
        else:
            print(texto, file=sys.stderr)
        sys.exit(4)


if __name__ == "__main__":
    principal(sys.argv)
