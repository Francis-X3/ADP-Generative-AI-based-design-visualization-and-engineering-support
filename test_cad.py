"""Self-check for the CAD stage on building blocks. Without CadQuery it checks everything but the files.
On WS2:  python test_cad.py --build   (builds the files for all three methods and checks the solids)"""
import sys
import tempfile
from pathlib import Path

from core import cad, data
from core.orchestrator import approve, cad_status
from core.state import Project

build = "--build" in sys.argv
spec = {"interfaces": {"value": [
            {"name": "wall side", "touches": "wall", "kind": "screw holes", "role": "fixed", "count": 2,
             "spacing": 60, "screw": "wood screw 4 x 30"},
            {"name": "board side", "touches": "wood board", "kind": "contact face", "role": "load"}]},
        "size_limit": {"value": [200, 40, 150]}, "design_load": {"value": 14.7}}   # margin 2 (2026-12-16): half the old 29.4 N
bom = lambda m, mat: {"chosen_method": m, "comparison": [{"method": m, "material": mat,
                                                           "values": data.properties(mat, m)}]}
# The shelf bracket as the composer would write it (z up as used).
part = {"blocks": [{"name": "wall plate", "kind": "box", "size": [8, 20, 100], "at": [0, 0, 0]},
                   {"name": "arm", "kind": "box", "size": [150, 20, 8], "at": [0, 0, 92]},
                   {"name": "rib", "kind": "wedge", "size": [60, 60, 4], "at": [8, 16, 92], "legs": "+x,-z"}],
        "places": [{"interface": "wall side", "block": "wall plate", "face": "-x"},
                   {"interface": "board side", "block": "arm", "face": "+z"}],
        "load_path": ["arm", "wall plate"], "reason": "an L: the wall plate is screwed on, the arm holds the board"}

rec = cad.design(spec, bom("3D printing", "PETG"), part)
assert rec["problems"] == [] and rec["size_mm"] == [150, 20, 100], rec["problems"]
assert rec["approach"]["up"] == "y" and rec["strength"][0]["ok"]

# Problems go back to the composer with what to change; questions go to the user.
thin = {**part, "blocks": [dict(part["blocks"][0], size=[2, 20, 100]), part["blocks"][1],
                           dict(part["blocks"][2], at=[2, 16, 92])]}        # the rib stays against the thinner wall
weak = [p for p in cad.design(spec, bom("3D printing", "PETG"), thin)["problems"] if "of the allowed stress" in p]
assert weak and all("brace the corner" in p for p in weak), weak       # user 2026-12-21: a brace only when needed
# Its pair: one block has no corner to brace, so no brace is suggested.
bar = {"blocks": [{"name": "bar", "kind": "box", "size": [2, 20, 100], "at": [0, 0, 0]}],      # a thin column
       "places": [{"interface": "wall side", "block": "bar", "face": "-x"},
                  {"interface": "board side", "block": "bar", "face": "+z"}], "load_path": ["bar"], "reason": "x"}
said = cad.design(spec, bom("3D printing", "PETG"), bar)["problems"]
assert any("of the allowed stress" in p for p in said) and not any("brace" in p for p in said), said
assert "the design load" in cad.design({**spec, "design_load": None}, bom("3D printing", "PETG"), part)["missing"][0]
# Real run 2026-12-16 (as a pair): a 162.6 g block passed a 40 g limit. The mass limit is checked at the CAD stage.
grams = rec["mass_g"]
assert any(f"over the {grams - 1:g} g mass limit" in p for p in
           cad.design({**spec, "mass_limit": {"value": grams - 1}}, bom("3D printing", "PETG"), part)["problems"])
assert not any("mass limit" in p for p in
               cad.design({**spec, "mass_limit": {"value": grams + 1}}, bom("3D printing", "PETG"), part)["problems"])
# Real run 2026-12-20 (as a pair): 1.4 g over with no amount, so the next try missed. The message names the size
# that passes, and that size really passes.
over = cad.design({**spec, "mass_limit": {"value": grams - 1}}, bom("3D printing", "PETG"), part)["problems"]
said = next(p for p in over if "mass limit" in p)
import re
name, axis, size = re.search(r"'(.+?)' [\d.]+ mm thick along (\w) at ([\d.]+) mm", said).groups()
thinner = {**part, "blocks": [b | {"size": [float(size) if "xyz"[i] == axis else s for i, s in enumerate(b["size"])]}
                              if b["name"] == name else b for b in part["blocks"]]}
assert cad.design({**spec, "mass_limit": {"value": grams - 1}}, bom("3D printing", "PETG"), thinner)["mass_g"] <= grams - 1
print("ok: the mass message names a size that passes:", said.split(": ", 1)[1][:90])
big = {**spec, "size_limit": {"value": [100, 40, 120]}}            # 150 mm arm: longer than any side
assert any("over the size limit" in p for p in cad.design(big, bom("3D printing", "PETG"), part)["problems"])
assert any("must be a list" in p or "blocks" in p for p in cad.design(spec, bom("3D printing", "PETG"), {"blocks": 3})["problems"])
# A bore: code sets the cylinder's inner diameter from the spec (22 mm bar + 0.2 printed).
ring = {"interfaces": {"value": [{"name": "bar", "touches": "22 mm bar", "kind": "bore", "role": "fixed", "diameter": 22},
                                 {"name": "lamp", "touches": "lamp", "kind": "contact face", "role": "load"}]},
        "design_load": {"value": 10}}
