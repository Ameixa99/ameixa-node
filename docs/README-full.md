# Ameixa

## Requirements

- Python 3.11 or newer
- Windows, macOS, or Linux

## Installing Python on Windows

Install Python from https://www.python.org/downloads/ (or with
`winget install -e --id Python.Python.3.12`), not from the Microsoft Store. During setup, check
**"Add python.exe to PATH"**.

## Setup

```
pip install --require-hashes -r requirements.txt
python -m ledger.genesis_snapshot
```

`genesis_snapshot` installs the **official mainnet genesis block** (embedded
in `protocol.py` as `OFFICIAL_GENESIS_BLOCK`, its hash pinned in
`protocol.GENESIS_HASH`). It never generates a new genesis from the current
clock, and it does not create any wallet. There is exactly one mainnet
genesis. To check it yourself, without writing anything:

```
python -m ledger.genesis_snapshot --verify
```

This recomputes the genesis hash from its contents and compares it with the
pinned hash (and with your local `blocks.jsonl`, if present). To create a
brand-new, separate test network on purpose (it will **not** sync with
mainnet): `python -m ledger.genesis_snapshot --new-network`.

## Checkpoints

A node that bootstraps from peers requires the official genesis and checks
the headers of the whole chain. When the release includes a checkpoint with a
state snapshot, it starts from that snapshot, which must match the state committed
in the checkpoint block, and validates every later block in full; otherwise, or
with `AMEIXA_FULL_SYNC=1`, it validates every block from the genesis. `protocol.CHECKPOINTS` can
additionally pin the hash of specific known-good blocks (`{height: hash}`):
a received chain, or a block received during sync, that contradicts a
checkpoint is rejected no matter how many peers vouch for it. Peer voting
alone cannot protect a brand-new node if most of the peers it knows are
hostile; a checkpoint can.

To generate the block to paste into `protocol.py`, run this on a trusted
node, inside the project folder (read-only, nothing is applied automatically):

```
python3 -m ledger.checkpoint_tool 1000
python3 -m ledger.checkpoint_tool 100 500 1000 --min-depth 200
```

It finds the node's main chain (the chain file may also contain blocks from
alternative branches), validates it completely, refuses any height that does
not have enough blocks on top of it (default: 100), merges the checkpoints
already in `protocol.py`, and prints the ready-to-paste `CHECKPOINTS = {...}`
block. Checkpoints are a trust anchor chosen by whoever maintains the code:
pick heights that are deeply buried, review the hashes, deploy `protocol.py`,
and run the local chain validation before restarting the node.

## Running a node (with the web wallet and mining widget)

For local use (only reachable from your own machine):

```
uvicorn web.app:app --port 8000
```

Then open `http://127.0.0.1:8000` in your browser.

## Running a public node (reachable from the internet)

By default, `uvicorn` only listens on `127.0.0.1`, so no one outside the
machine can reach it, even if the process is running correctly. To make the
node reachable from the internet, bind it to `0.0.0.0` instead:

```
uvicorn web.app:app --host 0.0.0.0 --port 8000
```

Two extra things are required for this to actually work:

1. **Open the port on the server's firewall.** Most cloud providers (Oracle
   Cloud, AWS, etc.) block incoming ports by default at the network level,
   separately from any firewall inside the machine itself (`ufw`,
   `iptables`). Check your provider's security rules/security list, not just
   the OS firewall.
2. **Keep the process running after you disconnect.** Running `uvicorn`
   directly in an SSH session stops the node the moment that session closes.
   Use a process manager, for example `systemd`:

   ```ini
   # /etc/systemd/system/ameixa.service
   [Unit]
   Description=Ameixa node
   After=network.target

   [Service]
   WorkingDirectory=/path/to/ameixa
   ExecStart=/usr/bin/uvicorn web.app:app --host 0.0.0.0 --port 8000
   Restart=on-failure
   User=ameixa

   [Install]
   WantedBy=multi-user.target
   ```

   Then:

   ```
   sudo systemctl enable --now ameixa
   ```

**HTTPS:** for a public node, put a reverse proxy in front of `uvicorn` and enable HTTPS, for example `nginx`
with a free certificate from Let's Encrypt (`certbot`). HTTPS is also required for the widget to load inside
websites served over HTTPS. A complete walk-through is in [HOST-NODE.md](HOST-NODE.md).

## Operator checkpoints

Besides `protocol.CHECKPOINTS`, a node reads `config/checkpoints.json` (or the file named by the
`AMEIXA_CHECKPOINTS_FILE` environment variable): `{"<height>": "<64 hex hash>"}`. Only entries you
put there are used. Bootstrap picks the valid chain with the most work and rejects any chain that
contradicts a checkpoint.

## Tools

- `python3 ferramentas/verificar_cadeia_existente.py ledger/blocks.jsonl` — read-only check of an
  existing chain against the canonical address format and the strict block rules.
- `python3 ferramentas/carteira.py` — command-line wallet (quantum-resistant `AMEIXA1` address, key file
  encrypted with a passphrase): new, address, key, balance, upgrade of an older key, send, mine.
- `python3 ferramentas/conferir_versao.py` — verifies a downloaded release (see `SECURITY.md`).
- `python3 ferramentas/montar_versao.py` — builds a release the same way every time (reproducible build).
- `python3 ferramentas/podar_historico.py` — with the node stopped, keeps only block headers below the
  newest checkpoint state snapshot.

Addresses are either `AMEIXA` followed by exactly 40 lowercase hex characters, or quantum-resistant
`AMEIXA1` addresses (66 characters, bech32m with checksum).

## Embedding the mining widget on your own site

See [WIDGET.md](../WIDGET.md).
