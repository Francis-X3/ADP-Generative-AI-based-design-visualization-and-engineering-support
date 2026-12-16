"""Web interface for the design assistant, in the team's Streamlit look.

Layout: sidebar (sessions, user level) | stage bar (top)
        left: the design so far + Approve | right: chat with the orchestrator
Run on WS2:  .venv/bin/streamlit run app.py --server.port 8501
This file only displays. The design lives in core/state.py, model calls in core/llm.py,
the orchestrator's decisions in core/orchestrator.py.
"""
import json
from functools import lru_cache
import uuid
from datetime import datetime
from pathlib import Path

import streamlit as st

from core.levels import LEVELS
from core.llm import transcribe
from core.schemas import Spec, to_confirm
from core import cad, configuration, drawing
from core.state import Project
import turns
from turns import add_chat, load_chat, make_audio, save_chat
from views import show_bom, show_cad, show_call_log, show_concepts, show_config, show_field, show_timeline, show_tree

st.set_page_config(page_title="PTW Design Assistant", layout="wide")
ROOT = Path("sessions")
# 2026-12-16 (user): CAD before manufacturing. Section "bom" (saved sessions keep the name) is Manufacturing.
STAGES = {"config": "Purpose", "tree": "BOM tree", "spec": "Specification", "cad": "CAD", "bom": "Manufacturing"}
STATUS = {"draft": "draft", "approved": "approved", "needs_recheck": "needs re-check"}

# User levels: how each level is asked lives in core/levels.py (one place for the agents' rules).
TIERS = list(LEVELS)


# ------------------------------------------------------------------ storage
def open_project(pid: str) -> Project:
    return Project.load(pid, ROOT) if (ROOT / pid / "design.json").exists() else Project(id=pid)


# ------------------------------------------------------------------ one chat turn
def save_uploads(uploads) -> list[str]:
    folder = ROOT / pid / "inputs"
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / f"{uuid.uuid4().hex[:6]}_{u.name}" for u in uploads]   # phones reuse "image.jpg"
    for path, u in zip(paths, uploads):
        path.write_bytes(u.getvalue())
    return [str(p) for p in paths]


def session_label(folder: Path) -> str:
    """'14 Dec 09:12 · phone holder · 3/4 approved' instead of the folder's random id. A file is read again only
    when it changed (audit 2026-12-16: every click parsed every session's design.json)."""
    stamp = lambda f: f.stat().st_mtime if f.exists() else 0
    return _label(str(folder), stamp(folder), stamp(folder / "design.json"))


