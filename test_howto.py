"""Self-check for 'How to make it' (core/howto.py): code only, no models. Run: python test_howto.py"""
from core import data, howto

spec = {"interfaces": {"value": [
            {"name": "wall side", "touches": "wall", "kind": "screw holes", "role": "fixed", "count": 2,
             "spacing": 60, "screw": "wood screw 4 x 30"},
            {"name": "board side", "touches": "wood board", "kind": "contact face", "role": "load"}]},
        "design_load": {"value": 14.7}}
bom = lambda m, mat: {"chosen_method": m, "comparison": [{"method": m, "material": mat}]}
part = {"blocks": [{"name": "wall plate", "kind": "box", "size": [8, 20, 100], "at": [0, 0, 0]},
                   {"name": "arm", "kind": "box", "size": [150, 20, 8], "at": [0, 0, 92]}],
        "places": [{"interface": "wall side", "block": "wall plate", "face": "-x"},
                   {"interface": "board side", "block": "arm", "face": "+z"}],
        "load_path": ["arm", "wall plate"], "reason": "an L"}

# Milled aluminium: the lab's chain from data (saw, mill, wash), holes from the CAD, tools from the lab's tooling
# sheet; only the cutting values stay open (the sheet has none; no invented numbers, user 2026-12-20).
# Printed PETG: one machine, no saw, nothing open.
milled = howto.plan(spec, bom("milling", "EN AW-2007"), part)
assert milled["chain"][0] == "MEBAeco 335 DGA-1000" and data.machines()[milled["chain"][1]]["process"] == "milling"
assert any(s["operation"].startswith("drill 2 x Ø") and s["operation"].endswith("along x") for s in milled["steps"])
assert milled["open"] == [howto.NO_CUTTING], milled["open"]
tools = {s["operation"].split(" ")[0]: s["tool"] for s in milled["steps"]}
assert tools["mill"].startswith("End Mills") and tools["drill"].startswith("twist drill Ø"), tools
assert tools["deburr"].startswith("Deburring Tools") and tools["1"].startswith("Serrated Clamping Jaws"), tools
assert milled["chain"][-1] == "MAFAC KEA" and [s["stage"] for s in milled["steps"]][-1] == "clean"
printed = howto.plan(spec, bom("3D printing", "PETG"), part)
assert len(printed["chain"]) == 1 and data.machines()[printed["chain"][0]]["process"] == "3D printing"
assert printed["open"] == [] and not any(s["stage"] == "prepare" for s in printed["steps"])
print("ok: the machine chain and tools come from the lab data, the operations from the CAD")

# A finish only when the spec's own words name one (data/words.csv): booth + gun, then the oven, in that order.
coated = howto.plan({**spec, "made_with": {"value": "milled aluminium, powder coated"}}, bom("milling", "EN AW-2007"), part)
finish = [s for s in coated["steps"] if s["stage"] == "finish"]
assert [s["operation"] for s in finish] == ["spray the powder coat", "cure the coating"], finish
assert "Wagner ID Booth" in finish[0]["machine"] and coated["chain"][-1] == "HeatEvent Ovens"
assert coated["chain"].index("MAFAC KEA") < coated["chain"].index("Wagner ID Booth + Wagner Sprint 2 MPS")  # washed first
assert not any(s["stage"] == "finish" for s in milled["steps"])
print("ok: coating steps appear only when the spec asks for a finish, in the lab's order")

# Laser: the holes are cut in the same pass, no drilling and no tooling question.
lasered = howto.plan(spec, bom("laser cutting", "Structural Steel"), part)
assert any("holes in the same pass" in s["operation"] for s in lasered["steps"])
assert not any(s["operation"].startswith("drill") for s in lasered["steps"]) and lasered["open"] == []
print("ok: laser-cut holes go in the same pass")

# 2026-12-20 (as a pair): the spec's own 'finish' field adds the coating; the method words alone don't need to.
field = howto.plan({**spec, "finish": {"value": "powder coated black"}}, bom("milling", "EN AW-2007"), part)
assert [s["operation"] for s in field["steps"] if s["stage"] == "finish"] == ["spray the powder coat", "cure the coating"]
assert not any(s["stage"] == "finish" for s in howto.plan({**spec, "finish": {"status": "missing"}}, bom("milling", "EN AW-2007"), part)["steps"])
print("ok: the finish field adds the coating steps")

