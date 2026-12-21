"""Self-check for the method rules on any model (CAD piece B). Run: python test_checks.py"""
from core.checks import Shape, check

# A small bracket that every method could make, if shaped for it.
ok = Shape(size_mm=(80, 40, 60), min_wall_mm=4, holes_mm=[4.7], min_inside_radius_mm=4)
problems, facts = check(ok, "3D printing")
assert problems == [] and facts["machine"] == "Bambu Lab X1C"
problems, facts = check(ok, "milling", "EN AW-2007")
assert problems == [] and facts["stock"] == "80 x 80 mm profile, 85 mm long"   # 40 x 60 section: nothing smaller in stock

# Each method's own rule, with what to change.
assert "under 1.2 mm" in check(Shape((80, 40, 60), 0.8), "3D printing")[0][0]
# The inside-radius check was removed (review 2026-12-16: the radius was set to the rule itself, it could never
# fail); the CAD build rounds inside corners and reports a corner it can't round.
assert not any("end mill" in p for p in check(Shape((80, 40, 60), 4, min_inside_radius_mm=1), "milling")[0])
# Any aluminium is milled from the lab's EN AW-2007 stock (review: plain 'Aluminium' skipped the stock check).
assert any("no aluminium profile" in p for p in check(Shape((300, 200, 120), 3), "milling", "Aluminium")[0])
assert not any("profile" in p for p in check(Shape((300, 200, 120), 3), "milling", "Structural Steel")[0])
assert "removed after printing" in check(Shape((80, 40, 60), 4, needs_support=True), "3D printing")[1]["support"]
assert "flat plates only" in check(ok, "laser cutting")[0][0]                 # a 3D part: split it
plates = Shape((80, 40, 60), 3, holes_mm=[2.5], plates_mm=[3])
assert "smaller than the 3 mm plate" in check(plates, "laser cutting")[0][0]
assert check(Shape((80, 40, 60), 3, holes_mm=[4.5], plates_mm=[3]), "laser cutting") == ([], {"machine": "skyCUBE p class (3 kW Fiber Laser)"})

# Too big for every machine of the method (user 2026-12-16, as a pair): no problem, but cut into parts, and
# the methods that make it in one piece are named; a part that fits gets no split line.
problems, facts = check(Shape((400, 400, 400), 3), "3D printing")
assert problems == [] and "cut into 8 parts" in facts["split"] and "in one piece by milling" in facts["split"], facts
assert "split" not in check(Shape((80, 40, 60), 3), "3D printing")[1]
assert check(Shape((1000, 20, 900), 3, holes_mm=[5], plates_mm=[3]), "laser cutting")[0] == []
assert any("no aluminium profile" in p for p in check(Shape((200, 200, 200), 3), "milling")[0])
print("ok: every method's rules checked on any shape, each problem says what to change")

# Real run 2026-12-20 (aeb82221), as a pair: the stock reject names the closest profile and the size that fits;
# a part within that size finds stock.
said = next(p for p in check(Shape((90, 90, 4), 4), "milling", "Aluminium")[0] if "no aluminium profile" in p)
width = float(said.split("within ")[1].split(" mm")[0])
assert "4 x 90 mm across" in said and not any("no aluminium profile" in p
                                              for p in check(Shape((width, 90, 4), 4), "milling", "Aluminium")[0])
print("ok: no stock names the widest profile and the size that fits:", said.split(": ", 1)[1][:70])

# 2026-12-21 (as pairs), the lab's tools and machine notes: an inside corner under the smallest end mill's radius
# (Ø2 -> 1 mm) and a hole under the smallest tool (Ø2) fail milling; 1 mm radius and a Ø2.5 hole pass. The mills
# can't work wood or fiber-reinforced material; aluminium passes.
from core.checks import Shape, check
tight = Shape(size_mm=(40, 30, 10), min_wall_mm=5, holes_mm=[1.5], min_inside_radius_mm=0.5)
fine = Shape(size_mm=(40, 30, 10), min_wall_mm=5, holes_mm=[2.5], min_inside_radius_mm=1)
said = " ".join(check(tight, "milling", "EN AW-2007")[0])
assert "inside corner radius 0.5 mm" in said and "hole 1.5 mm is smaller than the lab's smallest" in said, said
assert not [p for p in check(fine, "milling", "EN AW-2007")[0] if "smallest" in p]
assert any("can't work wood" in p for p in check(fine, "milling", "Beech wood")[0])
assert not any("can't work" in p for p in check(fine, "milling", "EN AW-2007")[0])
print("ok: milling checks the lab's smallest tools and the materials its machines can't work")

# 2026-12-21 (as pairs): a ±0.05 mm tolerance is too tight for the laser (0.1 mm) and fine for the mills (0.01 mm);
# a fit like H7 is named for the lab, not read as 7 mm; no tolerance says nothing.
from core.bom import tolerance
tol = lambda t: {"key_dimensions": {"value": [{"name": "bore", "value": 10, "tolerance": t}]}}
assert "too tight for laser cutting (holds about 0.1 mm)" in tolerance(tol("±0.05"), "laser cutting")
assert "milling holds about 0.01 mm: fine" in tolerance(tol("±0.05"), "milling")
assert tolerance(tol("H7"), "laser cutting") == "fits bore H7: check against ISO 286 with the lab"
assert "not in the machine sheet: ask" in tolerance(tol("+0.1/-0"), "3D printing") and tolerance({}, "milling") == ""
print("ok: tolerances are compared with each method's machine precision")
