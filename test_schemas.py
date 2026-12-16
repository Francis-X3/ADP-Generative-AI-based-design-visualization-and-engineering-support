"""Self-check for core/schemas.py. Run: python test_schemas.py"""
import json

from core.schemas import check_fields, FORM, PATCH_FORM, Spec, check, design_load, missing, parse, suggest_factor, to_confirm

user = "I need a mount for my GoPro, it weighs 120 g. Print it in PETG please."

# A good answer: given values quote the user, the rest is honestly 'missing'.
good = {
    "part_type":    {"value": "camera mount", "status": "given", "evidence": "a mount for my GoPro"},
    "connects_to":  {"status": "missing"},
    "holds":        {"value": "GoPro", "status": "given", "evidence": "my GoPro"},
    "load_case":    {"status": "missing"},
    "made_with":    {"value": "3D print, PETG", "status": "given", "evidence": "Print it in PETG"},
    "carried_mass": {"value": 120, "unit": "g", "status": "given", "evidence": "it weighs 120 g"},
    "mass_limit":   {"status": "missing"},
    "size_limit":   {"status": "missing"},
    "quantity":     {"status": "missing"},
    "interfaces":   {"status": "missing"},
    "key_dimensions": {"status": "missing"},
    "safety_factor": {"status": "missing"},
}
spec, errors = parse(json.dumps(good))
assert spec and not errors, errors
assert check(spec, user) == [], check(spec, user)
assert missing(spec) == ["connects_to", "load_case", "safety_factor", "interfaces", "mass_limit", "size_limit", "key_dimensions",
                         "quantity"]

# Form errors: an unknown unit, size with 2 sides, a field left out entirely.
bad_form = dict(good, carried_mass={"value": 120, "unit": "lb", "status": "given", "evidence": "x"},
                size_limit={"value": [40, 30], "status": "estimated", "evidence": "x"})
del bad_form["quantity"]
spec, errors = parse(json.dumps(bad_form))
assert spec is None and len(errors) == 3, errors
# 2026-12-14 (user): kg is converted by code, not refused.
kg_ok, errors = parse(json.dumps(dict(good, carried_mass={"value": 0.12, "unit": "kg", "status": "given",
                                                          "evidence": "it weighs 0.12 kg"})))
assert not errors and kg_ok.carried_mass.value == 120 and kg_ok.carried_mass.unit == "g"

# Rule errors: invented quote, value marked missing, no value but 'given', out of range.
bad_rules = dict(good,
                 part_type={"value": "camera mount", "status": "given", "evidence": "user wants a GoPro cage"},
                 load_case={"value": ["crash"], "status": "missing"},
                 connects_to={"status": "given", "evidence": "a mount"},
                 quantity={"value": 0, "status": "estimated", "evidence": "one per drone"},
                 size_limit={"value": [40, 30, -5], "status": "estimated", "evidence": "fits the frame"})
errors = check(Spec.model_validate(bad_rules), user)
for word in ("part_type", "load_case", "connects_to", "quantity", "size_limit"):
    assert any(e.startswith(word) for e in errors), (word, errors)
assert len(errors) == 5, errors

# A quote copied with the transcript's 'user:' label and quote marks still counts (seen in a real run).
labelled = dict(good, part_type={"value": "camera mount", "status": "given",
                                 "evidence": "\"user: I need a mount for my GoPro\""})
assert check(Spec.model_validate(labelled), user) == []

# The form Ollama gets: every key of every field is required (so 'value' can't be skipped),
# and it carries the field descriptions Qwen reads.
for name, part in FORM["$defs"].items():
    assert set(part["required"]) == set(part["properties"]), (name, part["required"])
assert set(FORM["required"]) == set(Spec.model_fields)
assert "NOT the item it holds" in json.dumps(FORM)

# Step (d): the load-case menu, key dimensions by level, the design load, the mounting to confirm.
dim = {"name": "hole spacing", "value": 30.5, "unit": "mm", "tolerance": ""}
step_d = Spec.model_validate(dict(good, load_case={"value": ["crash", "wind"], "status": "estimated", "evidence": "arm"},
                                  key_dimensions={"value": [dim], "status": "estimated", "evidence": "stack"}))
assert any("['wind'] not in the menu" in e for e in check(step_d, user))
# 2026-12-14 (user): not universal values are asked, not refused. The number of key dimensions per level is
# prompt guidance now; large masses or counts and a rule-of-thumb load factor go to to_confirm.
assert not any("key_dimensions" in e for e in check(step_d, user))
heavy = {"carried_mass": {"value": 12000, "status": "accepted"}, "quantity": {"value": 3, "status": "given"},
         "safety_factor": {"value": 1.5, "status": "estimated", "evidence": "rule of thumb for static load"}}
