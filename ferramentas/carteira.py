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

The key never leaves this computer: only signed transactions are sent to the node."""
import getpass
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ledger import pq, regras_v2  # noqa: E402
from ledger.phases import MICRO_PER_COIN  # noqa: E402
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
