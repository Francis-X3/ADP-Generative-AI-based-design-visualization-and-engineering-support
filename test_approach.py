"""Self-check for the best approach per method (CAD piece C). Run: python test_approach.py"""
from core.approach import best
from core.checks import Shape, check

# An L-bracket: legs along x and z, so the bending stress runs along x and z; the L stands on its side
# without support (y up); holes go in along z (wall leg) and x (shelf leg).
bracket = Shape((80, 40, 60), 4, holes_mm=[4.7], stress_axes={"x", "z"}, support_free_up={"y", "z"},
                hole_dirs={"x", "z"})
plan, made = best(bracket, "3D printing")
assert plan["up"] == "y" and not made.needs_support                    # lying on its side: both legs in layers
assert "along the layers" in plan["why"][0]
assert check(made, "3D printing")[0] == []                              # B runs on the part as it will be made

# Strength before support: if only a stressed axis can point up without support, accept support.
arm = Shape((100, 20, 20), 4, stress_axes={"x"}, support_free_up={"x"})
plan, made = best(arm, "3D printing")
assert plan["up"] in ("y", "z") and made.needs_support
assert "support" in check(made, "3D printing")[1] and not check(made, "3D printing")[0]   # a fact, not a problem

# Milling: smallest stock, one clamping per hole direction.
plan, _ = best(bracket, "milling", "EN AW-2007")
assert plan["steps"][0] == "saw 85 mm off the 80 x 80 mm aluminium profile" and "2 clampings" in plan["steps"][1]
assert "cut a block" in best(bracket, "milling", "Structural Steel")[0]["steps"][0]

# Laser: flat plates joined by tab and slot (no bending machine in the lab).
plates = Shape((80, 40, 60), 3, plates_mm=[3, 3, 3], plate_names=["wall plate", "shelf plate", "rib"])
plan, _ = best(plates, "laser cutting")
assert plan["steps"][0] == "cut wall plate (3 mm), shelf plate (3 mm), rib (3 mm)"
assert "no bending machine" in plan["why"][0]
assert best(Shape((80, 40, 3), 3, plates_mm=[3]), "laser cutting")[0]["steps"] == ["cut the part from one sheet"]
print("ok: best approach per method for any shape, each with its reasons")
