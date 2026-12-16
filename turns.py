"""Chat turns run in the background (2026-12-14, user: clicking in the app must not stop the assistant).

Why: Streamlit reruns the whole page on every click, and a turn running inside the page was stopped by it.
Now each turn runs in its own thread, kept in JOBS (this module stays loaded between reruns). The thread
saves the design after every step, so the other tabs can be looked at while it works; the page only reads.
Limits: while a turn runs, buttons that change the design are off (two writers would overwrite each other);
a restart of the app server ends a running turn (it is then logged as stopped).
"""
import json
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from core.agents import read_images
from core.llm import speak
from core.orchestrator import respond
from core.state import Project
import core.state as state
from views import progress

ROOT = Path("sessions")


# ------------------------------------------------------------------ chat file (one per session)
def chat_file(pid: str) -> Path:
    return ROOT / pid / "chat.json"


def load_chat(pid: str) -> list[dict]:
    f = chat_file(pid)
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def save_chat(pid: str, msgs: list[dict]) -> None:
    chat_file(pid).parent.mkdir(parents=True, exist_ok=True)
    tmp = chat_file(pid).with_suffix(".tmp")         # written whole, then swapped in: never read half-written
    tmp.write_text(json.dumps(msgs, indent=1), encoding="utf-8")
    tmp.replace(chat_file(pid))


def add_chat(pid: str, role: str, content: str, **extra) -> None:
    save_chat(pid, load_chat(pid) + [{"role": role, "content": content, **extra}])


def make_audio(pid: str, text: str, project: Project) -> str:
    """Piper reads the text aloud; the WAV is kept next to the chat so it can be replayed."""
    path = ROOT / pid / "audio" / f"{uuid.uuid4().hex[:8]}.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(speak(text, project))
    return str(path)


# ------------------------------------------------------------------ background turns
@dataclass
class Job:
    thread: threading.Thread | None = None
    line: str = "starting..."            # the latest progress line, shown by the page

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()


JOBS: dict[str, Job] = {}


def job(pid: str) -> Job | None:
    """The session's running turn, if any."""
    return JOBS[pid] if pid in JOBS and JOBS[pid].running else None


def start(pid: str, text: str, images: list[str], level: str, spoken: bool) -> bool:
    """Show the user's message at once and run the turn in its own thread. False if a turn already runs in
    this session (audit 2026-12-16: two people in one session started two turns; the last save won)."""
    if job(pid):
        return False
    history = load_chat(pid)
    add_chat(pid, "user", text, images=images)
    JOBS[pid] = Job()
    JOBS[pid].thread = threading.Thread(target=_turn, args=(JOBS[pid], pid, text, images, history, level, spoken),
                                        daemon=True, name=f"turn-{pid}")
    JOBS[pid].thread.start()
    return True


def _turn(job: Job, pid: str, text: str, images: list[str], history: list[dict], level: str, spoken: bool):
    project = Project.load(pid, ROOT) if (ROOT / pid / "design.json").exists() else Project(id=pid)
    me = threading.get_ident()                       # listeners are shared by all sessions: only our own

    def follow(event):
        if threading.get_ident() != me:
            return
        if line := progress(event):
            job.line = line
        if event.action in ("set", "approve", "agree", "disagree", "reject", "path"):
            project.save(ROOT)                       # the other tabs show the new output on the next look
    state.listeners.append(follow)
    try:
        prompt = text
        if images:
            job.line = "reading the images, then Gemma checks the reading..."
            reading, objections = read_images(images, text, project)
            note = f"What I read from your image(s):\n\n{reading}"
            if objections:
                note += f"\n\n**The checker still disagrees after 3 rounds:**\n\n{objections[0]}"
            add_chat(pid, "assistant", note)
            prompt += f"\n\n(Attached images, as read by the image reader:)\n{note}"
        reply = respond(prompt, history, project, level=level)
        audio = None
        if spoken:
            job.line = "speaking..."
            try:                                     # no voice must never cost the written answer
                audio = make_audio(pid, reply, project)
            except Exception as error:
                reply += f"\n\n(Could not speak the answer: {error})"
        add_chat(pid, "assistant", reply, **({"audio": audio} if audio else {}))
    except Exception as error:                       # the page is not there to show it: write it in the chat
        project.record("app", "user", "stopped", f"the turn failed: {error}")
        add_chat(pid, "assistant", f"Sorry, something went wrong: {error}")
    finally:
        state.listeners.remove(follow)
        project.save(ROOT)
