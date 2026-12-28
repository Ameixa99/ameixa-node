# Integrating Ameixa (exchanges, wallets and services)

This guide is for exchanges, wallets, payment services and anyone who wants to accept, hold and send AMEIXA automatically. Everything here uses the public node software in this repository; no permission or account is needed.

## 1. Run your own node

Use your own node for every deposit and withdrawal instead of relying on someone else's.

1. Download the latest release from https://github.com/Ameixa99/ameixa-node/releases and verify it, running the verifier from a copy of this repository taken from GitHub (not from inside the zip you are checking):

   ```
   python tools/verify_release.py ameixa-node-<version>.zip SHA256SUMS SHA256SUMS.sig
   ```

   It must print `OK: official, unchanged release.` and the key id `dca5827aa6bc78bb565de88c22e23f98`.
2. Start the node as described in [README.md](../README.md) (`python ameixa.py`) or, for a server, in [HOST-NODE.md](HOST-NODE.md).
3. Wait until `http://127.0.0.1:8000/api/v1/status` shows the same `height` as other nodes.

A daily copy of the whole chain is kept at https://github.com/Ameixa99/ameixa-chain/releases. Each release has `chain.jsonl.gz` (one block per line, from the genesis) and `manifest.json` (network, genesis hash, height, tip hash, size and SHA-256 of the file), signed with a key listed in `protocol.CHAIN_COPY_KEYS`. A new node uses it only when no node answers, and checks every block before writing anything. You can also keep these files as an independent archive of the chain.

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

One wallet file can also hold an address for every customer. The addresses are numbered; number 0 is the one `new` shows:

```
python tools/wallet_cli.py address deposits.wallet --index 1234
python tools/wallet_cli.py send deposits.wallet <to address> 12.5 --index 1234
```

Every command that takes a wallet file accepts `--index`. All the numbered addresses come from the file's one seed, so one backup of the file and its passphrase keeps all of them. How they are derived is in `docs/PROTOCOL.md`, for services that create addresses with their own software.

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
| `tip_height` | Height of the newest block of the node |
| `txs` | History, newest first: `{"txid": ..., "height": <block height>, "confirmations": ..., "tx": {...}}` (`limit` up to 200, use `offset` to page) |

A deposit is an entry whose `tx.type` is `transfer2` (or `transfer`, sent from an older address) with `tx.dst` equal to your address. For `transfer2`, `tx.amount` is the amount sent, in micro, **before** the transfer fee (see section 6). Entries of type `mint` or `mint2` are mining wins, not deposits.

Each history entry already carries its `txid`. To compute it yourself, use the node's own code, which is the reference: run it from the node folder.

```python
import sys; sys.path.insert(0, "/path/to/ameixa-node")
from ledger import rules_v2
txid = rules_v2.txid(tx)
```

For `AMEIXA1` transactions (`transfer2`, `mint2`) the id covers the content fields only, without the signatures: SHA-256 of the JSON of those fields with sorted keys and compact separators (`","` and `":"`). For older transaction types it is the SHA-256 of the whole transaction JSON with sorted keys.

`GET /api/v1/tx/<txid>` returns `{"txid", "height", "block_hash", "confirmations", "tx"}` for a transaction that is in a block.

### Following every block

Instead of polling each address, a service can read all transactions block by block:

```
GET /api/v1/transactions?from_height=<height>&blocks=100
```

It returns up to 100 blocks per call: `transactions` (each with `txid`, `height`, `block_hash`, `confirmations` and `tx`), `tip_height`, and `next_height`, the height to ask for next. Keep `next_height` and the `block_hash` of each block you have read: if a block hash changes on a later call, that block was replaced, so read again from its height.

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

### After crediting

Your node always follows the chain with the most work; your own books must follow your node. For every deposit keep the `txid`, its height and the block hash, and keep checking that block hash after crediting (for example until the deposit is 100 blocks deep):

- If the hash at that height changes and the `txid` is in the address history again at a new height, record the new height and hash; the deposit stays credited once it has the required confirmations again.
- If the hash changes and the `txid` is no longer in the history, reverse the credit in your books, including any balance the customer already used from it, and credit it again only when the transaction reappears with the required confirmations.

The same applies to withdrawals: check the withdrawal `txid` in the sending address history. If it disappears, check it again before paying again. A new `send` from the same wallet uses the same `nonce`, so the old and the new payment can never both be included.

## 6. Transfer fee

The fee is taken from the amount sent, so the receiver gets `amount - fee`:

```
fee = max(amount * fee_bps // 10000, 1000)      (micro)
```

- `fee_bps` depends on the emission phase: 0 in phase 1, then 10, 20, 30, 50, 70 and 100 (0.1% to 1%). The current value is in `GET /api/v1/mining_info` (`fee_bps`, `phase`).
- The minimum fee is 1,000 micro (0.001 AMEIXA). The amount must be greater than the fee.

### Priority tip

From block height 1220 a transfer can carry an optional tip, paid on top of the amount (the sender needs `amount + tip`; the receiver still gets `amount - fee`). When blocks are full, nodes include the highest tip per byte first. A deposit with a tip is credited like any other: the tip is not part of what the receiver gets.

## 7. Withdrawals

```
python tools/wallet_cli.py send <wallet file> <to address> <amount> [--tip AMOUNT] [--index N] [--node URL]
```

