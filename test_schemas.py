"""Self-check for core/schemas.py. Run: python test_schemas.py"""
import json

from core.schemas import FORM, Spec, check, missing, parse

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
}
spec, errors = parse(json.dumps(good))
assert spec and not errors, errors
assert check(spec, user) == [], check(spec, user)
assert missing(spec) == ["connects_to", "load_case", "mass_limit", "size_limit", "quantity"]

# Form errors: wrong unit, size with 2 sides, a field left out entirely.
bad_form = dict(good, carried_mass={"value": 0.12, "unit": "kg", "status": "given", "evidence": "x"},
                size_limit={"value": [40, 30], "status": "estimated", "evidence": "x"})
del bad_form["quantity"]
spec, errors = parse(json.dumps(bad_form))
assert spec is None and len(errors) == 3, errors

# Rule errors: invented quote, value marked missing, no value but 'given', out of range.
bad_rules = dict(good,
                 part_type={"value": "camera mount", "status": "given", "evidence": "user wants a GoPro cage"},
                 load_case={"value": "crashes", "status": "missing"},
                 connects_to={"status": "given", "evidence": "a mount"},
                 quantity={"value": 0, "status": "estimated", "evidence": "one per drone"},
                 size_limit={"value": [40, 30, 2000], "status": "estimated", "evidence": "fits the frame"})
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

print(f"ok: form + {len(errors)} rule errors caught, e.g. {errors[0]!r}")
