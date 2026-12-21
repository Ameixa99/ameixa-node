"""Chain file with a compressed prefix.

blocks.jsonl stays the source of truth, one block per line. Closed blocks at the
start of a long chain can be stored compressed in parts next to it
(blocks.jsonl.prefixo/). Byte positions are logical, so indexes keep working
unchanged. Without the prefix folder the file behaves exactly as a plain file.

A part is used only after it is written, decompressed and checked against the
original text (size and SHA-256). State changes are atomic and an interrupted
run is completed or undone by recuperar(); nothing is deleted before a checked
copy exists.

Usage:  python3 chain_file.py [compactar|verificar|restaurar|estado] [path to blocks.jsonl]
"""

import bisect
import collections
import hashlib
import io
import json
import lzma
import os
import shutil
import sys
import threading
import time

VERSAO = 1
PARTE_BLOCOS = 500
MANTER_BLOCOS = 10_000
SUFIXO_PASTA = ".prefixo"
_MARGEM_DISCO = 256 * 1024 * 1024


class ArquivoCadeiaInconsistente(RuntimeError):
    pass


def _pasta(caminho):
    return caminho + SUFIXO_PASTA


def _arq_estado(caminho):
    return os.path.join(_pasta(caminho), "estado.json")


def _fsync_pasta(pasta):
    try:
        fd = os.open(pasta, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _escrever_atomico(destino, dados):
    tmp = destino + ".tmp"
    with open(tmp, "wb") as f:
        f.write(dados)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, destino)
    _fsync_pasta(os.path.dirname(os.path.abspath(destino)))


_cache_estado = {}
_cache_lock = threading.Lock()
_cache_partes = collections.OrderedDict()
PARTES_EM_CACHE = 4
REVALIDAR_A_CADA_S = 5.0


def _validar_estado(caminho, est):
    if not isinstance(est, dict) or est.get("versao") != VERSAO:
        raise ArquivoCadeiaInconsistente("compressed prefix state in an unknown format")
    off = altura = 0
    for p in est["partes"]:
        if p["altura"] != altura or p["off"] != off or p["n"] <= 0:
            raise ArquivoCadeiaInconsistente("compressed prefix parts out of sequence")
        altura += p["n"]
        off += p["bruto"]
        arq = os.path.join(_pasta(caminho), p["nome"])
        try:
            if os.path.getsize(arq) != p["comp"]:
                raise ArquivoCadeiaInconsistente("part %s has a different size than recorded" % p["nome"])
        except OSError:
            raise ArquivoCadeiaInconsistente("compressed prefix part %s not found" % p["nome"])
    if est["base_altura"] != altura or est["base_off"] != off:
        raise ArquivoCadeiaInconsistente("compressed prefix state does not match its parts")
    return est


def carregar_estado(caminho):
    arq = _arq_estado(caminho)
    try:
        st = os.stat(arq)
    except OSError:
        return None
    chave = (st.st_mtime_ns, st.st_size)
    agora = time.monotonic()
    with _cache_lock:
        c = _cache_estado.get(caminho)
        if c and c[0] == chave and agora - c[2] < REVALIDAR_A_CADA_S:
            return c[1]
        est = c[1] if (c and c[0] == chave) else None
    if est is None:
        with open(arq, "rb") as f:
            est = json.loads(f.read())
    _validar_estado(caminho, est)
    with _cache_lock:
        _cache_estado[caminho] = (chave, est, agora)
    return est


def _estado_vazio():
    return {"versao": VERSAO, "base_altura": 0, "base_off": 0, "partes": []}


def _primeira_altura(caminho):
    try:
        with open(caminho, "rb") as f:
            for linha in f:
                if linha.strip():
                    return json.loads(linha).get("height")
    except OSError:
        return None
    return None


def _conferir_cabeca(caminho, est):
    h = _primeira_altura(caminho)
    if h is None and est["partes"]:
        raise ArquivoCadeiaInconsistente(
            "blocks.jsonl is empty but the compressed prefix goes up to height %s: the newest blocks "
            "are missing; restore blocks.jsonl from a backup (do not delete the .prefixo folder)" % (est["base_altura"] - 1))
    if h is not None and h != est["base_altura"]:
        raise ArquivoCadeiaInconsistente(
            "blocks.jsonl starts at height %s but the compressed prefix ends at %s: "
            "a compression was interrupted; restart the node (it repairs this itself) or run "
            "`python3 ledger/chain_file.py recuperar`" % (h, est["base_altura"]))


def tamanho(caminho):
    est = carregar_estado(caminho)
    tam = os.path.getsize(caminho)
    return tam if est is None else est["base_off"] + tam