@lru_cache(maxsize=512)          # one entry per session version, shared by everyone using the app
def _label(path: str, _folder_time: float, _design_time: float) -> str:
    folder = Path(path)
    try:
        design = json.loads((folder / "design.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):            # a session with no design yet, or a broken file
        return f"{folder.name} (empty)"
    status = design.get("status", {})
    when = datetime.fromtimestamp(folder.stat().st_mtime).strftime("%d %b %H:%M")
    what = configuration.name(design.get("sections", {}).get("config", {}))
    done = sum(v == "approved" for v in status.values())
    return f"{when} · {what} · {done}/{len(status)} approved"


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("Design Assistant")
    st.subheader("Session")
    if st.button("New session", width="stretch"):
        st.session_state.pid = uuid.uuid4().hex[:8]
    folders = sorted((p for p in ROOT.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime,
                     reverse=True) if ROOT.exists() else []          # newest first
    labels = {p.name: session_label(p) for p in folders}
    if labels:
        pick = st.selectbox("Saved sessions", ["-"] + list(labels), format_func=lambda k: labels.get(k, k))
        if pick != "-" and st.button("Open", width="stretch"):
            st.session_state.pid = pick
    # Real run 2026-12-16: a reload after a crash/restart lost the session (pid lived only in browser memory).
    # The address keeps it (?s=2ba34fe5), so a reload reopens the same session.
    pid = st.session_state.setdefault("pid", st.query_params.get("s") or uuid.uuid4().hex[:8])
    st.query_params["s"] = pid
    st.caption(f"Current: {labels.get(pid, 'new session')}")
    st.subheader("Settings")
    tier = st.radio("Your level", TIERS, key="tier",
                    captions=["I suggest everything", "I ask, with options", "You give exact values"])

project = open_project(pid)

# The way in (one part or several) is chosen by the orchestrator from the first message (choose_path).
# The sidebar picker was removed 2026-12-14; it may come back later as 'modes'.

# A turn runs in the background (turns.py): the page stays usable, design-changing buttons wait for it.
busy = st.session_state.busy = turns.job(pid) is not None


@st.fragment(run_every=2)
def follow_turn() -> None:
    """The running turn's progress line, refreshed every 2 s; when it ends, the whole page shows the answer."""
    running = turns.job(pid)
    if running is None:
        st.rerun(scope="app")
    st.caption(f"⏳ {running.line}")


# ------------------------------------------------------------------ stage bar
# One part has no BOM tree to show (code writes a single box): its tab is hidden.
shown = {s: n for s, n in STAGES.items() if not (s == "tree" and project.path == "part")}
view = st.session_state.setdefault("view", "config")
if view not in shown:
    view = st.session_state.view = "spec"
def stage_label(s: str) -> str:
    """Real run 2026-12-16: 'CAD · draft' read as if a model existed. Nothing made yet says so."""
    cad_ = project.sections["cad"]
    if not project.sections[s] or (s == "cad" and not (cad_.get("model") or {}).get("files") and not cad_.get("concepts")):
        return "not built" if s == "cad" and project.sections[s] else "not started"
    return STATUS[project.status[s]]


for col, (s, name) in zip(st.columns(len(shown)), shown.items()):
    if col.button(f"{name} · {stage_label(s)}", key=f"stage_{s}", width="stretch",
                  type="primary" if s == view else "secondary"):
        st.session_state.view = s
        st.rerun()

left, right = st.columns(2, gap="medium")

# ------------------------------------------------------------------ left: the design
with left:
    st.header(STAGES[view])
    names = ["Output", "Timeline", "Audit"] + (["Call log"] if tier == "Engineer" else [])
    tabs = dict(zip(names, st.tabs(names)))
    with tabs["Output"]:
        data = project.sections[view]
        if view == "cad" and (data.get("model") or {}).get("missing"):
            # Real run 2026-12-16: "Needed first: how many screws" stayed after the user answered: ask the spec now.
            data = {**data, "model": {**data["model"], "missing": cad.inputs(project.sections["spec"], {})[0]["missing"]}}
        if not data:
            st.info("Nothing here yet. The specialist agents will fill this in from the chat.")
        else:
            if view == "config":
                show_config(project)
            elif view == "tree":
                picked = show_tree(project)
                if picked:                           # picking the part to make approves the tree
                    try:
                        if picked != data.get("picked"):
                            project.set("tree", "picked", picked, by="user", why="picked in the BOM tree")
                        project.approve("tree")
                    except ValueError as error:      # e.g. the purpose is not approved
                        st.error(str(error))
                    else:
                        project.save(ROOT)
                        name = next(n["name"] for n in data["nodes"] if n["id"] == picked)
                        st.session_state.continue_with = f"I picked the {name} to design."
                        st.session_state.view = "spec"
                        st.rerun()
            elif view == "cad":
                if data.get("concepts"):             # pick one by how it looks; the others stay to switch back
                    with st.expander("Concepts: pick one by how it looks", expanded=bool(data["model"].get("pick"))):
                        if (pick := show_concepts(data, busy)) is not None:
                            concept, why = data["concepts"][pick[0]], pick[1]
                            project.set("cad", "model", concept, by="user",
                                        why=f"picked {concept['name']}" + (f": {why}" if why else ""))
                            if why:                  # the design decision, for the traceability table later
                                project.set("cad", "pick_reason", {"concept": concept["name"], "why": why},
                                            by="user", why="the user's reason for this concept")
                            project.save(ROOT)
                            st.session_state.continue_with = f"I picked the {concept['name']} design" + (
                                f" because: {why}" if why else ".")
                            st.rerun()
                show_cad(data.get("model", {}))
            elif view == "bom":
                picked = show_bom(project)
                if picked:                           # the user's own choice: a new version, re-approval needed
                    project.set("bom", "chosen_method", picked, by="user", why="picked in the method comparison")
                    project.save(ROOT)
                    add_chat(pid, "user", f"Switched the method to {picked}.")
                    st.rerun()
            else:
                st.table([show_field(k, v) for k, v in data.items()])
                if svg := drawing.size_box(data):    # visual guide, drawn by code from the recorded values
                    with st.expander("Drawing", expanded=True):
                        st.image(svg)
            todo = [] if view == "tree" else project.missing(view)   # the tree: picking approves it
            if view == "spec":                       # fields added to the form after this session started
                todo += [f for f in Spec.model_fields if f not in data]
                todo += [f"{f} ({why}; confirm it in the chat)" for f, why in to_confirm(data).items()]
            if view == "cad" and data:               # the same reasons the chat approval uses
                todo += cad.blocking(data.get("model", {}))
            if todo:                                 # approving is only possible once nothing is missing
                st.warning("Can't approve yet. Still missing: " + ", ".join(t.replace("_", " ") for t in todo)
                           + ". Answer the questions in the chat.")
            elif view != "tree" and project.status[view] != "approved" and st.button("Approve and continue",
                                                                   type="primary", width="stretch", disabled=busy):
                try:
                    project.approve(view)
                except ValueError as error:      # e.g. manufacturing before the CAD it is built on
                    st.error(str(error))
                else:
                    project.save(ROOT)
                    if view == "config":             # the pipeline continues: the orchestrator builds the tree
                        st.session_state.continue_with = "I approved the purpose."
                        st.session_state.view = "tree"
                    elif view == "spec":             # the pipeline continues: the orchestrator designs the part
                        st.session_state.continue_with = "I approved the specification."
                        st.session_state.view = "cad"
                    elif view == "cad":              # the pipeline continues: manufacturing compares the methods
                        st.session_state.continue_with = "I approved the CAD model."
                        st.session_state.view = "bom"
                    else:
                        add_chat(pid, "user", f"Approved the {STAGES[view].lower()}.")
                    st.rerun()
    with tabs["Timeline"]:
        show_timeline(project, view)
    with tabs["Audit"]:
        audits = [e for e in project.log if e.action in ("agree", "disagree")]
        if not audits:
            st.caption("No audits yet. Gemma's checks of Qwen's work appear here.")
        for e in audits:
            box = st.success if e.action == "agree" else st.warning
            box(f"**Gemma {e.action}s** with {e.callee} · {e.at}\n\n{e.detail}")
    if "Call log" in tabs:
        with tabs["Call log"]:
            show_call_log(project)

# ------------------------------------------------------------------ right: chat
with right:
    st.subheader("Chat")
    with st.container(height=520):
        msgs = load_chat(pid)
        if not msgs:
            with st.chat_message("assistant"):
                st.markdown("What do you want to make? Tell me what it is for, and whether it is one "
                            "part or something with several parts.")
        autoplay = st.session_state.pop("autoplay", None)     # play a new answer once, not on every rerun
        for i, m in enumerate(msgs):
            with st.chat_message(m["role"]):
                st.markdown(m["content"])
                if m.get("images"):
                    st.image(m["images"], width=160)
                if m.get("audio"):
                    st.audio(m["audio"], autoplay=m["audio"] == autoplay)
                elif m["role"] == "assistant" and st.button("Listen", key=f"listen_{i}", disabled=busy):
                    try:
                        with st.spinner("Speaking..."):
                            m["audio"] = make_audio(pid, m["content"], project)
                    except Exception as error:
                        st.error(f"Could not speak the answer: {error}")
                    else:
                        save_chat(pid, msgs)
                        project.save(ROOT)
                        st.session_state.autoplay = m["audio"]
                        st.rerun()
        live = st.container()                    # this turn's message and progress line: inside the chat, in view
    if error := st.session_state.pop("voice_error", None):
        st.warning(error)

    with st.expander("Attach images or speak"):
        sent = st.session_state.get("uploads_sent", 0)    # new key = empty uploader after sending
        uploads = st.file_uploader("Photos or sketches (sent with your next message)",
                                   type=["png", "jpg", "jpeg", "webp"],
                                   accept_multiple_files=True, key=f"up_{pid}_{sent}")
        audio = st.audio_input("Speak instead of typing", key=f"mic_{pid}", disabled=busy)

    spoken = ""
    if audio and st.session_state.get("last_audio") != hash(audio.getvalue()):
        st.session_state.last_audio = hash(audio.getvalue())     # each recording is used once
        try:
            with st.spinner("Turning speech into text..."):
                spoken = transcribe(audio.getvalue(), project)
        except Exception as error:               # a failed clip shows a message instead of crashing the page
            st.error(f"Speech input failed: {error}")

    typed = st.chat_input("The assistant is working: look around, it keeps going" if busy else
                          "Describe your part or ask a question", disabled=busy)
    prompt = None if busy else typed or spoken or st.session_state.pop("continue_with", None)   # e.g. after approving
    if prompt:
        images = save_uploads(uploads) if uploads else []
        if images:
            st.session_state.uploads_sent = st.session_state.get("uploads_sent", 0) + 1
        project.save(ROOT)                       # the turn's thread loads the design from disk
        if not turns.start(pid, prompt, images, tier, spoken=bool(spoken) and not typed):   # speak back only to voice
            st.session_state.voice_error = ("Someone else is working in this session right now; your message "
                                            "was not sent. Send it again when their answer appears.")
        st.rerun()
    if busy:
        with live:
            follow_turn()
