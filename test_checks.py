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
assert "end mill needs at least 3 mm" in check(Shape((80, 40, 60), 4, min_inside_radius_mm=1), "milling")[0][0]
assert "removed after printing" in check(Shape((80, 40, 60), 4, needs_support=True), "3D printing")[1]["support"]
assert "flat plates only" in check(ok, "laser cutting")[0][0]                 # a 3D part: split it
plates = Shape((80, 40, 60), 3, holes_mm=[2.5], plates_mm=[3])
assert "smaller than the 3 mm plate" in check(plates, "laser cutting")[0][0]
assert check(Shape((80, 40, 60), 3, holes_mm=[4.5], plates_mm=[3]), "laser cutting") == ([], {"machine": "skyCUBE p class (3 kW Fiber Laser)"})

# Too big for every machine of the method: a problem; the size of one plate counts for laser.
assert "fits no 3D printing machine" in check(Shape((400, 400, 400), 3), "3D printing")[0][0]
assert check(Shape((1000, 20, 900), 3, holes_mm=[5], plates_mm=[3]), "laser cutting")[0] == []
assert any("no aluminium profile" in p for p in check(Shape((200, 200, 200), 3), "milling")[0])
print("ok: every method's rules checked on any shape, each problem says what to change")
