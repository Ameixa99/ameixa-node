#!/bin/sh
# Copies the program of this image into the volume (the chain and the node's own files are never
# in the program, so they stay), installs the genesis block on the first start and runs the node.
set -e
cp -R /opt/ameixa-src/. /ameixa/
cd /ameixa
if [ ! -f ledger/blocks.jsonl ]; then
  /opt/venv/bin/python -m ledger.genesis_snapshot
fi
exec /opt/venv/bin/python -m uvicorn web.app:app --host 0.0.0.0 --port 8000 "$@"
