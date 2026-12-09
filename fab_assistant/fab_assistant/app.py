"""
Web interface for the fabrication assistant.

Layout: A sidebar (profile, sessions, settings) | C stage selector (top)
        B main panel (stage output, visuals, editing) | D chat

    source /workspace/fab_assistant/start.sh
    streamlit run app.py --server.port 8501

Open http://localhost:8501 on your laptop (VS Code forwards the port automatically).
The workflow itself is fab_assistant.py; this file only displays it.
"""

import contextlib
import io
import json
import re
import uuid

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from langgraph.types import Command

import fab_assistant as fa
import workshop

st.set_page_config(page_title="PTW Fabrication Assistant", layout="wide")
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")


def clean(text: str) -> str:
    """Remove emojis from model-written text before display."""
    return EMOJI.sub("", text)


STAGE_NAMES = {"requirements": "Requirements", "bom": "Bill of materials",
               "design": "Design", "manufacturing": "Manufacturing", "report": "Report"}


@st.cache_resource
def get_graph():
    return fa.build_graph(fa.make_checkpointer())


def table(rows) -> None:
    """Show a list of dicts as a table; text everywhere so mixed types display."""
    st.dataframe(pd.DataFrame(rows).astype(str), hide_index=True, width="stretch")


def config(thread: str) -> dict:
    return {"configurable": {"thread_id": thread}}


def run(graph, payload, thread: str) -> None:
    """Advance the graph until the next review or the end; keep its log."""
    buf = io.StringIO()
    with st.spinner("Working... each stage can take a minute or two."):
        with contextlib.redirect_stdout(buf):
            graph.invoke(payload, config(thread))
    st.session_state.log = st.session_state.get("log", "") + buf.getvalue()


def existing_threads() -> list[str]:
    if not fa.OUT_ROOT.exists():
        return []
    return sorted((p.name for p in fa.OUT_ROOT.iterdir() if p.is_dir()), reverse=True)


# ------------------------------------------------------------------ stage displays
def show_requirements(o: dict) -> None:
    st.markdown(f"**{o.get('product', '')}**: {o.get('function', '')}")
    c1, c2 = st.columns(2)
    c1.markdown(f"**Material:** {o.get('material') or 'not specified'}")
    c2.markdown(f"**Quantity:** {o.get('quantity', 1)}")
    if o.get("dimensions"):
        table(o["dimensions"])
    for key, label in [("parts_identified", "Parts identified"), ("constraints", "Constraints"),
                       ("assumptions", "Assumptions"), ("open_questions", "Open questions")]:
        if o.get(key):
            st.markdown(f"**{label}**")
            st.markdown("\n".join(f"- {x}" for x in o[key]))


def show_bom(o: dict) -> None:
    rows = [{"id": p["id"], "name": p["name"], "qty": p["quantity"], "source": p["source"],
             "size (mm)": (f"{p['size_mm']['x']:g} x {p['size_mm']['y']:g} x {p['size_mm']['z']:g}"
                           if p.get("size_mm") else "-"),
             "material": p.get("material") or "-", "notes": p.get("notes", "")}
            for p in o.get("parts", [])]
    table(rows)
    g, gr = o.get("planetary_gear_set"), o.get("gear_report", {})
    if g and gr:
        st.markdown("**Planetary gear set (checked by code)**")
        c = st.columns(4)
        c[0].metric("Ratio", f"{gr['ratio_carrier_output']:.2f} : 1")
        c[1].metric("Teeth sun / planet / ring", f"{g['z_sun']} / {g['z_planet']} / {g['z_ring']}")
        c[2].metric("Module", f"{g['module_mm']} mm")
        c[3].metric("Center distance", f"{gr['center_distance_mm']} mm")
    for w in o.get("warnings", []):
        st.warning(w)


def show_design(o: dict) -> None:
    for d in o.get("parts", []):
        with st.expander(f"{d['part_id']}  →  {d['machine_id']}", expanded=True):
            st.markdown("**CAD steps**")
            st.markdown("\n".join(f"{i}. {s}" for i, s in enumerate(d["cad_steps"], 1)))
            if d.get("design_rules_applied"):
                st.markdown("**Design rules applied**")
                st.markdown("\n".join(f"- {r}" for r in d["design_rules_applied"]))
            if d.get("critical_dimensions"):
                table(d["critical_dimensions"])
    for n in o.get("general_notes", []):
        st.info(n)


