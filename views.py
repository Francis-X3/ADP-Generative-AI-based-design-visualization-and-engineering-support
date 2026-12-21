"""How the app shows the design's history: readable sentences instead of raw tables.
Each view has a 'Raw table' switch for the full, uncut data."""
import json
from pathlib import Path
import re

import numpy as np

import streamlit as st

from core import data, drawing, howto, planner
from core.cad import allowed as cad_allowed
from core.state import Event, Project
from core.schemas import interface_text

# One colour per kind of actor, so a turn can be read at a glance.
COLORS = {"user": "blue", "app": "gray", "orchestrator": "violet", "auditor": "green", "code_check": "red",
          "code": "gray", "state": "gray"} | {a: "orange" for a in ("config_specialist", "tree_specialist",
          "spec_specialist", "bom_specialist", "image_reader", "write_config", "write_tree", "write_spec", "write_bom")}

# How each action reads as a sentence: {a} = who did it, {b} = to whom.
SENTENCES = {
    "message": "{a} writes", "ask": "{a} asks {b}", "answer": "{a} answers {b}",
    "tool_call": "{a} calls the tool {b}", "tool_result": "{a} reports back to {b}",
    "reject": "{a} rejects the work of {b}", "agree": "{a} agrees with {b}", "disagree": "{a} disagrees with {b}",
    "set": "{a} changes the design", "approve": "{a} approves", "error": "{a} reports an error to {b}",
    "transcribe": "{b} heard {a}", "speak": "{b} speaks for {a}",
    "cut": "{a} was cut off at the length limit", "path": "{a} chooses the way in",
    "approved in chat": "{a} approves in the chat",
    "stopped": "{a}: the turn stopped before the answer",
    "nudge": "{a} reminds {b} to record the user's answer",
}
TIMING = re.compile(r"^\s*\[([\d.]+) s, \d+ tokens\]\s*")


def readable(e: Event) -> str:
    """An event's detail in plain words: forms as 'field: value (status)', rejects as bullets, timings as 'took'."""
    text, took = e.detail, ""
    if m := TIMING.search(text):
        text, took = text[m.end():], f"took {m[1]} s"
    if m := re.search(r"\[([\d.]+) s, \d+ tokens\]\s*$", text):        # tool calls end with the timing
        text, took = text[:m.start()], f"took {m[1]} s"
    if e.action == "reject":
        return "\n".join(f"- {short(p, 160)}" for p in text.split("; "))
    if e.action == "tool_call" and "(" in text:
        args = text[text.index("(") + 1:].rstrip(") ")
        try:
            text = json.loads(args).get("reason", "") or args
        except ValueError:
            text = args
    elif e.action == "answer":
        try:
            form = json.loads(text)
            text = " · ".join(f"{k.replace('_', ' ')}: {v.get('value')} ({v.get('status')})" if isinstance(v, dict)
                              else f"{k.replace('_', ' ')}: {short(v, 60)}" for k, v in form.items())
        except ValueError:
            pass                                  # plain text (the orchestrator's reply, Gemma's verdict)
    return " — ".join(x for x in (short(text), took) if x)


def name(actor: str) -> str:
    return f":{COLORS.get(actor, 'gray')}[**{actor.replace('_', ' ').capitalize()}**]"


def short(text: str, limit: int = 220) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + " …"


# 2026-12-16 (tester): 'safety factor x4' was the hard-landing LOAD factor; the x2 safety margin is added in the
# CAD. The field keeps its saved name; the screen says what it is.
LABELS = {"safety_factor": "load factor (worst load case)"}


def show_field(field: str, v) -> dict:
    """One row of the Output table. Spec fields are {value, unit, status, evidence}."""
    if not isinstance(v, dict):
        return {"field": field, "value": str(v)}
    value = v.get("value")
    if isinstance(value, list):                  # a size, load cases, or key dimensions
        value = "; ".join(interface_text(x) if isinstance(x, dict) and "kind" in x
                          else f"{x['name']} {x['value']:g} mm {x.get('tolerance', '')}".strip() if isinstance(x, dict)
                          else f"{x:g}" if isinstance(x, (int, float)) else str(x) for x in value)
        value = value.replace("; ", " x ") if all(isinstance(x, (int, float)) for x in v["value"]) else value
    shown = "-" if value is None else f"{value} {v.get('unit') or ''}".strip()
    return {"field": LABELS.get(field, field.replace("_", " ")), "value": shown, "status": v.get("status", ""),
            "evidence": v.get("evidence", "")}