def _marca(caminho):
    st = os.stat(caminho)
    return (st.st_mtime_ns, st.st_ino)


def data_de_modificacao(caminho):
    """Change mark of the logical file, only compared with an earlier mark (equal = unchanged). It holds
    the time in nanoseconds and the inode: rewriting the whole file (os.replace) always changes the
    inode, even when size and time come out the same."""
    est = carregar_estado(caminho)
    m = _marca(caminho)
    if est is None:
        return m
    return (m, _marca(_arq_estado(caminho)))


def tem_prefixo(caminho):
    return carregar_estado(caminho) is not None


class _Logico(io.RawIOBase):
    def __init__(self, caminho, est):
        super().__init__()
        self._caminho = caminho
        self._est = est
        self._offs = [p["off"] for p in est["partes"]]
        self._base = est["base_off"]
        self._ativo = open(caminho, "rb")
        self._tam_ativo = os.fstat(self._ativo.fileno()).st_size
        self._pos = 0
        self._cache = (None, b"")

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, off, whence=io.SEEK_SET):
        if whence == io.SEEK_SET:
            nova = off
        elif whence == io.SEEK_CUR:
            nova = self._pos + off
        elif whence == io.SEEK_END:
            nova = self._base + self._tam_ativo + off
        else:
            raise ValueError("invalid whence")
        if nova < 0:
            raise ValueError("negative position")
        self._pos = nova
        return nova

    def _parte(self, i):
        p = self._est["partes"][i]
        nome = p["nome"]
        chave = (self._caminho, nome, p["sha256"])
        if self._cache[0] == chave:
            return self._cache[1]
        with _cache_lock:
            dados = _cache_partes.get(chave)
            if dados is not None:
                _cache_partes.move_to_end(chave)
        if dados is None:
            with open(os.path.join(_pasta(self._caminho), nome), "rb") as f:
                dados = lzma.decompress(f.read())
            if len(dados) != p["bruto"]:
                raise ArquivoCadeiaInconsistente("part %s decompresses to a different size than recorded" % nome)
            with _cache_lock:
                _cache_partes[chave] = dados
                while len(_cache_partes) > PARTES_EM_CACHE:
                    _cache_partes.popitem(last=False)
        self._cache = (chave, dados)
        return dados

    def readinto(self, b):
        n = len(b)
        if n == 0:
            return 0
        if self._pos < self._base:
            i = bisect.bisect_right(self._offs, self._pos) - 1
            dados = self._parte(i)
            ini = self._pos - self._est["partes"][i]["off"]
            pedaco = dados[ini:ini + n]
        else:
            self._ativo.seek(self._pos - self._base)
            pedaco = self._ativo.read(n)
        b[:len(pedaco)] = pedaco
        self._pos += len(pedaco)
        return len(pedaco)

    def close(self):
        if not self.closed:
            self._ativo.close()
            self._cache = (None, b"")
        super().close()


def abrir(caminho, modo="rb"):
    est = carregar_estado(caminho)
    if est is None:
        return open(caminho, modo)
    if modo not in ("r", "rb"):
        raise ValueError("a chain file with a compressed prefix opens read-only here")
    _conferir_cabeca(caminho, est)
    bruto = io.BufferedReader(_Logico(caminho, est), buffer_size=256 * 1024)
    return bruto if modo == "rb" else io.TextIOWrapper(bruto)


def _limpar_sobras(caminho, est):
    pasta = _pasta(caminho)
    if not os.path.isdir(pasta):
        return
    validos = {p["nome"] for p in (est["partes"] if est else [])} | {"estado.json"}
    for nome in os.listdir(pasta):
        if nome not in validos:
            try:
                os.unlink(os.path.join(pasta, nome))
            except OSError:
                pass
    for suf in (".novo", ".tmp"):
        try:
            os.unlink(caminho + suf)
        except OSError:
            pass


def recuperar(caminho):
    if not os.path.exists(_arq_estado(caminho)):
        _limpar_sobras(caminho, None) if os.path.isdir(_pasta(caminho)) else None
        return ""
    est = carregar_estado(caminho)
    h = _primeira_altura(caminho)
    feito = ""
    if h is not None and h < est["base_altura"]:
        alvo = est["base_altura"] - 1
        ultimo_parte = est["partes"][-1]["ultimo"]
        achou = None
        with open(caminho, "rb") as f:
            pos = 0
            for linha in f:
                if linha.strip():
                    b = json.loads(linha)
                    if b.get("height") == alvo:
                        achou = (b.get("hash"), pos + len(linha))
                        break
                pos += len(linha)
        if achou and achou[0] == ultimo_parte:
            _cortar_cabeca(caminho, achou[1])
            feito = "trimming of the start of blocks.jsonl completed"
        else:
            os.unlink(_arq_estado(caminho))
            _fsync_pasta(_pasta(caminho))
            feito = "compressed prefix discarded (blocks.jsonl holds the complete chain)"
            est = None
    elif h is not None and h > est["base_altura"]:
        raise ArquivoCadeiaInconsistente(
            "blocks.jsonl starts at height %s, after the end of the compressed prefix (%s): blocks are missing"
            % (h, est["base_altura"]))
    _limpar_sobras(caminho, est)
    return feito


