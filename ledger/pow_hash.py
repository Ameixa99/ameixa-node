"""Memory-hard hash used by the mini-PoW, built only from SHA-256.

It fills N_BLOCKS hashes in sequence and then runs MIX_ROUNDS passes of
data-dependent reads over them. The JavaScript version in the widget must
compute exactly the same result.
"""

import hashlib

# 4096 * 32 bytes = 128 KB per attempt.
N_BLOCKS = 4096
MIX_ROUNDS = 2048


def memory_hard_hash(data: bytes) -> bytes:
    blocks = [None] * N_BLOCKS
    cur = hashlib.sha256(data).digest()
    blocks[0] = cur
    for i in range(1, N_BLOCKS):
        cur = hashlib.sha256(cur).digest()
        blocks[i] = cur

    acc = blocks[-1]
    for _ in range(MIX_ROUNDS):
        idx = int.from_bytes(acc[:4], "big") % N_BLOCKS
        acc = hashlib.sha256(acc + blocks[idx]).digest()

    return acc


def memory_hard_hexdigest(data: bytes) -> str:
    return memory_hard_hash(data).hex()