def _value(v) -> str:
    """A value in a timeline sentence."""
    if isinstance(v, dict):
        if v.get("value") in (None, "", []):
            return "*missing*"
        row = show_field("", v)
        return f"**{row['value']}** ({row['status']})"
    if isinstance(v, list):                      # e.g. the comparison or the methods: too long for a sentence
        if all(isinstance(x, (int, float)) for x in v):
            return "**" + " x ".join(f"{x:g}" for x in v) + "**"
        return f"*{len(v)} entries* (see Output)"
    return "*empty*" if v is None else f"**{v}**"


def _turns(log: list[Event]) -> list[list[Event]]:
    """Split the log into turns: a new turn starts when the user writes or speaks."""
    turns = []
    for i, e in enumerate(log):
        spoken_before = e.action == "message" and i and log[i - 1].action == "transcribe"
        if not turns or (e.action in ("message", "transcribe") and not spoken_before):
            turns.append([])
        turns[-1].append(e)
    return turns


def show_call_log(project: Project) -> None:
    """Who talked to whom, one block per user turn, newest first."""
    if not project.log:
        st.caption("No calls yet.")
        return
    if st.toggle("Raw table", key="raw_log"):
        st.dataframe([e.model_dump() for e in project.log], hide_index=True)
        return
    turns = _turns(project.log)
    for n in range(len(turns), 0, -1):
        turn = turns[n - 1]
        said = f" · {short(turn[0].detail, 60)}" if turn[0].action in ("message", "transcribe") else ""
        with st.expander(f"Turn {n} · {turn[0].at[11:16]}{said}", expanded=n == len(turns)):
            changed = [e.detail.split(" = ")[0] for e in turn if e.action == "set"]
            for e in turn:
                if (e.caller == "auditor" and e.action == "answer") or e.action == "set" \
                        or (e.action == "ask" and e.caller != "user") or e.detail == "(continue)":
                    continue    # shown as agree/disagree; in the Timeline tab; the long prompt; an inner step
                sentence = SENTENCES.get(e.action, "{a} " + e.action + " {b}")
                st.markdown(f":gray[{e.at[11:19]}] " + sentence.format(a=name(e.caller), b=name(e.callee)))
                if e.detail:
                    st.caption(readable(e))
            if changed:
                st.caption(f"Changed {len(changed)} values: {', '.join(dict.fromkeys(changed))} "
                           "(details in the Timeline tab).")


def show_bom(project: Project) -> str | None:
    """The method comparison, one card per method. Returns a method the user picked, or None."""
    bom = project.sections["bom"]
    chosen, picked = bom.get("chosen_method"), None
    st.caption(f"Estimated part: {' x '.join(f'{x:g}' for x in bom.get('part_size_mm', []))} mm, "
               f"{bom.get('volume_cm3', 0):g} cm³ ({bom.get('volume_reason', '')}). "
               "Mass and fit: calculated by code from data/. Strength and time: the specialist's "
               "judgement, not measured. Approving the method also confirms its material values: they are "
               "typical, so say so in the chat if you have measured ones.")
    for row in bom.get("comparison", []):
        with st.container(border=True):
            title = f"**{row['method']}** · {row['material']}"
            title += " · :green[chosen]" if row["method"] == chosen else ""
            title += " · :violet[recommended]" if row["recommended"] else ""
            st.markdown(title)
            if not row["possible"]:
                st.caption(f"Not possible: {row['reason']}")
                continue
            # One line that wraps on narrow screens (side-by-side metric boxes got cut off).
            st.markdown(f"**{row.get('total_g', '-')} g** per piece · "
                        f"strength **{row['strength']}** · time **{row['time']}**"
                        + (" · :red[**over the mass limit**]" if row.get("over_mass_limit") else ""))
            if v := row.get("values"):               # what CAD and the strength check will use
                st.markdown(f"Material values for the strength check: stiffness **{v['E_mpa']:g} MPa**, "
                            f"strength **{v['strength_mpa']:g} MPa** :gray[({v['evidence']})]")
            details = [f"Machine: {row.get('machine')}", row.get("stock") and f"Stock: {row['stock']}",
                       row.get("tolerance") and f"Tolerance: {row['tolerance']}",
                       f"Hardware: {row.get('hardware') or 'none'}",
                       f"Why: {row['reason']}. {row['rating_reason']}"]
            st.caption("  \n".join(d for d in details if d))
            if row["method"] != chosen and st.button(f"Use {row['method']}", key=f"use_{row['method']}",
                                                       disabled=st.session_state.get("busy", False)):
                picked = row["method"]
    show_howto(project)
    return picked


