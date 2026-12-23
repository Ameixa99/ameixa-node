"""Runs the tests in a temporary copy of this folder, so they never touch your node data.

    python tests/run.py              all tests
    python tests/run.py test_pq_signatures.py

Each test prints one line per check and ends with RESULT; the exit code is 0 when all pass."""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".git", "venv", ".venv", "__pycache__", "estados", "node_modules"}
SKIP_FILES = {"blocks.jsonl", "blocks.json", "state.json", "peers.json", "producer.env"}


def _copy(dst):
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith("blocks.jsonl")]
        rel = os.path.relpath(base, ROOT)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in files:
            if f in SKIP_FILES or f.endswith((".pyc", ".wallet", ".key")):
                continue
            shutil.copy2(os.path.join(base, f), os.path.join(dst, rel, f))


def main(argv):
    names = argv[1:] or sorted(f for f in os.listdir(os.path.join(ROOT, "tests"))
                               if f.startswith("test_") and f.endswith(".py"))
    failed = []
    for name in names:
        with tempfile.TemporaryDirectory(prefix="ameixa-test-") as tmp:
            _copy(tmp)
            env = dict(os.environ, AMEIXA_TEST_COPY="1")
            print("== %s" % name, flush=True)
            r = subprocess.run([sys.executable, os.path.join("tests", name)], cwd=tmp, env=env)
            if r.returncode != 0:
                failed.append(name)
    print("\n%d of %d test files passed" % (len(names) - len(failed), len(names)) +
          ("" if not failed else "; failed: " + ", ".join(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