assert set(to_confirm(heavy)) == {"carried_mass", "safety_factor"}
assert to_confirm({"carried_mass": {"value": 12000, "status": "given"}}) == {}       # the user said it: no question
low = Spec.model_validate(dict(good, safety_factor={"value": 0.8, "status": "given", "evidence": "factor 0.8"}))
assert any("less than the load" in e for e in check(low))

d = step_d.model_dump()
d["load_case"]["value"] = ["vibration", "crash"]
# 2026-12-14: code suggests the worst case's rule of thumb as the factor; the design load uses the factor.
assert suggest_factor(d)["value"] == 10 and "crash" in suggest_factor(d)["evidence"]
assert design_load(d) is None                                   # no factor yet: no load
d["safety_factor"] = suggest_factor(d)
assert design_load(d)["value"] == 11.8                          # 120 g x 9.81 x 10
assert suggest_factor(dict(d, safety_factor={"value": 3, "status": "given"})) is None   # the user's factor stays
# Audit 2026-12-16: a heavier load case added after the user confirmed a factor is asked again, once.
low = dict(d, safety_factor={"value": 3, "status": "accepted", "evidence": "ok"})
again = suggest_factor(low, cases_changed=True)
assert again["value"] == 10 and again["status"] == "estimated" and "was 3" in again["evidence"]
assert suggest_factor(low) is None                                             # no change: their 3 stays
assert suggest_factor(dict(low, safety_factor={"value": 12, "status": "given"}), cases_changed=True) is None
assert design_load(dict(d, carried_mass={"status": "missing"})) is None
stack = [{"name": "base", "touches": "flight controller", "kind": "screw holes", "role": "fixed", "count": 4,
          "diameter": 3.2, "spacing": 30.5, "screw": "M3"}]
assert list(to_confirm({"interfaces": {"value": stack, "status": "estimated"}})) == ["interfaces"]
assert "4 screw holes, d 3.2 mm, 30.5 mm apart, M3 on flight controller (fixed)" in to_confirm(
    {"interfaces": {"value": stack, "status": "estimated"}})["interfaces"]
assert to_confirm({"interfaces": {"value": stack, "status": "given"}}) == {}

# Real run 2026-12-14: a quote shortened with '...' was refused twice. Allowed now; an invented piece is not.
from core.configuration import Purpose
said = "I want to make one single part: a phone holder that clamps onto my bike handlebar."
g = lambda ev: {"value": "x", "status": "given", "evidence": ev}
short = {"object": g("one single part: a phone holder..."), "purpose": g("a phone holder ... my bike handlebar"),
         "used_where": g("clamps onto my bike handlebar\u2026"), "attaches_to": g("my bike handlebar")}
assert check_fields(Purpose.model_validate(short), said) == []
assert check_fields(Purpose.model_validate({**short, "object": g("a phone holder... made of steel")}), said)
# Same run: two of the user's sentences quoted in the opposite order were refused 3 times (23 s each).
said2 = "It must survive a drop. Keep it under 60 g. The clamp bore is 22 mm. I need 1 piece."
swapped = {"object": g("The clamp bore is 22 mm. Keep it under 60 g.")}
assert check_fields(Purpose.model_validate({k: g("I need 1 piece.") for k in short} | swapped), said2) == []
assert check_fields(Purpose.model_validate({k: g("I need 1 piece.") for k in short}
                                           | {"object": g("The clamp bore is 25 mm. Keep it under 60 g.")}), said2)
# Next run: 'I need 1 piece.' refused because the user wrote 'I need 1 piece, printed in PETG.' (a comma).
said3 = "I need 1 piece, printed in PETG."
assert check_fields(Purpose.model_validate({k: g("I need 1 piece.") for k in short}), said3) == []
assert check_fields(Purpose.model_validate({k: g("I need 2 pieces.") for k in short}), said3)

# Real run 2026-12-14 (wall bracket): unknown values written as 0 were refused 4 times. Code makes them
# 'missing' and keeps what is known; the spec then passes and the user is asked.
z = Spec.model_validate(dict(good, mass_limit={"value": 0.0, "status": "missing"},
                             size_limit={"value": [200, 0, 0], "status": "given", "evidence": "200 mm long"},
                             key_dimensions={"value": [{"name": "hole spacing", "value": 0.0}], "status": "estimated",
                                             "evidence": "x"}))
assert z.mass_limit.status == "missing" and z.mass_limit.value is None
assert z.size_limit.status == "missing" and "length 200 mm" in z.size_limit.evidence
assert z.key_dimensions.status == "missing" and z.key_dimensions.value is None
assert not [e for e in check(z) if "outside" in e or "but it has a value" in e], check(z)

