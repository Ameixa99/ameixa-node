"""Shared re-entrant lock for signing, verification and key generation."""

import threading

CRYPTO_LOCK = threading.RLock()
