#!/bin/bash
# Run ONCE on a new Pod:  bash /workspace/fab_assistant/setup.sh
set -e
cd /workspace/fab_assistant

export OLLAMA_MODELS=/workspace/ollama_models
curl -fsSL https://ollama.com/install.sh | sh
ollama serve > /workspace/ollama.log 2>&1 &
sleep 5
ollama pull qwen3.8:27b
ollama pull gemma4:26b

python -m venv /workspace/venv
source /workspace/venv/bin/activate
pip install -r requirements.txt

mkdir -p /workspace/output
echo ""
echo "Setup complete. In each new terminal run:  source /workspace/fab_assistant/start.sh"
