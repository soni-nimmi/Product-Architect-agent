#!/usr/bin/env bash
# Run a local Graphify watcher for this repo (code-only, no LLM).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export GRAPHIFY_BACKEND="${GRAPHIFY_BACKEND:-none}"
export GRAPHIFY_QUERY_LOG_DISABLE="${GRAPHIFY_QUERY_LOG_DISABLE:-1}"
export PYTHONUNBUFFERED=1

if ! python3 -c "import graphify" 2>/dev/null; then
  echo "Install deps first: pip install -r requirements.txt" >&2
  exit 1
fi
if ! python3 -c "import watchdog" 2>/dev/null; then
  echo "Installing watchdog..." >&2
  pip3 install -q 'watchdog>=4'
fi

if [[ ! -f graphify-out/graph.json ]]; then
  echo "[graphify-watch] bootstrapping graphify-out/graph.json ..."
  graphify extract . --code-only
fi

echo "[graphify-watch] starting watcher on $ROOT"
exec graphify watch .
