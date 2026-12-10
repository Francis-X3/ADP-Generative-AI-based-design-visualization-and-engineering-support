"""The spec form the spec specialist must fill in, and the code checks run on it.

Two layers, both before Gemma ever sees the spec:
  1. The form (pydantic). Its JSON schema is given to Ollama, so Qwen can only answer in this shape.
  2. check(): rules a form can't express (ranges, evidence present, quotes really from the user).
Every problem comes back as one plain sentence, which is sent to Qwen to fix.
"""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core import data
from core.levels import KEY_DIMS

# given     = the user said it (or accepted our suggestion); evidence = their exact words
# estimated = the specialist worked it out;                  evidence = how
# missing   = not known yet; the orchestrator must ask the user (with a suggestion)
Status = Literal["given", "estimated", "missing"]

SIZE_MAX_MM = 1250      # largest work size in FlowFactory (laser sheet 1250 x 1250 mm)
MASS_MAX_G = 5000       # more than any part on a hobby drone carries
QUANTITY_MAX = 1000


class Text(BaseModel):
    # In the form Ollama gets, every key is required (value may still be null). Optional keys get
    # skipped under forced generation: a real run sent status 'given' with no value, 4 times.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
    value: str | None = None
    status: Status = "missing"
    evidence: str = Field("", description="given: the user's exact words; estimated: how it was worked out")


class Mass(Text):
    value: float | None = None
    unit: Literal["g"] = "g"


class Size(Text):
    value: Annotated[list[float], Field(min_length=3, max_length=3)] | None = None
    unit: Literal["mm"] = "mm"


class Count(Text):
    value: int | None = None


class Cases(Text):
    value: list[str] | None = None