def _cortar_cabeca(caminho, n_bytes):
    tmp = caminho + ".novo"
    with open(caminho, "rb") as src, open(tmp, "wb") as out:
        src.seek(n_bytes)
        shutil.copyfileobj(src, out, 1 << 20)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, caminho)
    _fsync_pasta(os.path.dirname(os.path.abspath(caminho)))


def _contar_blocos(caminho):
    n = 0
    tam = 0
    final_ok = True
    with open(caminho, "rb") as f:
        for linha in f:
            tam += len(linha)
            final_ok = linha.endswith(b"\n")
            if linha.strip():
                n += 1
    if not final_ok:
        raise ArquivoCadeiaInconsistente("blocks.jsonl ends with an incomplete line; run the node once to recover it")
    return n, tam


def _nome_parte(altura):
    return "p-%010d.xz" % altura


def compactar(caminho, parte=PARTE_BLOCOS, manter=MANTER_BLOCOS, log=print):
    recuperar(caminho)
    manter = max(1, manter)
    est = carregar_estado(caminho) or _estado_vazio()
    n_lin, tam_ativo = _contar_blocos(caminho)
    cortar = ((n_lin - manter) // parte) * parte if n_lin > manter else 0
    if cortar <= 0:
        return {"partes_novas": 0, "mensagem": "nothing to compress (the chain is still short)"}
    pasta = _pasta(caminho)
    os.makedirs(pasta, exist_ok=True)
    livre = shutil.disk_usage(os.path.dirname(os.path.abspath(caminho))).free
    if livre < tam_ativo // 3 + _MARGEM_DISCO:
        raise ArquivoCadeiaInconsistente("not enough free space to compress safely (%d MB free)" % (livre >> 20))
    novas = []
    altura = est["base_altura"]
    off = est["base_off"]
    ant = est["partes"][-1]["ultimo"] if est["partes"] else None
    consumido = 0
    try:
        with open(caminho, "rb") as f:
            for _ in range(cortar // parte):
                bloco_linhas = []
                contados = 0
                bruto = 0
                inicio = altura
                while contados < parte:
                    linha = f.readline()
                    if not linha:
                        raise ArquivoCadeiaInconsistente("blocks.jsonl ended earlier than expected")
                    bloco_linhas.append(linha)
                    bruto += len(linha)
                    if not linha.strip():
                        continue
                    b = json.loads(linha)
                    if b.get("height") != altura or (altura > 0 and b.get("prev_hash") != ant):
                        raise ArquivoCadeiaInconsistente(
                            "block at height %s out of sequence: compression cancelled, nothing was changed" % altura)
                    ant = b["hash"]
                    altura += 1
                    contados += 1
                texto = b"".join(bloco_linhas)
                sha = hashlib.sha256(texto).hexdigest()
                comp = lzma.compress(texto, format=lzma.FORMAT_XZ, check=lzma.CHECK_SHA256, preset=6)
                nome = _nome_parte(inicio)
                _escrever_atomico(os.path.join(pasta, nome), comp)
                with open(os.path.join(pasta, nome), "rb") as chk:
                    volta = lzma.decompress(chk.read())
                if len(volta) != len(texto) or hashlib.sha256(volta).hexdigest() != sha:
                    raise ArquivoCadeiaInconsistente("part %s did not round-trip to the original: cancelled, nothing was changed" % nome)
                novas.append({"nome": nome, "altura": inicio, "n": parte, "off": off, "bruto": bruto,
                              "comp": len(comp), "sha256": sha, "ultimo": ant})
                off += bruto
                consumido += bruto
                if log:
                    log("part %s: %d -> %d bytes" % (nome, bruto, len(comp)))
    except BaseException:
        for p in novas:
            try:
                os.unlink(os.path.join(pasta, p["nome"]))
            except OSError:
                pass
        raise
    antes_logico = est["base_off"] + tam_ativo
    novo = {"versao": VERSAO, "base_altura": altura, "base_off": off, "partes": est["partes"] + novas}
    _escrever_atomico(_arq_estado(caminho), json.dumps(novo, indent=1).encode())
    with _cache_lock:
        _cache_estado.pop(caminho, None)
    _cortar_cabeca(caminho, consumido)
    if tamanho(caminho) != antes_logico:
        raise ArquivoCadeiaInconsistente("logical size changed after compression (%d -> %d)" % (antes_logico, tamanho(caminho)))
    return {"partes_novas": len(novas), "bruto": consumido, "comprimido": sum(p["comp"] for p in novas),
            "base_altura": altura}


def verificar(caminho):
    try:
        est = carregar_estado(caminho)
        if est is None:
            return True, "plain file (no compressed prefix)"
        altura = 0
        ant = None
        for p in est["partes"]:
            with open(os.path.join(_pasta(caminho), p["nome"]), "rb") as f:
                texto = lzma.decompress(f.read())
            if hashlib.sha256(texto).hexdigest() != p["sha256"]:
                return False, "part %s does not match the recorded SHA-256" % p["nome"]
            for linha in texto.splitlines():
                if not linha.strip():
                    continue
                b = json.loads(linha)
                if b.get("height") != altura or (altura > 0 and b.get("prev_hash") != ant):
                    return False, "block %s out of sequence in part %s" % (altura, p["nome"])
                ant = b["hash"]
                altura += 1
            if ant != p["ultimo"]:
                return False, "last block of part %s does not match" % p["nome"]
        _conferir_cabeca(caminho, est)
        with open(caminho, "rb") as f:
            for linha in f:
                if not linha.strip():
                    continue
                b = json.loads(linha)
                if b.get("height") != altura or (altura > 0 and b.get("prev_hash") != ant):
                    return False, "block %s out of sequence in blocks.jsonl" % altura
                ant = b["hash"]
                altura += 1
        return True, "ok: %d blocks, %d compressed parts" % (altura, len(est["partes"]))
    except (ArquivoCadeiaInconsistente, OSError, ValueError, lzma.LZMAError) as e:
        return False, str(e)


def restaurar(caminho, log=print):
    recuperar(caminho)
    est = carregar_estado(caminho)
    if est is None:
        return {"partes": 0}
    _conferir_cabeca(caminho, est)
    total = est["base_off"] + os.path.getsize(caminho)
    livre = shutil.disk_usage(os.path.dirname(os.path.abspath(caminho))).free
    if livre < total + _MARGEM_DISCO:
        raise ArquivoCadeiaInconsistente("not enough space to decompress everything (%d MB free, %d MB needed)"
                                         % (livre >> 20, total >> 20))
    tmp = caminho + ".novo"
    with open(tmp, "wb") as out:
        for p in est["partes"]:
            with open(os.path.join(_pasta(caminho), p["nome"]), "rb") as f:
                texto = lzma.decompress(f.read())
            if hashlib.sha256(texto).hexdigest() != p["sha256"]:
                raise ArquivoCadeiaInconsistente("part %s does not match: restore cancelled, nothing was changed" % p["nome"])
            out.write(texto)
        with open(caminho, "rb") as ativo:
            shutil.copyfileobj(ativo, out, 1 << 20)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, caminho)
    _fsync_pasta(os.path.dirname(os.path.abspath(caminho)))
    os.unlink(_arq_estado(caminho))
    with _cache_lock:
        _cache_estado.pop(caminho, None)
    shutil.rmtree(_pasta(caminho), ignore_errors=True)
    return {"partes": len(est["partes"]), "bytes": total}


def _principal(argv):
    cmd = argv[1] if len(argv) > 1 else "estado"
    caminho = argv[2] if len(argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "blocks.jsonl")
    if cmd in ("compactar", "restaurar", "recuperar"):
        try:
            from ledger import data_lock as trava_dados
        except ImportError:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "trava_dados", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data_lock.py"))
            trava_dados = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(trava_dados)
        try:
            trava_dados.adquirir(os.path.join(os.path.dirname(os.path.abspath(caminho)), ".dados.lock"))
        except trava_dados.PastaEmUso:
            print("The node is running: stop it first and run this again.")
            return 2
    if cmd == "compactar":
        print(compactar(caminho))
        print(verificar(caminho)[1])
    elif cmd == "restaurar":
        print(restaurar(caminho))
    elif cmd == "recuperar":
        print(recuperar(caminho) or "nothing to recover")
    elif cmd == "verificar":
        ok, msg = verificar(caminho)
        print(("OK: " if ok else "PROBLEM: ") + msg)
        return 0 if ok else 1
    elif cmd == "estado":
        est = carregar_estado(caminho)
        print("plain file" if est is None else "compressed prefix: %d parts up to height %d (%d logical bytes)"
              % (len(est["partes"]), est["base_altura"], est["base_off"]))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(_principal(sys.argv))
