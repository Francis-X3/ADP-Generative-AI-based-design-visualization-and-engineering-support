"""Self-check for the part composer with fake models (no Ollama, no CadQuery). Run: python test_composer.py"""
import io
import json
import tempfile
import urllib.request
from pathlib import Path

from core import cad, composer, data
from core.state import Project

replies, sent, reviews = [], [], []


def fake_urlopen(request, timeout):
    body = json.loads(request.data)
    if body["model"] == GEMMA and (not replies or replies[0][0] != GEMMA):
        reviews.append(body)                 # the direction review agrees unless a test scripts its verdict
        return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": "AGREE"}}).encode())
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
assert any("Did not pass: arm: hangs in free air" in m for m in e.sections["cad"]["model"]["problems"])
print("ok: the composer thinks, code repairs slips and sends real problems back, no Gemma on geometry")

# Real run 2026-12-16: the composer got only the orchestrator's vague, false summary. Now the user's own words.
said = [{"role": "user", "content": "show me a different model"}, {"role": "assistant", "content": "Sure."},
        {"role": "user", "content": "okay"}]
replies += [(QWEN, json.dumps(part))]
composer.write_cad("A new design was created and is ready for review.", p, said, mode="change")
asked = sent[-1]["messages"][-1]["content"]
assert "the user's own words, newest last: show me a different model / okay" in asked and "was created" not in asked
print("ok: a redo gets the user's own words, not the orchestrator's retelling")

# A size-limit miss whose interfaces fit is the composer's: 'no shape found, the spec is fine', with what did
# not fit, never "internal" and never "raise the limit" (real run 2026-12-16: the user raised it to 2000 mm).
from core import orchestrator
tight = Project(id="composer-tight")
tight.sections.update(spec={**spec, "size_limit": {"value": [200, 40, 60]}})
tight.status.update(spec="approved")
replies += [(QWEN, json.dumps(part))] * 2
said = orchestrator.run_tool("write_cad", {"reason": "x", "mode": "change"}, [], tight)
assert "no shape was found" in said and "over the size limit 200 x 40 x 60" in said and "internal" not in said, said
assert "conflicts with the spec" not in said and "spec does not need to change" in said
replies.clear()
assert "which way it faces" in composer.COMPOSER and "opposite sides of one plate" in composer.COMPOSER
# Real run 2026-12-16 (c0321a44): the spec waits for confirmations, so its approve button is hidden: the
# message names what to confirm, never 'approve in the left panel'; a plain unapproved spec still says it.
h = Project(id="composer-hidden")
h.sections.update(spec={**spec, "safety_factor": {"value": 8, "status": "estimated", "evidence": "rule of thumb for drop"}})
said = composer.write_cad("", h)
assert "button stays hidden until the user confirms these: safety_factor" in said and "left panel" not in said, said
h.sections["spec"]["safety_factor"]["status"] = "given"
assert "approve the spec in the left panel" in composer.write_cad("", h)
print("ok: a missed size limit is 'no shape found, the spec is fine'; the composer reasons which way faces point")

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
assert c.sections["cad"]["concepts_failed"] == []                 # all three passed: no warning
assert [k["name"] for k in concepts] == ["Concept 1", "Concept 2", "Concept 3"] and len(sent) == calls + 3
second = sent[calls + 1]["messages"][-1]["content"]
assert "concept 2 of 3: the same job made lighter" in second and "1. an L: wall plate screwed on" in second
assert "No braces" in second and "Add a brace" not in second   # user 2026-12-21: no brace in the first concepts
assert "concept 3 of 3: a different load path" in sent[calls + 2]["messages"][-1]["content"]
# Mass from the blocks (the aerospace number): 8x20x100 + 150x20x8 mm = 40 cm3 of PETG (1.27 g/cm3).
assert concepts[0]["volume_cm3"] == 40.0 and concepts[0]["mass_g"] == 50.8, concepts[0].get("mass_g")
assert "about 50.8 g" in report
assert cad.blocking(c.sections["cad"]["model"]) == ["pick one of the concepts in the left panel"]
assert "pick one by how it looks" in orchestrator.cad_status(c)
# Real run 2026-12-21, as a pair: naming one concept in chat picks it, as the button does; naming two picks none.
said = [{"role": "assistant", "content": "Which concept do you like?"}, {"role": "user", "content": "i approve concept 3"}]
orchestrator.approve({"stage": "cad", "user_words": "i approve concept 3"}, said, c)
assert c.sections["cad"]["model"]["name"] == "Concept 3", c.sections["cad"]["model"].get("name")
c.set("cad", "model", {"pick": "pick one of the concepts in the left panel"}, by="code", why="test: back to picking")
said[-1]["content"] = "concept 1 or concept 2?"
assert orchestrator.approve({"stage": "cad", "user_words": "concept 1 or concept 2?"}, said, c).startswith("Not approved")
assert "pick" in c.sections["cad"]["model"]
c.set("cad", "model", concepts[1], by="user", why="picked Concept 2")       # what the app's pick button does
assert "CAD: built" in orchestrator.cad_status(c) or "can't be approved" in orchestrator.cad_status(c)
# One concept fails its tries: the other two are still offered.
replies += [(QWEN, json.dumps(part)), (QWEN, json.dumps(floating)), (QWEN, json.dumps(floating)), (QWEN, json.dumps(taller))]
report = composer.write_cad("", c, mode="concepts")
assert "2 concepts built" in report and "1 of 3 concepts found no shape" in report and not replies
# The panel is told too (real run 2026-12-16: 1 of 3 shown without a word), with what did not fit; none failed: empty.
assert len(c.sections["cad"]["concepts_failed"]) == 1 and "hangs in free air" in c.sections["cad"]["concepts_failed"][0]
assert any(e.action == "concept failed" for e in c.log)
print("ok: three different concepts to pick from; a failed one doesn't stop the others")

