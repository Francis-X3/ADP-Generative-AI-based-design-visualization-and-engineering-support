"""One test run: the AI user talks to the real orchestrator until a stage is approved or the turn cap is hit.

It calls orchestrator.respond() directly, the same call the app makes per message, without Streamlit.
Clicks the AI user can't make are done the way app.py does them: picking the part in the BOM tree.
Everything goes under agent_tester/runs/, never sessions/, so test runs don't show up in the app.
"""
import json
import time
from datetime import datetime
from pathlib import Path

from core import cad
from core.orchestrator import respond
from core.state import DEPENDS_ON, Project

from agent_tester import checks, fake_user

ORDER = ["config", "tree", "spec", "bom", "cad", "process", "fea"]     # the planned pipeline, in order
NAMES = {"config": "Purpose", "tree": "BOM tree", "spec": "Specification", "bom": "Methods", "cad": "CAD"}


def stages(project: Project) -> list[str]:
    """The stages this run goes through: only those built so far, no tree for a single part."""
    return [s for s in ORDER if s in DEPENDS_ON and not (s == "tree" and project.path == "part")]


def current(project: Project) -> str | None:
    return next((s for s in stages(project) if project.status[s] != "approved"), None)


def panel(project: Project, stage: str | None) -> str:
    """What the app's left panel shows the user, in one short text."""
    if stage is None:
        return "Every stage is approved."
    data = project.sections[stage]
    if not data:
        return f"{NAMES[stage]}: nothing yet."
    shown = {k: (v.get("value") if isinstance(v, dict) and "value" in v else v) for k, v in data.items()}
    todo = project.missing(stage) + (cad.blocking(data.get("model", {})) if stage == "cad" else [])
    state = f"still missing: {', '.join(todo)}" if todo else "ready to approve"
    return f"{NAMES[stage]} ({state}): {json.dumps(shown, default=str)[:1500]}"


def pick_part(project: Project, sheet: dict) -> str | None:
    """The tree is approved by a click on one part (app.py). Returns the app's click message, or None."""
    if current(project) != "tree" or not project.sections["tree"].get("nodes"):
        return None
    makes = [n for n in project.sections["tree"]["nodes"] if n.get("make_buy") == "make"]
    if not makes:
        return None
    node = next((n for n in makes if sheet.get("pick", "").lower() in n["name"].lower()), makes[0])
    project.set("tree", "picked", node["id"], by="user", why="picked in the BOM tree (tester)")
    project.approve("tree")
    return f"I picked the {node['name']} to design."


def run(sheet: dict, root: Path, until: str, max_turns: int) -> dict:
    """Talk until `until` is approved (or the last stage built so far), at most max_turns user messages."""
    project = Project(id=f"{sheet['name'].replace(' ', '_')}-{datetime.now():%H%M%S}")
    scratch = Project(id=f"{project.id}-fake-user")          # the fake user's calls, kept out of the tested log
    cad.ROOT = root                                          # CAD files go next to the run, not into sessions/
    chat, turns = [], []
    for _ in range(max_turns):
        stage = current(project)
        target = until if until in stages(project) else (stages(project) or [None])[-1]
        if project.status.get(target) == "approved":
            break
        reply = chat[-1]["content"] if chat else ""
        if not chat:
            text, made_up = sheet["opening"], []
        elif click := pick_part(project, sheet):
            text, made_up = click, []
        else:
            text = fake_user.message(sheet, chat, panel(project, stage), scratch)
            made_up = fake_user.invented(text, sheet, reply)
        start, began = len(project.log), time.time()
        try:
            answer = respond(text, chat, project, level=sheet["level"])
        except Exception as error:                          # a crash is a finding, not the end of the test
            project.record("tester", "user", "stopped", f"respond() raised: {error!r}")
            answer = f"(the assistant crashed: {error})"
        chat += [{"role": "user", "content": text}, {"role": "assistant", "content": answer}]
        turns.append({"stage": stage, "user": text, "reply": answer, "seconds": round(time.time() - began, 1),
                      "events": project.log[start:], "invented": made_up,
                      "open_approved": checks.approved_but_open(project)})
        project.save(root)
    return {"sheet": sheet, "project": project, "turns": turns, "until": until}
