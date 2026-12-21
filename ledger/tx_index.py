"""Transaction index (SQLite, next to blocks.jsonl): per-address history and the
height of each transaction. Not consensus: rebuilt from the chain when missing or
out of sync.
"""

import hashlib
import json
import os
import sqlite3
import threading


def txid_de(tx):
    from ledger import rules_v2 as regras_v2
    return regras_v2.txid(tx)


class IndiceTx:
    def __init__(self, caminho):
        self.caminho = caminho
        self._lock = threading.RLock()
        self._db = None
        self._abrir()


    def _abrir(self):
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                except Exception:
                    pass
                self._db = None
            try:
                self._db = self._conectar()
            except sqlite3.DatabaseError:
                self._descartar_arquivo()
                self._db = self._conectar()

    def _conectar(self):
        db = sqlite3.connect(self.caminho, check_same_thread=False, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS txs (txid TEXT PRIMARY KEY, height INTEGER NOT NULL, "
                   "corpo TEXT NOT NULL) WITHOUT ROWID")
        db.execute("CREATE TABLE IF NOT EXISTS hist (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
                   "addr TEXT NOT NULL, txid TEXT NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS hist_addr ON hist (addr, seq)")
        db.execute("SELECT count(*) FROM meta").fetchone()
        return db

    def _descartar_arquivo(self):
        for suf in ("", "-wal", "-shm"):
            try:
                os.unlink(self.caminho + suf)
            except OSError:
                pass


    def meta(self):
        with self._lock:
            r = dict(self._db.execute("SELECT k, v FROM meta").fetchall())
        try:
            return int(r["altura"]), r["hash"]
        except (KeyError, ValueError):
            return -1, None

    def zerar(self):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM hist")
                self._db.execute("DELETE FROM txs")
                self._db.execute("DELETE FROM meta")
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def acrescentar(self, blocos):
        blocos = list(blocos)
        if not blocos:
            return
        with self._lock:
            self._db.execute("BEGIN")
            try:
                for blk in blocos:
                    h = blk["height"]
                    for tx in blk.get("txs", []):
                        try:
                            txid = txid_de(tx)
                        except (TypeError, ValueError):
                            continue
                        self._db.execute("INSERT OR REPLACE INTO txs VALUES (?, ?, ?)",
                                         (txid, h, json.dumps(tx, sort_keys=True)))
                        dst, src = tx.get("dst"), tx.get("src")
                        if dst:
                            self._db.execute("INSERT INTO hist (addr, txid) VALUES (?, ?)", (dst, txid))
                        if src and src != dst:
                            self._db.execute("INSERT INTO hist (addr, txid) VALUES (?, ?)", (src, txid))
                        host = tx.get("host")
                        if isinstance(host, str) and host and host != dst and host != src:
                            self._db.execute("INSERT INTO hist (addr, txid) VALUES (?, ?)", (host, txid))
                ultimo = blocos[-1]
                self._db.execute("INSERT OR REPLACE INTO meta VALUES ('altura', ?)", (str(ultimo["height"]),))
                self._db.execute("INSERT OR REPLACE INTO meta VALUES ('hash', ?)", (ultimo["hash"],))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def sincronizar(self, cadeia):
        h, hh = self.meta()
        if 0 <= h < len(cadeia) and cadeia[h].get("hash") == hh:
            self.acrescentar(cadeia[h + 1:])
        else:
            self.zerar()
            self.acrescentar(cadeia)


    def pagina(self, addr, limite, deslocamento):
        with self._lock:
            total = self._db.execute("SELECT count(*) FROM hist WHERE addr=?", (addr,)).fetchone()[0]
            if deslocamento >= total:
                return total, []
            linhas = self._db.execute(
                "SELECT t.height, t.corpo FROM hist h JOIN txs t ON t.txid = h.txid "
                "WHERE h.addr=? ORDER BY h.seq DESC LIMIT ? OFFSET ?",
                (addr, limite, deslocamento)).fetchall()
        return total, [{"height": h, "tx": json.loads(t)} for h, t in linhas]

    def altura_da_tx(self, txid):
        with self._lock:
            r = self._db.execute("SELECT height FROM txs WHERE txid=?", (txid,)).fetchone()
        return r[0] if r else None

    def fechar(self):
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None
