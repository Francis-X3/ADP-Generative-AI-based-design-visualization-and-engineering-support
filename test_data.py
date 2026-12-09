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

# Mass and cost from volume: 10 cm3 PETG = 12.7 g; the source travels with the number.
petg = data.mass_and_cost(10, "PETG")
assert petg["grams"] == 12.7 and petg["cost_eur"] == 0.32 and "not verified" in petg["source"]
assert data.mass_and_cost(10, "Aluminium Alloy EN AW-2007")["material"] == "EN AW-2007"
assert data.mass_and_cost(10, "wood") is None

print(f"ok: data consistent; lookups, fit and mass/cost work. Options: {data.options()}")
