# Integrating Ameixa (exchanges, wallets and services)

This guide is for exchanges, wallets, payment services and anyone who wants to accept, hold and send AMEIXA automatically. Everything here uses the public node software in this repository; no permission or account is needed.

## 1. Run your own node

Use your own node for every deposit and withdrawal instead of relying on someone else's.

1. Download the latest release from https://github.com/Ameixa99/ameixa-node/releases and verify it:

   ```
   python tools/verify_release.py ameixa-node-<version>.zip SHA256SUMS SHA256SUMS.sig
   ```

   It must print `OK: official, unchanged release.` and the key id `dca5827aa6bc78bb565de88c22e23f98`.
2. Start the node as described in [README.md](../README.md) (`python ameixa.py`) or, for a server, in [HOST-NODE.md](HOST-NODE.md).
3. Wait until `http://127.0.0.1:8000/api/v1/status` shows the same `height` as other nodes.

All API calls below go to your node (default `http://127.0.0.1:8000`).

## 2. Units and addresses

- `1 AMEIXA = 1,000,000 micro`. Amounts inside transactions are in micro (whole numbers).
- Addresses start with `AMEIXA1` (bech32m). Spending from them needs an ML-DSA-65 signature together with ECDSA, so every transaction is post-quantum signed.
- Older addresses (`AMEIXA` followed by 40 hex characters) still exist on-chain. They can receive coins, but new wallets should always use `AMEIXA1`.

## 3. Deposit addresses

The simplest and most reliable model is **one wallet file per customer**:

```
python tools/wallet_cli.py new customer-1234.wallet
python tools/wallet_cli.py address customer-1234.wallet
```

`new` asks for a passphrase and writes an encrypted wallet file; `address` prints its `AMEIXA1` address. Keep the files and passphrases in your own key storage. The private keys never leave the machine: only signed transactions are sent to the node.

## 4. Detecting deposits

Poll each deposit address:

```
GET /api/v1/address/<address>?limit=50&offset=0
```

Response fields:

| Field | Meaning |
|---|---|
| `balance` / `balance_micro` | Confirmed balance (AMEIXA / micro) |
| `nonce` | Number of transactions sent from this address |
| `tx_count` | Number of history entries |
| `txs` | History, newest first: `{"height": <block height>, "tx": {...}}` (`limit` up to 200, use `offset` to page) |

A deposit is an entry whose `tx.type` is `transfer2` (or `transfer`, sent from an older address) with `tx.dst` equal to your address. For `transfer2`, `tx.amount` is the amount sent, in micro, **before** the transfer fee (see section 6). Entries of type `mint` or `mint2` are mining wins, not deposits.

The transaction id is computed by the node's own code, which is the reference: run it from the node folder.

```python
import sys; sys.path.insert(0, "/path/to/ameixa-node")
from ledger import rules_v2
txid = rules_v2.txid(tx)
```

For `AMEIXA1` transactions (`transfer2`, `mint2`) the id covers the content fields only, without the signatures: SHA-256 of the JSON of those fields with sorted keys and compact separators (`","` and `":"`). For older transaction types it is the SHA-256 of the whole transaction JSON with sorted keys.

**Recommended crediting rule:** with one address per customer, credit the increase of `balance_micro` once the newest deposit has enough confirmations. This always matches what the customer can actually spend, fee included.

## 5. Confirmations

```
GET /api/v1/status        ->  {"height": <tip height>, ...}
confirmations = status.height - tx_height + 1
```

When you first see a deposit, read its block and record the block hash:

```
GET /api/v1/block/<tx_height>   ->  "hash", and the transaction inside "txs"
```

Before crediting, read the same height again and check that `hash` is unchanged. If it changed, the block was replaced: look for the transaction again in the address history and start counting from its new height.

Wait for at least **10 confirmations** before crediting; larger amounts can wait longer. Blocks are produced as wins and transactions arrive, so the time between blocks varies.

## 6. Transfer fee

The fee is taken from the amount sent, so the receiver gets `amount - fee`:

```
fee = max(amount * fee_bps // 10000, 1000)      (micro)
```

- `fee_bps` depends on the emission phase: 0 in phase 1, then 10, 20, 30, 50, 70 and 100 (0.1% to 1%). The current value is in `GET /api/v1/mining_info` (`fee_bps`, `phase`).
- The minimum fee is 1,000 micro (0.001 AMEIXA). The amount must be greater than the fee.

## 7. Withdrawals

```
python tools/wallet_cli.py send <wallet file> <to address> <amount> [--node URL]
```

- `<amount>` is in AMEIXA, with up to 6 decimals (for example `12.5`). The command asks for the wallet passphrase, shows the destination and amount, and asks you to type `YES`.
- `--node` defaults to `http://127.0.0.1:8000`, your own node.
- It signs locally, submits the transaction to the node and waits until it is in a block (the sender's `nonce` increases). Treat a withdrawal as final only after the same number of confirmations as a deposit, counted from the block that holds it (find it in the sending address history).
- Each address sends one transaction at a time, in `nonce` order. To pay out to many customers, use several hot wallets, or wait for each payment to be included before the next from the same wallet.
- Validate destination addresses before sending; the command refuses invalid ones.

`python tools/wallet_cli.py balance <address> [--node URL]` prints the balance of any address.

## 8. Hot and cold storage

- Keep only what is needed for withdrawals in hot wallets on the node machine.
- Keep the rest in a wallet file created and kept on an offline machine, with the passphrase stored separately.
- Back up every wallet file. A lost file or passphrase cannot be recovered by anyone.

## 9. Request limits

Your node limits requests per IP address over a 10-second window, for example `/api/v1/address` 60, `/api/v1/status` 30, `/api/v1/block` 30. Spread polling over time; an HTTP 429 reply means "try again shortly".

## 10. Useful endpoints

| Endpoint | Returns |
|---|---|
| `GET /api/v1/status` | Height, supply, phase, network id |
| `GET /api/v1/mining_info` | Phase, `fee_bps`, genesis hash, network id |
| `GET /api/v1/address/<address>` | Balance, nonce, history |
| `GET /api/v1/block/<height>` | Full block |
| `GET /api/v1/blocks` | Last 50 blocks |
| `GET /api/v1/mempool` | Transactions waiting for a block |

Check that `network` and `genesis_hash` match the official chain before connecting a new node to your systems.
