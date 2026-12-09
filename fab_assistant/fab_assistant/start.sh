# Run after every Pod restart / new terminal:  source /workspace/fab_assistant/start.sh
export OLLAMA_MODELS=/workspace/ollama_models
command -v ollama >/dev/null || curl -fsSL https://ollama.com/install.sh | sh
pgrep -x ollama >/dev/null || (ollama serve > /workspace/ollama.log 2>&1 &)
source /workspace/venv/bin/activate
cd /workspace/fab_assistant
echo "Ready: ollama running, venv active, in $(pwd)"
