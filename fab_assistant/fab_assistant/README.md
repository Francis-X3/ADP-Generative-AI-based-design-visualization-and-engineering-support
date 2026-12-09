# Fabrication assistant (demo)

New Pod:      bash setup.sh            (once; downloads Qwen3.8-27B and Gemma 4 26B, ~36 GB)
Existing Pod: ollama pull gemma4:26b  (if you set up before Gemma was added)
Each session: source start.sh

| File | Purpose | Run |
|---|---|---|
| **app.py** | **Web interface for the complete flow** | **streamlit run app.py --server.port 8501 --server.headless true** |
| imagegen.py | Optional illustrations (SDXL); install with pip install -r requirements-image.txt | button in the web interface |
| workshop.py + workshop_layout.json | Workshop floor plan with numbered steps (manufacturing stage) | shown in the web interface |
| voice.py | Speech input (Whisper on the Pod); pip install -r requirements-voice.txt | microphone in the web interface |
| **fab_assistant.py** | **Complete flow: requirements, router, BOM, design, manufacturing, report (Qwen + Gemma 4 critic)** | **python fab_assistant.py [--thread NAME]** |
| advisor.py | Machining question -> written answer with tools and parameters | python advisor.py |
| stage2_requirements.py | Request -> requirements sheet | python stage2_requirements.py |
| stage3_parts.py | Requirements -> parts list (needs stage 2 output) | python stage3_parts.py |
| graph.py | Full LangGraph flow (stub stages) | USE_LLM=0 python graph.py |
| machines.py | Check machines.json | python machines.py |
| machining.py | Milling/turning calculations from tools_library.json | python machining.py |
| gear_check.py | Planetary gear check | python gear_check.py 12 18 48 3 1.0 |
| cad_codegen.py | FreeCAD / Grasshopper code generation | python cad_codegen.py |
| ingest.py | Drawing ingestion (pip install -r requirements-ingest.txt first) | python ingest.py drawing.pdf |

Outputs go to /workspace/output/.

Sessions (per-stage JSON, report.md, sessions.db) go to /workspace/output/sessions/<thread>/.

Images: attach sketches/photos on the start page (or --image FILE in the terminal version).
