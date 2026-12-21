"""The only file that talks to the models (our own Ollama on WS2, Whisper and Piper).

Every call is written to the project's log, so the info flow stays visible.
Quick check on WS2:  python -m core.llm
"""
import base64
import io
import json
import os
import re
import urllib.error
import wave
import urllib.request
from functools import lru_cache
from pathlib import Path

from core.state import Project

# Our own isolated Ollama, never the shared one on port 11434.
OLLAMA_URL = "http://127.0.0.1:11500/api/chat"

NUM_CTX = 16384        # tokens the model can see at once (prompt + answer + thinking)
KEEP_ALIVE = "30m"     # keep models in GPU memory between calls
# Most tokens one answer may write. Our forms need a few hundred; thinking needs more. Without a cap a model
# that loops ran 9,000+ tokens (5+ min) in one call on 2026-12-14. A cut answer fails the form check and is retried.
MAX_TOKENS = {"think": 6144, "plain": 2048}

# One block per agent: which model and whether it thinks first. Change models here only.
# think=None means the flag is not sent (model has no thinking mode, or we keep its default).
AGENTS = {
    "orchestrator":    {"model": "qwen3:32b",   "think": False},  # fast chat with the user
    "spec_specialist": {"model": "qwen3:32b",   "think": False,   # form filling; code + Gemma catch mistakes
                        "max_tokens": 1500},     # a spec is 580-730 tokens (Engineer, 12 dims: ~1100); runaway ~50 s, not 70
    "config_specialist": {"model": "qwen3:32b", "think": False,   # the 4-field purpose: 160-230 tokens seen
                          "max_tokens": 800},
    "tree_specialist": {"model": "qwen3:32b",   "think": False},  # thinking off 2026-12-14 (user): ~25 s faster
    "bom_specialist":  {"model": "qwen3:32b",   "think": False,   # thinking off 2026-12-14: the slowest step
                        "max_tokens": 4096},                       # 3 methods + hardware: ~1700 tokens seen
    # Thinking off again (real run 2026-12-16): it thought 208 s, hit the 6144-token cap and wrote nothing; x3
    # concepts = 10+ min. Most of the old 17-of-22 failures were a spec no shape could meet (now asked in the
    # spec stage) and slips code now repairs. It still plans in writing: 'doubts' and 'reason' come first.
    "part_composer":   {"model": "qwen3:32b",   "think": False},
    "process_planner": {"model": "qwen3:32b",   "think": False,   # extra plan steps from the user's words
                        "max_tokens": 800},       # (2026-12-21): at most 6 short steps
    "image_reader":    {"model": "qwen3-vl:8b", "think": None},   # turns photos/sketches into text
    "auditor":         {"model": "gemma3:12b",  "think": None},   # can also see images
}


def tool(name: str, description: str, **params: str) -> dict:
    """Describe one function a model may call. params: argument name -> what it means.
    The model never runs anything itself: it only asks for a call, and our code decides and runs it."""
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "required": list(params),
                       "properties": {p: {"type": "string", "description": d} for p, d in params.items()}}}}


def _turn(m: dict) -> dict:
    """Only what Ollama understands; chat.json also keeps image paths and audio files."""
    keep = {"role": m["role"], "content": m.get("content", "")}
    for key in ("tool_calls", "tool_name"):          # a model's tool request, and our tool's result
        if m.get(key):
            keep[key] = m[key]
    return keep


