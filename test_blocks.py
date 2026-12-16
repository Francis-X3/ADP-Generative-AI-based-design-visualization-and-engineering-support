"""Self-check for the building-block format (no CadQuery). Run: python test_blocks.py"""
from core.blocks import FORM, Block, Part, Place, box, check
from core.features import features

# The shelf bracket as the AI would write it: blocks, where the interfaces sit, the load path.
spec = {"interfaces": {"value": [
    {"name": "wall side", "touches": "wall", "kind": "screw holes", "role": "fixed", "count": 2, "spacing": 60,
     "screw": "wood screw 4 x 30"},
    {"name": "board side", "touches": "wood board", "kind": "contact face", "role": "load"}]}}
feats, _ = features(spec, "3D printing")                      # holes 4.7 mm, pad 78.8 x 18.8 mm
wall = Block(name="wall plate", kind="box", size=[8, 20, 100], at=[0, 0, 0])
arm = Block(name="arm", kind="box", size=[150, 20, 8], at=[0, 0, 92])
rib = Block(name="rib", kind="wedge", size=[60, 60, 4], at=[8, 8, 92], legs="+x,-z")
good = Part(blocks=[wall, arm, rib], load_path=["arm", "wall plate"], reason="an L with a rib",
            places=[Place(interface="wall side", block="wall plate", face="-x"),
                    Place(interface="board side", block="arm", face="+z")])
assert check(good, feats) == [], check(good, feats)
assert box(rib) == ([8, 8, 32], [68, 12, 92])                 # legs out along x and down along z

# Each mistake comes back with what to change.
loose = good.model_copy(update={"blocks": [wall, arm, rib.model_copy(update={"at": [300, 0, 0]})]})
assert "rib: hangs in free air" in check(loose, feats)[0]

# Solid, not just touching: an edge or a corner isn't a joint; nor is the empty part of a wedge's box.
from core.blocks import joined
edge = Block(name="edge", kind="box", size=[10, 10, 10], at=[8, 20, 0])             # meets the wall at one edge
assert not joined(wall, edge, 1) and joined(wall, edge.model_copy(update={"at": [8, 5, 0]}), 1)
corner = Block(name="corner", kind="box", size=[5, 5, 5], at=[8, 20, 100])
assert any("corner: hangs in free air" in e for e in check(good.model_copy(update={"blocks": [wall, arm, rib, corner]}), feats))
# A box resting against the wedge's sloped side (the empty corner of its outer box) is not joined.
slope = Block(name="slope", kind="box", size=[10, 4, 10], at=[58, 8, 32])
assert not joined(rib, slope, 1)
# A ring only grazing a plate along a line is not joined; sunk 2 mm into it, it is.
ring = Block(name="ring", kind="cylinder", size=[20, 20, 0], at=[30, 0, 10], axis="y")
plate = Block(name="plate", kind="box", size=[60, 20, 5], at=[0, 0, 15])           # ring top at z = 20
assert not joined(ring, plate.model_copy(update={"at": [0, 0, 20]}), 1) and joined(ring, plate, 1)
small = good.model_copy(update={"blocks": [wall.model_copy(update={"size": [8, 20, 60]}), arm, rib]})
assert any("its holes need 78.8 x 18.8 mm" in e for e in check(small, feats))
assert any("isn't placed" in e for e in check(good.model_copy(update={"places": good.places[:1]}), feats))
assert any("must start at arm" in e for e in check(good.model_copy(update={"load_path": ["wall plate", "arm"]}), feats))
bad_rib = good.model_copy(update={"blocks": [wall, arm, rib.model_copy(update={"legs": "+x,-x"})]})
assert "two different axes" in check(bad_rib, feats)[0]
tube = {"interfaces": {"value": [{"name": "bar", "touches": "22 mm bar", "kind": "bore", "role": "fixed",
                                  "diameter": 22}]}}
clamp = Part(blocks=[Block(name="ring", kind="cylinder", size=[30, 15, 22], at=[0, 0, 0], axis="y")],
             places=[Place(interface="bar", block="ring", face="+z")], load_path=["ring"], reason="a ring")
