"""Command-line wallet for keys kept outside the browser (large balances, offline backups).

    python ferramentas/carteira.py new <wallet file>
        creates a quantum-resistant wallet (AMEIXA1 address); the file is encrypted with a passphrase
    python ferramentas/carteira.py address <wallet file>
    python ferramentas/carteira.py key <wallet file>
        shows the key in the same form as the web wallet ("v2-..."), to import it there if wanted
    python ferramentas/carteira.py balance <address> [--node URL]
    python ferramentas/carteira.py upgrade <wallet file> [--node URL]
        moves the whole balance of an old key (typed, hidden) to the wallet's AMEIXA1 address
    python ferramentas/carteira.py send <wallet file> <to address> <amount> [--node URL]
    python ferramentas/carteira.py mine <wallet file> [--number N] [--wins N] [--node URL]
        mines with this computer: each try picks a number (random, or the one given with --number)
        and wins 1 AMEIXA when it is drawn; stops after --wins wins, or with Ctrl+C

The key never leaves this computer: only signed transactions are sent to the node."""
import getpass
import json
import os
import random
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ledger import pq, regras_v2  # noqa: E402
from ledger.phases import MICRO_PER_COIN, sorteio_do_seed  # noqa: E402
from ledger.pow_hash import memory_hard_hexdigest  # noqa: E402
from release import assinatura  # noqa: E402
from wallet.wallet import Wallet  # noqa: E402

NO_PADRAO = "http://127.0.0.1:8000"
MINIMO_PARA_MOVER_MICRO = 10000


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
    s = getpass.getpass("Wallet passphrase: ")
    if confirmar:
        if len(s) < 12:
            sys.exit("Use a passphrase with at least 12 characters.")
        if getpass.getpass("Passphrase again: ") != s:
            sys.exit("The passphrases do not match.")
    return s


def _abrir(arquivo):
    try:
        return pq.ChavesV2(assinatura.ler_seed(arquivo, _senha()))
    except FileNotFoundError:
        sys.exit("Wallet file not found.")
    except Exception:
        sys.exit("Wrong passphrase or damaged wallet file.")


def _moedas(micro):
    return "%d.%06d" % divmod(micro, MICRO_PER_COIN)


def _micro(texto):
    inteiro, _, frac = texto.strip().partition(".")
    if not inteiro.isdigit() or (frac and (not frac.isdigit() or len(frac) > 6)):
        sys.exit("Invalid amount.")
    return int(inteiro) * MICRO_PER_COIN + int(frac.ljust(6, "0") or 0)


def _acompanhar(no, endereco, nonce_antes):
    for _ in range(60):
        time.sleep(2)
        if _get(no, "/api/v1/address/" + endereco).get("nonce", 0) > nonce_antes:
            return True
    return False


def _rede(no):
    info = _get(no, "/api/v1/mining_info")
    if info.get("v22") is not True:
        sys.exit("The network does not accept AMEIXA1 addresses yet.")
    return info


def _enviar_v2(no, k, conteudo):
    info = _rede(no)
    dados = _get(no, "/api/v1/address/" + k.address)
    if info.get("daily_off") is True:
        print("Signing with the rescue key (takes a few seconds)...")
        tx = regras_v2.montar_resgate(k, conteudo)
    else:
        tx = regras_v2.montar(k, conteudo, dados.get("registered") is True)
    return _post(no, tx)


def _opcao(args, nome):
    if nome in args:
        i = args.index(nome)
        try:
            valor = int(args[i + 1])
        except (IndexError, ValueError):
            sys.exit("%s needs a whole number." % nome)
        del args[i:i + 2]
        return valor
    return None


def _info_valida(info):
    return isinstance(info, dict) and isinstance(info.get("prev_hash"), str) and isinstance(info.get("pow_bits"), int)


