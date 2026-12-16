"""Self-check for the BOM specialist, the write_bom tool and the pipeline rules, with fake models.
Run: python test_bom_agent.py"""
import io
import json
import urllib.request

from core.agents import write_bom
from core.orchestrator import design_status
from core.state import Project

replies = []


def fake_urlopen(request, timeout):
    model = json.loads(request.data)["model"]
    expected, content = replies.pop(0)
    assert model == expected, f"expected {expected}, got {model}"
    return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": content}}).encode())


urllib.request.urlopen = fake_urlopen
QWEN, GEMMA = "qwen3:32b", "gemma3:12b"


def given(value, **extra):
    return {"value": value, "status": "given", "evidence": "x", **extra}


spec = {"part_type": given("camera mount"), "connects_to": given("5 inch quad frame, M3"),
        "holds": given("GoPro Hero 11"), "load_case": given(["crash"]), "interfaces": given([{"name": "frame side", "touches": "frame", "kind": "screw holes", "role": "fixed", "count": 2, "diameter": 3.2, "spacing": 20, "screw": "M3"},
                                {"name": "camera side", "touches": "GoPro", "kind": "contact face", "role": "load", "count": None, "diameter": None, "spacing": None, "screw": None}]),
        "key_dimensions": given([{"name": "prong gap", "value": 3.2, "unit": "mm", "tolerance": ""}] * 2), "made_with": given("3D print, PETG"),
        "carried_mass": given(154, unit="g"), "mass_limit": given(30, unit="g"), "size_limit": given([40, 40, 30], unit="mm"), "quantity": given(2), "safety_factor": given(10)}
bom = {"part_size_mm": [38, 30, 25], "volume_cm3": 9, "volume_reason": "L-bracket, 3 mm walls",
       "methods": [
           {"process": "3D printing", "material": "PETG", "possible": True, "reason": "any shape",
            "strength": "medium", "time": "low", "rating_reason": "tough plastic, fast",
            "hardware": [{"item": "insert_m3", "quantity": 2, "purpose": "threads"},
                         {"item": "screw_m3x8", "quantity": 2, "purpose": "to frame"}]},
           {"process": "milling", "material": "aluminium", "possible": True, "reason": "prismatic",
            "strength": "high", "time": "high", "rating_reason": "strong alloy, slow",
            "hardware": [{"item": "screw_m3x8", "quantity": 2, "purpose": "to frame"}]},
           {"process": "laser cutting", "material": "ABS", "possible": False, "reason": "not flat",
            "strength": None, "time": None, "rating_reason": "", "hardware": []}],
       "recommended": "3D printing", "recommended_reason": "user asked for PETG print; light and cheap"}

p = Project(id="bom-test")
p.status.update(config="approved", tree="approved")   # the stages before the spec are done
for field, value in spec.items():
    p.set("spec", field, value, by="spec_specialist", why="test")

# 1. 2026-12-16 (user): manufacturing comes after the CAD. Not before the model is approved; no model called.
p.approve("spec")
assert "CAD is not approved" in write_bom(p) and p.sections["bom"] == {}
assert "Manufacturing: compared once the user approves the CAD" in design_status(p)

# 2. Approved CAD: specialist + Gemma; code adds the comparison; the recommendation becomes the choice.
model = {"size_mm": [38, 30, 25], "process": "any method", "part": {
    "blocks": [{"name": "base", "kind": "box", "size": [38, 30, 3], "at": [0, 0, 0]}], "reason": "a plate"}}
p.set("cad", "model", model, by="code", why="built")
p.approve("cad")
assert "Manufacturing: not compared yet" in design_status(p)
replies += [(QWEN, json.dumps(bom)), (GEMMA, "AGREE")]
report = write_bom(p)
assert not replies and "Recommended: 3D printing" in report
b = p.sections["bom"]
assert b["chosen_method"] == "3D printing" and len(b["comparison"]) == 3
assert {e.by for e in p.timeline if e.section == "bom"} == {"bom_specialist", "code"}
assert "Ask the user to compare" in design_status(p)

# 3. The user switches to milling and approves; a rebuild keeps the user's choice.
p.set("bom", "chosen_method", "milling", by="user", why="picked in the method comparison")
p.approve("bom")
replies += [(QWEN, json.dumps(bom)), (GEMMA, "AGREE")]
write_bom(p)
assert p.sections["bom"]["chosen_method"] == "milling" and p.status["bom"] == "approved"   # nothing changed

# 4. The model changes: manufacturing needs re-checking and the orchestrator is told to compare again.
p.set("cad", "model", {**model, "size_mm": [40, 30, 25]}, by="code", why="rebuilt")
assert p.status["bom"] == "needs_recheck"
p.approve("cad")
assert "model changed after the comparison" in design_status(p)

print(f"ok: manufacturing waits for the CAD, compares the methods, keeps the user's method, compares again after a model change.")
