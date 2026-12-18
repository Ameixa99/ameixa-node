# Mining widget: how to put it on your site

Any website can let its visitors mine Ameixa, without running a node or handling anyone's private key.

## Basic use

Paste this into any HTML page:

```html
<iframe
  src="https://YOUR-NODE/widget"
  width="360"
  height="280"
  style="border:1px solid #ddd; border-radius:8px;">
</iframe>
```

Replace `YOUR-NODE` with the address of the node you use: your own, or a public node you trust.

## Why an `<iframe>` and not a script on your page

Inside the iframe, the visitor's wallet is isolated: JavaScript from your site (or any other script on your
page, such as ads) cannot reach it. This is the same principle payment sites use for card fields. If you
include the widget code directly in your page, your own JavaScript gains access to the visitor's wallet, so
only do that if you trust every script that runs on your page.

## Earning the hosting bonus

Run a node with a producer key (see `docs/HOST-NODE.md`). The widget served by your node already names your
address as host, so each person who mines through it shares a small percentage of the reward with you.

You can also name an address explicitly on any node's widget:

```html
<iframe src="https://YOUR-NODE/widget?host=YOUR_AMEIXA_ADDRESS" ...>
```

The bonus is paid when that address is eligible: within the last 30 days it assembled a block containing a
mining transaction from another address that named it as host. The percentage is set by the network
(`host_bonus_bps` in `ledger/phases.py`), never by your site. Without a `host`, 100% of the reward goes to
the miner.

## Security

- The visitor's private key never leaves their browser: not to you, not to the node.
- The network enforces the bonus percentage; a site cannot configure a higher value.
- The node checks the signature of every transaction before accepting it, so nobody can mine on behalf of someone else.

## Checking that you are on the official network

Before pointing a widget at a node, compare its genesis hash with the official one. It is shown by
`GET /api/v1/mining_info`, field `genesis_hash`, and it must start with `0a25a3ba4f9c6d7d`.

## Signing library

The widget does not load scripts from a CDN. Its signing library (`web/static/pq/ameixa-pq.min.js`, built
reproducibly from pinned versions) is served with a pinned hash and Subresource Integrity (`integrity` +
`crossorigin`).

## Full-page wallet

The same page opened directly at `/wallet` works as a complete wallet (create or import the key, balance,
send, mine). The key stays in the browser of whoever uses it.
