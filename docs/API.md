# Node API

Every node serves the same HTTP API, by default on `http://127.0.0.1:8000`. All answers are JSON. Amounts ending in `_micro` are in micro (`1 AMEIXA = 1,000,000 micro`); `balance` is in AMEIXA.

Requests are limited per IP address over 10 seconds (see "Request limits" in `docs/EXCHANGES.md`); an HTTP 429 answer means "try again shortly". How transactions are built and signed is in `docs/PROTOCOL.md`.

## Chain

| Request | Answer |
|---|---|
| `GET /api/v1/status` | `height` (newest block), `supply` (AMEIXA emitted), `phase`, `network`, `protocol_version`, `frozen`, `freeze_height` |
| `GET /api/v1/block/<height>` | The block at that height of the best chain: `hash`, `prev_hash`, `height`, `timestamp`, `txs`, header fields. 404 if there is none. |
| `GET /p2p/block/<hash>` | The block with that hash (64 hex characters), on any branch the node knows. |
| `GET /api/v1/blocks` | The newest blocks of the best chain, oldest first (up to 50): `{"blocks": [...]}` |
| `GET /api/v1/transactions?from_height=<h>&blocks=<n>` | Every transaction from height `h` on, for up to 100 blocks: `transactions` (each `txid`, `height`, `block_hash`, `confirmations`, `tx`), `tip_height`, `next_height` |
| `GET /api/v1/mempool` | Transactions waiting for a block, by the node's key: `{"<key>": {"tx": {...}, "added_at": <unix time>}}` |

## Addresses and transactions

| Request | Answer |
|---|---|
| `GET /api/v1/address/<address>?limit=50&offset=0` | `address`, `balance`, `balance_micro`, `nonce`, `registered` (AMEIXA1 addresses: whether its public keys are on the chain), `tip_height`, `tx_count`, `txs` (newest first, each `txid`, `height`, `confirmations`, `tx`; `limit` up to 200). 404 for an invalid address. |
| `GET /api/v1/tx/<txid>` | A transaction in a block of the best chain: `txid`, `height`, `block_hash`, `confirmations`, `tx`. 404 if it is not in a block. |
| `GET /api/v1/win/<txid>` | Public win verifier: every value the rules check for a win in the best chain, recomputed by the node: `height`, `block_hash`, `confirmations`, `type`, `address`, `template` (`ref`, `template_height`, `template_producer`, `commons_root`, or null), `producer`, `producer_signature_valid`, `seed`, `seed_valid`, `phase`, `range`, `picked_number`, `drawn_number`, `match`, `paid`, `reward`, `counts_toward_weight`, `weight` (the block's W when the win weighs, else 0). 404 if it is not a win in a block. |
| `GET /api/v1/win/<height>/<index>` | The same, for the transaction at position `index` (from 0) of the block at that height. Both answer 503 if the best chain changed during the check (ask again). |
| `POST /api/v1/p2p/tx` with `{"tx": {...}}` | Submits a signed transaction. `{"status": true, "motivo": null}` when it entered the queue, otherwise `{"status": false, "motivo": "<reason>"}`. |

### Reasons a transaction is refused

Nothing is lost when a transaction is refused: it was not included.

| `motivo` | Meaning |
|---|---|
| `saldo_insuficiente` | The balance is below `amount + tip` |
| `nonce_desatualizado` | `nonce` is not the current nonce of the address |
| `nonce_ja_pendente` | A transaction with this nonce is already waiting for a block |
| `valor_menor_que_taxa` | The amount is not greater than the fee |
| `valor_minimo_endereco_novo` | The first transfer to a new address must be at least 0.01 AMEIXA |
| `para_si_mesmo` | `src` and `dst` are the same |
| `endereco_invalido` | An address is not valid |
| `campos_fora_do_formato`, `malformada`, `campo_ausente`, `valor_invalido`, `nonce_invalido`, `tipo`, `acima_dos_limites` | The transaction does not have the exact format |
| `assinatura_invalida`, `assinatura_nao_canonica`, `chave_nao_confere`, `mensagem_nao_confere` | The signatures do not match the content or the address |
| `gorjeta_inativa` | A tip before its activation height (1220) |
| `v22_inativa` | AMEIXA1 transactions before their activation |
| `destino_nao_permitido` | The network does not accept this destination for this kind of address |
| `servidor_ocupado` | The node's queue is full; try again in a few seconds |
| `disco_quase_cheio` | The node's disk is almost full |

Mining wins have reasons of their own (`cooldown`, `seed_ja_usada`, `nao_atinge_alvo`, `molde_invalido` and others); the miners in this repository handle them.

## Mining

| Request | Answer |
|---|---|
| `GET /api/v1/mining_info` | Everything a miner needs for the next block: `prev_hash`, `phase`, `range`, `pow_bits`, `base_pow_bits`, `cooldown_seconds`, `fee_bps`, `host_bonus_bps`, `recycled`, `window`, `recent`, `network`, `genesis_hash`, and, when active, `v22`, `v2_only_wins`, `daily_off`, `tip` and `template` (the block template a win is bound to) |
| `POST /api/v1/mint` with `{"tx": {...}}` | Submits a win and waits briefly for its block: `{"status", "confirmado", "txid", "altura", "motivo"}` |
| `GET /api/v1/mint_status/<key>` | `{"estado": "confirmado" | "pendente" | "recusado" | "desconhecido"}` |

## Node to node

These routes are used by nodes to find each other and to exchange blocks; services do not need them.

`GET /p2p/peers`, `POST /p2p/peers`, `GET /p2p/chain/head`, `GET /p2p/chain/headers?from=<h>&limit=<n>`, `GET /p2p/chain/blocks?from=<h>&limit=<n>`, `GET /p2p/chain/block/<height>`, `GET /p2p/blocks/ancestrais/<hash>?n=<n>`, `POST /p2p/block`, `GET /p2p/state`, `GET /p2p/state/<block hash>?page=<n>`.

## Pages

`/` (home), `/wallet` (web wallet and miner), `/widget` (the same wallet for embedding), `/explorer` (search by address, transaction id, block height or block hash), `/host-guide`, `/about`, `/supporters`.
