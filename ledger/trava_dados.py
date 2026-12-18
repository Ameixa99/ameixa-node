"""One process per data folder."""

import os

_ARQUIVO = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".dados.lock")
_segurando = None


class PastaEmUso(RuntimeError):
    pass


def adquirir(caminho=None):
    global _segurando
    if _segurando is not None:
        return True
    caminho = caminho or _ARQUIVO
    f = open(caminho, "a+")
    try:
        try:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            try:
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except ImportError:
                f.close()
                return False
    except OSError:
        f.close()
        raise PastaEmUso(
            "another Ameixa process (node or CLI) is already using this data folder; "
            "stop it first, or use a separate copy of the project")
    _segurando = f
    return True
