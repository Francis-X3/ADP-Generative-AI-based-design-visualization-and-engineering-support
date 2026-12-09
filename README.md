# ADP-Generative-AI-based-design-visualization-and-engineering-support
The repository is set for the advanced design project in AI based design and visualization and engineering support 

A local AI design assistant (TU Darmstadt PTW): a beginner describes one drone part by voice, text or photo,
and the assistant builds a checked specification and a bill of materials comparing 3D printing, milling and
laser cutting. The user approves every stage. Background, architecture and history:
[ITERATIONS_2026-12-05_06.md](ITERATIONS_2026-12-05_06.md).

## How to run (on WS2)

Pulling the code is not enough: the Python packages, AI models (~40 GB) and voice are installed by a setup
script and are deliberately not in git.

**First time**, on WS2:

```bash
git clone https://github.com/Francis-X3/ADP-Generative-AI-based-design-visualization-and-engineering-support.git ptw-design-agent
cd ptw-design-agent && bash deploy/setup_ws2.sh
```

The setup makes a Python environment, installs the packages, downloads the Piper voice, starts your own
Ollama (port 11500, models in `~/ptw-ollama/models`), pulls the 3 models and test-calls every agent.

**Every time after that:**

1. On WS2: `bash deploy/start_app.sh` (starts Ollama if needed, then the app on port 8502)
2. On your laptop, in a second window: `ssh -N -L 8502:127.0.0.1:8502 WS2` (looks stuck, that's normal)
3. Open http://localhost:8502

**When you are done**, free the GPU for others (on WS2):

```bash
pkill -u $USER -f streamlit; pkill -u $USER -f 'ollama serve'
```

**After changing code:** restart the app (Ctrl+C, then `bash deploy/start_app.sh`). Python only reads the code at start.

**Self-checks** (models are faked, run anywhere): `python test_bom.py` and the other `test_*.py`.

## Limits

| Limit | Why | What to do |
|---|---|---|
| Only one person can run it at a time on WS2 | Ports 11500 (Ollama, in `core/llm.py`) and 8502 (app) are fixed | One person runs it, others tunnel to it |
| Each person downloads ~40 GB of models | Models go into your own home folder | Share one model folder if the lab allows it |
| Needs Linux and a large NVIDIA GPU | `qwen3:32b` needs ~20 GB of GPU memory; the scripts are bash | A laptop only views the app through the tunnel |
| Data is approximate | Prices and machine sizes are marked "not verified" in `data/` | Confirm against the FlowFactory file |
| Models can misunderstand | Code checks + a second model (Gemma) audit every result, but not perfectly | The user approves every stage |
