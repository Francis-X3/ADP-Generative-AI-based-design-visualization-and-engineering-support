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

# Review 2026-12-16 (as a pair): material and method come from the same lab row ("PLA or milled aluminium" was
# milled PLA); a material the user names within that row stays theirs.
from core import data
assert data.design_material("PLA or milled aluminium")[:2] == ("EN AW-2007", "milling")
assert data.design_material("3D printing in ASA")[:2] == ("ASA", "3D printing")
print("ok: material and method from the same row")

# 2026-12-16 (as pairs): the words that name methods, finishes and materials come from data/words.csv.
assert data.said("milled from aluminium", data.word_lists()["method"]["milling"])
assert not data.said("a 3 millimetre wall", data.word_lists()["method"]["milling"])      # was a substring match
assert data.find("powder coated in black") and all(r["process"] == "powder coating" for r in data.find("powder coated in black"))
assert data.design_material("made by powder bed fusion")[3] is False        # 'powder' alone is no coating, no method
assert data.design_material("printed")[:2] == ("PETG", "3D printing")       # default material from method_rules.csv
assert data.setting("snap_mm") == 3 and data.setting("concepts") == 3
print("ok: method, finish and material words, default materials and settings come from the CSV files")

# 2026-12-21 (as a pair): a family name ('aluminium') is the lab's alloy when the lab stocks one for the method;
# with two in stock the user decides, and the CAD keeps the family's safe low values meanwhile.
from core import data
assert data.design_material("milled aluminium")[:2] == ("EN AW-2007", "milling")
real_ref, real_mat = data.reference, data.materials
extra = {"material": "EN AW-6082", "density_g_cm3": 2.7, "E_mpa": 70000.0, "strength_mpa": 250.0,
         "across_layers": None, "source": "test", "as_of": "2026-12", "family": ""}
data.reference = lambda: real_ref() + [extra]
data.materials = lambda: real_mat() + [dict(real_mat()[0], material="Aluminium Alloy EN AW-6082")]
try:
    material, process, why, _ = data.design_material("milled aluminium")
    assert material == "Aluminium" and "EN AW-2007, EN AW-6082" in why and "until the user says which" in why, why
finally:
    data.reference, data.materials = real_ref, real_mat
print("ok: a family name becomes the lab's one alloy; with several, the user is asked")
