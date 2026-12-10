"""The configuration stage: which kind of drone (Level 0 of the BOM tree). Decided 2026-12-10.

Path 1 (design a drone): the mission is asked, then 2-3 configurations from data/configurations.csv are
         ranked, one recommended; the user picks.
Path 2 (make one part):  the user's own drone is recorded (type, size, the part); nothing is chosen.
The specialist judges (ranking, reasons); code checks the hard facts (types exist, hover).
"""
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core import data
from core.schemas import Mass, Text, check_fields, missing

MIN_OPTIONS, MAX_OPTIONS = 2, 3


class _Form(BaseModel):
    # Every key required in the form Ollama gets (optional keys get skipped, see core/schemas.py).
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class Option(_Form):
    type: str = Field(description="exactly one 'type' from the configurations list, e.g. 'quadplane'")
    reason: str = Field(description="one line: why it fits (or fits less well) THIS mission")


class Mission(_Form):
    """Path 1. Options stay empty until every mission fact is known."""
    payload: Text = Field(description="what the drone carries, e.g. 'GoPro Hero 11', 'parcel', 'nothing'")
    payload_mass: Mass = Field(description="mass of the payload in grams")
    endurance: Text = Field(description="flight time in minutes or range in km, e.g. '20 min' or '5 km'")
    takeoff_landing: Text = Field(description="where it takes off and lands, e.g. 'small yard', 'open field'")
    hover: Text = Field(description="'yes' if it must hold still in the air (filming, inspection), else 'no'")
    options: list[Option] = Field(description="2-3 configurations ranked best first. EMPTY while any mission "
                                              "field is still missing")
    recommended_reason: str = Field(description="why the first option is recommended; empty while options are empty")


class OwnDrone(_Form):
    """Path 2. Recorded, not designed."""
    drone_type: Text = Field(description="the user's drone as exactly one 'type' from the configurations list, "
                                         "e.g. '5 inch quad' -> 'quadcopter'")
    drone_size: Text = Field(description="its size class as the user said it, e.g. '5 inch', '250 mm', or "
                                         "'unknown' if the user says they don't know")
    part: Text = Field(description="the part the user wants to make, e.g. 'camera mount', 'arm'")


MISSION_FORM = Mission.model_json_schema(mode="serialization")
OWN_DRONE_FORM = OwnDrone.model_json_schema(mode="serialization")


def parse(text: str, form: type[BaseModel]) -> tuple[BaseModel | None, list[str]]:
    try:
        return form.model_validate_json(text), []
    except ValidationError as error:
        return None, [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()]


def table() -> str:
    """The configurations list as the specialist sees it, one line per type."""
    return "\n".join(f"- {t}: hover {c['hover']}, cruise efficiency {c['cruise']}, launch {c['launch']}. "
                     f"Pros: {c['pros']}. Cons: {c['cons']}." for t, c in data.configurations().items())


def check_mission(m: Mission, user_text: str = "") -> list[str]:
    errors = check_fields(m, user_text)
    if m.hover.status != "missing" and m.hover.value not in ("yes", "no"):
        errors.append(f"hover: value must be 'yes' or 'no', got {m.hover.value!r}")
    types = [o.type for o in m.options]
    if missing(m):
        if types:
            errors.append(f"options: leave them empty while {', '.join(missing(m))} is still missing")
        return errors
    if not MIN_OPTIONS <= len(types) <= MAX_OPTIONS or len(set(types)) != len(types):
        errors.append(f"options: give {MIN_OPTIONS}-{MAX_OPTIONS} different configurations, got {types}")
    known = data.configurations()
    for t in types:
        if t not in known:
            errors.append(f"options: {t!r} is not in the configurations list. Use one of: {', '.join(known)}")
        elif m.hover.value == "yes" and known[t]["hover"] == "no":      # a hard fact, checked by code
            errors.append(f"options: {t!r} can't hover, but the mission needs hovering")
    if types and not m.recommended_reason.strip():
        errors.append("recommended_reason: say why the first option is recommended")
    return errors


def check_own_drone(d: OwnDrone, user_text: str = "") -> list[str]:
    errors = check_fields(d, user_text)
    known = data.configurations()
    if d.drone_type.status != "missing" and d.drone_type.value not in known:
        errors.append(f"drone_type: {d.drone_type.value!r} is not in the configurations list. "
                      f"Use one of: {', '.join(known)}")
    return errors
