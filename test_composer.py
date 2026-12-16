"""Self-check for the part composer with fake models (no Ollama, no CadQuery). Run: python test_composer.py"""
import io
import json
import tempfile
import urllib.request
from pathlib import Path

from core import cad, composer, data
from core.state import Project

replies, sent = [], []


def fake_urlopen(request, timeout):
    body = json.loads(request.data)
    sent.append(body)
    expected, content = replies.pop(0)
    assert body["model"] == expected, f"expected {expected}, got {body['model']}"
    return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": content}}).encode())


urllib.request.urlopen = fake_urlopen
QWEN, GEMMA = "qwen3:32b", "gemma3:12b"
cad.ROOT = Path(tempfile.mkdtemp())

spec = {"part_type": {"value": "shelf bracket"}, "holds": {"value": "wood board"},
        "interfaces": {"value": [
            {"name": "wall side", "touches": "wall", "kind": "screw holes", "role": "fixed", "count": 2,
             "spacing": 60, "screw": "wood screw 4 x 30"},
            {"name": "board side", "touches": "wood board", "kind": "contact face", "role": "load"}]},
        "size_limit": {"value": [200, 40, 150]}, "design_load": {"value": 14.7}}   # margin 2 (2026-12-16): half the old 29.4 N
bom = {"chosen_method": "3D printing", "comparison": [{"method": "3D printing", "material": "PETG",
                                                        "values": data.properties("PETG", "3D printing")}]}
p = Project(id="composer-test")
p.sections.update(spec=spec, bom=bom)
p.status.update(config="approved", tree="approved", spec="approved", bom="approved")

part = {"blocks": [{"name": "wall plate", "kind": "box", "size": [8, 20, 100], "at": [0, 0, 0], "axis": "z", "legs": ""},
                   {"name": "arm", "kind": "box", "size": [150, 20, 8], "at": [0, 0, 92], "axis": "z", "legs": ""}],
        "places": [{"interface": "wall side", "block": "wall plate", "face": "-x"},
                   {"interface": "board side", "block": "arm", "face": "+z"}],
        "load_path": ["arm", "wall plate"], "reason": "an L: wall plate screwed on, the arm holds the board"}
floating = {**part, "blocks": [part["blocks"][0], dict(part["blocks"][1], at=[20, 0, 120])]}

# First answer: the arm floats above the wall plate -> code sends it back; then right; Gemma agrees.
asked = {**part, "doubts": ["The board screws are 200 mm apart but the board is 200 mm deep: closer?"]}
replies += [(QWEN, json.dumps(floating)), (QWEN, json.dumps(asked)), (GEMMA, "AGREE")]
report = composer.write_cad("", p)
assert "ask the user about them in plain words: The board screws are 200 mm apart" in report   # it thought first
assert "Model built" in report and replies == [], report
fix = sent[1]["messages"][-1]["content"]
assert "arm: hangs in free air" in fix                                        # the code check, in plain words
task = sent[0]["messages"][-1]["content"]
assert "needs a face of at least 78.8 x 18.8 mm" in task and "Thickness guide" in task   # code-worked numbers
assert "Measured by code: 150 x 20 x 100 mm" in sent[2]["messages"][-1]["content"]      # Gemma sees the measures
assert p.sections["cad"]["model"]["part"]["load_path"] == ["arm", "wall plate"]

# A change asked by the user goes in with the current model.
replies += [(QWEN, json.dumps(part)), (GEMMA, "AGREE")]
composer.write_cad("make the arm 120 mm long", p)
assert "What to change: make the arm 120 mm long" in sent[3]["messages"][-1]["content"]
assert "The current model" in sent[3]["messages"][-1]["content"]

# Missing answers are asked before any model is called.
q = Project(id="composer-ask")
q.sections.update(spec={**spec, "interfaces": None}, bom=bom)
q.status.update(bom="approved")
calls = len(sent)
assert "ask the user" in composer.write_cad("", q) and len(sent) == calls
# Real run 2026-12-14: after a CAD question, the user's answer ("220 x 40 x 400") is a spec value: code sends
# it to the spec specialist (faked here), and a changed spec goes back to the user before any model is built.
seen = []
def fake_spec(conversation, project, level):
    seen.append(conversation[-1]["content"])
    project.status["spec"] = "needs_recheck"
    return "Spec written."
composer.write_spec, real = fake_spec, composer.write_spec
q.status.update(spec="approved")
q.sections["cad"]["model"] = {"missing": ["board side: ..."]}
said = [{"role": "user", "content": "size limit 220 x 40 x 400"}]
assert "approve the spec, then the method" in composer.write_cad("", q, said) and seen == [said[-1]["content"]]
q.status.update(spec="approved")
composer.write_cad("", q, [{"role": "user", "content": "I approved the method."}])   # a click: not sent to the spec
assert len(seen) == 1
composer.write_spec = real
# All tries fail: the CAD tab shows code's own reasons, not the orchestrator's retelling (real run 2026-12-14).
replies += [(QWEN, json.dumps(floating))] * 4
try:
    composer.write_cad("", p)
    raise AssertionError("should fail")
except RuntimeError:
    pass
replies.clear()
assert any("The last try failed: arm: hangs in free air" in m for m in p.sections["cad"]["model"]["problems"])
print("ok: the composer writes blocks, code sends problems back, Gemma reviews the measured part")
