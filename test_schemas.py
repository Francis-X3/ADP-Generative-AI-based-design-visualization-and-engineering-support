"""Self-check for core/schemas.py. Run: python test_schemas.py"""
import json

from core.schemas import check_fields, FORM, PATCH_FORM, Spec, check, reused_quotes, design_load, missing, parse, suggest_factor, to_confirm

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
assert missing(spec) == ["connects_to", "load_case", "safety_factor", "interfaces", "finish", "mass_limit", "size_limit", "key_dimensions",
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
heavy = {"carried_mass": {"value": 12000, "status": "estimated"}, "quantity": {"value": 3, "status": "given"},
         "safety_factor": {"value": 1.5, "status": "estimated", "evidence": "rule of thumb for static load"}}
assert set(to_confirm(heavy)) == {"carried_mass", "safety_factor"}
assert to_confirm({"carried_mass": {"value": 12000, "status": "given"}}) == {}       # the user said it: no question
# 2026-12-16: 'accepted' = the user said yes to this value when asked (orchestrator._confirm): no second question.
assert to_confirm({"carried_mass": {"value": 12000, "status": "accepted"}}) == {}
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
# A large size is neither refused nor questioned for being big (user 2026-12-16: no fixed size; too big for a
# machine is cut into parts). The size limit is the user's space, never a machine's.
assert "size_limit" not in to_confirm({"size_limit": {"value": [240, 40, 4000], "status": "given"}})
print("ok: interfaces need a fixed side and a load side; looked-up numbers stay 'estimated'")

# Real run 2026-12-16 (session 00a25300): the words were exact but wrapped in a label, 16 rejects in 4 turns.
from core.configuration import Purpose
from core.schemas import quotes
said = ("lets try to build a monocoque for a drone the whole part should include a rotor design. "
        "it doesmt attach to anything it is an independent part")
for wrapped in ("user said: 'lets try to build a monocoque for a drone'",       # 1. the exact failing wrapper
                "the user said 'lets try to build a monocoque for a drone'",     # 2. every variant seen
                "user: 'lets try to build a monocoque for a drone'",
                '"lets try to build a monocoque for a drone"',
                "User Said: lets try to build a monocoque for a drone",
                "user said: 'lets try ... for a drone'",                         # 4. a cut quote in a wrapper
                "user said: 'lets try … for a drone'",
                "it doesmt attach to anything"):                                 # the user's typo kept
    assert quotes(wrapped, said), wrapped
for invented in ("user said: 'I want to build a carbon frame'",                  # 3. no hole for invented quotes
                 "it does not attach to anything",                               # a fixed typo isn't their words
                 "user wants a drone"):
    assert not quotes(invented, said), invented

# 5. The word 'missing' as the value of a missing field means no value; 6. a real value can't be marked missing.
field = lambda value, status="missing": {"value": value, "status": status, "evidence": "" if status == "missing" else "x"}
for word in ("missing", "Unknown", "N/A"):
    p = Purpose.model_validate({"object": field("drone", "estimated"), "purpose": field(word),
                                "used_where": field(None), "attaches_to": field(word)})
    assert p.attaches_to.value is None and check_fields(p) == []
p = Purpose.model_validate({"object": field("6 rotor drone"), "purpose": field(None), "used_where": field(None),
                            "attaches_to": field(None)})
assert any("status is 'missing' but it has a value" in e for e in check_fields(p))
print("ok: a label around the user's words passes, invented words don't, 'missing' as a value is cleared")

# Real run 2026-12-14: screws 200 mm apart under a 200 mm size limit, found only at CAD 47 minutes later.
# Now the spec can't be approved with it; the numbers are the mildest method's, so it clashes with every method.
from core.schemas import face_conflicts
clash = {"size_limit": {"value": [200, 40, 160], "status": "given"},
         "interfaces": {"value": [{"name": "board side", "touches": "board", "kind": "screw holes", "role": "load",
                                   "count": 2, "spacing": 200, "screw": "wood screw 4 x 16"}], "status": "given"}}
assert "213.6" in to_confirm(clash)["size_limit"] and "closer together" in to_confirm(clash)["size_limit"]
clash["interfaces"]["value"][0]["spacing"] = 120
assert face_conflicts(clash) == [] and "size_limit" not in to_confirm(clash)
print("ok: holes that can't fit the size limit are asked in the spec stage")

# Real run 2026-12-16 (hexacopter, payload bracket): the tester's checks, each as a PAIR: a wrong input that must
# fail and a right one that must pass (a check that blocks real answers is as bad as one that misses).
ev = lambda v, e, status="estimated": {"value": v, "status": status, "evidence": e}
fails = lambda spec, text: any(text in e for e in check(spec))
# A number must be in its own reason; a reason that shows its working passes.
assert fails(Spec.model_validate(dict(good, carried_mass=ev(20, "approx. 120 g per rotor arm, 60 g for motor"))),
             "20 g is not a number its evidence gives (120 g, 60 g)")
assert not fails(Spec.model_validate(dict(good, carried_mass=ev(400, "drone 1200 g x 2 thrust / 6 arms = 400 g"))), "carried_mass:")
# One acceptance for two values fails; one sentence that states both values passes (the bracket's first message).
reused = Spec.model_validate(dict(good, load_case=ev(["crash"], "yes accesptable", "accepted"),
                                  safety_factor=ev(10, "yes accesptable", "accepted")))
assert fails(reused, "the evidence 'yes accesptable' is also used for load_case and safety_factor")
bracket = Spec.model_validate(dict(good, holds=ev("500 g payload box", "where a 500 g payload box is screwed on", "given"),
                                   carried_mass=ev(500, "where a 500 g payload box is screwed on", "given")))
assert not fails(bracket, "also used for")
assert not fails(Spec.model_validate(dict(good, load_case=ev(["crash"], "yes all fine", "accepted"),
                                          safety_factor=ev(10, "yes all fine", "accepted"))), "also used for")
# Old values (from before a rule) never fail a write: they come back to confirm with the user.
assert not any("also used for" in e for e in check(reused, changed={"interfaces"}))
assert reused_quotes(reused, {"interfaces"})[1] == ["load_case and safety_factor both rest on 'yes accesptable'"]
# Thrust as the load (a motor, a spring, a person) is the spec specialist's reasoning now, not a 'motor' word
# rule (user 2026-12-16: word lists break on the next product). The prompt and Gemma's checklist carry it.
from core.agents import SPEC_CHECKLIST, SPEC_SPECIALIST
assert "Think about the FORCE first" in SPEC_SPECIALIST and any("largest force" in c for c in SPEC_CHECKLIST)
# A comma join of the user's words passes; an invented piece fails.
assert quotes("they are fixed, motor mount load cases okay", "2. they are fixed  motor mount load cases okay")
assert not quotes("they are fixed, motor mount is aluminium", "2. they are fixed  motor mount load cases okay")
print("ok: numbers match their reason, one answer per question, motors carry thrust, comma joins of quotes pass")

# Replay of the stuck monocoque session (713bd4e6, 2026-12-16): its stored spec + the user's "25 mm is okay".
# Before: every write failed on old answers. Now the write passes and the old answers come back to ask.
stored = json.load(open("fixtures/monocoque_spec_2026-12-16.json", encoding="utf-8"))
side = dict(stored["interfaces"]["value"][0], spacing=25)
patch = {"interfaces": {**stored["interfaces"], "value": [side, *stored["interfaces"]["value"][1:]],
                        "status": "accepted", "evidence": "25 mm is okay"}}
spec, changed, errors = merge(stored, json.dumps(patch))
assert errors == [] and changed == ["interfaces"], (changed, errors)
assert check(spec, changed=set(changed)) == [] and check_fields([("interfaces", spec.interfaces)], "25 mm is okay") == []
old = reused_quotes(spec, set(changed))[1]
assert any("load_case and safety_factor" in o for o in old) and any("carried_mass and mass_limit" in o for o in old), old
print("ok: the stuck monocoque session accepts '25 mm' and asks only about the old shared answers")

# Real runs 2026-12-16 (as a pair): 'missing' with a value is cleared by code, not rejected; a real value stays.
from core.schemas import merge, slips
bad = json.dumps({"made_with": {"value": "PETG", "status": "missing", "evidence": ""},
                  "quantity": {"value": 1, "status": "missing", "evidence": ""}})
spec, changed, errors = merge({}, bad)
assert not errors and spec.made_with.value is None and spec.quantity.value is None, errors
assert not any("but it has a value" in e for e in check(spec)) and slips(bad) == ["made_with", "quantity"]
ok = json.dumps({"quantity": {"value": 2, "status": "given", "evidence": "user said: 'two of them'"}})
assert merge({}, ok)[0].quantity.value == 2 and slips(ok) == []
print("ok: 'missing' with a value is cleared by code; a given value stays")

# Review 2026-12-16 (as a pair): a 3 g load is a small number, not 0 (the CAD asked for it forever); 500 g as before.
from core.schemas import design_load
light = design_load({"carried_mass": {"value": 3, "unit": "g"}, "safety_factor": {"value": 1.5}})
assert light and light["value"] == 0.044, light
assert design_load({"carried_mass": {"value": 500, "unit": "g"}, "safety_factor": {"value": 2}})["value"] == 9.8
print("ok: a light load is not rounded to zero")

# Real runs 2026-12-20/21, as a pair: stray brackets around a tolerance go, text with no digit is no tolerance;
# a real tolerance or fit stays as given.
from core.schemas import Dimension
assert [Dimension(name="a", value=1, tolerance=t).tolerance for t in ("':[±0.1 mm]'", "And")] == ["±0.1 mm", ""]
assert [Dimension(name="a", value=1, tolerance=t).tolerance for t in ("H7", "+0.1/-0")] == ["H7", "+0.1/-0"]
print("ok: a tolerance is a number or a fit; anything else is dropped")

# Real run 2026-12-21 (baac3509): "camera on the side face" had nowhere to go. Every interface has 'faces' in the
# form the model fills (required there, '' when not said), and the composer's task carries it.
from core.schemas import Interface, Spec
form = json.dumps(Spec.model_json_schema(mode="serialization"))
assert '"faces"' in form and Interface(name="camera", touches="camera", kind="screw holes", role="load").faces == ""
from core import composer
side = {"interfaces": {"value": [{"name": "camera", "touches": "camera", "kind": "screw holes", "role": "load",
                                  "count": 2, "spacing": 20, "screw": "M4", "faces": "side face, hanging down"},
                                 {"name": "frame", "touches": "drone frame", "kind": "screw holes", "role": "fixed",
                                  "count": 4, "spacing": 30, "screw": "M3", "faces": "top"}]},
        "design_load": {"value": 15.7}, "made_with": {"value": "milled aluminium"}}
assert "side face, hanging down" in composer.task(side, {}, "", None)
print("ok: an interface keeps where it faces, in the user's words, up to the composer")

# 2026-12-21 (as a pair): a sentence that no field quotes is found; one that a field quotes (even in part) is not;
# short replies and questions are skipped.
from core.schemas import unstored
said = ("It is milled from aluminium. The camera side hangs down on the left edge. "
        "I need 4 pieces. b. Is that ok?")
fields = {"made_with": {"value": "aluminium", "evidence": "It is milled from aluminium."},
          "quantity": {"value": 4, "evidence": "I need 4 pieces"}}
assert unstored(said, [fields]) == ["The camera side hangs down on the left edge."], unstored(said, [fields])
fields["interfaces"] = {"value": [], "evidence": "The camera side hangs down on the left edge"}
assert unstored(said, [fields]) == []
print("ok: the user's sentences that no field stores are found")

# 2026-12-21 (as a pair): a threaded M2 is outside the lab's taps (M3 to M12) and is asked about in the spec;
# a threaded M4, or a plain M2 through hole, passes.
side = lambda screw, threaded: dict(good, interfaces={"status": "estimated", "evidence": "two M4 holes, 20 mm apart",
    "value": [{"name": "frame", "touches": "frame", "kind": "screw holes", "role": "fixed", "count": 2, "spacing": 20,
               "screw": screw, "threaded": threaded},
              {"name": "camera", "touches": "camera", "kind": "contact face", "role": "load"}]})
taps = [e for e in check(Spec.model_validate(side("M2", True))) if "lab's taps" in e]
assert taps and "M3 to M12" in taps[0], taps
assert not [e for s in (side("M4", True), side("M2", False)) for e in check(Spec.model_validate(s)) if "lab's taps" in e]
print("ok: a thread the lab can't tap is asked about in the spec")
