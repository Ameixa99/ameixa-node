# Ameixa node

Ameixa is a peer-to-peer digital currency with a fixed supply of 100,000,000 coins. Anyone can run a node: it downloads the chain from the network, checks every block with the same open rules, and gives you your own wallet page on your computer.

The network is run by the nodes of its users. It does not depend on any website or central server: every node checks the whole chain, mines, sends and receives on its own.

## What you need
- Windows, Linux or macOS
- Python 3.11 or newer (on Windows: `winget install -e --id Python.Python.3.12`, then open a new window; do not use the Microsoft Store version)
- an ordinary computer with an internet connection

## Start your node (one command)

1. Download the latest release: open https://github.com/Ameixa99/ameixa-node/releases/latest and download `ameixa-node-<version>.zip`, then extract it. This is the signed release; to verify it before use, download `SHA256SUMS` and `SHA256SUMS.sig` from the same page and see "Verify what you download" in `SECURITY.md`. If you use git: `git clone https://github.com/Ameixa99/ameixa-node.git`.
2. Open a terminal inside the extracted folder (the one that contains `ameixa.py` and `README.md`). On Windows: in File Explorer click the address bar, type `powershell` and press Enter.
3. Run:

**Windows**
```
python ameixa.py
```

**Linux / macOS**
```
python3 ameixa.py
```

The first run prepares a private Python environment inside this folder, installs the requirements (each file is checked against its published SHA-256), installs the official genesis block (its hash starts with `0a25a3ba4f9c6d7d`), starts the node and opens your wallet page. Nothing is changed outside this folder.

When the release includes a checkpoint with a state snapshot, the first start does not replay the whole history: the node checks the headers of the chain, downloads the snapshot of the network state at that checkpoint, accepts it only if it matches the state committed in the checkpoint block, and then validates every later block in full. Otherwise, or with the environment variable `AMEIXA_FULL_SYNC=1`, it validates every block from the first one.

Leave the window open: it is your node running. To stop it, press **Ctrl+C**. To start it again, run the same command.

Useful options: `--port 8001` (use another port), `--no-browser` (do not open the page automatically).

## Check that it works
With your node running, open http://127.0.0.1:8000/api/v1/status in your browser (this address is your own computer, so it only opens while the node runs). The `height` is the number of the newest block your node has; it grows as the chain downloads and as new blocks arrive. To compare with another node, open the same address on it (`https://<node address>/api/v1/status`): the heights should match, or differ by 1 while a block arrives.

If the command printed another port, use that number instead of `8000`.

## Your wallet
With your node running, open http://127.0.0.1:8000/wallet. Your key is created and kept only in your own browser; the node never sees it. **Save the key** (use "Show my key"): without it, the coins cannot be recovered.

To mine, press **Mine** on the same page. Your browser does the work and the rewards go to the wallet of that page.

New wallets get a quantum-resistant `AMEIXA1` address. A wallet created before that shows an **Upgrade wallet** button: it creates the new address, saves its key in your browser first, and then moves your whole balance to it.

For keys you keep outside the browser (large balances, offline backups) there is a command-line wallet, with the key in a file encrypted with your passphrase:
```
python tools/wallet_cli.py new my-wallet.json
python tools/wallet_cli.py upgrade my-wallet.json
python tools/wallet_cli.py send my-wallet.json <address> <amount>
python tools/wallet_cli.py mine my-wallet.json
```
A wallet kept on a computer that never connects can still pay: `prepare` on a connected computer, `sign` on the offline one, `broadcast` on the connected one (see "Hot and cold storage" in `docs/EXCHANGES.md`).
`mine` mines with this computer to the wallet's address: each try picks a number and wins 1 AMEIXA when that number is drawn. Stop it with **Ctrl+C**, or give `--wins 5` to stop after 5 wins and `--number 7` to always choose the same number. Run `python tools/wallet_cli.py` to see every command.

## Finding other nodes
On its first start, the node contacts the addresses listed in `config/seeds.json`. From them it learns the addresses of other nodes and keeps them in `p2p/peers.json`, so later starts reach the network through any node it already knows.

To add other nodes, create the file `config/my-seeds.json` with their addresses, for example `["https://some-node.example.org"]`, and start the node again. The node reads it together with `config/seeds.json`. Leave `config/seeds.json` as it is: it is part of the signed release. Anyone who runs a public node (see `docs/HOST-NODE.md`) can share its address so that others can join through it.

## Update
A new installation needs only the latest release; older versions are not needed.

If you already run a node: download the latest release zip (or run `git pull`), extract it over your node folder so your chain and wallet data stay in place, and run the same command. Keep your node on the latest version so it follows the network.

Before using a downloaded release, verify it: see "Verify what you download" in `SECURITY.md`.

## Keep the node small
With the node stopped, `python tools/prune_history.py` keeps only block headers below the newest checkpoint state snapshot. The node keeps validating everything new and still knows the exact weight of the whole chain.

## Run the tests
After the first start (which prepares the `venv` folder), run `venv/bin/python tests/run.py` (Windows: `venv\Scripts\python tests\run.py`). It checks the signatures against the official NIST and BIP-350 vectors, the transaction rules and the chain rules, in a temporary copy of the folder, so your node data is not touched.

## Exchanges and services
To accept, hold and send AMEIXA automatically (deposits, confirmations, fees, withdrawals), see [docs/EXCHANGES.md](docs/EXCHANGES.md).

## Problems?
- `python` is not recognized: reinstall Python and open a new window. On Linux/macOS use `python3`.
- Could not create the environment (Debian/Ubuntu): `sudo apt install python3-venv`, then run the command again.
- The requirements could not be installed: check your internet connection and run the command again.
- Port already in use: the command picks the next free port by itself, or choose one with `--port`.
- The height stays at 0 after 5 minutes: the node did not reach any other node. Add the address of a running public node to `config/my-seeds.json` (see "Finding other nodes") and start it again.

Want to host the mining widget and earn the hosting bonus? See `docs/HOST-NODE.md`.

More technical details, including the manual step-by-step commands: `docs/README-full.md`. How the security works: `SECURITY.md`.

## License

Copyright (C) 2025-2026 The Ameixa developers.

Ameixa is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License, version 3 (see `LICENSE`). Third-party components and their licenses are listed in `THIRD_PARTY_NOTICES.md`.
