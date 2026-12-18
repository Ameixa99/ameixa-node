# Security

## What protects your coins

- **Two signatures from different mathematical families.** Every ordinary spend from an `AMEIXA1` address
  carries an ECDSA (secp256k1) signature and an ML-DSA-65 signature (NIST FIPS 204). Both must be valid,
  so breaking one of them is not enough to move anyone's coins.
- **A rescue key inside every address.** Each `AMEIXA1` address also commits to an SLH-DSA-SHAKE-128s key
  (NIST FIPS 205), a signature that relies only on hash functions. It is the owner's alternative way to
  spend, on its own, if the everyday keys can no longer be used. Only its fingerprint is in the address;
  the key itself is revealed only if it is ever used.
- **One secret, three keys.** A single 32-byte key derives all three keys, so a backup is one line.
- **Addresses with a checksum.** `AMEIXA1` addresses use bech32m (BIP-350): a mistyped address is
  rejected instead of sending coins to nowhere.
- **Signatures bound to this network.** Every signature from an `AMEIXA1` address covers the network
  name, the genesis block and the transaction type, so it cannot be reused on another network or for
  another kind of transaction.
- **No coin is ever frozen.** Older addresses keep working. Moving them to an `AMEIXA1` address, which
  brings all the protections above, is one click in the wallet ("Upgrade wallet") or one command
  (`ferramentas/carteira.py upgrade`).
- **Keys stay with you.** The web wallet creates and keeps its key only in your own browser, separately
  for each site. The command-line wallet keeps it in a file encrypted with your passphrase. Nodes only
  ever receive signed transactions.

## What keeps the network honest and light

- Every node checks every rule by itself. A block that breaks any rule is rejected by every honest node,
  whoever sent it.
- Since the v22 rules (block 1158), every block commits to the complete state of the network (balances,
  nonces, registered keys and the weight of the chain). A new node starts from a recent state that it verifies against that commitment,
  and then validates every new block in full. It does not have to replay the whole history.
- A full node can keep only block headers below its newest verified state (`ferramentas/podar_historico.py`)
  and still knows the exact weight of the whole chain.
- Checkpoints of the chain are built into each release.

## Built only from open standards

SHA-256, ECDSA secp256k1, ML-DSA (FIPS 204), SLH-DSA (FIPS 205), bech32m (BIP-350) and MuHash3072.
The way Ameixa combines them is its own design. The implementations are checked against the official
NIST and BIP test vectors, and the browser wallet and the node produce and accept exactly the same
signatures.

## Verify what you download

Each release is published as `ameixa-node-<version>.zip` together with `SHA256SUMS` and
`SHA256SUMS.sig`, signed with the project release key (ML-DSA-65 and SLH-DSA; both must be valid).

1. Download the three files into the same folder.
2. From a copy of this repository taken from GitHub (not from inside the zip you are checking), run,
   with Python 3.11 or newer and `cryptography` installed:
   ```
   python ferramentas/conferir_versao.py ameixa-node-<version>.zip SHA256SUMS SHA256SUMS.sig
   ```
3. It must print `OK: official, unchanged release.` Compare the `Signed with key id` it prints with the
   project key id `dca5827aa6bc78bb565de88c22e23f98`. If anything differs, do not use that download.

The build is reproducible: with `--compare <source folder>` the tool checks that a release you build
yourself from the source gives exactly the same files.

When an official release starts, the node also checks its program files against the signed manifest
and stops if one of them was changed, removed or added.

## Report a vulnerability

Please use GitHub's private vulnerability reporting on this repository (the **Security** tab, then
**Report a vulnerability**). Do not open a public issue for a vulnerability.