def show_howto(project: Project) -> None:
    """How to make it with the chosen method (2026-12-20): machines in order, then each step with its tool
    and source. Code from the approved CAD and data/, no model; tools wait for the lab's tooling sheet."""
    bom, part = project.sections["bom"], (project.sections["cad"].get("model") or {}).get("part")
    if not bom.get("chosen_method") or not part:
        return
    try:
        plan = howto.plan(project.sections["spec"], bom, part)
    except Exception as error:          # a plan that can't be made must not hide the comparison above
        st.warning(f"How to make it: no plan ({error})")
        return
    # The steps the user's own words ask for (core/planner.py): one model call per plan, kept for this session.
    key, cache = json.dumps([project.id, plan], sort_keys=True), st.session_state.setdefault("howto_extra", {})
    if key not in cache:
        try:
            with st.spinner("Checking the plan against your words..."):
                cache[key] = planner.extra_steps(plan, project.sections["spec"], project)
        except Exception as error:      # the code plan still shows; the extra steps are a check on top
            st.caption(f"Extra steps from your words: not checked ({error})")
            cache[key] = []
    plan = planner.merge(plan, cache[key])
    st.subheader(f"How to make it: {plan['quantity']} x {plan['method']} in {plan['material']}")
    if len(plan["chain"]) > 1:
        st.markdown(f"**{len(plan['chain'])} machines, in this order:** " + " → ".join(plan["chain"]))
    st.table([{"step": i, "machine": s["machine"], "what": s["operation"], "tool": s["tool"], "from": s["source"]}
              for i, s in enumerate(plan["steps"], 1)])
    if plan["why"]:
        st.caption("Why: " + "; ".join(plan["why"]))
    for item in plan["open"]:
        st.info(f"Open: {item}")


def read_stl(path) -> tuple[np.ndarray, np.ndarray]:
    """A binary STL (CadQuery's kind): 80-byte header, the triangle count, then 50 bytes per triangle.
    Returns the corner points and, per triangle, the numbers of its three corners."""
    raw = Path(path).read_bytes()
    count = int.from_bytes(raw[80:84], "little")
    tri = np.frombuffer(raw, np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("attr", "<u2")]),
                        count=count, offset=84)
    points, corner = np.unique(tri["corners"].reshape(-1, 3), axis=0, return_inverse=True)
    return points, corner.reshape(-1, 3)


def show_stl(path) -> None:
    """The model as a 3D view the user can turn and zoom (plotly; works without internet)."""
    try:
        import plotly.graph_objects as go
    except ImportError:          # shortcut: optional until plotly is in requirements on every machine
        st.caption("3D view: needs plotly on the app's machine (pip install plotly).")
        return
    p, f = read_stl(path)
    mesh = go.Mesh3d(x=p[:, 0], y=p[:, 1], z=p[:, 2], i=f[:, 0], j=f[:, 1], k=f[:, 2],
                     color="#b9c4cf", flatshading=True, lighting={"ambient": 0.5, "diffuse": 0.8})
    fig = go.Figure(mesh).update_layout(scene={"aspectmode": "data"}, height=420,
                                        margin={"l": 0, "r": 0, "t": 0, "b": 0})
    st.plotly_chart(fig, width="stretch")


