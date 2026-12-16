"""Self-check for core/bom.py: the BOM form, its code checks and the comparison. Run: python test_bom.py"""
import json

from core.bom import FORM, Bom, check, compare, stock_profile
from core.schemas import parse

# The approved spec, as it is stored in the design.
spec = {"size_limit": {"value": [40, 40, 30], "unit": "mm", "status": "given"},
        "quantity": {"value": 2, "status": "given"}}

good = {
    "part_size_mm": [38, 30, 25], "volume_cm3": 9, "volume_reason": "L-bracket, 3 mm walls",
    "methods": [
        {"process": "3D printing", "material": "PETG", "possible": True, "reason": "any shape prints",
         "strength": "medium", "time": "low", "rating_reason": "PETG is tough; prints in about 1 h",
         "hardware": [{"item": "insert_m3", "quantity": 2, "purpose": "threads in the plastic"},
                      {"item": "screw_m3x8", "quantity": 2, "purpose": "mount to frame"}]},
        {"process": "milling", "material": "aluminium", "possible": True, "reason": "simple prismatic shape",
         "strength": "high", "time": "high", "rating_reason": "alloy is strongest; two setups take long",
         "hardware": [{"item": "screw_m3x8", "quantity": 2, "purpose": "into tapped holes"}]},
        {"process": "laser cutting", "material": "ABS", "possible": False, "reason": "the part is 3D, not flat",
         "strength": None, "time": None, "rating_reason": "", "hardware": []},
    ],
    "recommended": "3D printing", "recommended_reason": "light, cheap, fast, strong enough",
}

# 1. A good BOM passes; the form Ollama gets requires every key.
bom, errors = parse(json.dumps(good), Bom)
assert bom and not errors and check(bom, spec) == [], (errors, check(bom, spec))
assert set(FORM["required"]) == set(Bom.model_fields)

# 2. Code calculates the comparison from data/ (never the model).
rows = {r["method"]: r for r in compare(bom, spec)}
printed, milled, laser = rows["3D printing"], rows["milling"], rows["laser cutting"]
assert printed["machine"] == "Bambu Lab X1C" and printed["part_g"] == 11.4      # 9 cm3 x 1.27 g/cm3
assert printed["hardware_g"] == 2.5 and printed["recommended"]
assert milled["machine"] == "DMG MORI CMX 600 V" and milled["part_g"] == 25.7  # 9 cm3 x 2.85 g/cm3 = 25.65
assert printed["values"]["strength_mpa"] == 17.5 and milled["values"]["strength_mpa"] == 220   # what CAD/FEA get
assert milled["stock"] == "25 x 40 mm profile, 43 mm long"                     # smallest profile that fits
assert "total_eur" not in milled and "order_eur" not in printed                 # cost removed (2026-12-10)
assert "part_g" not in laser and laser["reason"] == "the part is 3D, not flat"  # impossible: no numbers
assert stock_profile([90, 90, 90]) is None                                     # nothing that big in stock

# 3. Every rule the form can't express is caught, each as a sentence for the specialist.
bad = json.loads(json.dumps(good))
bad["methods"][0]["hardware"][0]["item"] = "screw_m6x8"            # not in the catalog
bad["methods"][1]["material"] = "PETG"                             # not a milling material
bad["methods"][1]["strength"] = None                               # possible, but no rating
bad["methods"] = bad["methods"][:2]                                # laser cutting left out
bad["part_size_mm"] = [50, 30, 25]                                 # bigger than size_limit
bad["volume_cm3"] = 99                                             # more than its own box
bad["recommended"] = "laser cutting"                               # not a possible method
errors = check(Bom.model_validate(bad), spec)
for word in ("screw_m6x8", "no 'PETG'", "needs strength", "exactly one entry", "size_limit",
             "volume_cm3", "recommended"):
    assert any(word in e for e in errors), (word, errors)

print(f"ok: form, comparison (print {printed['total_g']} g vs milled {milled['total_g']} g per piece), "
      f"{len(errors)} rule errors caught")

# 'Not possible' must be about the shape, not the user's material or hardware (seen in a real run).
blamed = json.loads(json.dumps(good))
blamed["methods"][2]["reason"] = "needs M4 screws that are not in the catalog"
assert any("shape only" in e for e in check(Bom.model_validate(blamed), spec))
blamed["methods"][2]["reason"] = "the user wants PETG"
assert any("shape only" in e for e in check(Bom.model_validate(blamed), dict(spec, made_with={"value": "PETG"})))
print("not-possible reason rule OK")

# The spec's mass_limit: code marks methods whose piece (part + hardware) is too heavy.
light = {r["method"]: r for r in compare(bom, dict(spec, mass_limit={"value": 20}))}
assert not light["3D printing"]["over_mass_limit"] and light["milling"]["over_mass_limit"]   # 13.9 g vs 26.5 g
print("mass limit flag OK")