class Dimension(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
    name: str = Field(description="what is measured, e.g. 'hole spacing', 'tube bore', 'wall thickness'")
    value: float
    unit: Literal["mm"] = "mm"
    tolerance: str = Field("", description="only if the user gave one, e.g. 'H7' or '+0.1/-0'; else empty")


class Dims(Text):
    value: list[Dimension] | None = None


class Spec(BaseModel):
    """What the part must do. Nothing about how it is made in detail: that is the BOM's job."""
    part_type: Text = Field(description="the specific kind of part, e.g. camera mount, antenna mount, battery "
                                        "holder, landing gear, motor mount. Never just 'mount'.")
    connects_to: Text = Field(description="the DRONE side it attaches to and how, e.g. '5 inch quad frame, "
                                          "30.5 mm stack, M3 bolts'. NOT the item it holds (that is 'holds').")
    holds: Text = Field(description="the item the part carries, as exactly as the user named it, "
                                    "e.g. 'GoPro Hero 11', 'DJI O3 Air Unit', '4S 1500 mAh LiPo'. "
                                    "Landing gear or arm guards may hold nothing: then 'nothing'.")
    load_case: Cases = Field(description="what it must survive, one or more cases from this menu only: "
                                         + ", ".join(data.load_cases()))
    mounting: Text = Field(description="how it attaches: hole pattern + screw, e.g. '30.5 x 30.5 mm, M3'. Look "
                                       "it up in the mounting patterns list; 'estimated' until the user confirms it")
    made_with: Text = Field(description="manufacturing method and/or material the user wants, e.g. '3D print, "
                                        "PETG', or 'any method' if the user wants all methods compared")
    carried_mass: Mass = Field(description="mass of the item in 'holds', in grams. For arms or landing gear: "
                                           "their share of the whole drone's weight")
    mass_limit: Mass = Field(description="largest allowed mass of ONE finished part itself (not what it holds), "
                                         "in grams. If the user only says 'as light as possible', suggest a number")
    size_limit: Size = Field(description="largest allowed size: length, width, height in mm")
    key_dimensions: Dims = Field(description="the few measures the part must hit, e.g. hole spacing, tube bore, "
                                             "wall thickness, in mm; how many depends on the user's level")
    quantity: Count = Field(description="how many pieces")


# The form given to Ollama ("serialization" = the shape of a complete answer, all keys present).
FORM = Spec.model_json_schema(mode="serialization")


def parse(text: str) -> tuple[Spec | None, list[str]]:
    """Qwen's JSON answer -> Spec, or the reasons it doesn't fit the form."""
    try:
        return Spec.model_validate_json(text), []
    except ValidationError as error:
        return None, [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()]


def _norm(text: str) -> str:
    """Compare quotes ignoring case, spacing, surrounding quote marks and a copied 'user:' label."""
    text = " ".join(text.lower().split()).strip("\"'")
    return text.removeprefix("user:").strip()


def check_fields(form: BaseModel, user_text: str = "") -> list[str]:
    """Rules for every value-with-evidence field of any form (spec, configuration, ...).
    user_text = everything the user said; if given, each 'given' value's evidence must be a quote
    from it (stops invented 'user said ...'). Fields that are not Text (e.g. lists) are skipped."""
    errors = []
    said = _norm(user_text)
    for name, v in form:
        if not isinstance(v, Text):
            continue
        if isinstance(v, Mass) and v.value is not None and not 0 < v.value <= MASS_MAX_G:
            errors.append(f"{name}: {v.value} g is outside 0..{MASS_MAX_G} g")
        empty = v.value in (None, "", [])
        if v.status == "missing":
            if not empty:
                errors.append(f"{name}: status is 'missing' but it has a value; use 'given' or 'estimated'")
            continue
        if empty:
            errors.append(f"{name}: status is '{v.status}' but 'value' is empty; write the value into "
                          "'value' (or use status 'missing' if it is really unknown)")
            continue
        if not v.evidence.strip():
            errors.append(f"{name}: needs evidence (the user's exact words, or how it was estimated)")
        elif v.status == "given" and said and _norm(v.evidence) not in said:
            errors.append(f"{name}: evidence {v.evidence!r} is not what the user said; quote their exact words")
    return errors


def check(spec: Spec, user_text: str = "", level: str = "Maker") -> list[str]:
    """The spec's rules: the field rules above, plus ranges, the load-case menu and key dimensions by level."""
    errors = check_fields(spec, user_text)
    if bad := [c for c in spec.load_case.value or [] if c not in data.load_cases()]:
        errors.append(f"load_case: {bad} not in the menu; use only: {', '.join(data.load_cases())}")
    low, high = KEY_DIMS.get(level, KEY_DIMS["Maker"])
    dims = spec.key_dimensions.value or []
    if spec.key_dimensions.status != "missing" and not low <= len(dims) <= high:
        errors.append(f"key_dimensions: give {low}-{high} for a {level}, got {len(dims)}")
    errors += [f"key_dimensions: {d.name} = {d.value} mm is outside 0..{SIZE_MAX_MM} mm"
               for d in dims if not 0 < d.value <= SIZE_MAX_MM]
    s, q = spec.size_limit, spec.quantity
    if s.value and not all(0 < x <= SIZE_MAX_MM for x in s.value):
        errors.append(f"size_limit: every side must be between 0 and {SIZE_MAX_MM} mm, got {s.value}")
    if q.value is not None and not 1 <= q.value <= QUANTITY_MAX:
        errors.append(f"quantity: {q.value} is outside 1..{QUANTITY_MAX}")
    return errors


def missing(form: BaseModel) -> list[str]:
    """Fields the orchestrator still has to ask the user about (any form)."""
    return [name for name, v in form if isinstance(v, Text) and v.status == "missing"]


def to_confirm(spec: dict) -> list[str]:
    """Values the user must confirm before approval: the mounting pattern is a lookup, never assumed."""
    return [f for f in ("mounting",) if spec.get(f, {}).get("status") == "estimated"]


def design_load(spec: dict) -> dict | None:
    """Code, not a model: the largest load the part must carry = carried weight x the worst case's factor.
    Feeds the FEA in step (f). None until carried_mass and load_case are known."""
    mass, cases = spec.get("carried_mass", {}).get("value"), spec.get("load_case", {}).get("value") or []
    known = [c for c in cases if c in data.load_cases()]
    if not mass or not known:
        return None
    worst = max(known, key=lambda c: data.load_cases()[c]["factor"])
    factor = data.load_cases()[worst]["factor"]
    newton = round(mass / 1000 * 9.81 * factor, 1)
    return {"value": newton, "unit": "N", "status": "estimated",
            "evidence": f"code: {mass:g} g x 9.81 m/s2 x {factor:g} ({worst}, data/load_cases.csv)"}