def show_manufacturing(o: dict) -> None:
    plan = o.get("machining")
    if plan and "error" not in plan:
        m = plan["machine"]
        st.markdown(f"**Machine:** {m['name']} ({m['data_status']})  ·  "
                    f"**Material:** {plan['material']['as_given']}")
        rows = []
        for op in plan["operations"]:
            p = op.get("parameters", {})
            val = lambda k: p.get(k, {}).get("value", "-") if isinstance(p.get(k), dict) else "-"
            rows.append({"operation": op["operation"], "tool": p.get("tool", "-"),
                         "rpm": val("spindle_speed_rpm"), "feed (mm/min)": val("feed_rate_mm_min"),
                         "vc (m/min)": val("cutting_speed_m_min"),
                         "f (mm/rev) / fz (mm)": val("feed_mm_rev") if "feed_mm_rev" in p
                         else val("feed_per_tooth_mm"),
                         "passes / plunges": (op.get("passes") or {}).get("roughing_passes")
                         or (op.get("groove_plan") or {}).get("plunges_per_groove") or "-"})
        table(rows)
        for w in plan.get("warnings", []):
            st.warning(w)
        for q in plan.get("open_questions", []):
            st.info(f"Open question: {q}")
    elif plan:
        st.error(plan["error"])
    for p in o.get("other_processes", []):
        with st.expander(f"{p['part_id']}  →  {p['machine_id']}", expanded=True):
            st.markdown("\n".join(f"{i}. {s}" for i, s in enumerate(p["steps"], 1)))
            if p.get("settings"):
                table(p["settings"])
            if p.get("checks_after_production"):
                st.markdown("**Checks:** " + "; ".join(p["checks_after_production"]))


def show_attached(values: dict) -> None:
    if values.get("images"):
        with st.expander(f"Attached images ({len(values['images'])})"):
            st.image(values["images"], width=300)
    notes = values.get("image_notes")
    if notes:
        with st.expander("What was read from the images", expanded=True):
            st.markdown(notes.get("description", ""))
            if notes.get("dimensions"):
                table(notes["dimensions"])
            for label, key in [("Parts seen", "parts_seen"), ("Text on image", "text_on_image"),
                               ("Could not read with certainty", "unclear")]:
                if notes.get(key):
                    st.markdown(f"**{label}:** " + "; ".join(notes[key]))
            st.caption("Machine-read: check these values, and correct them below if needed.")


def illustration_panel(values: dict, thread: str) -> None:
    folder = fa.OUT_ROOT / thread / "illustrations"
    files = sorted(list(folder.glob("*.svg")) + list(folder.glob("*.png")),
                   key=lambda p: p.stat().st_mtime) if folder.exists() else []
    st.caption("Illustrations are for communication only. Schematic (SVG): drawn by Qwen as shapes, "
               "proportions follow the approved data where given. Picture (PNG): Stable "
               "Diffusion, realistic look but details invented, not to scale.")
    for f in files:
        st.image(f.read_text() if f.suffix == ".svg" else str(f), width=420, caption=f.name)
        st.download_button(f"Download {f.name}", f.read_bytes(), file_name=f.name,
                           key=f"dl_{f.name}")
    kind = st.radio("Type", ["Schematic (SVG, fast)", "Picture (PNG, Stable Diffusion)"],
                    horizontal=True, key="ill_kind")
    if st.button("Create illustration"):
        import imagegen
        try:
            with st.spinner("Creating illustration..."):
                if kind.startswith("Schematic"):
                    imagegen.create_svg(fa.GENERATOR, values["request"],
                                        values.get("outputs", {}), folder)
                else:
                    imagegen.create_illustration(fa.GENERATOR, values["request"],
                                                 values.get("outputs", {}), folder)
        except ImportError:
            st.error("Picture generation is not installed. Run once on the Pod: "
                     "pip install -r requirements-image.txt")
            return
        except RuntimeError as e:
            st.error(str(e))
            return
        st.rerun()