def show_steps(model: dict) -> None:
    """How it's made, as simple pictures with Back / Next (core/preview.py draws them from the model)."""
    from core import preview                       # Pillow comes with Streamlit
    if not (shots := preview.frames(model)):
        return
    key = f"step_{model['process']}_{len(shots)}"   # a new model with other frames starts again at 1
    at = min(st.session_state.get(key, 0), len(shots) - 1)
    with st.expander("How it's made, step by step", expanded=True):
        st.image(shots[at][0], width="stretch")
        back, where, forward = st.columns([1, 2, 1])
        if back.button("Back", key=f"{key}_back", disabled=at == 0, width="stretch"):
            st.session_state[key] = at - 1
            st.rerun()
        where.caption(f"picture {at + 1} of {len(shots)}")
        if forward.button("Next", key=f"{key}_next", disabled=at == len(shots) - 1, width="stretch"):
            st.session_state[key] = at + 1
            st.rerun()



def show_concepts(cad: dict, busy: bool = False) -> tuple[int, str] | None:
    """The concepts side by side (user 2026-12-16: pick by how it looks): drawing sheet, mass, size, weakest
    place. Returns (index of the concept the user picked, their optional reason), or None."""
    from core.drawing import sheet
    picked, current = None, (cad.get("model") or {}).get("part")
    masses = [c["mass_g"] for c in cad["concepts"] if c.get("mass_g")]
    # Optional, a few seconds: the design decision in the user's words, kept with the model (2026-12-16).
    if failed := cad.get("concepts_failed"):
        st.warning(f"{len(failed)} of {len(failed) + len(cad['concepts'])} concepts found no shape that passes "
                   "the checks. Ask for new concepts, or describe the shape you want.")
        with st.expander("What did not fit"):
            st.markdown("\n".join(f"- {f}" for f in failed))
    why = st.text_input("Why this one? Optional: type it, then press Pick under the concept", key="concept_why",
                        disabled=busy)
    for i, (col, c) in enumerate(zip(st.columns(len(cad["concepts"])), cad["concepts"])):
        with col:
            st.markdown(f"**{c['name']}**")
            if (c.get("part") or {}).get("blocks"):
                st.image(sheet(c["part"], c["name"], width=420), width="stretch")
            if c.get("mass_g"):
                st.markdown(f"**about {c['mass_g']:g} g**" + (" · lightest" if len(masses) > 1 and
                                                              c["mass_g"] == min(masses) else ""))
            if "size_mm" in c:
                worst = (c.get("strength") or [None])[0]
                st.caption(f"{' x '.join(f'{x:g}' for x in c['size_mm'])} mm"
                           + (f" · weakest place uses {worst['uses']:.0%} of the allowed stress" if worst else ""))
            st.caption((c.get("part") or {}).get("reason", ""))
            for problem in c.get("problems", []):
                st.warning(problem)
            if st.button("Picked" if c.get("part") == current else "Pick this one", key=f"concept_{i}",
                         width="stretch", disabled=busy or c.get("part") == current):
                picked = i
    return (picked, why.strip()) if picked is not None else None


