"""Self-check for the hand-formula strength check (CAD piece D). Run: python test_strength.py
The numbers are worked out by hand in the comments, so anyone can follow them."""
from core import data
from core.schemas import design_load
from core.strength import Section, check, thickness_for

# The shelf: 4 kg of books on 2 brackets -> 2000 g each; static load factor 1.5 (the user confirms it).
spec = {"carried_mass": {"value": 2000}, "safety_factor": {"value": 1.5, "status": "accepted"}}
load = design_load(spec)["value"]
assert load == 29.4                                     # 2 kg x 9.81 x 1.5 = 29.43 N

petg = data.properties("PETG", "3D printing")           # 17.5 MPa across the layers, E 2000 MPa
leg = Section("wall leg at the bend", lever_mm=100, width_mm=30, thick_mm=5)
row = check([leg], load, petg["strength_mpa"], petg["E_mpa"])[0]
# M = 29.4 x 100 = 2940 N mm; W = 30 x 5^2 / 6 = 125 mm3; stress = 23.5 MPa > 17.5: too thin
assert row["stress_mpa"] == 23.5 and row["uses"] == 1.34 and not row["ok"]
assert row["sag_mm"] == 15.68                           # 29.4 x 100^3 / (3 x 2000 x 30 x 5^3 / 12)

# How thick it must be: t = sqrt(6 x 29.4 x 100 / (30 x 17.5)) = 5.797 -> 5.8 mm, and that passes.
t = thickness_for(load, 100, 30, petg["strength_mpa"])
assert t == 5.8 and check([Section("leg", 100, 30, t)], load, 17.5, 2000)[0]["ok"]

# Milled aluminium, same 5 mm leg: uses about a tenth of its strength.
alu = data.properties("EN AW-2007", "milling")
assert check([leg], load, alu["strength_mpa"], alu["E_mpa"])[0]["uses"] == 0.11

# Several sections: the worst comes first, so the family knows where to add material.
rows = check([Section("shelf leg", 40, 30, 5), leg], load, 17.5, 2000)
assert rows[0]["section"] == "wall leg at the bend" and rows[1]["ok"]
print("ok: bending stress, sag and needed thickness by hand formula, worst section first")

# Review 2026-12-16 (as a pair): the sag is judged in cad.design with the method's limit (method_rules.csv):
# the reviewer's 20 N at 200 mm on 20 x 6 mm PETG sags 74 mm (37 %); 20 x 20 mm sags far under 3 %.
from core import data
limit = data.rules("3D printing")["max_sag_ratio"]
floppy, stiff = (check([Section("beam", 200, 20, t)], 20, 20, 2000)[0] for t in (6, 20))
assert floppy["sag_mm"] > limit * floppy["lever_mm"] and stiff["sag_mm"] < limit * stiff["lever_mm"], (floppy, stiff)
# Twisting is now computed, not skipped: a thin 30 x 2 mm plate twisted by 10 N at 50 mm fails, 30 x 10 holds.
thin, thick = (check([Section("arm", 50, 30, t, kind="twist")], 10, 20, 2000)[0]["ok"] for t in (2, 10))
assert not thin and thick
print("ok: floppy beams are caught by the sag limit; twisting is checked")