def show_workshop(manufacturing: dict) -> None:
    steps = workshop.build_steps(manufacturing)
    if not steps:
        return
    st.caption("Numbers on the machines are the step order. Click a machine for its steps.")
    page, height = workshop.render_html(steps)    # all step text is escaped in the page
    if hasattr(st, "iframe"):                      # Streamlit 1.5x and later
        st.iframe(page, height=height)
    else:
        components.html(page, height=height, scrolling=True)


DISPLAY = {"requirements": show_requirements, "bom": show_bom,
           "design": show_design, "manufacturing": show_manufacturing}



# ------------------------------------------------------------------ direct editing
def lines(text: str) -> list[str]:
    return [x.strip() for x in text.splitlines() if x.strip()]


def none_if_nan(v):
    return None if v is None or (isinstance(v, float) and v != v) else v


def edit_requirements(o: dict) -> dict:
    e = dict(o)
    e["product"] = st.text_input("Product", o.get("product", ""))
    e["function"] = st.text_area("Function", o.get("function", ""), height=70)
    c1, c2 = st.columns(2)
    e["material"] = c1.text_input("Material", o.get("material") or "") or None
    e["quantity"] = int(c2.number_input("Quantity", min_value=1, value=int(o.get("quantity", 1))))
    st.markdown("**Dimensions**")
    df = st.data_editor(
        pd.DataFrame(o.get("dimensions") or [],
                     columns=["feature", "value", "unit", "status"]),
        num_rows="dynamic", hide_index=True, width="stretch", key="ed_dims",
        column_config={
            "value": st.column_config.NumberColumn(),
            "unit": st.column_config.SelectboxColumn(
                options=["mm", "deg", "rpm", "Ncm", "N", "g", "s", "count"]),
            "status": st.column_config.SelectboxColumn(
                options=["given", "estimated", "missing"])})
    e["dimensions"] = [{k: none_if_nan(r[k]) for k in ("feature", "value", "unit", "status")}
                       for r in df.to_dict("records") if r.get("feature")]
    for key, label in [("parts_identified", "Parts (one per line)"),
                       ("constraints", "Constraints (one per line)"),
                       ("assumptions", "Assumptions (one per line)")]:
        e[key] = lines(st.text_area(label, "\n".join(o.get(key, [])), height=90))
    e["open_questions"] = []      # your edit answers or replaces them
    return e


def edit_bom(o: dict) -> dict:
    e = dict(o)
    rows = [{"id": p["id"], "name": p["name"], "quantity": p["quantity"],
             "source": p["source"], "function": p.get("function", ""),
             "x_mm": (p.get("size_mm") or {}).get("x"), "y_mm": (p.get("size_mm") or {}).get("y"),
             "z_mm": (p.get("size_mm") or {}).get("z"), "material": p.get("material") or "",
             "interfaces": ", ".join(p.get("interfaces", [])), "notes": p.get("notes", "")}
            for p in o.get("parts", [])]
    df = st.data_editor(pd.DataFrame(rows), num_rows="dynamic", hide_index=True,
                        width="stretch", key="ed_parts",
                        column_config={"source": st.column_config.SelectboxColumn(
                            options=["make", "buy", "existing"]),
                            "quantity": st.column_config.NumberColumn(min_value=1, step=1)})
    parts = []
    for r in df.to_dict("records"):
        if not r.get("id"):
            continue
        size = [none_if_nan(r.get(k)) for k in ("x_mm", "y_mm", "z_mm")]
        parts.append({"id": r["id"], "name": r.get("name") or r["id"],
                      "quantity": int(none_if_nan(r.get("quantity")) or 1),
                      "source": r.get("source") or "make", "function": r.get("function") or "",
                      "size_mm": ({"x": size[0], "y": size[1], "z": size[2]}
                                  if all(size) else None),
                      "material": r.get("material") or None,
                      "interfaces": [i.strip() for i in str(r.get("interfaces") or "").split(",")
                                     if i.strip()],
                      "notes": r.get("notes") or ""})
    e["parts"] = parts
    g = o.get("planetary_gear_set")
    if g:
        st.markdown("**Planetary gear set** (checked again by code when you save)")
        c = st.columns(5)
        e["planetary_gear_set"] = {
            "z_sun": int(c[0].number_input("Sun teeth", 6, 200, g["z_sun"])),
            "z_planet": int(c[1].number_input("Planet teeth", 6, 200, g["z_planet"])),
            "z_ring": int(c[2].number_input("Ring teeth", 12, 400, g["z_ring"])),
            "n_planets": int(c[3].number_input("Planets", 2, 6, g["n_planets"])),
            "module_mm": float(c[4].number_input("Module", 0.2, 10.0, float(g["module_mm"]),
                                                 step=0.1))}
    for k in ("gear_report", "warnings"):
        e.pop(k, None)                      # recalculated by the code check
    return e


