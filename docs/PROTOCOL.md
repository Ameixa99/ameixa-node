# Ameixa protocol for wallets and services

This document describes, byte by byte, what a wallet or service needs to create addresses, sign transactions and send them to the network without using the code of this repository. The code in this repository is the reference: when in doubt, `ledger/pq.py` (keys and addresses) and `ledger/rules_v2.py` (transactions) are the single implementation used by every node.

`tests/vectors/wallet_vectors.json` has test vectors for everything below; `tests/test_protocol_vectors.py` checks them against this code and against the browser library.

## 1. Network

| Constant | Value |
|---|---|
| Network id | `ameixa-mainnet` |
| Genesis block hash | `0a25a3ba4f9c6d7d5c73ebd74df7c962658032b09aa0a75210be7dc4c04796ce` |
| Unit | `1 AMEIXA = 1,000,000 micro`; amounts in transactions are whole numbers of micro |
| Total supply | 100,000,000 AMEIXA |

Hashes are SHA-256 unless stated otherwise. Hex is lowercase. "||" is concatenation of bytes.

## 2. Keys from one seed

A wallet is one random 32-byte seed. Its three key pairs come from it:

| Key | Derivation |
|---|---|
| ECDSA secp256k1 | `d = int(SHA-256("AMEIXA-ECDSA" \|\| seed \|\| counter))`, counter as 4 bytes big-endian starting at 0, increased until `1 <= d < n` (curve order). Public key: the 64 bytes `X \|\| Y`. |
| ML-DSA-65 (FIPS 204) | key generation from the 32-byte seed `SHA-256("AMEIXA-MLDSA" \|\| seed)` (the standard `ξ` seed). Public key: 1952 bytes. |
| SLH-DSA-SHAKE-128s (FIPS 205) | `SHAKE-256("AMEIXA-SLHDSA" \|\| seed)`, first 48 bytes = `SK.seed \|\| SK.prf \|\| PK.seed` (16 bytes each). Public key: `PK.seed \|\| PK.root`, 32 bytes. |

The text tags are ASCII bytes without a terminator.

### Numbered addresses

One seed can hold many addresses. Address number `i` (1 to 2,147,483,647) uses the seed `SHA-256("AMEIXA-INDEX" || seed || i)`, with `i` as 4 bytes big-endian, and derives its keys as above. Address number 0 is the seed itself. A service can give each customer an address of its own and back up only the one seed.

## 3. Addresses

```
h_daily  = SHA-256("AMEIXA-DAILY"   || ecdsa_pub (64) || mldsa_pub (1952))
h_rescue = SHA-256("AMEIXA-RESCUE"  || slh_pub (32))
commit   = SHA-256("AMEIXA-ADDR-v2" || h_daily || h_rescue)
address  = upper( bech32m("ameixa", [1] + to_5_bit(commit)) )
```

- bech32m as in BIP-350, human-readable part `ameixa`, witness version 1 followed by the 32-byte commitment converted to 5-bit groups (with padding).
- The address is written in upper case and starts with `AMEIXA1`. Only the upper-case form is valid; a lower-case or mixed-case address is refused.
- An address commits to two independent locks: the daily lock (ECDSA and ML-DSA together) and the rescue lock (SLH-DSA, hash-based only). Neither public key is visible until the address spends.

Older addresses, `AMEIXA` followed by 40 hex characters, exist on the chain. They can receive coins and send them with the older transaction type `transfer`; new wallets should always create `AMEIXA1` addresses.

## 4. Transfer (`transfer2`)

### Content fields

| Field | Type | Rule |
|---|---|---|
| `type` | string | `"transfer2"` |
| `src` | string | the sending `AMEIXA1` address |
| `dst` | string | any valid address, different from `src` |
| `amount` | integer | micro, at least 1, below 2^63 |
| `nonce` | integer | the number of transactions already sent from `src` (`nonce` of `GET /api/v1/address/<src>`) |
| `tip` | integer | optional priority tip in micro, at least 1; leave the field out for no tip. Accepted from block height 1220. |

No other content fields exist. `true`/`false` and fractional numbers are never valid integers.

### What is signed

```
signed_content = JSON of the content fields, keys sorted, separators "," and ":", ASCII only, no spaces
context        = "AMEIXA|ameixa-mainnet|0a25a3ba4f9c6d7d5c73ebd74df7c962658032b09aa0a75210be7dc4c04796ce|transfer2"
M'             = 0x00 || len(context) (1 byte) || context || signed_content
```

- **ECDSA**: signature over `SHA-256(M')`, written as `r || s` (64 bytes) with `s <= n/2` (low s). Any nonce is valid; this code uses RFC 6979.
- **ML-DSA-65**: the FIPS 204 signature of `signed_content` with the context string `context` (pure ML-DSA). 3309 bytes.
- **SLH-DSA-SHAKE-128s**: the FIPS 205 signature of `signed_content` with the context string `context` (pure SLH-DSA, the message is `M'`). 7856 bytes.

The context binds every signature to this network, this genesis block and this transaction type.

### Authorization fields

A transfer carries exactly one of these sets, next to the content fields:

