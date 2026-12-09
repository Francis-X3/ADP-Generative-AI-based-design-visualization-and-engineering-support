"""Self-check for core/state.py. Run: python test_state.py"""
import tempfile

from core.state import Project

p = Project(id="demo")

# Spec is built and approved, then the BOM.
p.set("spec", "part_type", "motor mount", by="spec_specialist", why="user said 'mount for my motor'")
p.approve("spec")
p.set("bom", "screws", "4x M3x8", by="bom_specialist", why="motor has 4 M3 holes")
p.approve("bom")
assert p.status == {"spec": "approved", "bom": "approved"}

# BOM can't be approved before the spec it is built on.
q = Project(id="order")
try:
    q.approve("bom")
    raise AssertionError("bom approved before spec")
except ValueError:
    pass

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
assert p.status == {"spec": "needs_recheck", "bom": "needs_recheck"}
assert [c.new for c in p.history("spec", "part_type")] == ["motor mount", "motor mount 2306"]
assert p.version == 3

# Same value again is not a change; empty reason and unknown section are refused.
p.set("spec", "part_type", "motor mount 2306", by="x", why="same")
assert p.version == 3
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

print(f"ok: {len(p.timeline)} changes, {len(p.log)} log entries")
