"""Block storage on disk.

Only the most recent blocks stay in memory. Older blocks of the best chain are
read from blocks.jsonl (the source of truth) through an SQLite index kept next
to it. The index is rebuilt from the file whenever it is missing or out of sync.
"""

import collections
import json
import os
import sqlite3
import threading

from ledger import chain_file as arquivo_cadeia


class Armazem:
    def __init__(self, arquivo, caminho_db=None):
        self.arquivo = arquivo
        self.caminho = caminho_db or (arquivo + ".armazem.sqlite")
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
        cols = {r[1]: (r[2] or "").upper() for r in db.execute("PRAGMA table_info(bloco)")}
        # a3: the weight by the block template rule; an index without it is rebuilt too
        if cols and (cols.get("a0") != "TEXT" or cols.get("a3") != "TEXT"):
            db.execute("DROP TABLE bloco")
            db.execute("DELETE FROM meta")
        db.execute("CREATE TABLE IF NOT EXISTS bloco (altura INTEGER PRIMARY KEY, hash TEXT NOT NULL, "
                   "off INTEGER NOT NULL, a0 TEXT NOT NULL, a1 INTEGER NOT NULL, a2 INTEGER NOT NULL, a3 TEXT NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS bloco_hash ON bloco (hash)")
        db.execute("SELECT count(*) FROM meta").fetchone()
        return db

    def _descartar_arquivo(self):
        for suf in ("", "-wal", "-shm"):
            try:
                os.unlink(self.caminho + suf)
            except OSError:
                pass

    def fechar(self):
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None


    def contagem(self):
        with self._lock:
            m = self._db.execute("SELECT max(altura) FROM bloco").fetchone()[0]
        return 0 if m is None else m + 1

    def hash_em(self, altura):
        with self._lock:
            r = self._db.execute("SELECT hash FROM bloco WHERE altura=?", (altura,)).fetchone()
        return r[0] if r else None

    def altura_de(self, h):
        with self._lock:
            r = self._db.execute("SELECT altura FROM bloco WHERE hash=?", (h,)).fetchone()
        return r[0] if r else None

    def acum_de(self, h):
        with self._lock:
            r = self._db.execute("SELECT a0, a1, a2, a3 FROM bloco WHERE hash=?", (h,)).fetchone()
        return (int(r[0]), r[1], r[2], int(r[3])) if r else None

    def _posicao(self, altura):
        with self._lock:
            return self._db.execute("SELECT off FROM bloco WHERE altura=?", (altura,)).fetchone()

    def bloco_em(self, altura):
        r = self._posicao(altura)
        if r is None:
            return None
        with arquivo_cadeia.abrir(self.arquivo, "rb") as f:
            f.seek(r[0])
            linha = f.readline()
        b = json.loads(linha)
        if b.get("height") != altura:
            raise RuntimeError(f"block store: position {altura} points to another block")
        return b

    def sequencia(self, ini, fim):
        if fim <= ini:
            return
        r = self._posicao(ini)
        if r is None:
            raise IndexError("chain index out of range")
        altura = ini
        with arquivo_cadeia.abrir(self.arquivo, "rb") as f:
            f.seek(r[0])
            while altura < fim:
                linha = f.readline()
                if not linha:
                    raise RuntimeError("block store: file shorter than the index")
                if not linha.strip():
                    continue
                yield json.loads(linha)
                altura += 1


    def _meta(self):
        with self._lock:
            return dict(self._db.execute("SELECT k, v FROM meta").fetchall())

    def acrescentar(self, linhas, tamanho_arquivo):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.executemany(
                    "INSERT OR REPLACE INTO bloco VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(a, h, o, str(ac[0]), ac[1], ac[2], str(ac[3])) for a, h, o, ac in linhas])
                self._db.execute("INSERT OR REPLACE INTO meta VALUES ('tam', ?)", (str(tamanho_arquivo),))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def cortar(self, n):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM bloco WHERE altura >= ?", (n,))
                self._db.execute("DELETE FROM meta WHERE k='tam'")
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def posicao_de(self, altura):
        r = self._posicao(altura)
        return None if r is None else r[0]


    def consistente(self):
        try:
            tam = arquivo_cadeia.tamanho(self.arquivo)
            m = self._meta()
            if m.get("tam") != str(tam):
                return False
            n = self.contagem()
            if n == 0:
                return tam == 0
            ult = self._db.execute("SELECT hash, off FROM bloco WHERE altura=?", (n - 1,)).fetchone()
            if ult is None:
                return False
            with arquivo_cadeia.abrir(self.arquivo, "rb") as f:
                f.seek(ult[1])
                linha = f.readline()
            if ult[1] + len(linha) != tam:
                return False
            b = json.loads(linha)
            return b.get("hash") == ult[0] and b.get("height") == n - 1
        except (OSError, ValueError, sqlite3.DatabaseError):
            return False

    def reconstruir(self, acumular, _repetiu=False):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM bloco")
                self._db.execute("DELETE FROM meta")
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            lote = []
            ac = (0, 0, 0, 0)
            altura = 0
            off = 0
            ultimo_hash = None
            descartadas = []
            boas = []
            with arquivo_cadeia.abrir(self.arquivo, "rb") as f:
                for linha in f:
                    tam_linha = len(linha)
                    if linha.strip():
                        b = json.loads(linha)
                        segue = (b.get("height") == altura
                                 and (altura == 0 or b.get("prev_hash") == ultimo_hash))
                        if segue:
                            ac = acumular(b, ac)
                            lote.append((altura, b["hash"], off, ac))
                            ultimo_hash = b["hash"]
                            altura += 1
                            if len(lote) >= 5000:
                                self.acrescentar(lote, off + tam_linha)
                                lote = []
                        else:
                            descartadas.append((off, tam_linha))
                    off += tam_linha
            if descartadas and altura > 0 and not _repetiu:
                self._reescrever_sem(descartadas)
                return self.reconstruir(acumular, _repetiu=True)
            if descartadas and altura == 0:
                raise RuntimeError("blocks.jsonl: does not start with the block at height 0")
            self.acrescentar(lote, off)

    def _reescrever_sem(self, trechos):
        base = 0
        est = arquivo_cadeia.carregar_estado(self.arquivo)
        if est is not None:
            base = est["base_off"]
            if any(off < base for off, _ in trechos):
                raise RuntimeError("blocks.jsonl: line out of sequence inside the compressed part of the chain")
            trechos = [(off - base, tam) for off, tam in trechos]
        tmp = self.arquivo + ".tmp"
        with open(self.arquivo, "rb") as src, open(tmp, "wb") as out, open(self.arquivo + ".descartadas", "ab") as lixo:
            pos = 0
            for off, tam in trechos:
                restante = off - pos
                while restante > 0:
                    pedaco = src.read(min(1 << 20, restante))
                    out.write(pedaco)
                    restante -= len(pedaco)
                lixo.write(src.read(tam))
                pos = off + tam
            while True:
                pedaco = src.read(1 << 20)
                if not pedaco:
                    break
                out.write(pedaco)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, self.arquivo)

    def sincronizar(self, acumular):
        if not self.consistente():
            self.reconstruir(acumular)


