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
# The rib stands at the plate's edge (y 16..20): in the middle it sat on the top wall screw (caught 2026-12-16).
rib = Block(name="rib", kind="wedge", size=[60, 60, 4], at=[8, 16, 92], legs="+x,-z")
good = Part(blocks=[wall, arm, rib], load_path=["arm", "wall plate"], reason="an L with a rib",
            places=[Place(interface="wall side", block="wall plate", face="-x"),
                    Place(interface="board side", block="arm", face="+z")])
assert check(good, feats) == [], check(good, feats)
assert box(rib) == ([8, 16, 32], [68, 20, 92])                 # legs out along x and down along z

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
# Bad legs are a form error on reading (tested below, 'the turn failed: no'), so check() never sees them.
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
# Real run 2026-12-21 (baac3509): a square top leg with a leg of the same width hanging down is an L, not a
# doubled bar: the two only share a 40 x 3 mm strip.
hanging = Part(blocks=[B("top leg", [40, 40, 3], [0, 0, 30]), B("side leg", [40, 3, 30], [0, 0, 0])],
               places=[], load_path=["side leg", "top leg"], reason="L")
assert not any("side by side" in t for t in tidy(hanging, 1.2)), tidy(hanging, 1.2)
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
assert "add a block whose face points that way" in said    # 2026-12-21: the hint no longer steers only to a flat plate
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
        assert "on two different axes" in str(error) and "run from its corner" in str(error)
assert Block.model_validate(wedge("+x,-z")).legs == "+x,-z"
assert Block.model_validate({**wedge("none"), "kind": "box"}).kind == "box"      # legs only matter on a wedge
print("ok: bad wedge legs are a normal reject, not a crash")
# The model's form offers only valid pairs (9 rejects in one run); a box's stray legs are ignored.
from core.blocks import LEG_PAIRS
assert Block.model_json_schema()["properties"]["legs"]["enum"] == LEG_PAIRS and len(LEG_PAIRS) == 25 and "+x,-x" not in LEG_PAIRS
assert Block.model_validate({**wedge("+x,-z"), "kind": "box", "legs": "no"}).legs == ""
print("ok: the form lists the 24 valid leg pairs")

# Real run 2026-12-16 (as a pair): holes on a face a column stands on are covered; on the free bottom they fit.
col = lambda face: Part.model_validate({"doubts": [], "reason": "", "load_path": ["base"],
    "blocks": [{"name": "base", "kind": "box", "size": [44, 44, 12], "at": [0, 0, 0], "axis": "z", "legs": ""},
               {"name": "column", "kind": "box", "size": [30, 44, 60], "at": [7, 0, 12], "axis": "z", "legs": ""}],
    "places": [{"interface": "mount", "block": "base", "face": face}]})
said = " ".join(check(col("+z"), pad))
assert "column covers base's +z face" in said, said
assert not any("covers" in e for e in check(col("-z"), pad))
print("ok: a mounting face under another block is caught; a free face passes")

# Review 2026-12-16 (as pairs): an arm right behind the wall holes makes them blind; beside them it doesn't.
wall = [{"name": "wall side", "role": "fixed", "kind": "screw holes", "pad": [28, 18], "holes": [(-5, 0), (5, 0)], "edge": 9,
         "hole_d": 4.5}]
plate = lambda x: Part.model_validate({"doubts": [], "reason": "", "load_path": ["arm", "plate"],
    "blocks": [{"name": "plate", "kind": "box", "size": [60, 5, 30], "at": [0, 0, 0], "axis": "z", "legs": ""},
               {"name": "arm", "kind": "box", "size": [20, 40, 30], "at": [x, 5, 0], "axis": "z", "legs": ""}],
    "places": [{"interface": "wall side", "block": "plate", "face": "-y"}]})
assert any("arm sits behind plate's holes" in e for e in check(plate(20), wall))
assert not any("behind" in e for e in check(plate(0), wall))           # the arm at x 0..20: heads at 25 and 35 are free
# A square pattern on a tube end breaks into the bore; on a solid cylinder wide enough it fits.
tube = lambda d, inner: Part.model_validate({"doubts": [], "reason": "", "load_path": ["tube"],
    "blocks": [{"name": "tube", "kind": "cylinder", "size": [d, 40, inner], "at": [0, 0, 0], "axis": "z", "legs": ""}],
    "places": [{"interface": "mount", "block": "tube", "face": "+z"}]})
four = [{"name": "mount", "role": "fixed", "kind": "screw holes", "pad": [29.6, 29.6], "edge": 6.8,
         "holes": [(-8, -8), (8, -8), (-8, 8), (8, 8)]}]
assert any("of the 20 mm bore" in e for e in check(tube(40, 20), four)), check(tube(40, 20), four)
assert any("make the cylinder at least" in e for e in check(tube(30, 0), four))
assert not any("bore" in e or "diameter" in e for e in check(tube(40, 0), four))
print("ok: screw holes blocked from behind or crowding a round face are caught")

# 2026-12-16 real run (as pairs): a rib braces only with both leg faces against blocks.
from core.blocks import Part, check as _check
_w = lambda at: Part.model_validate({"doubts": [], "reason": "", "load_path": ["wall"], "places": [], "blocks": [
    {"name": "wall", "kind": "box", "size": [5, 60, 85], "at": [0, 0, 0], "axis": "z", "legs": ""},
    {"name": "shelf", "kind": "box", "size": [60, 60, 5], "at": [5, 0, 80], "axis": "z", "legs": ""},
    {"name": "rib", "kind": "wedge", "size": [40, 40, 4], "at": at, "axis": "z", "legs": "+x,-z"}]})