def chat(agent: str, prompt: str | None, project: Project, system: str = "", caller: str = "orchestrator",
         timeout: int = 600, history: list[dict] = (), images: list[str] = (),
         schema: dict | None = None, tools: list[dict] = ()) -> dict:
    """Send one prompt to an agent's model; return its message {"content": ..., "tool_calls": [...]}.

    history: earlier turns, so the model remembers the conversation (it has no memory between calls).
    images:  file paths sent with this prompt (only image-capable models can use them).
    schema:  a JSON schema; Ollama then forces the answer into exactly that shape.
    tools:   functions the model may ask to call (see tool()).
    prompt=None sends no new user turn, e.g. to let the model continue after a tool result.
    """
    cfg = AGENTS[agent]
    messages = [{"role": "system", "content": system}] if system else []
    messages += [_turn(m) for m in history]
    if prompt is not None:
        user = {"role": "user", "content": prompt}
        if images:
            user["images"] = [base64.b64encode(Path(p).read_bytes()).decode() for p in images]
        messages.append(user)
    # Speed: a 16k-token window instead of Ollama's huge default (our prompts are a few thousand tokens),
    # and models stay loaded for 30 min so the next call doesn't wait for a reload.
    body = {"model": cfg["model"], "messages": messages, "stream": False,
            "options": {"num_ctx": NUM_CTX, "num_predict": cfg.get("max_tokens", MAX_TOKENS["think" if cfg["think"] else "plain"])},
            "keep_alive": KEEP_ALIVE}
    if cfg["think"] is not None:
        body["think"] = cfg["think"]
    if schema:
        body["format"] = schema
    if tools:
        body["tools"] = list(tools)

    note = (f" [+{len(images)} image(s)]" if images else "") + (" [form]" if schema else "")
    project.record(caller, agent, "ask", (prompt or "(continue)")[:300] + note)
    request = urllib.request.Request(OLLAMA_URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            reply = json.load(response)
            message = reply["message"]
    except urllib.error.HTTPError as error:      # Ollama answered, but with an error (e.g. model not downloaded)
        reason = error.read().decode(errors="replace")
        project.record(agent, caller, "error", reason)
        raise RuntimeError(f"Ollama error for {agent} ({cfg['model']}): {reason}") from error
    except urllib.error.URLError as error:       # nothing answered on the port at all
        project.record(agent, caller, "error", str(error))
        raise RuntimeError(f"Ollama not reachable at {OLLAMA_URL} - is your own 'ollama serve' running?") from error
    # How long the call took and how much the model wrote (Ollama reports both), so slow steps are visible.
    took = f" [{reply.get('total_duration', 0) / 1e9:.1f} s, {reply.get('eval_count', 0)} tokens]"
    if reply.get("done_reason") == "length":     # hit MAX_TOKENS: visible in the log, the form check rejects it
        project.record(agent, caller, "cut", f"stopped at the {body['options']['num_predict']}-token limit{took}")
    for call in message.get("tool_calls") or []:
        f = call["function"]
        project.record(agent, f["name"], "tool_call", f"{f['name']}({json.dumps(f.get('arguments', {}))}){took}")
    if message.get("content"):
        # 4000, not 300 (2026-12-16): a cut answer could not be replayed to test a fix against the real failure.
        project.record(agent, caller, "answer", took.strip() + " " + message["content"][:4000])
    return message


def ask(agent: str, prompt: str, project: Project, **options) -> str:
    """Like chat(), but returns only the answer text (all current callers need just that)."""
    return chat(agent, prompt, project, **options)["content"]


# ------------------------------------------------------------------ speech to text
# Runs on WS2 next to the app; audio never leaves the machine. Install once: pip install faster-whisper
WHISPER_MODEL = "large-v3-turbo"
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cuda")   # set WHISPER_DEVICE=cpu if the GPU is full
# Words Whisper should expect, so lab and part terms are spelled right.
VOCABULARY = ("PLA, PETG, TPU, ASA, M3, M4, M5, heat-set insert, standoff, bracket, clamp, handlebar, "
              "aluminium profile, T-nut, bearing, GoPro, LiPo, motor mount")


@lru_cache(maxsize=1)
def _whisper():
    """Loaded once on first use (the model downloads the first time)."""
    from faster_whisper import WhisperModel
    return WhisperModel(WHISPER_MODEL, device=WHISPER_DEVICE,
                        compute_type="float16" if WHISPER_DEVICE == "cuda" else "int8")


def transcribe(audio: bytes, project: Project) -> str:
    """Recorded clip (WAV bytes) -> text. Logged like every other model call."""
    segments, _ = _whisper().transcribe(io.BytesIO(audio), vad_filter=True, initial_prompt=VOCABULARY)
    text = " ".join(s.text.strip() for s in segments).strip()
    project.record("user", "whisper", "transcribe", text)
    return text


# ------------------------------------------------------------------ text to speech
# Piper: small, runs on the CPU (no GPU memory taken from the LLMs). Install once:
#   pip install piper-tts
#   python -m piper.download_voices en_US-lessac-medium --data-dir voices
PIPER_VOICE = "voices/en_US-lessac-medium.onnx"


@lru_cache(maxsize=1)
def _piper():
    from piper import PiperVoice
    return PiperVoice.load(PIPER_VOICE)


def speak(text: str, project: Project) -> bytes:
    """Answer text -> WAV bytes. Markdown marks are removed so they aren't read out."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        _piper().synthesize_wav(re.sub(r"[*#_`>|]", "", text), wav)
    project.record("orchestrator", "piper", "speak", text[:300])
    return buffer.getvalue()


if __name__ == "__main__":
    demo = Project(id="llm-check")
    for name in ("orchestrator", "image_reader", "auditor"):
        print(name, "->", ask(name, "Reply with one word: ready", demo))
    for event in demo.log:
        print(f"  log: {event.caller} -> {event.callee} [{event.action}] {event.detail}")
