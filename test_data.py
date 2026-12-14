"""Self-check for core/data.py and the data/ CSV files. Run: python test_data.py"""
from core import data

# The CSV files are complete and consistent with each other.
assert data.validate() == [], data.validate()
assert len(data.materials()) == 27 and len(data.profiles()) == 15

# Lookup: a user's words -> FlowFactory rows; the method narrows it down; unknown -> nothing.
assert [r["process"] for r in data.find("3D print, PETG")] == ["3D printing"]
assert {r["process"] for r in data.find("aluminium")} == {"milling", "laser cutting"}
assert [r["process"] for r in data.find("milled aluminium")] == ["milling"]
assert [r["process"] for r in data.find("laser cut ABS sheet")] == ["laser cutting"]
assert data.find("wood") == [] and data.find("PLAstic toy") == []       # whole words only
assert "3D printing: PLA, PETG / ASA / ABS/ TPU" in data.options()

# Fit: any orientation counts; unknown machine size -> None (not a guess).
assert data.fits([40, 40, 30], "Bambu Lab X1C") is True
assert data.fits([30, 260, 40], "Bambu Lab X1C") is False
assert data.fits([30, 260, 40], "Bambu Lab H2D") is True
assert data.fits([10, 10, 10], "MEBAeco 335 DGA-1000") is None

# Mass from volume: 10 cm3 PETG = 12.7 g, EN AW-2007 = 28.5 g; unknown material -> None.
assert data.mass(10, "PETG") == 12.7 and data.mass(10, "Aluminium Alloy EN AW-2007") == 28.5
assert data.mass(10, "wood") is None

print(f"ok: data consistent; lookups, fit and mass work. Options: {data.options()}")

# 2026-12-14 (user): stiffness and strength for CAD/FEA, typical values the user confirms with the method.
petg = data.properties("PETG", "3D printing")
assert petg["strength_mpa"] == 17.5 and "across the print layers" in petg["evidence"]   # 35 x 0.5: worst direction
assert data.properties("PETG", "laser cutting")["strength_mpa"] == 35                  # not printed: no reduction
assert data.properties("EN AW-2007 (AlCuMgPb)", "milling")["E_mpa"] == 70000
assert data.properties("unobtainium", "milling") is None
assert all("not verified" in r["source"] or "by name" in r["source"] for r in data.reference())  # never sold as fact
print("ok: material values per method, printed parts weaker across layers, every source marked")