- `<amount>` is in AMEIXA, with up to 6 decimals (for example `12.5`). `--tip` adds an optional priority tip, also in AMEIXA. The command asks for the wallet passphrase, shows the destination and amount, and asks you to type `YES`.
- It prints the transaction id and, when the transaction is in a block, the block height. It waits for that exact transaction id, not just for the address nonce to change.
- `--node` defaults to `http://127.0.0.1:8000`, your own node.
- It signs locally, submits the transaction to the node and waits until that transaction is in a block. Treat a withdrawal as final only after the same number of confirmations as a deposit, counted from the block that holds it (find it in the sending address history).
- Each address sends one transaction at a time, in `nonce` order. To pay out to many customers, use several hot wallets, or wait for each payment to be included before the next from the same wallet.
- Validate destination addresses before sending; the command refuses invalid ones.

`python tools/wallet_cli.py balance <address> [--node URL]` prints the balance of any address.

### Running the wallet from your own programs

```
AMEIXA_WALLET_PASSPHRASE_FILE=/secure/hot-1.pass \
  python tools/wallet_cli.py send hot-1.wallet <to address> 12.5 --yes --json
```

- `--json` prints the result as one line of JSON, for example `{"height": 1234, "status": "in_block", "txid": "..."}` (`status` is `pending` if the block has not arrived yet). `new`, `address`, `balance`, `prepare`, `sign` and `broadcast` also accept `--json`.
- `--yes` skips the confirmation question.
- With `--json`, errors are also one line of JSON on standard output, for example `{"error": "rejected", "message": "...", "reason": "..."}`, and the exit code tells the outcome:

  | Exit code | Meaning | `error` values |
  |---|---|---|
  | 0 | Done (`status` `in_block` or `pending`) | |
  | 1 | Wallet or input problem; nothing was sent | `wrong_passphrase`, `wallet_not_found`, `passphrase_file`, `short_passphrase`, `passphrase_mismatch`, `file_exists`, `invalid_address`, `invalid_amount`, `invalid_number`, `number_out_of_range`, `invalid_old_key`, `nothing_to_move`, `v2_not_active`, `cancelled`, `bad_file`, `wrong_wallet`, `wrong_network`, `rescue_needed` |
  | 2 | Unknown command or wrong arguments | `usage` |
  | 3 | The node refused the transaction; nothing was lost (`reason` says why) | `rejected` |
  | 4 | The node could not be reached or gave an unreadable answer; check the address history before sending again | `node_unreachable` |
- `AMEIXA_WALLET_PASSPHRASE_FILE` reads the passphrase from the first line of that file instead of asking for it. Keep it readable only by the account that runs the wallet.
- Wallet files are created readable only by their owner (mode 600 on Linux and macOS).

## 8. Hot and cold storage

- Keep only what is needed for withdrawals in hot wallets on the node machine.
- Keep the rest in a wallet file created and kept on an offline machine, with the passphrase stored separately. The offline machine never needs a network connection, also to pay from it:

  ```
  online:   python tools/wallet_cli.py prepare <cold address> <to address> <amount> request.json
  offline:  python tools/wallet_cli.py sign cold.wallet request.json signed.json
  online:   python tools/wallet_cli.py broadcast signed.json
  ```

  `prepare` uses no key: it reads the address nonce and the network settings from your node. `sign` checks that the request is for this network and this wallet, shows the destination, the amount and which keys it signs with, and writes the signed transaction. It signs with the daily keys; it uses the rescue key only when you add `--rescue`, and it stops with `rescue_needed` if the request says the network accepts only the rescue key, so the online computer can never choose the keys for you; the key never leaves the offline machine. `broadcast` sends it and waits for its block, like `send`. Sending the same signed file twice never pays twice. Prepare and sign one payment at a time per cold address, and prepare the next one after the previous is in a block.
- Back up every wallet file. A lost file or passphrase cannot be recovered by anyone.

## 9. Request limits

Your node limits requests per IP address over a 10-second window, for example `/api/v1/address` 60, `/api/v1/status` 30, `/api/v1/block` 30, `/api/v1/transactions` 30. An HTTP 429 reply means "try again shortly".

Your own systems can skip these limits: start the node with the addresses they connect from, separated by commas.

```
AMEIXA_RATE_LIMIT_EXEMPT="127.0.0.1,::1" python ameixa.py
```

Only list addresses you control; everyone else keeps the normal limits.

## 10. Useful endpoints

| Endpoint | Returns |
|---|---|
| `GET /api/v1/status` | Height, supply, phase, network id |
| `GET /api/v1/mining_info` | Phase, `fee_bps`, genesis hash, network id |
| `GET /api/v1/address/<address>` | Balance, nonce, history with ids and confirmations |
| `GET /api/v1/tx/<txid>` | Block height, block hash and confirmations of a transaction |
| `GET /api/v1/transactions?from_height=<h>` | Every transaction from a height on, block by block |
| `GET /api/v1/block/<height>` | Full block |
| `GET /api/v1/blocks` | Last 50 blocks |
| `GET /api/v1/mempool` | Transactions waiting for a block |

Check that `network` and `genesis_hash` match the official chain before connecting a new node to your systems.

Every route of the node and every reason a transaction can be refused: `docs/API.md`. Addresses, signatures and transaction format, for your own software: `docs/PROTOCOL.md`.
