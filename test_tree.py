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
p = Project(id="tree", path="assembly")
assert "not approved" in write_tree(talk, p) and not replies
assert "BOM tree: waits for the purpose" in design_status(p)

# 2. Path 1. Code refuses a piece under an unknown box, a brand instead of a kind, a 'make' box without
#    material class; the fix passes, Gemma agrees, the tree is written and the user is asked to pick.
p.set("config", "object", {"value": "quadcopter", "status": "given", "evidence": "quadcopter"}, by="t", why="t")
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

# 5. One part: no tree model call; code writes one box, picks it and approves; write_tree refuses politely.
q = Project(id="mine", path="part")
q.set("config", "object", {"value": "GoPro mount", "status": "given", "evidence": "GoPro mount"}, by="t", why="t")
q.approve("config")
agents._one_part_tree(q)
assert q.sections["tree"]["root"] == "GoPro mount" and q.sections["tree"]["picked"] == "part"
assert q.status["tree"] == "approved" and len(q.sections["tree"]["nodes"]) == 1
assert "no BOM tree" in write_tree(talk, q) and not replies
assert "material not chosen yet" in agents._picked_part(q, "part")

# 6. The diagram: the picked part framed green.
dot = tree_dot(q)
assert '"n_part"' in dot and "#16a34a" in dot

print("ok: tree checked by code (parents, kinds, classes, one part without a model), pick + hand-over, change by chat, diagram")

# 6. Shelf (2026-12-14): a wood board, printed brackets and counted screws pass the code check.
from core.tree import Tree, check
shelf = Tree.model_validate({"reason": "shelf", "nodes": [
    {"id": "board", "name": "wood board 600 x 200 x 18 mm", "count": 1, "level": 1, "parent": "",
     "make_buy": "buy", "material_class": "", "kind": "wood board"},
    {"id": "bracket", "name": "shelf bracket, printed", "count": 2, "level": 1, "parent": "",
     "make_buy": "make", "material_class": "plastic", "kind": ""},
    {"id": "wall_screw", "name": "wood screw 4 x 40", "count": 4, "level": 2, "parent": "bracket",
     "make_buy": "buy", "material_class": "", "kind": "screw"}]})
assert check(shelf) == [], check(shelf)
print("ok: a shelf tree (board with size, printed brackets, counted screws) passes")

# 7. Real run 2026-12-14: the tree specialist only got the purpose, so "two 3D printed PETG brackets" from the
#    first message was lost and it invented steel brackets. Every user message is in its task now.
seen = []
agents.audited = lambda agent, task, project, **k: seen.append(task) or (json.dumps(
    {"reason": "2 brackets x 2 screws = 4", "nodes": shelf.model_dump()["nodes"]}), [])
s = Project(id="shelf", path="assembly")
s.sections["config"] = {"object": {"value": "wall shelf", "status": "given"}}
s.status["config"] = "approved"
talk = [{"role": "user", "content": "a wood board, two 3D printed PETG brackets and the screws"},
        {"role": "assistant", "content": "Please approve."}, {"role": "user", "content": "looks right"}]
report = write_tree(talk, s)
assert "two 3D printed PETG brackets" in seen[0] and "2 brackets x 2 screws = 4" in report
print("ok: the tree specialist sees every user message; its reason reaches the orchestrator")

# 8. Decision 2026-12-14: the lab can't make wood, so a wood board must be 'buy'.
wood = Tree.model_validate({"reason": "x", "nodes": [{"id": "board", "name": "wood board 600 x 200 x 18 mm", "count": 1,
    "level": 1, "parent": "", "make_buy": "make", "material_class": "plastic", "kind": ""}]})
assert any("wood can't be made in the lab" in e for e in check(wood)), check(wood)
print("ok: a wood board must be bought")

# 9. Real run 2026-12-14 (twice): the whole object appeared again as a level-1 box under itself.
whole = Tree.model_validate({"reason": "x", "nodes": [{"id": "x", "name": "Wall shelf", "count": 1, "level": 1,
    "parent": "", "make_buy": "make", "material_class": "composite", "kind": ""}]})
assert any("is the whole object" in e for e in check(whole, "wall shelf")) and check(whole) == []
print("ok: the object itself can't be a box in its own tree")

# 10. System check 2026-12-14: the wood rule must not hit a plastic part that only mentions wood.
holder = Tree.model_validate({"reason": "x", "nodes": [{"id": "b", "name": "bracket for the wood board", "count": 2,
    "level": 1, "parent": "", "make_buy": "make", "material_class": "plastic", "kind": ""}]})
assert check(holder) == [], check(holder)
print("ok: a plastic bracket 'for the wood board' is allowed")

# 11. 2026-12-14: 2 brackets under one board share the load; the hand-over tells the spec specialist so.
from core.agents import _picked_part
sh = Project(id="share", path="assembly")
sh.sections["tree"] = {"root": "wall shelf", "nodes": shelf.model_dump()["nodes"], "picked": "bracket"}
assert "shared by 2" in _picked_part(sh, "bracket") and "shared by" not in _picked_part(sh, "board")
print("ok: the hand-over names load sharing for parts that come more than once")

# 12. 2026-12-14 (user): code writes name and count from the pick; the user's own words win.
from core.agents import _from_tree
ft = Project(id="from-tree", path="assembly")
ft.sections["tree"] = {"root": "wall shelf", "nodes": shelf.model_dump()["nodes"], "picked": "bracket"}
_from_tree(ft, "bracket")
assert ft.sections["spec"]["quantity"]["value"] == 2 and ft.sections["spec"]["part_type"]["status"] == "estimated"
ft.sections["spec"]["quantity"] = {"value": 4, "status": "given", "evidence": "make 4"}
_from_tree(ft, "bracket")
assert ft.sections["spec"]["quantity"]["value"] == 4
print("ok: name and count come from the tree pick by code, never over the user's words")

# 2026-12-16 (logs: ~30 parent rejections, a 2.5 min tree): code repairs parent slips; a right tree is untouched.
from core.tree import repair
box = lambda i, level, parent, mb="make": {"id": i, "name": i, "count": 1, "level": level, "parent": parent,
                                           "make_buy": mb, "material_class": "plastic", "kind": ""}
slips = Tree.model_validate({"reason": "x", "nodes": [box("arm", 1, "root"), box("mount", 1, "arm"),
                                                      box("motor", 2, "mount", "buy")]})
fixed, notes = repair(slips)
assert [(n.id, n.level, n.parent) for n in fixed.nodes] == [("arm", 1, ""), ("mount", 2, "arm"), ("motor", 2, "arm")], notes
assert repair(shelf) == (shelf, []) or repair(shelf)[1] == []                  # a right tree: no notes
print("ok: code repairs tree parent slips; a right tree is left alone")