class Blocos:
    def __init__(self, armazem):
        self._arm = armazem
        self.quentes = {}
        self.n_frios = 0
        self._cache = collections.OrderedDict()
        self._cache_lock = threading.Lock()

    def _frio(self, h):
        with self._cache_lock:
            b = self._cache.get(h)
            if b is not None:
                self._cache.move_to_end(h)
                return b
        a = self._arm.altura_de(h)
        if a is None:
            return None
        b = self._arm.bloco_em(a)
        if b is None or b.get("hash") != h:
            return None
        with self._cache_lock:
            self._cache[h] = b
            while len(self._cache) > 64:
                self._cache.popitem(last=False)
        return b

    def __getitem__(self, h):
        b = self.quentes.get(h)
        if b is None:
            b = self._frio(h)
            if b is None:
                raise KeyError(h)
        return b

    def get(self, h, padrao=None):
        b = self.quentes.get(h)
        if b is None:
            b = self._frio(h)
        return padrao if b is None else b

    def __contains__(self, h):
        return h in self.quentes or self._frio(h) is not None

    def __setitem__(self, h, b):
        self.quentes[h] = b

    def __delitem__(self, h):
        del self.quentes[h]

    def pop(self, h, *padrao):
        return self.quentes.pop(h, *padrao)

    def __len__(self):
        return len(self.quentes) + self.n_frios

    def __iter__(self):
        return iter(self.quentes)

    def keys(self):
        return self.quentes.keys()

    def values(self):
        return self.quentes.values()

    def items(self):
        return self.quentes.items()


class ListaCadeia:
    def __init__(self, armazem, base=0, quente=None):
        self._arm = armazem
        self._bq = (base, quente if quente is not None else [])

    @property
    def base(self):
        return self._bq[0]

    def __len__(self):
        base, q = self._bq
        return base + len(q)

    def __getitem__(self, i):
        base, q = self._bq
        n = base + len(q)
        if isinstance(i, slice):
            ini, fim, passo = i.indices(n)
            if passo == 1:
                return list(self.faixa(ini, fim))
            return [self[k] for k in range(ini, fim, passo)]
        if i < 0:
            i += n
        if not 0 <= i < n:
            raise IndexError("chain index out of range")
        if i >= base:
            return q[i - base]
        b = self._arm.bloco_em(i)
        if b is None:
            raise IndexError("chain index out of range")
        return b

    def faixa(self, ini, fim):
        base, q = self._bq
        if ini < min(fim, base):
            yield from self._arm.sequencia(ini, min(fim, base))
        for k in range(max(ini, base), fim):
            yield q[k - base]

    def __iter__(self):
        return self.faixa(0, len(self))

    def extend(self, novos):
        self._bq[1].extend(novos)

    def cortada(self, n):
        base, q = self._bq
        if n >= base:
            return ListaCadeia(self._arm, base, q[:n - base])
        return ListaCadeia(self._arm, n, [])

    def com(self, novos):
        base, q = self._bq
        return ListaCadeia(self._arm, base, q + list(novos))

    def recolher(self, nova_base):
        base, q = self._bq
        if nova_base > base:
            self._bq = (nova_base, q[nova_base - base:])