clamp = {"blocks": [{"name": "ring", "kind": "cylinder", "size": [34, 20, 5], "at": [0, 0, 0], "axis": "y"},
                    {"name": "arm", "kind": "box", "size": [60, 20, 6], "at": [0, 0, 14]}],
         "places": [{"interface": "bar", "block": "ring", "face": "+y"},
                    {"interface": "lamp", "block": "arm", "face": "+z"}],
         "load_path": ["arm", "ring"], "reason": "a ring on the bar, an arm for the lamp"}
r = cad.design(ring, bom("3D printing", "PETG"), clamp)
assert r["part"]["blocks"][0]["size"][2] == 22.2 and r["problems"] == [], r["problems"]

# The stage: needs the approved spec (2026-12-16: CAD before manufacturing); no files = no approval.
p = Project(id="cad-test")
p.sections.update(spec=spec, bom=bom("milling", "EN AW-2007"))      # an old session's method: ignored here
assert "approved spec first" in cad.write_cad(p)
p.status.update(config="approved", tree="approved", spec="approved")
assert "No part was composed" in cad.write_cad(p)
cad.ROOT = Path(tempfile.mkdtemp())
report = cad.write_cad(p, part)
model = p.sections["cad"]["model"]
# Designed for any method: strictest rules, nominal holes, sized for printed PETG (no material named).
assert model["process"] == "any method" and model["material"] == "PETG" and "weakest common choice" in model["material_why"]
assert "any method can make it" in report and "How to make it" not in report and "approach" in model
assert model["features"][0]["hole_d"] == 4.5                                # nominal: no 0.2 mm print oversize
if not build:
    assert "CadQuery isn't installed" in report or "Model built" in report
    if "files" not in model:
        assert cad.blocking(model) == ["the model hasn't been built yet"] and "can't be approved yet" in cad_status(p)
        talk = [{"role": "user", "content": "looks good, approve the cad"}]
        assert "Not approved: the model hasn't been built" in approve({"stage": "cad", "user_words": "looks good"}, talk, p)
else:                                           # WS2: real solids and files
    assert model["problems"] == [] and cad.blocking(model) == [], model["problems"]
    for method, mat in (("3D printing", "PETG"), ("milling", "EN AW-2007"), ("laser cutting", "Structural Steel")):
        r = cad.design(spec, bom(method, mat), part)
        files, problems = cad.export(r, Path(tempfile.mkdtemp()) / method.replace(" ", "_"))
        assert problems == [] and all(Path(f).stat().st_size > 0 for f in files.values()), (method, problems)
        print(method, "->", ", ".join(Path(f).name for f in files.values()))
    r = cad.design(ring, bom("3D printing", "PETG"), clamp)
    print("clamp ->", cad.export(r, Path(tempfile.mkdtemp()))[1] or "ok")
    # The real solid has the last word: a block in free air makes two pieces, and nothing is written.
    loose = {**part, "blocks": [*part["blocks"], {"name": "loose", "kind": "box", "size": [5, 5, 5], "at": [300, 0, 0]}]}
    r = cad.design(spec, bom("3D printing", "PETG"), part) | {"part": cad.design(spec, bom("3D printing", "PETG"), loose)["part"]}
    assert cad.export(r, Path(tempfile.mkdtemp()))[1][0].startswith("the model falls apart into 2 pieces")
print("ok: the CAD stage checks, measures and sizes the AI's blocks" + (", and builds the files" if build else ""))

# Real run 2026-12-14: a session whose method comparison was made before material values existed asked the
# user for "the stiffness and strength of PETG". That is data: it is looked up, never asked.
old = {"chosen_method": "3D printing", "comparison": [{"method": "3D printing", "material": "PETG"}]}
assert cad.inputs(spec, old)[0]["values"]["strength_mpa"] == 17.5 and cad.inputs(spec, old)[0]["missing"] == []
assert "for the lab" in cad.inputs(spec, {"chosen_method": "3D printing", "comparison": [
    {"method": "3D printing", "material": "unobtainium"}]})[0]["missing"][0]
print("ok: material values are looked up, not asked")

# Real run 2026-12-14: screws 200 mm apart can't fit a 200 mm size limit; asked, never sent to the AI.
far = {**spec, "size_limit": {"value": [200, 40, 160]},
       "interfaces": {"value": [dict(spec["interfaces"]["value"][0], spacing=200), *spec["interfaces"]["value"][1:]]}}
rec, _ = cad.inputs(far, bom("3D printing", "PETG"))
assert any("at least 18.8 mm closer together" in m and "e.g. 220 mm" in m for m in rec["missing"]), rec["missing"]
print("ok: a spec no shape can meet is asked, not composed")
assert cad.on_white('<?xml?><svg w="1"><g/></svg>') == '<?xml?><svg w="1"><rect width="100%" height="100%" fill="white"/><g/></svg>'
print("ok: views get a white sheet")

# 2026-12-16 (user: "use my method"): a named method sets the CAD's rules; none named: any method.
printed = {**spec, "made_with": {"value": "3D Printing"}}
rec, holes = cad.inputs(printed, {})
assert rec["process"] == "3D printing" and rec["material"] == "PETG", rec
assert cad.inputs({**spec, "made_with": {"value": "any method"}}, {})[0]["process"] == "any method"
assert cad.inputs({**spec, "made_with": {"value": "aluminium"}}, {})[0]["process"] == "milling"
print("ok: the method the user named sets the CAD's rules")