# Review 2026-12-21 (as pairs): threaded M4 -> ISO tap drill 3.3 mm and a tapping step; plain M4 -> the spec's
# hole, no tapping. From bar stock: one clamping more, to face the side the vise held. The quantity is planned.
thread = lambda t: {**spec, "quantity": {"value": 6}, "interfaces": {"value": [
    spec["interfaces"]["value"][0] | {"screw": "M4", "threaded": t, "spacing": 20}, spec["interfaces"]["value"][1]]}}
plate = {"blocks": [{"name": "plate", "kind": "box", "size": [60, 30, 8], "at": [0, 0, 0]}],   # fits a 10 x 50 bar
         "places": [{"interface": "wall side", "block": "plate", "face": "-z"},
                    {"interface": "board side", "block": "plate", "face": "+z"}], "load_path": ["plate"], "reason": "x"}
tapped = howto.plan(thread(True), bom("milling", "EN AW-2007"), plate)
ops = [s["operation"] for s in tapped["steps"]]
assert any(o.startswith("drill 2 x Ø3.3 mm") and "tap drill for M4" in o for o in ops), ops
assert "tap 2 x M4 along z" in ops and tapped["quantity"] == 6 and ops[0].startswith("saw 6 x"), ops
assert any("plus one to face the side the vise held" in o for o in ops), ops
assert not any("vise held" in s["operation"] for s in milled["steps"])        # no bar fits: no bar clamping
plain = [s["operation"] for s in howto.plan(thread(False), bom("milling", "EN AW-2007"), plate)["steps"]]
assert not any(o.startswith("tap ") for o in plain) and not any("Ø3.3" in o for o in plain), plain
print("ok: threaded holes get the tap drill and a tapping step; quantity and the extra clamping are planned")

# 2026-12-21 (as pairs), the lab's tool ranges: Ø3.3 is drilled; Ø2.5 (M3's tap drill, under the smallest drill
# Ø2.8) and Ø14 (over the largest, Ø12) are milled round with the end mill, and only Ø2.5 asks the lab.
# M3 to M12 are tapped with the lab's taps; M2 asks. A toleranced size adds the measuring machine.
assert howto._drill(3.3)[0] == "twist drill Ø3.3 mm" and howto._drill(3.3, ask=True) == ""
assert howto._drill(2.5)[0].startswith("end mill Ø2") and "ask the lab for a Ø2.5 drill" in howto._drill(2.5, ask=True)
assert "over the largest drill" in howto._drill(14)[0] and howto._drill(14, ask=True) == ""
assert "no drill or end mill" in howto._drill(1.5, ask=True)
step = lambda what, tool, source, ask="": {"operation": what, "tool": tool, "open": ask}
from collections import Counter
m3, m2 = (howto._taps(Counter({(d, "z", t): 2}), step)[0] for d, t in ((2.5, "M3"), (1.6, "M2")))
assert m3["tool"].startswith("Thread Taps") and m3["open"] == "" and "M3 to M12" in m2["open"], (m3, m2)
dims = {"key_dimensions": {"value": [{"name": "bore", "value": 10, "tolerance": "+0.05/-0"}]}}
checked = howto.plan({**spec, **dims}, bom("milling", "EN AW-2007"), part)
assert checked["steps"][-1]["machine"] == "ZEISS DuraMax 5/5/5" and "bore 10 mm +0.05/-0" in checked["steps"][-1]["operation"]
assert not any(s["stage"] == "check" for s in milled["steps"])
print("ok: holes and threads get the lab's tools or an open question; toleranced sizes are measured")

# A nozzle pair: the lab's hardened nozzles take an abrasive filament; without a hardened one the question stays open.
fiber = {"material": "Fiber-Reinforced Materials", "notes": "Requires hardened steel nozzles"}
assert howto._nozzle(fiber)[1] == "" and "Hardened" in howto._nozzle(fiber)[0]
real = data.tools
data.tool.__globals__["tools"] = lambda: [dict(t, name="3D Printer Nozzles (Brass)") if t["name"].startswith("3D") else t
                                          for t in real()]
try:
    assert "needs a hardened nozzle" in howto._nozzle(fiber)[1]
finally:
    data.tool.__globals__["tools"] = real
print("ok: an abrasive filament needs a hardened nozzle from the lab's list")
