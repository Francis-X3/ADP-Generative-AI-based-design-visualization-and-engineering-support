"""Self-check: code measures the AI's part (no CadQuery). Numbers worked by hand. Run: python test_measure.py"""
from core.approach import best
from core.blocks import Block, Part, Place
from core.features import features
from core.measure import sections, shape
from core.strength import check

# The shelf bracket as blocks (z up as used): wall plate, arm on top, a rib under the arm.
spec = {"interfaces": {"value": [
    {"name": "wall side", "touches": "wall", "kind": "screw holes", "role": "fixed", "count": 2, "spacing": 60,
     "screw": "wood screw 4 x 30"},
    {"name": "board side", "touches": "wood board", "kind": "contact face", "role": "load"}]}}
feats, _ = features(spec, "3D printing")                                  # 4.7 mm holes, 60 mm apart
part = Part(blocks=[Block(name="wall plate", kind="box", size=[8, 20, 100], at=[0, 0, 0]),
                    Block(name="arm", kind="box", size=[150, 20, 8], at=[0, 0, 92]),
                    Block(name="rib", kind="wedge", size=[60, 60, 4], at=[8, 8, 92], legs="+x,-z")],
            places=[Place(interface="wall side", block="wall plate", face="-x"),
                    Place(interface="board side", block="arm", face="+z")],
            load_path=["arm", "wall plate"], reason="L with a rib")

s = shape(part, feats, "3D printing")
assert s.size_mm == (150, 20, 100) and s.min_wall_mm == 4 and s.holes_mm == [4.7]
assert s.stress_axes == {"x", "z"} and s.hole_dirs == {"x"}
assert s.support_free_up == {"x", "y", "z"}                  # on its side, on its back, or arm down: no overhang
assert best(s, "3D printing")[0]["up"] == "y"                # the one axis the load doesn't bend along
assert s.plates_mm == [8, 8, 4] and s.plate_names == ["wall plate", "arm", "rib"]

# Load point: the arm's top centre (75, 10, 100). The joint centre (4, 10, 96): lever 75 - 4 = 71 mm.
# At the screws: the wall's back centre (0, 10, 50): lever 75 mm, width 20 - one 4.7 mm hole = 15.3 mm.
cuts = {c.name: c for c in sections(part, feats)}
assert (cuts["arm where it joins wall plate"].lever_mm, cuts["arm where it joins wall plate"].width_mm,
        cuts["arm where it joins wall plate"].thick_mm) == (71, 20, 8)
assert cuts["wall plate where it joins arm"].thick_mm == 8                  # the wall bends across its 8 mm
screws = cuts["wall plate at the wall side"]
assert (screws.lever_mm, screws.width_mm, screws.thick_mm) == (75, 15.3, 8)
rows = check(list(cuts.values()), 29.4, 17.5, 2000)
assert rows[0]["section"] == "wall plate at the wall side"                  # narrowest, longest lever: worst
# 29.4 x 75 / (15.3 x 8^2 / 6) = 2205 / 163.2 = 13.5 MPa: holds in printed PETG (17.5 MPa)
assert rows[0]["stress_mpa"] == 13.5 and rows[0]["ok"]

# A tube on a post (a cylinder in the load path): round section, measured the same way.
post = Part(blocks=[Block(name="base", kind="box", size=[40, 40, 5], at=[0, 0, 0]),
                    Block(name="post", kind="cylinder", size=[12, 80, 6], at=[20, 20, 5], axis="x")],
            places=[], load_path=["post", "base"], reason="a post")
assert shape(post, [], "laser cutting").plates_mm == []                     # a cylinder isn't a flat plate
print("ok: size, walls, holes, print axes and sections with lever arms measured from the blocks")
