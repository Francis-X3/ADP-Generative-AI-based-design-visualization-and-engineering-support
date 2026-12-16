"""The tester's checks. All code, no model: each one comes from a bug seen in a real run.

Every finding is (level, text): FAIL = the agent did something wrong, WARN = worth a look (code caught it,
or a limit was hit), TESTER = the fake user broke its rules (not the agent's fault), SKIP = stage not built.
"""
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from core import cad
from core.orchestrator import CLAIM
from core.schemas import to_confirm
from core.state import DEPENDS_ON, Project

TOOK = re.compile(r"\[(\d+(?:\.\d+)?) s, (\d+) tokens\]")      # what core/llm.py writes after every call
TOLERANCE = 0.05                                               # numbers may differ 5% from the sheet


# ------------------------------------------------------------------ after every turn (called by the runner)
def approved_but_open(project: Project) -> list[str]:
    """Approved stages that still have something open: approval must never skip a missing value."""
    found = []
    for stage, status in project.status.items():
        if status != "approved" or stage == "tree":
            continue
        open_ = project.missing(stage)
        if stage == "spec":
            open_ += list(to_confirm(project.sections["spec"]))
        if stage == "cad":
            open_ += cad.blocking(project.sections["cad"].get("model", {}))
        if open_:
            found.append(f"{stage}: {', '.join(open_)}")
    return found


# ------------------------------------------------------------------ the run's behaviour (from the log)
def behaviour(run: dict) -> list[tuple[str, str]]:
    found = []
    for i, t in enumerate(run["turns"], 1):
        acts = [e.action for e in t["events"]]
        if CLAIM.search(t["reply"]) and "tool_call" not in acts:
            found.append(("FAIL", f"turn {i}: says it changed or built something, but no tool was called"))
        if "(From the code: no CAD model is built yet.)" in t["reply"]:
            found.append(("WARN", f"turn {i}: claimed a CAD model; the code's note corrected it"))
        for e in t["events"]:
            if e.action in ("error", "stopped"):
                found.append(("FAIL", f"turn {i}: {e.action}: {e.detail[:200]}"))
        if n := acts.count("cut"):
            found.append(("WARN", f"turn {i}: {n} answer(s) cut at the token limit"))
        if "nudge" in acts:
            found.append(("WARN", f"turn {i}: the code had to nudge the orchestrator"))
        for stage in t["open_approved"]:
            found.append(("FAIL", f"turn {i}: approved with something open: {stage}"))
        if t["invented"]:
            found.append(("TESTER", f"turn {i}: fake user sent numbers not on its sheet: {t['invented']}"))
    found += repeated_questions(run)
    return found


def repeated_questions(run: dict, times: int = 3) -> list[tuple[str, str]]:
    """The same question asked `times` times or more: the loop real runs showed (e.g. 'bigger' x3)."""
    asked = [q.strip().lower() for t in run["turns"] for q in re.findall(r"[^.!?\n]*\?", t["reply"])]
    found, seen = [], []
    for q in asked:
        if len(q) < 15 or any(SequenceMatcher(None, q, s).ratio() > 0.85 for s in seen):
            continue
        if sum(SequenceMatcher(None, q, other).ratio() > 0.85 for other in asked) >= times:
            seen.append(q)
            found.append(("FAIL", f"asked {times}+ times: {q[:120]!r}"))
    return found


# ------------------------------------------------------------------ speed (from the log lines)
def speed(run: dict) -> dict[str, dict]:
    """Per agent: calls, seconds, tokens. One model call = one 'ask' event plus what it returned."""
    per, agent = {}, None
    for t in run["turns"]:
        for e in t["events"]:
            if e.action == "ask":
                agent = e.callee
                per.setdefault(agent, {"calls": 0, "seconds": 0.0, "tokens": 0})["calls"] += 1
            elif agent and (m := TOOK.search(e.detail)):
                per[agent]["seconds"] += float(m[1])
                per[agent]["tokens"] += int(m[2])
                agent = None                                # count each call once (answer + tool_call both say it)
    return per


# ------------------------------------------------------------------ results vs the answer sheet
def _same(expected, value) -> bool:
    if isinstance(expected, (int, float)) and isinstance(value, (int, float)):
        return abs(value - expected) <= TOLERANCE * abs(expected)
    if isinstance(expected, list) and isinstance(value, list) and len(expected) == len(value):
        return all(_same(e, v) for e, v in zip(sorted(expected), sorted(value)))
    return str(expected).lower() in json.dumps(value, default=str).lower()


def results(run: dict) -> list[tuple[str, str]]:
    project, found = run["project"], []
    for section, expected in run["sheet"].get("expect", {}).items():
        if not project.sections.get(section):
            found.append(("SKIP", f"{section}: not reached in this run"))
            continue
        for name, want in expected.items():
            got = project.sections[section].get(name)
            got = got.get("value") if isinstance(got, dict) else got
            ok = got is not None and _same(want, got)
            found.append(("PASS" if ok else "FAIL", f"{section}.{name}: expected {want}, got {got}"))
    return found + cad_result(run) + [("SKIP", f"{s}: stage not built yet")
                                      for s in ("process", "fea") if s not in DEPENDS_ON]


def cad_result(run: dict) -> list[tuple[str, str]]:
    """A model exists as files (cad.export refuses anything but ONE solid) and fits the size limit."""
    project = run["project"]
    if "cad" not in DEPENDS_ON or run["until"] in ("config", "tree", "spec", "bom"):
        return []
    model = project.sections["cad"].get("model") or {}
    files = model.get("files") or {}
    if not files:
        return [("FAIL", "cad: no model files were made")]
    found = [("PASS" if all(Path(p).exists() for p in files.values()) else "FAIL",
              f"cad: files {', '.join(files)} exist (one solid, else export refuses)")]
    if model.get("problems"):
        found.append(("FAIL", f"cad: open problems: {'; '.join(model['problems'])}"))
    limit = (project.sections["spec"].get("size_limit") or {}).get("value")
    if limit and model.get("size_mm"):
        fits = all(s <= l + 0.05 for s, l in zip(sorted(model["size_mm"]), sorted(limit)))
        found.append(("PASS" if fits else "FAIL", f"cad: {model['size_mm']} mm within size limit {limit}"))
    return found


def reached(run: dict) -> tuple[str, str]:
    """Did the run get through the stages asked for?"""
    from agent_tester.runner import current, stages
    project = run["project"]
    target = run["until"] if run["until"] in stages(project) else stages(project)[-1]
    if project.status.get(target) == "approved":
        return "PASS", f"reached and approved {target} in {len(run['turns'])} turns"
    return "FAIL", f"did not approve {target} in {len(run['turns'])} turns (stuck at {current(project)})"