def edit_design(o: dict) -> dict:
    e = dict(o)
    machine_ids = [m["id"] for m in fa.machine_db()["machines"]]
    parts = []
    for i, d in enumerate(o.get("parts", [])):
        st.markdown(f"**{d['part_id']}**")
        m = st.selectbox("Machine", machine_ids, key=f"ed_m_{i}",
                         index=machine_ids.index(d["machine_id"])
                         if d["machine_id"] in machine_ids else 0)
        steps = lines(st.text_area("CAD steps (one per line)", "\n".join(d["cad_steps"]),
                                   key=f"ed_s_{i}", height=110))
        parts.append({**d, "machine_id": m, "cad_steps": steps})
    e["parts"] = parts
    return e


def edit_manufacturing(o: dict) -> dict:
    e = dict(o)
    if o.get("machining"):
        st.info("Machining tools, speeds and feeds are calculated from the tool library. "
                "To change them, ask in the chat (for example: use the 6 mm end mill).")
    procs = []
    for i, p in enumerate(o.get("other_processes") or []):
        st.markdown(f"**{p['part_id']}** on {p['machine_id']}")
        steps = lines(st.text_area("Steps (one per line)", "\n".join(p["steps"]),
                                   key=f"ed_p_{i}", height=110))
        procs.append({**p, "steps": steps})
    e["other_processes"] = procs
    return e


EDITORS = {"requirements": edit_requirements, "bom": edit_bom,
           "design": edit_design, "manufacturing": edit_manufacturing}


# ------------------------------------------------------------------ chat storage
def chat_file(thread: str):
    return fa.OUT_ROOT / thread / "chat.json"


