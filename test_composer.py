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

# First answer: the arm floats far from the wall plate -> code sends it back; then right. No Gemma (2026-12-16).
asked = {**part, "doubts": ["The board screws are 200 mm apart but the board is 200 mm deep: closer?"]}
replies += [(QWEN, json.dumps(floating)), (QWEN, json.dumps(asked))]
report = composer.write_cad("", p, mode="change")      # one model; concepts are tested below
assert "ask the user about them in plain words: The board screws are 200 mm apart" in report   # it thought first
assert "Model built" in report and replies == [], report
fix = sent[1]["messages"][-1]["content"]
assert "arm: hangs in free air" in fix                                        # the code check, in plain words
task = sent[0]["messages"][-1]["content"]
assert "needs a face of at least 78 x 18 mm" in task and "any lab method" in task and "Thickness guide" in task   # code-worked numbers
assert all(m["model"] == QWEN for m in sent) and sent[0].get("think") is False  # no Gemma; thinking ran out (2026-12-16)
assert p.sections["cad"]["model"]["part"]["load_path"] == ["arm", "wall plate"]

# A change asked by the user goes in with the current model.
replies += [(QWEN, json.dumps(part))]
composer.write_cad("make the arm 120 mm long", p)
assert "What to change: make the arm 120 mm long" in sent[2]["messages"][-1]["content"]
assert "The current model" in sent[2]["messages"][-1]["content"]

# 2026-12-16: slips code repairs itself, no retry: an arm 2.5 mm above the plate, the load path backwards.
slipped = {**part, "blocks": [part["blocks"][0], dict(part["blocks"][1], at=[0, 0, 102.5])],
           "load_path": ["wall plate", "arm"]}
calls = len(sent)
replies += [(QWEN, json.dumps(slipped))]
assert "Model built" in composer.write_cad("", p) and len(sent) == calls + 1
assert p.sections["cad"]["model"]["part"]["blocks"][1]["at"] == [0, 0, 100]
assert p.sections["cad"]["model"]["part"]["load_path"] == ["arm", "wall plate"]
assert any(e.action == "repair" and "moved arm -2.5 mm" in e.detail for e in p.log)

# Missing answers are asked before any model is called.
q = Project(id="composer-ask")
q.sections.update(spec={**spec, "interfaces": None}, bom=bom)
q.status.update(spec="approved")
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
assert "approve the spec;" in composer.write_cad("", q, said) and seen == [said[-1]["content"]]
q.status.update(spec="approved")
composer.write_cad("", q, [{"role": "user", "content": "I approved the method."}])   # a click: not sent to the spec
assert len(seen) == 1
composer.write_spec = real
# All tries fail. Real run 2026-12-16: a failed try deleted the working model. Now it stays; and the same
# answer twice stops early (2 calls, not 4).
good, calls = p.sections["cad"]["model"], len(sent)
replies += [(QWEN, json.dumps(floating))] * 4
try:
    composer.write_cad("", p)
    raise AssertionError("should fail")
except RuntimeError as error:
    assert "conflicts" not in str(error)                     # its own slip: not the user's decision
assert len(sent) == calls + 2 and p.sections["cad"]["model"] == good
replies.clear()
# With no model yet, the CAD tab shows code's own reasons, not the orchestrator's retelling (real run 2026-12-14).
e = Project(id="composer-empty")
e.sections.update(spec=spec)
e.status.update(spec="approved")
replies += [(QWEN, json.dumps(floating))] * 2
try:
    composer.write_cad("", e, mode="change")
except RuntimeError:
    pass
assert any("The last try failed: arm: hangs in free air" in m for m in e.sections["cad"]["model"]["problems"])
print("ok: the composer thinks, code repairs slips and sends real problems back, no Gemma on geometry")

# Real run 2026-12-16: the composer got only the orchestrator's vague, false summary. Now the user's own words.
said = [{"role": "user", "content": "show me a different model"}, {"role": "assistant", "content": "Sure."},
        {"role": "user", "content": "okay"}]
replies += [(QWEN, json.dumps(part))]
composer.write_cad("A new design was created and is ready for review.", p, said, mode="change")
asked = sent[-1]["messages"][-1]["content"]
assert "the user's own words, newest last: show me a different model / okay" in asked and "was created" not in asked
print("ok: a redo gets the user's own words, not the orchestrator's retelling")

# A size or strength failure is the user's decision: numbers and a choice, never "internal".
from core import orchestrator
tight = Project(id="composer-tight")
tight.sections.update(spec={**spec, "size_limit": {"value": [200, 40, 60]}})
tight.status.update(spec="approved")
replies += [(QWEN, json.dumps(part))] * 2
said = orchestrator.run_tool("write_cad", {"reason": "x", "mode": "change"}, [], tight)
assert "conflicts with the spec" in said and "over the size limit 200 x 40 x 60" in said and "internal" not in said, said
replies.clear()
print("ok: a design conflict shows the user the numbers and a choice")

# 2026-12-16 (user): three structurally different concepts; the user picks one by how it looks.
c = Project(id="composer-concepts")
c.sections.update(spec=spec)
c.status.update(config="approved", tree="approved", spec="approved")
longer = {**part, "blocks": [part["blocks"][0], dict(part["blocks"][1], size=[140, 20, 8])], "reason": "a shorter L"}
taller = {**part, "blocks": [dict(part["blocks"][0], size=[8, 20, 110]), dict(part["blocks"][1], at=[0, 0, 102])],
          "reason": "a taller L"}
calls = len(sent)
replies += [(QWEN, json.dumps(part)), (QWEN, json.dumps(longer)), (QWEN, json.dumps(taller))]
report = composer.write_cad("", c)
assert "3 concepts built" in report and "pick one by how it looks" in report and not replies
concepts = c.sections["cad"]["concepts"]
assert [k["name"] for k in concepts] == ["Concept 1", "Concept 2", "Concept 3"] and len(sent) == calls + 3
second = sent[calls + 1]["messages"][-1]["content"]
assert "concept 2 of 3: the same job made stiffer and lighter" in second and "1. an L: wall plate screwed on" in second
assert "concept 3 of 3: a different load path" in sent[calls + 2]["messages"][-1]["content"]
# Mass from the blocks (the aerospace number): 8x20x100 + 150x20x8 mm = 40 cm3 of PETG (1.27 g/cm3).
assert concepts[0]["volume_cm3"] == 40.0 and concepts[0]["mass_g"] == 50.8, concepts[0].get("mass_g")
assert "about 50.8 g" in report
assert cad.blocking(c.sections["cad"]["model"]) == ["pick one of the concepts in the left panel"]
assert "pick one in the left panel" in orchestrator.cad_status(c)
c.set("cad", "model", concepts[1], by="user", why="picked Concept 2")       # what the app's pick button does
assert "CAD: built" in orchestrator.cad_status(c) or "can't be approved" in orchestrator.cad_status(c)
# One concept fails its tries: the other two are still offered.
replies += [(QWEN, json.dumps(part)), (QWEN, json.dumps(floating)), (QWEN, json.dumps(floating)), (QWEN, json.dumps(taller))]
report = composer.write_cad("", c, mode="concepts")
assert "2 concepts built" in report and "1 more could not pass" in report and not replies
print("ok: three different concepts to pick from; a failed one doesn't stop the others")
