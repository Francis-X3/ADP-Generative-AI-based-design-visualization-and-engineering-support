"""How the app shows the design's history: readable sentences instead of raw tables.
Each view has a 'Raw table' switch for the full, uncut data."""
import streamlit as st

from core import data
from core.state import Event, Project

# One colour per kind of actor, so a turn can be read at a glance.
COLORS = {"user": "blue", "app": "gray", "orchestrator": "violet", "auditor": "green", "code_check": "red",
          "spec_specialist": "orange", "bom_specialist": "orange", "image_reader": "orange", "write_spec": "orange"}

# How each action reads as a sentence: {a} = who did it, {b} = to whom.
SENTENCES = {
    "message": "{a} writes", "ask": "{a} asks {b}", "answer": "{a} answers {b}",
    "tool_call": "{a} calls the tool {b}", "tool_result": "{a} reports back to {b}",
    "reject": "{a} rejects the work of {b}", "agree": "{a} agrees with {b}", "disagree": "{a} disagrees with {b}",
    "set": "{a} changes the design", "approve": "{a} approves", "error": "{a} reports an error to {b}",
    "transcribe": "{b} heard {a}", "speak": "{b} speaks for {a}",
}


def name(actor: str) -> str:
    return f":{COLORS.get(actor, 'gray')}[**{actor.replace('_', ' ').capitalize()}**]"


def short(text: str, limit: int = 220) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + " …"


def show_field(field: str, v) -> dict:
    """One row of the Output table. Spec fields are {value, unit, status, evidence}."""
    if not isinstance(v, dict):
        return {"field": field, "value": str(v)}
    value = v.get("value")
    if isinstance(value, list):                  # a size, load cases, or key dimensions
        value = "; ".join(f"{x['name']} {x['value']:g} mm {x.get('tolerance', '')}".strip() if isinstance(x, dict)
                          else f"{x:g}" if isinstance(x, (int, float)) else str(x) for x in value)
        value = value.replace("; ", " x ") if all(isinstance(x, (int, float)) for x in v["value"]) else value
    shown = "-" if value is None else f"{value} {v.get('unit') or ''}".strip()
    return {"field": field.replace("_", " "), "value": shown, "status": v.get("status", ""),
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
            for e in turn:
                if e.caller == "auditor" and e.action == "answer":
                    continue                      # the same text is shown as agree / disagree
                sentence = SENTENCES.get(e.action, "{a} " + e.action + " {b}")
                st.markdown(f":gray[{e.at[11:19]}] " + sentence.format(a=name(e.caller), b=name(e.callee)))
                if e.detail:
                    st.caption(short(e.detail))


def show_bom(project: Project) -> str | None:
    """The method comparison, one card per method. Returns a method the user picked, or None."""
    bom = project.sections["bom"]
    chosen, picked = bom.get("chosen_method"), None
    st.caption(f"Estimated part: {' x '.join(f'{x:g}' for x in bom.get('part_size_mm', []))} mm, "
               f"{bom.get('volume_cm3', 0):g} cm³ ({bom.get('volume_reason', '')}). "
               "Mass and fit: calculated by code from data/. Strength and time: the specialist's "
               "judgement, not measured.")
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
            details = [f"Machine: {row.get('machine')}", row.get("stock") and f"Stock: {row['stock']}",
                       f"Hardware: {row.get('hardware') or 'none'}",
                       f"Why: {row['reason']}. {row['rating_reason']}"]
            st.caption("  \n".join(d for d in details if d))
            if row["method"] != chosen and st.button(f"Use {row['method']}", key=f"use_{row['method']}"):
                picked = row["method"]
    return picked


def show_config(project: Project) -> str | None:
    """The configuration: the facts asked so far, then (path 1) one card per option. Returns a type the user
    picked, or None. Pros and cons come from data/configurations.csv, so every card cites its source."""
    config = project.sections["config"]
    facts = {k: v for k, v in config.items() if isinstance(v, dict)}
    st.table([show_field(k, v) for k, v in facts.items()])
    chosen, picked, known = config.get("chosen"), None, data.configurations()
    for rank, option in enumerate(config.get("options", []), 1):
        row = known.get(option["type"], {})
        with st.container(border=True):
            st.markdown(f"**{rank}. {option['type']}** · {row.get('family', '')}"
                        + (" · :green[chosen]" if option["type"] == chosen else "")
                        + (" · :violet[recommended]" if rank == 1 else ""))
            st.markdown(f"Why: {option['reason']}")
            st.caption(f"Hover: {row.get('hover')} · cruise efficiency: {row.get('cruise')} · "
                       f"launch: {row.get('launch')}  \nPros: {row.get('pros')}  \nCons: {row.get('cons')}  \n"
                       f"Source: {row.get('source')}")
            if option["type"] != chosen and st.button(f"Use {option['type']}", key=f"cfg_{option['type']}"):
                picked = option["type"]
    return picked


def _dot(text: str) -> str:
    return str(text).replace('"', "'")


def tree_dot(project: Project) -> str:
    """The BOM tree as a Graphviz diagram: L0 left, its components, their pieces. Make = blue, buy = grey,
    the picked part with a green frame. Path 2: the drone's other components greyed, from configurations.csv."""
    t = project.sections["tree"]
    lines = ['digraph { rankdir=LR; node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10];',
             f'root [label="{_dot(t["root"])}\\nL0 configuration", fillcolor="#ede9fe"];']
    for n in t["nodes"]:
        make = n["make_buy"] == "make"
        frame = ', penwidth=3, color="#16a34a"' if n["id"] == t.get("picked") else ""
        lines.append(f'"n_{_dot(n["id"])}" [label="{_dot(n["name"])}\\n{n["count"]}u · {n["make_buy"]} · '
                     f'{_dot(n["material_class"] if make else n["kind"])}", '
                     f'fillcolor="{"#dbeafe" if make else "#f1f5f9"}"{frame}];')
        lines.append(f'"{"n_" + _dot(n["parent"]) if n["parent"] else "root"}" -> "n_{_dot(n["id"])}";')
    if project.path == "part":           # the rest of the user's drone: context only, not detailed
        drone = project.sections["config"]["drone_type"]["value"]
        for i, name in enumerate(data.configurations()[drone]["components"]):
            lines.append(f'g{i} [label="{_dot(name)}", fontcolor="#94a3b8", color="#cbd5e1", style="rounded,dashed"]; '
                         f'root -> g{i} [color="#cbd5e1"];')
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
    makes = {n["id"]: n["name"] for n in t["nodes"] if n["make_buy"] == "make"}
    if project.path == "part":
        st.caption("Your part is framed in green; the rest of your drone is shown greyed, for context.")
        return None
    ids, picked = list(makes), t.get("picked")
    choice = st.selectbox("Part to design (make parts only)", ids, format_func=makes.get,
                          index=ids.index(picked) if picked in ids else 0)
    if st.button("Design this part", type="primary", width="stretch") and (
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
