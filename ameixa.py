#!/usr/bin/env python3
"""Start an Ameixa node with one command:

    python ameixa.py            (Windows)
    python3 ameixa.py           (Linux / macOS)

It prepares a private Python environment inside this folder, installs the
requirements, installs the official genesis block, starts the node and opens
your wallet page. Run it again any time to start the node again.

Options:
    --port N        use this port instead of the first free one from 8000
    --no-browser    do not open the wallet page automatically
    --dry-run       only show what would be done
"""

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
IS_WINDOWS = os.name == "nt"
VENV = os.path.join(HERE, "venv")
VENV_PY = os.path.join(VENV, "Scripts" if IS_WINDOWS else "bin", "python.exe" if IS_WINDOWS else "python")
REQ = os.path.join(HERE, "requirements.txt")
REQ_MARK = os.path.join(VENV, ".requirements.sha256")
BLOCKS = os.path.join(HERE, "ledger", "blocks.jsonl")
GENESIS_PREFIX = "0a25a3ba4f9c6d7d"


def say(text=""):
    print(text, flush=True)


def stop(text, code=1):
    say("")
    say(text)
    sys.exit(code)


def run(cmd, **kw):
    return subprocess.run(cmd, cwd=HERE, **kw)


def check_python():
    if sys.version_info < (3, 11):
        stop("Python 3.11 or newer is needed (this is %d.%d).\n"
             "Windows: winget install -e --id Python.Python.3.12  (then open a new window)\n"
             "Linux:   install python3.11 or newer with your package manager\n"
             "macOS:   https://www.python.org/downloads/" % sys.version_info[:2])


def make_venv(dry):
    if os.path.exists(VENV_PY):
        return
    say("1/4  Creating the private Python environment ...")
    if dry:
        return
    r = run([sys.executable, "-m", "venv", VENV])
    if r.returncode != 0 or not os.path.exists(VENV_PY):
        stop("Could not create the environment.\n"
             "On Debian/Ubuntu run:  sudo apt install python3-venv  and try again.")


def req_hash():
    with open(REQ, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def install_requirements(dry):
    want = req_hash()
    try:
        with open(REQ_MARK) as f:
            if f.read().strip() == want:
                return
    except OSError:
        pass
    say("2/4  Installing the requirements (first run only, may take a minute) ...")
    if dry:
        return
    r = run([VENV_PY, "-m", "pip", "install", "--disable-pip-version-check", "-q", "--require-hashes", "-r", REQ])
    if r.returncode != 0:
        stop("The requirements could not be installed. Check your internet connection and run the command again.")
    with open(REQ_MARK, "w") as f:
        f.write(want)


def install_genesis(dry):
    if os.path.exists(BLOCKS):
        return
    say("3/4  Installing the official genesis block ...")
    if dry:
        return
    r = run([VENV_PY, "-m", "ledger.genesis_snapshot"], capture_output=True, text=True)
    out = (r.stdout or "") + (r.stderr or "")
    say(out.strip())
    if r.returncode != 0 or GENESIS_PREFIX not in out:
        stop("The genesis block was not installed as expected. The hash must start with " + GENESIS_PREFIX + ".")


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) != 0


def pick_port(want):
    if want:
        if not port_free(want):
            stop("Port %d is already in use. Choose another one with --port." % want)
        return want
    for p in range(8000, 8021):
        if port_free(p):
            return p
    stop("No free port found between 8000 and 8020. Choose one with --port.")


def get_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser(description="Start an Ameixa node")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    check_python()
    say("Ameixa node")
    make_venv(args.dry_run)
    install_requirements(args.dry_run)
    install_genesis(args.dry_run)
    port = pick_port(args.port)
    say("4/4  Starting the node on port %d ..." % port)
    if args.dry_run:
        say("(dry run: nothing was started)")
        return 0

    node = subprocess.Popen([VENV_PY, "-m", "uvicorn", "web.app:app", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=HERE)
    base = "http://127.0.0.1:%d" % port
    try:
        ready = False
        for _ in range(90):
            if node.poll() is not None:
                stop("The node stopped while starting (exit code %s). Run it again; if it repeats, "
                     "see the Problems section of the README." % node.returncode)
            try:
                get_json(base + "/api/v1/status", timeout=2)
                ready = True
                break
            except Exception:
                time.sleep(1)
        if not ready:
            say("The node is still starting; keep this window open.")
        else:
            say("")
            say("Your node is running.")
            say("  Wallet:          %s/wallet" % base)
            say("  Node status:     %s/api/v1/status" % base)
            say("The first start downloads the chain; the height catches up with the network after a short time.")
            say("Keep this window open. Press Ctrl+C to stop the node.")
            if not args.no_browser:
                try:
                    webbrowser.open(base + "/wallet")
                except Exception:
                    pass
        node.wait()
    except KeyboardInterrupt:
        say("")
        say("Stopping the node ...")
    finally:
        if node.poll() is None:
            node.terminate()
            try:
                node.wait(timeout=15)
            except subprocess.TimeoutExpired:
                node.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