assert any("end face of a cylinder" in e for e in check(clamp, features(tube, "3D printing")[0]))
assert "blocks" in FORM["properties"] and "load_path" in FORM["required"]
print("ok: the AI's part is checked before building: one piece, interfaces fit, load path runs fixed-to-load")

# Sensible, not only valid (2026-12-14): a doubled bar and a step are sent back; the clean L passes.
from core.blocks import tidy
B = lambda n, size, at: Block(name=n, kind="box", size=size, at=at)
clean = Part(blocks=[B("wall", [8, 20, 100], [0, 0, 0]), B("arm", [150, 20, 8], [0, 0, 92])],
             places=[], load_path=["arm", "wall"], reason="L")
assert tidy(clean, 1.2) == []
doubled = Part(blocks=[B("arm", [180, 20, 8], [0, 0, 92]), B("strip", [200, 15, 8], [20, 20, 92])],
               places=[], load_path=["strip", "arm"], reason="x")
assert "lie side by side" in tidy(doubled, 1.2)[0]
step = Part(blocks=[B("wall", [8, 20, 100], [0, 0, 0]), B("arm", [150, 20, 8], [0, 5, 92])],
            places=[], load_path=["arm", "wall"], reason="x")
assert "offset along y (0..20 vs 5..25 mm)" in tidy(step, 1.2)[0]
print("ok: doubled bars and steps are sent back, a clean L passes")

# Mass from the blocks (2026-12-16): box, half-box wedge, hollow cylinder.
from core import blocks
v = blocks.Part.model_validate({"blocks": [
    {"name": "plate", "kind": "box", "size": [10, 10, 10], "at": [0, 0, 0]},
    {"name": "rib", "kind": "wedge", "size": [10, 10, 10], "at": [10, 0, 0], "legs": "+x,+z"},
    {"name": "ring", "kind": "cylinder", "size": [20, 10, 10], "at": [0, 0, 10], "axis": "z"}],
    "places": [], "load_path": ["plate"], "reason": "x"})
assert blocks.volume(v) == round((1000 + 500 + 3.14159 / 4 * (400 - 100) * 10) / 1000, 2)
print("ok: the volume (for the mass) counts wedges as half and bores as empty")

# Real run 2026-12-16 (as a pair): a pad on a face too small names the faces that DO fit; none fitting -> bigger.
from core.blocks import Part, check
pad = [{"name": "mount", "role": "fixed", "kind": "screw holes", "pad": [43.6, 43.6]}]
one = lambda size, face: Part.model_validate({"doubts": [], "reason": "", "load_path": ["b"],
    "blocks": [{"name": "b", "kind": "box", "size": size, "at": [0, 0, 0], "axis": "z", "legs": ""}],
    "places": [{"interface": "mount", "block": "b", "face": face}]})
said = " ".join(check(one([60, 43.6, 40], "+y"), pad))
assert "its +z and -z faces fit" in said, said
assert "faces fit" not in " ".join(check(one([30, 30, 30], "+y"), pad))
assert not any("holes need" in e for e in check(one([60, 43.6, 40], "+z"), pad))
print("ok: a too-small face names the faces that fit")

# Real run 2026-12-16 'the turn failed: no' (as a pair): bad wedge legs are a form error, good ones pass.
from pydantic import ValidationError
wedge = lambda legs: {"name": "rib", "kind": "wedge", "size": [5, 5, 5], "at": [0, 0, 0], "axis": "z", "legs": legs}
for legs in ("no", "none", "+x", "+x,-x"):
    try:
        Block.model_validate(wedge(legs))
        raise AssertionError(legs)
    except ValidationError as error:
        assert "legs must name two different axes" in str(error)
assert Block.model_validate(wedge("+x,-z")).legs == "+x,-z"
assert Block.model_validate({**wedge("none"), "kind": "box"}).kind == "box"      # legs only matter on a wedge
print("ok: bad wedge legs are a normal reject, not a crash")
