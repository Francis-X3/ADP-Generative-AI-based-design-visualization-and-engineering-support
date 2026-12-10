"""Self-check for the BOM tree (step c), with fake models. Run: python test_tree.py"""
import io
import json
import urllib.request

from core import agents
from core.agents import write_tree
from core.orchestrator import design_status
from core.state import Project
from views import tree_dot

replies, sent = [], []          # canned answers in call order; what was sent to the models


def fake_urlopen(request, timeout):
    body = json.loads(request.data)
    sent.append(body)
    expected, content = replies.pop(0)
    assert body["model"] == expected, f"expected a call to {expected}, got {body['model']}"
    return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": content}}).encode())


urllib.request.urlopen = fake_urlopen
QWEN, GEMMA = "qwen3:32b", "gemma3:12b"


def box(id, name, count, make_buy, cls="", kind="", level=1, parent=""):
    return {"id": id, "name": name, "count": count, "level": level, "parent": parent, "make_buy": make_buy,
            "material_class": cls, "kind": kind}


def answer(nodes, why="from the quadcopter's typical components") -> str:
    return json.dumps({"nodes": nodes, "reason": why})


quad = [box("frame", "frame plate", 1, "make", "composite"), box("arm", "arm", 4, "make", "plastic"),
        box("arm_insert", "M3 heat-set insert", 8, "buy", kind="insert", level=2, parent="arm"),
        box("motor", "2207 motor", 4, "buy", kind="motor"), box("battery", "4S 1500 mAh LiPo", 1, "buy", kind="battery")]
talk = [{"role": "user", "content": "build me the tree"}]

# 1. No tree before the configuration is approved: no model is called.
p = Project(id="tree", path="drone")
assert "not approved" in write_tree(talk, p) and not replies
assert "BOM tree: waits for the configuration" in design_status(p)

# 2. Path 1. Code refuses a piece under an unknown box, a brand instead of a kind, a 'make' box without
#    material class; the fix passes, Gemma agrees, the tree is written and the user is asked to pick.
p.set("config", "chosen", "quadcopter", by="user", why="picked")
p.approve("config")
assert "BOM tree: not built yet" in design_status(p)
bad = quad[:2] + [box("x", "insert", 8, "buy", kind="insert", level=2, parent="wing"),
                  box("m", "T-Motor", 4, "buy", kind="T-Motor"), box("mount", "GoPro mount", 1, "make")]
replies += [(QWEN, answer(bad)), (QWEN, answer(quad)), (GEMMA, "AGREE")]
report = write_tree(talk, p)
assert not replies and "5 boxes, 2 to make" in report and "pick ONE part" in report, report
reject = next(e.detail for e in p.log if e.action == "reject")
assert "parent 'wing' is not a level-1 box" in reject and "'T-Motor' is not in the bought-parts list" in reject
assert "mount: a 'make' box needs material_class" in reject
assert p.sections["tree"]["root"] == "quadcopter" and "Ask the user to pick" in design_status(p)
assert "Spec: waits for a part picked" in design_status(p)

# 3. The user picks the arm: the tree is approved; the spec specialist gets the hand-over, Gemma checks it.
p.set("tree", "picked", "arm", by="user", why="picked in the BOM tree")
p.approve("tree")
assert "Picked part: arm" in design_status(p)
handover = agents._picked_part(p, "arm")
assert "4 x arm (make, plastic)" in handover and "Its own pieces: 8 x M3 heat-set insert" in handover
assert "It sits on: quadcopter" in handover and "2207 motor" in handover
spec = json.dumps({n: {"status": "missing"} for n in agents.Spec.model_fields})
replies += [(QWEN, spec), (GEMMA, "AGREE")]
agents.write_spec([{"role": "user", "content": "go on"}], p)
assert "Part picked from the BOM tree: 4 x arm" in sent[-2]["messages"][-1]["content"]
assert "Values taken from the BOM tree fit the picked part" in sent[-1]["messages"][0]["content"]

# 4. A change by chat that removes the picked part: code clears the pick, the user picks again.
replies += [(QWEN, answer([quad[0], quad[3], quad[4]], "user asked for a unibody frame")), (GEMMA, "AGREE")]
report = write_tree(talk + [{"role": "user", "content": "make it a unibody frame without separate arms"}], p)
assert "gone: ask them to pick again" in report and p.sections["tree"]["picked"] is None
assert p.status["tree"] == "needs_recheck" and p.status["spec"] == "draft"   # a draft stays a draft

# 5. Path 2: only the user's part (exactly one level-1 'make' box); code picks it and approves the tree.
q = Project(id="mine", path="part")
for name, value in {"drone_type": "quadcopter", "drone_size": "5 inch", "part": "GoPro mount"}.items():
    q.set("config", name, {"value": value, "status": "given", "evidence": value}, by="t", why="t")
q.approve("config")
mount = [box("mount", "GoPro mount", 1, "make", "plastic"),
         box("bolt", "GoPro thumb screw M5", 1, "buy", kind="screw", level=2, parent="mount")]
replies += [(QWEN, answer(quad)), (QWEN, answer(mount, "the user's GoPro mount")), (GEMMA, "AGREE")]
report = write_tree([{"role": "user", "content": "a GoPro mount for my 5 inch quad"}], q)
assert "exactly one level-1 box" in next(e.detail for e in q.log if e.action == "reject")
assert q.sections["tree"]["root"] == "5 inch quadcopter" and q.sections["tree"]["picked"] == "mount"
assert q.status["tree"] == "approved" and "call write_spec" in report, report

# 6. The diagram: the picked part framed green; path 2 shows the rest of the drone greyed.
dot = tree_dot(q)
assert '"n_mount"' in dot and "#16a34a" in dot and '"n_mount" -> "n_bolt"' in dot and "4 arms" in dot

print("ok: tree checked by code (parents, kinds, classes, path 2 shape), pick + hand-over, change by chat, diagram")
