"""Verifies a downloaded release before it is used.

    python tools/verify_release.py <ameixa-node-X.zip> [<SHA256SUMS> <SHA256SUMS.sig>]
    python tools/verify_release.py <ameixa-node-X.zip> --compare <source folder>

Checks that MANIFEST.sig is a valid signature of an official key (both ML-DSA-65 and SLH-DSA), that
every file in the zip matches the manifest and that nothing was added. Prints the key id: compare it
with the id published by the project. With --compare it also checks that a release built by you from
the source gives exactly the same files."""
import json
import os
import sys
import zipfile
import hashlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from release import signing as assinatura  # noqa: E402
from release.official_keys import CHAVES_OFICIAIS  # noqa: E402


def conferir_zip(caminho, chaves=None):
    chaves = CHAVES_OFICIAIS if chaves is None else chaves
    problemas = []
    with zipfile.ZipFile(caminho) as z:
        nomes = [n for n in z.namelist() if not n.endswith("/")]
        raiz = nomes[0].split("/")[0] + "/" if nomes else ""
        if any(not n.startswith(raiz) or ".." in n.split("/") for n in nomes):
            return False, ["unexpected paths in the zip"], None
        try:
            dados = z.read(raiz + assinatura.MANIFESTO)
            sig = json.loads(z.read(raiz + assinatura.ASSINATURA))
            manifesto = json.loads(dados)
        except (KeyError, ValueError):
            return False, ["the zip has no readable signed manifest"], None
        if assinatura.json_canonico(manifesto) != dados or not assinatura.verificar(dados, sig, chaves):
            problemas.append("the signature is not valid for an official key")
        arquivos = manifesto.get("files", {})
        dentro = {n[len(raiz):] for n in nomes} - {assinatura.MANIFESTO, assinatura.ASSINATURA}
        for nome in sorted(dentro - set(arquivos)):
            problemas.append("file not in the manifest: " + nome)
        for nome, esperado in sorted(arquivos.items()):
            if nome not in dentro:
                problemas.append("missing file: " + nome)
            elif hashlib.sha256(z.read(raiz + nome)).hexdigest() != esperado:
                problemas.append("changed file: " + nome)
    return not problemas, problemas, manifesto


def main(argv):
    if len(argv) >= 2 and argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    if len(argv) < 2:
        sys.exit(__doc__)
    ok, problemas, manifesto = conferir_zip(argv[1])
    if len(argv) == 4 and argv[2] != "--compare":
        soma = open(argv[2], "rb").read()
        if not assinatura.verificar(soma, json.loads(open(argv[3]).read()), CHAVES_OFICIAIS):
            ok, problemas = False, problemas + ["SHA256SUMS is not signed by an official key"]
        elif assinatura.sha256_arquivo(argv[1]) not in soma.decode():
            ok, problemas = False, problemas + ["the zip does not match SHA256SUMS"]
    if len(argv) == 4 and argv[2] == "--compare" and manifesto:
        from tools.build_release import listar
        proprio = assinatura.montar_manifesto(argv[3], listar(argv[3]), manifesto["version"])
        if proprio["files"] != manifesto["files"]:
            ok, problemas = False, problemas + ["your own build from the source gives different files"]
    if manifesto:
        print("Release %s, %d files" % (manifesto.get("version"), len(manifesto.get("files", {}))))
        sig_id = None
        try:
            with zipfile.ZipFile(argv[1]) as z:
                n = [x for x in z.namelist() if x.endswith(assinatura.ASSINATURA)][0]
                sig_id = json.loads(z.read(n)).get("key_id")
        except Exception:
            pass
        print("Signed with key id: %s" % sig_id)
    if ok:
        print("OK: official, unchanged release.")
        return 0
    print("NOT OFFICIAL OR CHANGED. Do not use this release:")
    for p in problemas:
        print("  - " + p)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
