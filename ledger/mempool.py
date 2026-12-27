"""Pending transactions waiting to be included in a block."""

import hashlib
import json
import math
import os
import tempfile
import threading
import time

from ledger import rules_v2 as regras_v2
from ledger.limits import tx_within_limits

MEMPOOL_FILE = os.path.join(os.path.dirname(__file__), "mempool.json")

TX_TTL = 600

MAX_MEMPOOL_SIZE = 500

MAX_TX_PER_ADDRESS = 20

MAX_TX_PER_SECOND = 50

RESERVA_VAGAS_MINT = 50
RESERVA_POR_SEGUNDO_MINT = 10


def chave_prioridade(item):
    """Order in which a node builds blocks (node policy, not a consensus rule): wins first; then the
    transfers by tip per byte, highest first; on a tie, the order of arrival."""
    txid, w = item
    tx = w["tx"]
    if tx.get("type") in ("mint", "mint2"):
        return (0, 0, w["added_at"], txid)
    try:
        tamanho = max(1, len(json.dumps(tx, sort_keys=True)))
    except (TypeError, ValueError):
        tamanho = 1
    return (1, -(regras_v2.gorjeta(tx) * 1_000_000 // tamanho), w["added_at"], txid)


class Mempool:
    """Pending transactions, persisted atomically."""
    def __init__(self):
        self.lock = threading.Lock()
        self.pool = {}

        self.recent_add_times = []

        self._np_d = {}

        self._load()

    def _np(self):
        d = self.__dict__.get("_np_d")
        if d is None:
            d = self.__dict__["_np_d"] = {}
        return d

    @staticmethod
    def _chave_nonce(tx):
        if tx.get("type") in ("transfer", "transfer2"):
            return (tx.get("src"), tx.get("nonce"))
        return None

    def _reindexar(self):
        self._np_d = {}
        for txid, w in self.pool.items():
            k = self._chave_nonce(w["tx"])
            if k is not None:
                self._np()[k] = txid

    @staticmethod
    def _tipos_ok(tx):
        def inteiro(v):
            return isinstance(v, int) and not isinstance(v, bool)
        t = tx.get("type")
        if t in ("transfer", "transfer2"):
            return (isinstance(tx.get("src"), str) and isinstance(tx.get("dst"), str)
                    and inteiro(tx.get("amount")) and inteiro(tx.get("nonce")))
        if t in ("mint", "mint2"):
            return isinstance(tx.get("dst"), str) and isinstance(tx.get("nonce"), str)
        return False

    @staticmethod
    def _entrada_valida(txid, w):
        try:
            return (isinstance(txid, str) and isinstance(w, dict)
                    and isinstance(w.get("tx"), dict)
                    and isinstance(w.get("added_at"), (int, float))
                    and not isinstance(w.get("added_at"), bool)
                    and math.isfinite(w["added_at"])
                    and Mempool._tipos_ok(w["tx"])
                    and (regras_v2.canonica(w["tx"]) if regras_v2.eh_v2(w["tx"]) else tx_within_limits(w["tx"]))
                    and hashlib.sha256(json.dumps(w["tx"], sort_keys=True).encode()).hexdigest() == txid)
        except Exception:
            return False

    def _quarentena(self):
        try:
            os.replace(MEMPOOL_FILE, f"{MEMPOOL_FILE}.corrupt-{int(time.time())}")
        except OSError:
            try:
                os.unlink(MEMPOOL_FILE)
            except OSError:
                pass


    def _load(self):
        if not os.path.exists(MEMPOOL_FILE):
            self.pool = {}
            self._np_d = {}
            self._save()
            return

        try:
            with open(MEMPOOL_FILE, "r") as f:
                dados = json.load(f)
            if not isinstance(dados, dict):
                raise ValueError("mempool.json is not an object")
        except (OSError, ValueError):
            self._quarentena()
            self.pool = {}
            self._np_d = {}
            self._save()
            return

        pool = {}
        vistos = set()
        descartou = False
        for txid, w in sorted(dados.items()):
            if len(pool) >= MAX_MEMPOOL_SIZE:
                descartou = True
                break
            if not self._entrada_valida(txid, w):
                descartou = True
                continue
            k = self._chave_nonce(w["tx"])
            if k is not None:
                if k in vistos:
                    descartou = True
                    continue
                vistos.add(k)
            pool[txid] = w
        self.pool = pool
        self._reindexar()
        if descartou:
            self._save()


    def _save(self):
        d = os.path.dirname(MEMPOOL_FILE) or "."
        fd, tmp = tempfile.mkstemp(prefix=".mempool_", suffix=".tmp", dir=d)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(self.pool, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, MEMPOOL_FILE)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


    def reload_from_disk(self):
        with self.lock:
            self._load()


    def nonce_pendente(self, src, nonce) -> bool:
        try:
            with self.lock:
                return (src, nonce) in self._np()
        except TypeError:
            return False

    def quantos_mints(self) -> int:
        with self.lock:
            return sum(1 for w in self.pool.values() if w["tx"].get("type") in ("mint", "mint2"))

    def mint_pendente(self, dst) -> bool:
        with self.lock:
            for w in self.pool.values():
                t = w["tx"]
                if t.get("type") in ("mint", "mint2") and t.get("dst") == dst:
                    return True
        return False

    def exists(self, txid: str):
        with self.lock:
            return txid in self.pool


    def add(self, txid: str, tx: dict):
        return self.add_com_motivo(txid, tx)[0]

    def add_com_motivo(self, txid: str, tx: dict):
        """Add a transaction; returns (accepted, reason)."""
        now = int(time.time())

        with self.lock:
            agora_mono = time.monotonic()

            if txid in self.pool:
                return False, "duplicada"

            eh_mint = tx.get("type") in ("mint", "mint2")

            if len(self.pool) >= (MAX_MEMPOOL_SIZE if eh_mint else MAX_MEMPOOL_SIZE - RESERVA_VAGAS_MINT):
                return False, "mempool_cheio"

            chave = self._chave_nonce(tx)
            if chave is not None and chave in self._np():
                return False, "nonce_ja_pendente"


            self.recent_add_times = [
                t for t in self.recent_add_times if agora_mono - t < 1.0
            ]

            if len(self.recent_add_times) >= (
                    MAX_TX_PER_SECOND if eh_mint else MAX_TX_PER_SECOND - RESERVA_POR_SEGUNDO_MINT):
                return False, "limite_por_segundo"


            addr = tx.get("src") or tx.get("dst")

            if addr:
                count = 0

                for wrapper in self.pool.values():
                    existing = wrapper["tx"]

                    existing_addr = existing.get("src") or existing.get("dst")

                    if existing_addr == addr:
                        count += 1

                        if count >= MAX_TX_PER_ADDRESS:
                            return False, "limite_por_endereco"


            if eh_mint:

                dst = tx.get("dst")

                for wrapper in self.pool.values():
                    existing = wrapper["tx"]

                    if (
                        existing.get("type") in ("mint", "mint2")
                        and existing.get("dst") == dst
                    ):
                        return False, "mint_ja_pendente"


            self.pool[txid] = {
                "tx": tx,
                "added_at": now,
            }
            if chave is not None:
                self._np()[chave] = txid

            try:
                self._save()
            except Exception:
                self._tirar(txid)
                return False, "erro_de_gravacao"

            self.recent_add_times.append(agora_mono)

            return True, "ok"


    def _desfazer(self, antes):
        self.pool, np = antes
        self._np_d = np

    def _foto(self):
        return dict(self.pool), dict(self._np())

    def _tirar(self, txid):
        w = self.pool.pop(txid, None)
        if w is not None:
            k = self._chave_nonce(w["tx"])
            if k is not None and self._np().get(k) == txid:
                del self._np()[k]
        return w

    def purge_expired(self):
        """Drop transactions older than the expiry time."""
        now = int(time.time())

        removed = []

        with self.lock:
            antes = self._foto()

            for txid, wrapper in list(self.pool.items()):

                age = now - wrapper.get("added_at", now)

                if age > TX_TTL:
                    removed.append(txid)
                    self._tirar(txid)

            if removed:
                try:
                    self._save()
                except Exception:
                    self._desfazer(antes)
                    return []

        return removed


    def remove(self, txid: str):
        with self.lock:
            antes = self._foto()
            existed = self._tirar(txid) is not None
            if existed:
                try:
                    self._save()
                except Exception:
                    self._desfazer(antes)
                    return False
            return existed

    def remove_many(self, txids):
        with self.lock:
            antes = self._foto()
            n = 0
            for txid in txids:
                if self._tirar(txid) is not None:
                    n += 1
            if n:
                try:
                    self._save()
                except Exception:
                    self._desfazer(antes)
                    return 0
            return n


    def all(self):
        with self.lock:
            return dict(self.pool)


    def clear(self):
        with self.lock:
            antes = self._foto()
            self.pool = {}
            self._np_d = {}
            try:
                self._save()
            except Exception:
                self._desfazer(antes)
                return False
            return True
