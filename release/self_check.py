"""Checks, when the node starts, that its own files are exactly the ones of a signed official release.
Without a manifest (a development copy) nothing is checked. With one, a node whose files were changed,
replaced or added to does not start, unless the operator sets AMEIXA_ALLOW_MODIFIED=1 on purpose."""

import json
import os
import sys

from release import signing as assinatura
from release.official_keys import CHAVES_OFICIAIS

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CODIGO = (".py", ".html", ".js", ".mjs", ".css", ".json", ".txt", ".md", ".sha384")
_IGNORAR_PASTAS = {"__pycache__", ".git", "venv", ".venv", "node_modules", "data", "logs"}
_IGNORAR_EXTRA = {assinatura.MANIFESTO, assinatura.ASSINATURA}
# Files of releases up to 22.0.1 that later releases renamed. Nothing imports them, so a copy left behind
# by unpacking a newer release over an older folder is harmless.
_DE_VERSOES_ANTERIORES = frozenset((
    "ferramentas/carteira.py",
    "ferramentas/conferir_versao.py",
    "ferramentas/montar_versao.py",
    "ferramentas/podar_historico.py",
    "ferramentas/verificar_cadeia_existente.py",
    "ferramentas/pq_navegador/ameixa_pq.mjs",
    "ledger/armazem.py",
    "ledger/arquivo_cadeia.py",
    "ledger/conferencia.py",
    "ledger/estado_v22.py",
    "ledger/indice_tx.py",
    "ledger/jsonl_seguro.py",
    "ledger/peso.py",
    "ledger/produtores.py",
    "ledger/regras_v2.py",
    "ledger/retrato.py",
    "ledger/trava_dados.py",
    "p2p/limite_transferencias.py",
    "release/assinatura.py",
    "release/chaves_oficiais.py",
    "release/conferir.py",
    "web/seguranca.py",
    "web/templates/_rodape.html",
))


def _arquivos_de_codigo(raiz):
    for pasta, subpastas, nomes in os.walk(raiz):
        subpastas[:] = sorted(p for p in subpastas if p not in _IGNORAR_PASTAS and not p.startswith("."))
        for nome in nomes:
            if nome.endswith((".py", ".html", ".js", ".mjs", ".css")):
                yield os.path.relpath(os.path.join(pasta, nome), raiz).replace(os.sep, "/")


def conferir(raiz=RAIZ, chaves=None):
    """Returns (state, problems): state is 'no-manifest', 'official' or 'modified'."""
    chaves = CHAVES_OFICIAIS if chaves is None else chaves
    man = os.path.join(raiz, assinatura.MANIFESTO)
    if not os.path.exists(man):
        return "no-manifest", []
    problemas = []
    try:
        with open(man, "rb") as f:
            dados = f.read()
        manifesto = json.loads(dados)
        with open(os.path.join(raiz, assinatura.ASSINATURA)) as f:
            sig = json.load(f)
    except (OSError, ValueError):
        return "modified", ["the release manifest or its signature cannot be read"]
    if assinatura.json_canonico(manifesto) != dados:
        problemas.append("the release manifest is not in its signed form")
    elif not assinatura.verificar(dados, sig, chaves):
        problemas.append("the release signature does not match an official key")
    arquivos = manifesto.get("files") if isinstance(manifesto, dict) else None
    if not isinstance(arquivos, dict):
        return "modified", problemas + ["the release manifest has no file list"]
    for nome, esperado in sorted(arquivos.items()):
        caminho = os.path.join(raiz, *nome.split("/"))
        if not os.path.isfile(caminho):
            problemas.append("missing file: " + nome)
        elif assinatura.sha256_arquivo(caminho) != esperado:
            problemas.append("changed file: " + nome)
    for nome in _arquivos_de_codigo(raiz):
        if nome not in arquivos and nome not in _IGNORAR_EXTRA and nome not in _DE_VERSOES_ANTERIORES:
            problemas.append("file not in the release: " + nome)
    return ("modified" if problemas else "official"), problemas


def ao_ligar():
    estado, problemas = conferir()
    if estado != "modified":
        if estado == "official":
            print("Release check: all files match the signed official release.", file=sys.stderr)
        return estado
    print("Release check FAILED: this node's files are not the signed official release.", file=sys.stderr)
    for p in problemas[:20]:
        print("  - " + p, file=sys.stderr)
    if len(problemas) > 20:
        print("  ... and %d more" % (len(problemas) - 20), file=sys.stderr)
    if os.environ.get("AMEIXA_ALLOW_MODIFIED") == "1":
        print("AMEIXA_ALLOW_MODIFIED=1 is set: starting anyway with modified files.", file=sys.stderr)
        return estado
    print("Download the release again from the official source and verify it (see SECURITY.md).", file=sys.stderr)
    sys.exit(2)