assert not any(e.startswith("rib:") for e in _check(_w([5, 28, 80]), []))          # in the wall-shelf corner
loose = [e for e in _check(_w([5, 28, 40]), []) if e.startswith("rib:")]           # hangs below the shelf
assert loose and "braces nothing" in loose[0] and "corner 'at'" in loose[0], loose
# A cylinder written like a box gets told how its numbers were read, and the fix.
_c = Part.model_validate({"doubts": [], "reason": "", "load_path": ["post"], "places": [], "blocks": [
    {"name": "post", "kind": "cylinder", "size": [18, 18, 60], "at": [0, 0, 0], "axis": "z", "legs": ""}]})
assert "reads as diameter 18, length 18, inner 60" in _check(_c, [])[0] and "[18, 60, 0]" in _check(_c, [])[0]
print("ok: a rib must brace two blocks; a cylinder read as a box is explained")

# Real run 2026-12-20 (aeb82221), as a pair: 'Wall_Side' for the spec's 'wall side' is the same name, so code
# writes the spec's name and the check passes; a really different name ('ceiling side') still fails.
from core.blocks import repair
slipped = good.model_copy(update={"places": [Place(interface="Wall_Side", block="Wall-Plate", face="-x"),
                                             Place(interface="board side", block="arm", face="+z")]})
fixed, notes = repair(slipped, feats, 1.2)
assert check(fixed, feats) == [] and any("read as 'wall side'" in n for n in notes), (check(fixed, feats), notes)
wrong = good.model_copy(update={"places": [Place(interface="ceiling side", block="wall plate", face="-x"),
                                           Place(interface="board side", block="arm", face="+z")]})
assert any("no such interface" in e for e in check(repair(wrong, feats, 1.2)[0], feats))
print("ok: names that differ only in case, spaces, '_' or '-' are repaired; other names still fail")

# Connect by faces (2026-12-21, finding 40), as a pair. Must pass: an L written as "the side leg hangs from the top
# leg's -z face, flush with its -y edge" is a real L: code works out where, the camera holes fit the leg's -y face,
# and the part checks clean. Must fail: a block can't grow from a block that isn't there, nor flush along its
# own grow direction, so a leg floating apart from the plate can't be written this way.
from pydantic import ValidationError
lspec = {"interfaces": {"value": [
    {"name": "frame", "touches": "drone frame", "kind": "screw holes", "role": "fixed", "count": 4, "spacing": 30,
     "screw": "M3"},
    {"name": "camera", "touches": "camera", "kind": "screw holes", "role": "load", "count": 2, "spacing": 20,
     "screw": "M4"}]}}
lfeats, _ = features(lspec, "milling")
grown = lambda **g: {"name": "side leg", "kind": "box", "size": [0, 0, 0], "at": [0, 0, 0],
                     "grow": {"block": "Top Leg", "face": "-z", "flush": "-y", "length": 30, "thickness": 3,
                              "width": 0} | g}
ell = {"blocks": [{"name": "top leg", "kind": "box", "size": [44, 44, 3], "at": [0, 0, 30]}, grown()],
       "places": [{"interface": "frame", "block": "top leg", "face": "+z"},
                  {"interface": "camera", "block": "side leg", "face": "-y"}],
       "load_path": ["side leg", "top leg"], "reason": "an L"}
L = Part.model_validate(ell)
assert box(L.blocks[1]) == ([0, 0, 0], [44, 3, 30]), box(L.blocks[1])      # under the top leg, at its -y edge
assert check(L, lfeats, 1.0) == [], check(L, lfeats, 1.0)
assert Part.model_validate(L.model_dump()).blocks[1].size == [44, 3, 30]    # read again: the same blocks
for bad, said in ((grown(block="arm"), "not a block listed before it"), (grown(flush="+z"), "runs along the grow")):
    try:
        Part.model_validate({**ell, "blocks": [ell["blocks"][0], bad]})
        raise AssertionError(f"accepted: {bad['grow']}")
    except ValidationError as error:
        assert said in str(error), error
print("ok: a block grown out of another's face always touches it; an L is written by what touches what")

# Real run 2026-12-21 (dfb255f6, finding 41), as a pair: a dummy grow on the first block (no parent, or length 0)
# and a grow on a wedge that has its own size and at are read as 'not grown'; the part checks as written.
# A later box growing out of a block that isn't there still fails (above).
dummy = {**ell, "blocks": [{**ell["blocks"][0], "grow": {"block": "", "face": "+z", "flush": "", "length": 0,
                                                       "thickness": 0, "width": 0}}, grown()]}
assert Part.model_validate(dummy).blocks[0].grow is None and box(Part.model_validate(dummy).blocks[1])[1] == [44, 3, 30]
rooted = {**dummy, "blocks": [{**dummy["blocks"][0], "grow": {"block": "side leg", "face": "-z", "flush": "",
                                                              "length": 5, "thickness": 3, "width": 0}}, grown()]}
assert Part.model_validate(rooted).blocks[0].at == [0, 0, 30]
rib_grow = {"name": "rib", "kind": "wedge", "size": [10, 10, 3], "at": [20, 3, 30], "legs": "+y,-z",
            "grow": {"block": "top leg", "face": "-z", "flush": "", "length": 5, "thickness": 3, "width": 0}}
assert Part.model_validate({**ell, "blocks": ell["blocks"] + [rib_grow]}).blocks[2].grow is None
print("ok: the first block is the start; a dummy grow there, or on a placed wedge, is read as not grown")
