"""Self-check for interfaces -> features (CAD piece A). Run: python test_features.py"""
from core.features import clearance, features, pattern

# Standards and rules of thumb, each with its source.
assert clearance("M4") == (4.5, "ISO 273 clearance for M4")
assert clearance("wood screw 4 x 30")[0] == 4.5
assert clearance("glue") is None and clearance("M7") is None                 # unknown: ask, never guess
assert pattern(4, 30.5)[3] == (15.25, 15.25)                                  # a square motor/board pattern
assert pattern(2, 60) == [(-30.0, 0.0), (30.0, 0.0)]

# The same interfaces for three methods: only the method's numbers change (holes, edges, pads).
spec = {"interfaces": {"value": [
    {"name": "wall side", "touches": "wall", "kind": "screw holes", "role": "fixed", "count": 2,
     "diameter": None, "spacing": 60, "screw": "wood screw 4 x 30"},
    {"name": "tube", "touches": "22 mm handlebar", "kind": "bore", "role": "fixed", "diameter": 22},
    {"name": "board side", "touches": "wood board", "kind": "contact face", "role": "load"}]}}
printed, todo = features(spec, "3D printing")
assert todo == []
wall = printed[0]
assert wall["hole_d"] == 4.7 and wall["edge"] == 9.4 and wall["pad"] == (78.8, 18.8)   # 60 + 2 x 9.4
assert printed[1]["bore_d"] == 22.2 and printed[1]["min_wall"] == 1.2
assert "pad" not in printed[2] and printed[2]["role"] == "load"
milled, _ = features(spec, "milling")
assert milled[0]["hole_d"] == 4.5 and milled[0]["edge"] == 6.8                         # no oversize, 1.5 x hole
assert any("rule of thumb" in e or "not verified" in e for e in wall["evidence"])

# Whatever CAD can't build from is a question for the user, never a guess.
_, todo = features({"interfaces": {"value": [{"name": "base", "touches": "frame", "kind": "screw holes",
                                              "role": "fixed", "count": 4, "screw": None}]}}, "milling")
assert todo == ["base: the screw size or hole diameter", "base: the distance between the holes"]
assert "where the part touches other things" in features({}, "milling")[1][0]   # a plain question, not a field name
print("ok: interfaces become holes, bores and pads per method; anything unknown becomes a question")

# Review 2026-12-16 (as pairs): 'M2.5x6' is M2.5 (it was read as M2), 'M3x8' gets the ISO hole (it got 3.5).
from core.features import clearance
assert clearance("M2.5x6")[0] == 2.9 and clearance("M3x8")[0] == 3.4 and clearance("M4")[0] == 4.5
print("ok: metric screw names with a length are read right")
