"""Recover a .jsonl file whose last line was cut by a crash."""

import json
import os

_JANELA_FINAL = 4 * 1024 * 1024


def recuperar_cauda_truncada(caminho):
    if not os.path.exists(caminho):
        return False

    from ledger import chain_file as arquivo_cadeia
    mexeu_no_prefixo = bool(arquivo_cadeia.recuperar(caminho))

    tamanho = os.path.getsize(caminho)
    if tamanho == 0:
        return mexeu_no_prefixo

    with open(caminho, "rb+") as f:
        inicio = max(0, tamanho - _JANELA_FINAL)
        f.seek(inicio)
        final = f.read()

        if final.endswith(b"\n"):
            return mexeu_no_prefixo

        ultima_quebra = final.rfind(b"\n")
        if ultima_quebra == -1 and inicio > 0:
            return mexeu_no_prefixo

        cauda = final[ultima_quebra + 1:]

        try:
            json.loads(cauda)
            f.seek(0, os.SEEK_END)
            f.write(b"\n")
        except ValueError:
            f.truncate(inicio + ultima_quebra + 1)

        f.flush()
        os.fsync(f.fileno())

    return True