def show_cad(model: dict) -> None:
    """The CAD model: views, size, how to make it, strength, problems, downloads. All numbers from code."""
    if not (model.get("part") or {}).get("blocks"):     # real run 2026-12-16: only "Needed first" showed
        st.info("No model yet. " + ("Pick one of the concepts above." if model.get("pick") else
                                    "It waits for your answers in the chat." if model.get("missing") else
                                    "The assistant builds it once the spec is approved; if a try failed, the chat "
                                    "and the lines below say why."))
    for problem in model.get("missing", []):
        st.warning(f"Needed first: {problem}")
    for problem in model.get("problems", []):
        st.error(problem)
    for doubt in (model.get("part") or {}).get("doubts", []):        # the composer's questions about the spec
        st.info(f"Worth checking: {doubt}")
    files = model.get("files", {})
    if "STL" in files and Path(files["STL"]).exists():
        show_stl(files["STL"])
    if (model.get("part") or {}).get("blocks"):         # the drawing sheet: front, from the left, from above
        from core.drawing import sheet
        st.image(sheet(model["part"], model.get("name", "")), width="stretch")
    if views := [v for v in ("3D", "front", "top", "side") if v in files and Path(files[v]).exists()]:
        with st.expander("Views from the built model (these show the holes)"):
            for col, v in zip(st.columns(2) * 2, views):
                col.image(Path(files[v]).read_text(encoding="utf-8"), caption=v)
    if "size_mm" not in model:
        return
    made = ("any method can make it" if model["process"] == "any method"
            else f"{model['process']} in {model['material']}")
    st.markdown(f"**{' x '.join(f'{s:g}' for s in model['size_mm'])} mm** · {made}"
                + (f" · about {model['mass_g']:g} g (from the blocks, holes not subtracted)" if model.get("mass_g") else ""))
    how = model.get("approach", {})
    if model.get("material_why"):         # the CAD stage: how to make it belongs to the manufacturing page
        st.caption(f"Strength checked for {model['material']}: {model['material_why']}. The manufacturing page "
                   "compares every method after you approve this model.")
    elif how.get("steps"):
        st.markdown("**How to make it**  \n" + "  \n".join(f"{n}. {s}" for n, s in enumerate(how["steps"], 1)))
        st.caption("Why: " + "; ".join(how.get("why", [])))
        show_steps(model)
    if facts := model.get("facts"):
        st.caption(" · ".join(f"{k}: {v}" for k, v in facts.items() if v))
    if rows := model.get("strength"):
        st.markdown(f"**Strength** (load {model['load_n']:g} N incl. the load factor from the spec; allowed stress "
                    f"= material {model['values']['strength_mpa']:g} MPa / safety margin "
                    f"{model['values']['strength_mpa'] / cad_allowed(model):g}; hand formula, the FEA comes later)")
        st.table([{"where": r["section"], "stress MPa": f"{r['stress_mpa']:g}", "uses": f"{r['uses']:.0%}",
                   "sag mm": f"{r['sag_mm']:g}", "holds": "yes" if r["ok"] else "NO"} for r in rows])
    with st.expander("The building blocks"):
        part = model.get("part", {})
        st.caption(part.get("reason", ""))
        st.table([{"block": b["name"], "kind": b["kind"], "size mm": " x ".join(f"{s:g}" for s in b["size"]),
                   "at mm": ", ".join(f"{a:g}" for a in b["at"])} for b in part.get("blocks", [])])
        st.caption("Load path: " + " -> ".join(part.get("load_path", [])))
    for kind, path in files.items():
        if kind not in ("3D", "front", "top", "side") and Path(path).exists():
            st.download_button(f"Download {kind}", Path(path).read_bytes(), file_name=Path(path).name,
                               key=f"dl_{kind}")


WAYS = {"assembly": "Something with several parts", "part": "One single part", None: "Way in not decided yet"}
LABELS = {"purpose": "What it is for", "used_where": "Where it is used", "attaches_to": "What it attaches to"}


def show_config(project: Project) -> None:
    """The purpose as a card (G5): the object as the title, then what it is for, where and what it attaches to.
    Each value shows its status, so a guess can't pass for the user's words."""
    facts = {k: v for k, v in project.sections["config"].items() if isinstance(v, dict)}
    shown = lambda f: (f"{facts[f]['value']}  :gray[({facts[f]['status']})]" if facts.get(f, {}).get("value")
                       else ":orange[not said yet]")
    with st.container(border=True):
        st.subheader(facts.get("object", {}).get("value") or "Object not named yet")
        st.caption(WAYS.get(project.path, project.path))
        for field, label in LABELS.items():
            st.markdown(f"**{label}:** {shown(field)}")
    if st.toggle("Evidence", key="purpose_evidence"):           # where each value came from
        st.table([show_field(k, v) for k, v in facts.items()])