# 2026-12-16: the reviewer sees only the interface directions and why (code checks the geometry).
from core.composer import _directions, FACING_CHECKLIST
shown = _directions('{"places": [{"interface": "drone", "block": "plate", "face": "+y", "toward": "under the drone -> +z"}]}')
assert "plate's +y face" in shown and "under the drone -> +z" in shown and "blocks" not in shown
assert _directions("not json") == "not json" and len(FACING_CHECKLIST) == 3
print("ok: the reviewer checks each interface's direction against the spec")

# 2026-12-16 (as a pair): the reviewer reads only the directions; a disagreement goes back to the composer.
assert reviews and "Interface directions" in reviews[-1]["messages"][-1]["content"]
assert "board side: on" in reviews[-1]["messages"][-1]["content"]
calls = len(sent)
replies += [(QWEN, json.dumps(part)), (GEMMA, "DISAGREE: the board rests on top, but the board side faces -x"),
            (QWEN, json.dumps(part))]
composer.write_cad("", p, mode="change")
assert "An auditor disagreed:\nDISAGREE: the board rests on top" in sent[calls + 2]["messages"][-1]["content"]
assert not replies
# Real run 2026-12-21 (baac3509), the pair's other half: still objecting after its last round, nothing is built
# and the objection is what the user hears (it was built as "No problems").
good = p.sections["cad"]["model"]
flat = "DISAGREE: the user asked for an L, this is a flat plate"
replies += [(QWEN, json.dumps(part)), (GEMMA, flat), (QWEN, json.dumps(part)), (GEMMA, flat),
            (QWEN, json.dumps(part)), (GEMMA, flat)]
try:
    composer.write_cad("", p, mode="change")
    raise AssertionError("should fail")
except RuntimeError as error:
    assert "the reviewer still objects" in str(error) and "flat plate" in str(error), error
assert not replies and p.sections["cad"]["model"] == good          # the working model stays
print("ok: a wrong direction goes back to the composer with the reviewer's reason; still wrong, nothing is built")

# Real run 2026-12-20 (as a pair): every concept failed and only the last, worst try was reported (656 g), not the
# 1.4 g near miss. Now each concept's closest try (fewest problems), closest first: concept 1's first try had one
# problem, its later tries more, so that first try is what the user hears about.
closest = Project(id="composer-closest")
closest.sections.update(spec={**spec, "size_limit": {"value": [200, 40, 60]}})
closest.status.update(spec="approved")
far = {**floating, "blocks": floating["blocks"] + [dict(part["blocks"][0], name="extra", at=[100, 0, 0])]}
P, F, L = (QWEN, json.dumps(part)), (QWEN, json.dumps(far)), (QWEN, json.dumps(floating))
replies += [P, F, F, F, L, L, L, F, F]
try:
    composer.write_cad("", closest, mode="concepts")
    raise AssertionError("should fail")
except RuntimeError as error:
    said = str(error)
assert not replies and said.index("concept 1's closest try: 150 x 20 x 100 mm is over the size limit") < \
    said.index("concept 2's closest try"), said
assert "extra" not in said.split("concept 2")[0]                    # concept 1's far tries are not reported
print("ok: when no concept passes, each one's closest try is reported, closest first")

# Real run 2026-12-20 (aeb82221), as pairs: (a) after every concept failed, the user's own description reaches the
# composer (there was no model, so it was dropped); (b) the failure asks about placement only when a problem names
# an interface, and never asks for a description the user just gave.
from core.composer import _next_ask
feats_ = [{"name": "wall side"}, {"name": "board side"}]
asking = Project(id="composer-ask")
assert "do not ask them where" in _next_ask(["about 61.4 g from the blocks, over the 60 g mass limit"], feats_, asking)
assert "describe the shape" in _next_ask(["interface 'wall side' isn't placed on any block"], feats_, asking)
assert "do not ask again" in _next_ask(["wall side: its holes need 40 x 40 mm"], feats_, asking)   # asked once
again = Project(id="composer-again")
again.sections.update(spec=spec, cad={"model": {"problems": ["Did not pass: concept 1's closest try: x"]}})
again.status.update(spec="approved")
replies += [(QWEN, json.dumps(part))] * 3
composer.write_cad("user described the plate", again,
                   [{"role": "user", "content": "One flat plate, 60 x 60 x 4 mm, no ribs."}], mode="concepts")
asked = sent[-1]["messages"][-1]["content"]
assert "One flat plate, 60 x 60 x 4 mm, no ribs." in asked and "A shape the user describes" in asked
replies.clear()
print("ok: a described shape reaches the composer after failed tries; placement is asked only when it failed")

# Real runs 2026-12-20/21 (as a pair): a brace that braces nothing no longer sinks a concept: code drops it when
# the part passes without it. A loose brace next to another problem still goes back to the composer.
from core import blocks, cad
from core.composer import _unbraced
loose = {**part, "blocks": part["blocks"] + [{"name": "brace", "kind": "wedge", "size": [30, 30, 4],
                                             "at": [300, 0, 0], "axis": "z", "legs": "+x,+z"}]}
lp = blocks.Part.model_validate(loose)
said = cad.design(spec, {}, loose)["problems"]
assert said and all(s.startswith("brace:") for s in said), said
assert not cad.design(spec, {}, _unbraced(lp, said).model_dump())["problems"]
assert _unbraced(lp, said + ["arm: hangs in free air"]) is None
print("ok: a brace that braces nothing is dropped when the part passes without it")
