"""Self-check: a chat turn runs in the background and saves as it goes (no Streamlit, no Ollama).
Run: python test_turns.py"""
import tempfile
import threading
import time
from pathlib import Path

import turns
from core.state import Project

turns.ROOT = Path(tempfile.mkdtemp())
gate = threading.Event()


def slow_respond(prompt, history, project, level):
    """Stands in for the orchestrator: records a step, then waits until the test lets it finish."""
    project.set("config", "object", {"value": "shelf", "status": "given"}, by="config_specialist", why="test")
    gate.wait(5)
    return f"answer to {prompt!r}"


turns.respond = slow_respond
Project(id="t1").save(turns.ROOT)
turns.start("t1", "a wall shelf", [], "Maker", spoken=False)

# While it runs: the user's message is in the chat, the step is already saved, the page could read both.
assert turns.job("t1") is not None
assert turns.load_chat("t1")[-1] == {"role": "user", "content": "a wall shelf", "images": []}
# Audit 2026-12-16: a second person in the same session can't start a second turn on top of it.
assert turns.start("t1", "from the other browser", [], "Maker", spoken=False) is False
assert turns.load_chat("t1")[-1]["content"] == "a wall shelf"
time.sleep(0.3)
assert Project.load("t1", turns.ROOT).sections["config"]["object"]["value"] == "shelf"   # saved mid-turn
assert "config" in turns.job("t1").line or turns.job("t1").line                          # a progress line

gate.set()                                       # the "click" that used to stop it changes nothing now
turns.JOBS["t1"].thread.join(5)
assert turns.job("t1") is None and turns.load_chat("t1")[-1]["content"] == "answer to 'a wall shelf'"

# A failing turn ends with a message in the chat and a 'stopped' entry, never silently.
turns.respond = lambda *a, **k: 1 / 0
turns.start("t1", "again", [], "Maker", spoken=False)
turns.JOBS["t1"].thread.join(5)
assert "something went wrong" in turns.load_chat("t1")[-1]["content"]
assert any(e.action == "stopped" for e in Project.load("t1", turns.ROOT).log)
print("ok: turns run in the background, save as they go, and never end silently")