def _tentar(no, endereco, numero, info):
    """One try, as the web wallet does it: search for a seed under the target, then the draw decides.
    Returns ("win", content to sign, info) or ("lose", drawn number, info)."""
    cur = info
    base, bits_base, fase_base = cur["prev_hash"], cur["pow_bits"], cur["phase"]

    def bits(p):
        return bits_base if (p.get("window") and p["phase"] == fase_base) else p["pow_bits"]

    alvo = 1 << (256 - bits(cur))
    nonce = random.randrange(2 ** 31)
    checado = time.monotonic()
    while True:
        dados = base + endereco + json.dumps([numero]) + str(nonce)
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
                if cur.get("window"):
                    conteudo["ref"] = base
                return "win", conteudo, cur
            if not base_ok:
                base, bits_base, fase_base = cur["prev_hash"], cur["pow_bits"], cur["phase"]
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
            if _info_valida(novo) and novo["prev_hash"] != cur["prev_hash"]:
                cur = novo
                if not (cur.get("window") and base in cur.get("recent", [])):
                    base, bits_base, fase_base = cur["prev_hash"], cur["pow_bits"], cur["phase"]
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
                sys.exit("In phase %d the number must be between 1 and %d." % (info["phase"], info["range"]))
            tentativa += 1
            resultado, valor, info = _tentar(no, k.address, numero, info)
            if resultado == "lose":
                if valor is not None:
                    saida("Try %d: your number %d, drawn %d." % (tentativa, numero, valor))
                continue
            r = _enviar_v2(no, k, valor)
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


def main(argv):
    args = list(argv[1:])
    no = _no(args)
    if not args:
        sys.exit(__doc__)
    cmd = args[0]
    if cmd == "new" and len(args) == 2:
        if os.path.exists(args[1]):
            sys.exit("The file already exists; nothing was changed.")
        seed = os.urandom(32)
        assinatura.gravar_seed(args[1], seed, _senha(True))
        print("Wallet created: %s" % args[1])
        print("Address: %s" % pq.ChavesV2(seed).address)
        print("Keep a copy of the file and the passphrase in a safe place: without both the coins cannot be moved.")
    elif cmd == "address" and len(args) == 2:
        print(_abrir(args[1]).address)
    elif cmd == "key" and len(args) == 2:
        print("v2-" + _abrir(args[1]).seed.hex())
    elif cmd == "balance" and len(args) == 2:
        d = _get(no, "/api/v1/address/" + args[1])
        print("%s AMEIXA (nonce %d)" % (_moedas(d.get("balance_micro", 0)), d.get("nonce", 0)))
    elif cmd == "upgrade" and len(args) == 2:
        k = _abrir(args[1])
        _rede(no)
        texto = getpass.getpass("Old key (64 hex characters, hidden): ").strip()
        try:
            antiga = Wallet.from_seed(texto)
        except Exception:
            sys.exit("This is not a valid old key.")
        d = _get(no, "/api/v1/address/" + antiga.address)
        saldo, nonce = d.get("balance_micro", 0), d.get("nonce", 0)
        print("Old address %s: %s AMEIXA" % (antiga.address, _moedas(saldo)))
        if saldo < MINIMO_PARA_MOVER_MICRO:
            sys.exit("Nothing to move (less than 0.01).")
        print("Moving everything to %s" % k.address)
        if input("Type YES to confirm: ").strip() != "YES":
            sys.exit("Cancelled; nothing was sent.")
        msg = ("%s->%s:%d:%d" % (antiga.address, k.address, saldo, nonce)).encode()
        tx = {"type": "transfer", "src": antiga.address, "dst": k.address, "amount": saldo, "nonce": nonce,
              "pub": antiga.pub_hex(), "sig": antiga.sign(msg).hex(), "msg": msg.hex()}
        r = _post(no, tx)
        if not r.get("status"):
            sys.exit("Not accepted (%s). Nothing was lost; try again later." % (r.get("reason") or r.get("motivo") or r))
        print("Sent. Waiting for the block...")
        print("Done." if _acompanhar(no, antiga.address, nonce) else "Still waiting; check the balance later.")
    elif cmd == "mine" and len(args) >= 2:
        numero, vitorias = _opcao(args, "--number"), _opcao(args, "--wins")
        if len(args) != 2:
            sys.exit(__doc__)
        minerar(no, _abrir(args[1]), numero, vitorias)
    elif cmd == "send" and len(args) == 4:
        k = _abrir(args[1])
        para, micro = args[2], _micro(args[3])
        if not regras_v2.endereco_valido(para):
            sys.exit("Invalid destination address.")
        nonce = _get(no, "/api/v1/address/" + k.address).get("nonce", 0)
        print("Sending %s AMEIXA to %s" % (_moedas(micro), para))
        if input("Type YES to confirm: ").strip() != "YES":
            sys.exit("Cancelled; nothing was sent.")
        r = _enviar_v2(no, k, {"type": "transfer2", "src": k.address, "dst": para, "amount": micro, "nonce": nonce})
        if not r.get("status"):
            sys.exit("Not accepted (%s). Nothing was lost." % (r.get("reason") or r.get("motivo") or r))
        print("Sent. Waiting for the block...")
        print("Done." if _acompanhar(no, k.address, nonce) else "Still waiting; check the balance later.")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