def load_chat(thread: str) -> list[dict]:
    try:
        return json.loads(chat_file(thread).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def add_chat(thread: str, role: str, content: str, **extra) -> None:
    msgs = load_chat(thread) + [{"role": role, "content": content, **extra}]
    chat_file(thread).parent.mkdir(parents=True, exist_ok=True)
    chat_file(thread).write_text(json.dumps(msgs, indent=1))


# ------------------------------------------------------------------ A: sidebar
graph = get_graph()


def reset_view() -> None:
    st.session_state.view = None
    st.session_state.log = ""
    st.session_state.pending_change = None


with st.sidebar:
    st.title("Fabrication Assistant")
    st.subheader("Profile")
    st.text_input("Your name", key="user_name", placeholder="e.g. Owais")

    st.subheader("Session")
    if st.button("New session", width="stretch"):
        st.session_state.thread = uuid.uuid4().hex[:8]
        reset_view()
    threads = existing_threads()
    if threads:
        pick = st.selectbox("Saved sessions", ["-"] + threads)
        if pick != "-" and st.button("Open", width="stretch"):
            st.session_state.thread = pick
            reset_view()

if "thread" not in st.session_state and st.query_params.get("session"):
    st.session_state.thread = st.query_params["session"]      # open via ?session=<id>
thread = st.session_state.setdefault("thread", uuid.uuid4().hex[:8])
snapshot = graph.get_state(config(thread))
values = snapshot.values or {}
outputs = values.get("outputs", {})
interrupt_payload = (snapshot.tasks[0].interrupts[0].value
                     if snapshot.next and snapshot.tasks and snapshot.tasks[0].interrupts
                     else None)
pending = interrupt_payload["stage"] if interrupt_payload else None

with st.sidebar:
    st.caption(f"Current: `{thread}`" + (f" · started by {values['user']}"
                                         if values.get("user") else ""))
    st.subheader("Settings")
    keys = list(fa.AUTONOMY)
    current = values.get("autonomy") or st.session_state.get("autonomy", fa.DEFAULT_AUTONOMY)
    autonomy = st.selectbox("AI autonomy", keys, index=keys.index(current),
                            format_func=lambda k: fa.AUTONOMY[k]["label"], key="autonomy")
    st.caption(fa.AUTONOMY[autonomy]["description"])
    if values and autonomy != values.get("autonomy"):
        st.caption("This session switches to the new level with your next action.")
    st.caption(f"Generator: {fa.GENERATOR} · Critic: {fa.EVALUATOR}")
    if values.get("mode"):
        st.caption(f"Route chosen by the assistant: {values['mode']} "
                   f"({values.get('route_reason', '')})")
    if st.session_state.get("log"):
        with st.expander("Process log"):
            st.code(clean(st.session_state.log))


def resume(payload: dict) -> None:
    payload["autonomy"] = autonomy
    run(graph, Command(resume=payload), thread)
    after_run()


def after_run() -> None:
    """Tell the user in the chat what is waiting for them."""
    snap = graph.get_state(config(thread))
    st.session_state.view = None
    st.session_state.pending_change = None
    if snap.next and snap.tasks and snap.tasks[0].interrupts:
        p = snap.tasks[0].interrupts[0].value
        msg = (f"The {STAGE_NAMES[p['stage']].lower()} draft is ready in the main panel. "
               "Approve it, edit it directly, or tell me here what to change.")
        if p["issues"]:
            msg += f" I could not resolve {len(p['issues'])} point(s); they are listed there."
        add_chat(thread, "assistant", msg)
    elif snap.values.get("report"):
        add_chat(thread, "assistant", "All stages are done. The report is in the main "
                                      "panel. Ask me anything about it.")


# ------------------------------------------------------------------ C: stage selector
def stage_status(s: str) -> str:
    if s == "report":
        return "ready" if values.get("report") else "waiting"
    if s in outputs:
        return "approved"
    if s == pending:
        return "your turn"
    if values.get("mode") == "single" and s != "requirements" and s != values.get("target"):
        return "skipped"
    return "waiting"


view = st.session_state.get("view") or pending or ("report" if values.get("report") else None)
bar = st.columns(len(STAGE_NAMES))
for col, (s, name) in zip(bar, STAGE_NAMES.items()):
    status = stage_status(s)
    if col.button(f"{name} · {status}", key=f"stage_{s}", width="stretch",
                  type="primary" if s == view else "secondary",
                  disabled=status in ("waiting", "skipped")):
        st.session_state.view = s
        st.rerun()

# ------------------------------------------------------------------ B and D
col_b, col_d = st.columns(2, gap="medium")


def visual_tab(stage: str, data: dict) -> None:
    if stage == "manufacturing":
        if workshop.build_steps(data):
            show_workshop(data)
        else:
            st.caption("No steps to place on the workshop plan.")
        return
    if stage == "requirements":
        show_attached(values)
    illustration_panel(values, thread)


def details_tab(stage: str, data: dict) -> None:
    for ev in [e for e in values.get("events", []) if e["stage"] == stage]:
        st.markdown(f"- **{ev['who']}**: {ev['text']}")
    st.download_button("Download JSON", json.dumps(data, indent=2),
                       file_name=f"{stage}_{thread}.json", key=f"dl_json_{stage}")
    st.json(data, expanded=False)


with col_b:
    if not values:
        st.header("Fabrication assistant")
        st.markdown(
            "Describe what you want to make in the chat on the right, optionally with "
            "sketches or photos. The assistant works through four stages with you:\n\n"
            "1. **Requirements**: what the product must do\n"
            "2. **Bill of materials**: which parts to make or buy\n"
            "3. **Design**: machine choice and CAD steps per part\n"
            "4. **Manufacturing**: tools, parameters and where each step happens\n\n"
            "Choose how much the assistant decides on its own under **AI autonomy** in "
            "the sidebar. Machining questions skip straight to manufacturing.")

    elif view == "report":
        st.header("Report")
        st.markdown(clean(values["report"]))
        st.download_button("Download report (Markdown)", clean(values["report"]),
                           file_name=f"report_{thread}.md")
        with st.expander("Illustrations"):
            illustration_panel(values, thread)

    elif view and (view in outputs or view == pending):
        reviewing = view == pending
        data = interrupt_payload["output"] if reviewing else outputs[view]
        st.header(("Review: " if reviewing else "Approved: ") + STAGE_NAMES[view])
        if reviewing:
            for issue in interrupt_payload["issues"]:
                st.error(f"Unresolved: {issue}")
            if st.button("Approve and continue", type="primary", width="stretch"):
                add_chat(thread, "user", f"Approved the {STAGE_NAMES[view].lower()}.")
                resume({"action": "approve"})
                st.rerun()
        names = ["Output", "Visual"] + (["Edit"] if reviewing else []) + ["Details"]
        tabs = dict(zip(names, st.tabs(names)))
        with tabs["Output"]:
            DISPLAY[view](data)
        with tabs["Visual"]:
            visual_tab(view, data)
        if reviewing:
            with tabs["Edit"]:
                st.caption("Change the output yourself. Your edit is checked by the same "
                           "code rules as the assistant's; if it passes, the stage is "
                           "approved with your version.")
                edited = EDITORS[view](data)
                if st.button("Save my edits and approve", type="primary"):
                    add_chat(thread, "user", f"Edited the {STAGE_NAMES[view].lower()} "
                                             "directly.")
                    resume({"action": "edit", "draft": edited})
                    st.rerun()
        with tabs["Details"]:
            details_tab(view, data)

    else:
        st.info("This session is between steps.")
        if st.button("Continue"):
            run(graph, None, thread)
            after_run()
            st.rerun()


# ------------------------------------------------------------------ D: chat
def start_session(text: str, uploads) -> None:
    paths = []
    if uploads:
        folder = fa.OUT_ROOT / thread / "inputs"
        folder.mkdir(parents=True, exist_ok=True)
        for u in uploads:
            p = folder / u.name
            p.write_bytes(u.getvalue())
            paths.append(str(p))
    add_chat(thread, "user", text + (f"\n\n({len(paths)} image(s) attached)" if paths else ""))
    run(graph, {"request": text, "thread": thread, "outputs": {}, "images": paths,
                "feedback": [], "attempts": 0, "events": [], "autonomy": autonomy,
                "user": st.session_state.get("user_name", "")}, thread)
    after_run()


def handle_message(text: str, uploads=None) -> None:
    if not values:
        start_session(text, uploads)
        return
    stage = view if view in fa.STAGES else (pending or "report")
    can_change = stage == pending
    add_chat(thread, "user", text, stage=stage)
    history = [m for m in load_chat(thread) if m["role"] in ("user", "assistant")][:-1]
    with st.spinner("Thinking..."):
        reply = fa.chat(values, stage, text, history, can_change)
    add_chat(thread, "assistant", reply["reply"], stage=stage,
             change=reply.get("change_request"))
    st.session_state.pending_change = reply.get("change_request")


with col_d:
    st.subheader("Chat")
    box = st.container(height=520)
    with box:
        msgs = load_chat(thread)
        if not msgs:
            with st.chat_message("assistant"):
                st.markdown("What would you like to make? Describe the part or product, "
                            "or ask a machining question.")
        for m in msgs:
            with st.chat_message(m["role"]):
                st.markdown(clean(m["content"]))
                if m.get("change"):
                    st.caption(f"Proposed change: {m['change']}")

    change = st.session_state.get("pending_change")
    if change and pending:
        c1, c2 = st.columns(2)
        if c1.button("Apply this change", type="primary", width="stretch"):
            add_chat(thread, "user", f"Apply: {change}")
            resume({"action": "change", "text": change})
            st.rerun()
        if c2.button("Dismiss", width="stretch"):
            st.session_state.pending_change = None
            st.rerun()

    uploads = None
    with st.expander("Attach images or speak"):
        if not values:
            uploads = st.file_uploader("Sketches, photos, drawings",
                                       type=["png", "jpg", "jpeg", "webp"],
                                       accept_multiple_files=True)
        audio = st.audio_input("Speak instead of typing", key=f"mic_{thread}")
    if audio and st.session_state.get("last_audio") != hash(audio.getvalue()):
        st.session_state.last_audio = hash(audio.getvalue())
        try:
            import voice
            with st.spinner("Transcribing..."):
                spoken, _ = voice.transcribe(audio.getvalue())
            if spoken:
                handle_message(spoken, uploads)
                st.rerun()
        except ImportError:
            st.error("Speech input is not installed. Run once on the Pod: "
                     "pip install -r requirements-voice.txt")

    prompt = st.chat_input("Describe your product, ask a question, or request a change")
    if prompt:
        handle_message(prompt, uploads)
        st.rerun()