def progress(event) -> str | None:
    """One plain line for the live progress display, or None for events not worth showing (e.g. each field)."""
    who = lambda name: name.replace("_", " ")
    return {"ask": f"{who(event.callee)} is working...",
            "tool_call": f"orchestrator hands over to {who(event.callee).removeprefix('write ')}",
            "reject": f"code check sent {who(event.callee)}'s answer back: {event.detail[:90]}",
            "agree": f"Gemma agrees with {who(event.callee)}",
            "disagree": f"Gemma disagrees with {who(event.callee)}, it fixes its answer",
            "cut": f"{who(event.caller)} hit the length limit, trying again",
            "approve": f"{event.detail} approved",
            "approved in chat": f"approved from your words: {event.detail}"}.get(event.action)


def _dot(text: str) -> str:
    return str(text).replace('"', "'")


def tree_dot(project: Project) -> str:
    """The BOM tree as a Graphviz diagram: L0 left, its components, their pieces. Make = blue, buy = grey,
    the picked part with a green frame."""
    t = project.sections["tree"]
    lines = ['digraph { rankdir=LR; node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10];',
             f'root [label="{_dot(t["root"])}\\nL0 object", fillcolor="#ede9fe"];']
    for n in t["nodes"]:
        make = n["make_buy"] == "make"
        frame = ', penwidth=3, color="#16a34a"' if n["id"] == t.get("picked") else ""
        lines.append(f'"n_{_dot(n["id"])}" [label="{_dot(n["name"])}\\n{n["count"]}u · {n["make_buy"]} · '
                     f'{_dot(n["material_class"] if make else n["kind"])}", '
                     f'fillcolor="{"#dbeafe" if make else "#f1f5f9"}"{frame}];')
        lines.append(f'"{"n_" + _dot(n["parent"]) if n["parent"] else "root"}" -> "n_{_dot(n["id"])}";')
    return "\n".join(lines + ["}"])


def show_tree(project: Project) -> str | None:
    """The BOM tree as a diagram (or a table), and the pick of ONE part to make. Returns a picked id or None."""
    t = project.sections["tree"]
    if st.toggle("Table", key="tree_table"):
        st.dataframe([{"level": n["level"], "name": n["name"], "count": f"{n['count']}u", "make/buy": n["make_buy"],
                       "material class / kind": n["material_class"] or n["kind"], "part of": n["parent"] or t["root"]}
                      for n in t["nodes"]], hide_index=True)
    else:
        st.graphviz_chart(tree_dot(project), width="stretch")
    if project.path != "part":                   # visual guide: every part with its size and count, drawn by code
        with st.expander("Parts board", expanded=True):
            st.image(drawing.parts_board(t))
    makes = {n["id"]: n["name"] for n in t["nodes"] if n["make_buy"] == "make"}
    if project.path == "part":
        st.caption("Your part is framed in green.")
        return None
    ids, picked = list(makes), t.get("picked")
    choice = st.selectbox("Part to design (make parts only)", ids, format_func=makes.get,
                          index=ids.index(picked) if picked in ids else 0)
    if st.button("Design this part", type="primary", width="stretch",
                 disabled=st.session_state.get("busy", False)) and (
            choice != picked or project.status["tree"] != "approved"):
        return choice
    return None


def show_timeline(project: Project, section: str) -> None:
    """Every change to one section, newest first, as a sentence."""
    changes = [c for c in project.timeline if c.section == section]
    if not changes:
        st.caption("No changes yet.")
        return
    if st.toggle("Raw table", key=f"raw_timeline_{section}"):
        st.dataframe([{k: str(v) for k, v in c.model_dump().items()} for c in changes], hide_index=True)
        return
    for c in reversed(changes):
        st.markdown(f"`v{c.version}` **{c.field.replace('_', ' ')}**: {_value(c.old)} → {_value(c.new)}  \n"
                    f":gray[by {c.by.replace('_', ' ')} · {c.at[11:16]} · “{short(c.why, 120)}”]")
