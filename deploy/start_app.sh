#!/usr/bin/env bash
# Starts the app on WS2.  Run in ~/ptw-design-agent:  bash deploy/start_app.sh [port]   (default 8502)
set -euo pipefail
cd "$(dirname "$0")/.."

# Our own Ollama: the lab's program, but our port and model folder, so the shared one on 11434 is untouched.
export OLLAMA_HOST=127.0.0.1:11500 OLLAMA_MODELS=~/ptw-ollama/models
if ! curl -s "http://$OLLAMA_HOST" > /dev/null; then
  echo "Starting our Ollama on $OLLAMA_HOST (log: ~/ptw-ollama/serve.log)"
  nohup /usr/local/bin/ollama serve >> ~/ptw-ollama/serve.log 2>&1 &   # keeps running after logout
  for _ in $(seq 20); do curl -s "http://$OLLAMA_HOST" > /dev/null && break; sleep 1; done
fi
# Stop here with the reason, instead of starting an app that can't reach its models.
if ! curl -s "http://$OLLAMA_HOST" > /dev/null; then
  echo "Ollama did not start on $OLLAMA_HOST. Last lines of ~/ptw-ollama/serve.log:"
  tail -n 15 ~/ptw-ollama/serve.log
  exit 1
fi
echo "Ollama is running on $OLLAMA_HOST"

# Whisper's GPU engine needs the CUDA 12 libraries pip put in .venv; Linux only finds them via this path.
SITE=$(.venv/bin/python -c "import site; print(site.getsitepackages()[0])")
export LD_LIBRARY_PATH="$SITE/nvidia/cublas/lib:$SITE/nvidia/cudnn/lib:${LD_LIBRARY_PATH:-}"

exec .venv/bin/streamlit run app.py --server.port "${1:-8502}" --server.address 127.0.0.1 \
     --server.headless true --browser.gatherUsageStats false
