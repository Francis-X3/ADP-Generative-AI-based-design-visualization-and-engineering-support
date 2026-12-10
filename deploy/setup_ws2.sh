#!/usr/bin/env bash
# One-time setup of the design assistant on WS2, inside your home folder only (no sudo).
# Run on WS2 inside the cloned folder:  bash deploy/setup_ws2.sh      Then start with: bash deploy/start_app.sh
set -euo pipefail

APP="$(cd "$(dirname "$0")/.." && pwd)"   # the folder this copy lives in, wherever it was cloned
# Use the lab's Ollama program, but our own port and model folder (shared Ollama on 11434 stays untouched).
export OLLAMA_HOST=127.0.0.1:11500
export OLLAMA_MODELS=~/ptw-ollama/models
OLLAMA=/usr/local/bin/ollama
MODELS="qwen3:32b qwen3-vl:8b gemma3:12b"   # must match AGENTS in core/llm.py

cd "$APP"

echo "== 1. Python environment + state self-check"
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python test_state.py

echo "== 2. Piper voice (~60 MB)"
.venv/bin/python -m piper.download_voices en_US-lessac-medium --data-dir voices

echo "== 3. Start our Ollama if it is not running"
mkdir -p "$OLLAMA_MODELS"
if ! curl -s "http://$OLLAMA_HOST" > /dev/null; then
  nohup "$OLLAMA" serve >> ~/ptw-ollama/serve.log 2>&1 &
  sleep 5
fi

echo "== 4. Download models (first time only, ~40 GB)"
for m in $MODELS; do "$OLLAMA" pull "$m"; done

echo "== 5. Smoke test: every agent answers"
.venv/bin/python -m core.llm
nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv

echo "== done. Stop Ollama to free the GPU for others:  pkill -u \$USER -f 'ollama serve'"
 