# Real run 2026-12-14: "about 5 kg of books" recorded as 5 g. Code catches kg written as grams.
kg = Spec.model_validate(dict(good, carried_mass={"value": 5.0, "status": "given", "evidence": "about 5 kg of books"}))
assert any("5 kg, that is 5000 g" in e for e in check(kg)), check(kg)
ok_kg = Spec.model_validate(dict(good, carried_mass={"value": 5000, "status": "given", "evidence": "about 5 kg of books"}))
assert not any("kg" in e for e in check(ok_kg))

# 2026-12-14: a suggestion the user only said 'okay' to is 'accepted', not 'given' (CAD/FEM may relax it).
said_ok = "Make it 2 pieces.\nokay"
sugg = lambda status: Spec.model_validate(dict(good, mass_limit={"value": 1500, "status": status, "evidence": "okay"}))
assert any("use status 'accepted'" in e for e in check(sugg("given"), said_ok))
assert not any(e.startswith("mass_limit") for e in check(sugg("accepted"), said_ok)), check(sugg("accepted"), said_ok)
invented = Spec.model_validate(dict(good, mass_limit={"value": 1500, "status": "accepted", "evidence": "sounds great"}))
assert any(e.startswith("mass_limit: evidence") for e in check(invented, said_ok))      # still the user's words
two = Spec.model_validate(dict(good, quantity={"value": 2, "status": "given", "evidence": "Make it 2 pieces."}))
assert not any(e.startswith("quantity") for e in check(two, said_ok))

# 2026-12-14: one text repeated itself until the token limit (70 s, 3 times). The form caps text lengths,
# and Ollama gets the caps in the schema.
from core.schemas import FORM, parse
assert FORM["$defs"]["Text"]["properties"]["evidence"]["maxLength"] == 400
_, errs = parse(json.dumps(dict(good, holds={"value": "books " * 60, "status": "given", "evidence": "x"})))
assert errs and "200 characters" in errs[0], errs

print(f"ok: form + {len(errors)} rule errors caught, e.g. {errors[0]!r}")

# 2026-12-14 (user): changes only. Null = unchanged; a 'missing' for a known value is a slip and ignored.
from core.schemas import merge
now = {"part_type": {"value": "bracket", "status": "estimated", "evidence": "from the BOM tree"},
       "mass_limit": {"value": 80, "unit": "g", "status": "given", "evidence": "at most 80 g"}}
whole, changed, errs = merge(now, json.dumps({"mass_limit": {"status": "missing"},
                                              "carried_mass": {"value": 2, "unit": "kg", "status": "estimated",
                                                               "evidence": "total 4 kg shared by 2"}}))
assert not errs and changed == ["carried_mass"] and whole.mass_limit.value == 80 and whole.carried_mass.value == 2000
assert whole.part_type.value == "bracket" and whole.holds.status == "missing"      # untouched and absent fields
print("ok: changes-only answers merge; a slip can't wipe a known value; kg converted")

# 2026-12-14 (user): interfaces replace free-text mounting. One record for CAD (holes), FEA (fixed/load), making.
wall = {"name": "wall side", "touches": "brick wall", "kind": "screw holes", "role": "fixed", "count": 2,
        "diameter": 4.5, "spacing": 60, "screw": "wood screw 4 x 30"}
board = {"name": "shelf side", "touches": "wood board", "kind": "contact face", "role": "load", "count": 0,
         "diameter": None, "spacing": None, "screw": None}
holds = lambda sides, status="estimated", ev="shelf bracket pattern": Spec.model_validate(dict(
    good, interfaces={"value": sides, "status": status, "evidence": ev}))
assert holds([wall, board]).interfaces.value[1].count is None                # a 0 is a placeholder, not a hole
assert not [e for e in check(holds([wall, board])) if e.startswith("interfaces")]
assert any("none is 'fixed'" in e for e in check(holds([board])))             # nothing holds it: no FEA possible
assert any("none has role 'load'" in e for e in check(holds([wall])))          # 120 g carried, but where?
assert any("numbers aren't in the user's words" in e for e in check(holds([wall, board], "given", "on the wall")))
assert "interfaces" in PATCH_FORM["properties"] and "mounting" not in PATCH_FORM["properties"]
# Real run 2026-12-14: a large size is asked, not refused (a cap fought the auditor over "4000").
assert "bigger than any machine" in to_confirm({"size_limit": {"value": [240, 40, 4000], "status": "estimated"}})["size_limit"]
print("ok: interfaces need a fixed side and a load side; looked-up numbers stay 'estimated'")
