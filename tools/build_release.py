"""Builds a signed release of the node, the same way every time.

    python tools/build_release.py <source folder> <version> <release key file> <output folder>

The source folder is a clean copy of the release tree. The result is ameixa-node-<version>.zip (fixed
dates, order and permissions, so the same tree always gives the same files), with MANIFEST.json and
MANIFEST.sig inside, and SHA256SUMS + SHA256SUMS.sig next to it."""
import getpass
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from release import signing as assinatura  # noqa: E402

IGNORAR_PASTAS = {"__pycache__", ".git", "venv", ".venv", "node_modules"}
DATA_FIXA = (1980, 1, 1, 0, 0, 0)


def listar(origem):
    out = []
    for pasta, subpastas, nomes in os.walk(origem):
        subpastas[:] = sorted(p for p in subpastas if p not in IGNORAR_PASTAS)
        for nome in nomes:
            rel = os.path.relpath(os.path.join(pasta, nome), origem).replace(os.sep, "/")
            if rel in (assinatura.MANIFESTO, assinatura.ASSINATURA) or nome.endswith((".pyc", ".pyo")):
                continue
            out.append(rel)
    return sorted(out)


def _entrada(z, nome, dados, executavel=False):
    info = zipfile.ZipInfo(nome, DATA_FIXA)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = ((0o100755 if executavel else 0o100644) << 16)
    z.writestr(info, dados, compresslevel=9)


def montar(origem, versao, chave, saida):
    arquivos = listar(origem)
    manifesto = assinatura.montar_manifesto(origem, arquivos, versao)
    dados_man = assinatura.json_canonico(manifesto)
    sig = assinatura.json_canonico(chave.assinar(dados_man))
    pasta = "ameixa-node-%s" % versao
    os.makedirs(saida, exist_ok=True)
    zip_nome = os.path.join(saida, pasta + ".zip")
    with zipfile.ZipFile(zip_nome, "w") as z:
        for rel in arquivos:
            caminho = os.path.join(origem, *rel.split("/"))
            with open(caminho, "rb") as f:
                dados = f.read()
            _entrada(z, pasta + "/" + rel, dados, dados.startswith(b"#!"))
        _entrada(z, pasta + "/" + assinatura.MANIFESTO, dados_man)
        _entrada(z, pasta + "/" + assinatura.ASSINATURA, sig)
    soma = "%s  %s\n" % (assinatura.sha256_arquivo(zip_nome), os.path.basename(zip_nome))
    with open(os.path.join(saida, "SHA256SUMS"), "wb") as f:
        f.write(soma.encode())
    with open(os.path.join(saida, "SHA256SUMS.sig"), "wb") as f:
        f.write(assinatura.json_canonico(chave.assinar(soma.encode())))
    return zip_nome, manifesto


def main(argv):
    if len(argv) != 5:
        sys.exit(__doc__)
    origem, versao, arq_chave, saida = argv[1:]
    chave = assinatura.ChaveDoProjeto(assinatura.ler_seed(arq_chave, getpass.getpass("Passphrase: ")))
    zip_nome, manifesto = montar(origem, versao, chave, saida)
    print("Release %s: %d files, signed with key %s" % (versao, len(manifesto["files"]), chave.publica["id"]))
    print(open(os.path.join(saida, "SHA256SUMS")).read().strip())


if __name__ == "__main__":
    main(sys.argv)
