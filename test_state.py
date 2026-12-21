"""Self-check for core/state.py. Run: python test_state.py"""
import tempfile

from core.state import Project

p = Project(id="demo")
p.status.update(config="approved", tree="approved")   # the stages before the spec are done

# Spec, then the CAD, then manufacturing (2026-12-16, user: CAD before the method).
p.set("spec", "part_type", "motor mount", by="spec_specialist", why="user said 'mount for my motor'")
p.approve("spec")
p.set("cad", "model", {"size_mm": [30, 30, 5]}, by="code", why="built")
p.approve("cad")
p.set("bom", "screws", "4x M3x8", by="bom_specialist", why="motor has 4 M3 holes")
p.approve("bom")
assert p.status == {"config": "approved", "tree": "approved", "spec": "approved", "cad": "approved", "bom": "approved"}

# Manufacturing can't be approved before the CAD it is built on, the CAD not before the spec.
q = Project(id="order")
q.status.update(config="approved", tree="approved", spec="approved")
q.set("bom", "screws", "x", by="bom_specialist", why="t")
try:
    q.approve("bom")
    raise AssertionError("bom approved before cad")
except ValueError as e:
    assert "cad" in str(e)

# Nothing can be approved while a field is still 'missing', or while the section is empty.
m = Project(id="missing")
m.set("spec", "load_case", {"value": None, "status": "missing"}, by="spec_specialist", why="not said yet")
for section in ("spec", "bom"):
    try:
        m.approve(section)
        raise AssertionError(f"{section} approved while incomplete")
    except ValueError:
        pass
assert m.missing("spec") == ["load_case"]

# A specialist changes approved work: both need re-approval, history keeps the old value.
p.set("spec", "part_type", "motor mount 2306", by="bom_specialist", why="chosen motor is a 2306")
assert p.status == {"config": "approved", "tree": "approved", "spec": "needs_recheck", "cad": "needs_recheck", "bom": "needs_recheck"}
assert [c.new for c in p.timeline if c.field == "part_type"] == ["motor mount", "motor mount 2306"]
assert p.version == 4

# Same value again is not a change; empty reason and unknown section are refused.
p.set("spec", "part_type", "motor mount 2306", by="x", why="same")
assert p.version == 4
for bad in [("spec", "a", 1, "x", " "), ("wings", "a", 1, "x", "why")]:
    try:
        p.set(*bad)
        raise AssertionError(f"accepted {bad}")
    except ValueError:
        pass

# Save: shared design file and separate log file, and a round trip gives the same project.
with tempfile.TemporaryDirectory() as tmp:
    folder = p.save(tmp)
    assert '"log"' not in (folder / "design.json").read_text(encoding="utf-8")
    assert (folder / "log.jsonl").read_text(encoding="utf-8").count("\n") == len(p.log)
    assert Project.load("demo", tmp) == p

    # Two agents share one design: what one saves, the next one loads.
    spec_agent = Project.load("demo", tmp)
    spec_agent.set("spec", "load_case", "crashes", by="spec_specialist", why="default for drones")
    spec_agent.save(tmp)
    bom_agent = Project.load("demo", tmp)
    assert bom_agent.sections["spec"]["load_case"] == "crashes"

# The chain (step c): a configuration change reaches the tree, the spec and the BOM, however far.
p.set("config", "chosen", "hexacopter", by="user", why="picked in the configuration options")
assert p.status == {"config": "needs_recheck", "tree": "needs_recheck", "spec": "needs_recheck",
                    "cad": "needs_recheck", "bom": "needs_recheck"}

# Step (a), 2026-12-10: a change re-checks everything downstream, however far (target chain
# config -> bom -> spec -> process -> ...), the session's way in is stored and logged, and a session
# saved before a stage existed still opens.
from core import state
saved = dict(state.DEPENDS_ON)
state.DEPENDS_ON.update({"a": [], "b": ["a"], "c": ["b"]})
assert state.downstream("a") == ["b", "c"] and state.downstream("c") == []
state.DEPENDS_ON.clear(); state.DEPENDS_ON.update(saved)

w = Project(id="way")
w.choose_path("part", by="user", why="one GoPro mount")
w.choose_path("part", by="user", why="same again: not logged twice")
assert w.path == "part" and [e.action for e in w.log] == ["path"]
with tempfile.TemporaryDirectory() as tmp:
    folder = w.save(tmp)
    old = (folder / "design.json").read_text(encoding="utf-8").replace('"config": {},', "").replace('"config": "draft",', "")
    (folder / "design.json").write_text(old, encoding="utf-8")
    back = Project.load("way", tmp)
    assert back.path == "part" and back.sections["config"] == {} and back.status["config"] == "draft"

print(f"ok: {len(p.timeline)} changes, {len(p.log)} log entries")

# User 2026-12-16 (as a pair): a size limit nobody named is 'no limit', not something missing; others still are.
from core.state import Project as P2
nl = P2(id="no-limit")
nl.sections["spec"] = {"size_limit": {"value": None, "status": "missing"}, "made_with": {"value": None, "status": "missing"}}
assert nl.missing("spec") == ["made_with"]
print("ok: an unnamed size limit means no limit; other missing fields still block approval")