| Path | Fields |
|---|---|
| Daily, first spend of the address | `ec_sig`, `ml_sig`, `ec_pub`, `ml_pub`, `h_rescue` |
| Daily, later spends | `ec_sig`, `ml_sig` |
| Rescue | `slh_pub`, `slh_sig`, `h_daily` |

- `ec_sig`, `ml_sig`, `ec_pub`, `ml_pub`, `slh_pub`, `slh_sig` are standard base64 (with `=` padding) of the exact byte length; any other spelling is refused.
- `h_rescue`, `h_daily` are 64 hex characters.
- On its first daily spend an address registers its public keys on the chain; later spends carry only the two signatures. `registered` in `GET /api/v1/address/<address>` says which case applies. Sending the same keys again on a later spend is accepted.
- The rescue path is for emergencies: it works with no registration and keeps working if the network ever switches the daily signatures off.
- A whole transaction is at most 16 KiB of JSON.

### Fee and tip

```
fee = max(amount * fee_bps // 10000, 1000)
```

- `fee_bps` is that of the phase of the previous block: 0 in phase 1, then 10, 20, 30, 50, 70 and 100. The current value is `fee_bps` in `GET /api/v1/mining_info`.
- The fee is taken from the amount: the receiver gets `amount - fee`, so the amount must be greater than the fee.
- The tip is paid on top of the amount: the sender needs a balance of at least `amount + tip`; the receiver still gets `amount - fee`.
- Fee and tip go to the recycling pool, which turns every whole AMEIXA collected into a coin that miners can win again. No coin is created by a transfer.
- When blocks are full, nodes include the transfers with the highest tip per byte of transaction first; mining wins have places of their own and are never displaced by tips. `tip` is `true` in `GET /api/v1/mining_info` once tips are accepted.

### Other rules

- `nonce` must be exactly the current nonce of `src`: each address has one transfer waiting at a time; send the next one after the previous is in a block.
- The first transfer to an address the chain has never seen must be at least 0.01 AMEIXA (node policy).

## 5. Transaction ids

```
txid  = SHA-256(signed_content)                                   (hex)
wtxid = SHA-256(JSON of the whole transaction, keys sorted, separators ", " and ": ")
```

- `txid` covers the content only, so it does not change with the signatures: use it to follow a payment. `wtxid` identifies one exact signed copy.
- For older transaction types (`transfer`, `mint`) the id is the SHA-256 of the whole transaction JSON with sorted keys (Python `json.dumps(tx, sort_keys=True)`, separators `", "` and `": "`).

## 6. Sending

```
POST /api/v1/p2p/tx
{"tx": { ...the signed transaction... }}
```

The answer is `{"status": true, "motivo": null}` when the node accepted it into its queue, or `{"status": false, "motivo": "<reason>"}`. The reasons are listed in `docs/API.md`. Then follow it with `GET /api/v1/tx/<txid>` or the address history until it is in a block, and count confirmations as in `docs/EXCHANGES.md`.

## 7. Mining wins (`mint2`)

Wins are made by the miner in the web wallet and by `tools/wallet_cli.py mine`; a wallet that only holds and sends coins does not need them. A `mint2` has the content fields `type`, `dst`, `amount` (whole coins, 1), `numbers` (one chosen number), `seed`, `nonce` (string), optional `host` and `recycled`, and the block template fields `ref`, `template_height`, `template_producer`, `commons_root`; it is signed exactly like a transfer, with `context` ending in `|mint2`, and `dst` is the owner of the signing keys. The seed is the memory-hard hash of the template id, the address, the chosen numbers and the nonce; `ledger/template.py`, `ledger/pow_hash.py` and `ledger/phases.py` define it.

## 8. Blocks

Blocks are JSON objects linked by `prev_hash`. From the v22 rules every block header commits to the transactions by `txid` (`merkle_root`), to the full signed transactions by `wtxid` (`witness_root`) and to the whole network state after the block (`state_root`), and from height 1200 to the weight of each mining win in it (`weight_unit`). A wallet reads blocks through `GET /api/v1/block/<height>` and `GET /api/v1/transactions`; validating blocks is the node's work (`ledger/block.py`, `ledger/chain.py`).

## 9. Daily chain copy

https://github.com/Ameixa99/ameixa-chain/releases holds a copy of the whole chain, renewed every day; the newest release is marked latest. Each release has two files:

- `chain.jsonl.gz`: gzip of one block per line, from the genesis to the tip, as JSON with sorted keys and no spaces.
- `manifest.json`: `format` (`ameixa-chain-copy-1`), `network`, `genesis_hash`, `height`, `tip_hash`, `file` (`chain.jsonl.gz`), `bytes` and `sha256` of that file, `created_utc`, and `signature`.

`signature` is `{"key_id": ..., "sig": ...}`: an ECDSA secp256k1 signature, SHA-256, `r||s` in hex with low `s`, over the bytes `AMEIXA-CHAIN-COPY-1` followed by the manifest without `signature` as JSON with sorted keys, separators `,` and `:` and ASCII only. `key_id` is the first 32 hex characters of the SHA-256 of the 64-byte public key; the accepted keys are in `protocol.CHAIN_COPY_KEYS`. `network/bootstrap.py` (`conferir_manifesto`, `bootstrap_from_copy`) checks a copy; a copy is only a faster way to get blocks, and every block in it is validated like any other.
