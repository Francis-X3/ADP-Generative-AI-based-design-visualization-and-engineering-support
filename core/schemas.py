"""The spec form the spec specialist must fill in, and the code checks run on it.

Two layers, both before Gemma ever sees the spec:
  1. The form (pydantic). Its JSON schema is given to Ollama, so Qwen can only answer in this shape.
  2. check(): rules a form can't express (ranges, evidence present, quotes really from the user).
Every problem comes back as one plain sentence, which is sent to Qwen to fix.
"""
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model, model_validator

from core import data

# given     = the user said it (or accepted our suggestion); evidence = their exact words
# estimated = the specialist worked it out;                  evidence = how
# missing   = not known yet; the orchestrator must ask the user (with a suggestion)
# 'accepted' (2026-12-14): the user said yes to the assistant's suggestion. Kept apart from 'given' so CAD/FEM can
# tell the user's own requirements from suggestions nobody really decided (those can be relaxed).
Status = Literal["given", "accepted", "estimated", "missing"]

TEXT_MAX, EVIDENCE_MAX = 200, 400   # characters; caps a runaway answer (see Text)
# Not universal, so not refusals (2026-12-14): above these the user is asked to confirm (to_confirm).
UNUSUAL = {"carried_mass": 5000, "mass_limit": 5000, "quantity": 1000}
PLACEHOLDERS = {"missing", "unknown", "n/a", "na", "none", "not given", "not known", "-", ""}   # words meaning "no value"


class Text(BaseModel):
    # In the form Ollama gets, every key is required (value may still be null). Optional keys get
    # skipped under forced generation: a real run sent status 'given' with no value, 4 times.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
    # Length caps go into the form Ollama gets: a real run 2026-12-14 repeated one text until the 2048-token
    # limit, 3 times at 70 s each. A cut-off quote is still the user's words, so the quote check holds.
    value: Annotated[str, Field(max_length=TEXT_MAX)] | None = None
    status: Status = "missing"
    evidence: str = Field("", max_length=EVIDENCE_MAX, description="given: the user's exact words; accepted: the user's words of "
                                          "acceptance; estimated: how it was worked out")

    @model_validator(mode="after")
    def _placeholder(self):
        """'missing' written AS the value means no value (real run 2026-12-16: value 'missing', status
        'missing', rejected 3 times). Code clears the word; a real value with status 'missing' is still refused."""
        if self.status == "missing" and isinstance(self.value, str) and self.value.strip().lower() in PLACEHOLDERS:
            self.value = None
        return self


def _unknown(field: Text, known: str = "") -> Text:
    """A 0 is never a real mass or size: the model wrote it for 'unknown' (real run 2026-12-14, 4 rejects in
    a row). Code turns it into 'missing', keeping what is known, so the user gets asked."""
    field.value, field.status = None, "missing"
    field.evidence = f"{known}still needed (the answer had 0 as a placeholder)"
    return field


class Mass(Text):
    value: float | None = None
    unit: Literal["g", "kg"] = Field("g", description="the unit of value as the user gave it; code stores grams")

    @model_validator(mode="after")
    def _zero(self):
        if self.value == 0:
            return _unknown(self)
        if self.unit == "kg":                   # 2026-12-14 (user): code converts instead of refusing a retry
            self.value, self.unit = self.value * 1000, "g"
        return self


class Factor(Text):
    value: float | None = None


class Size(Text):
    value: Annotated[list[float], Field(min_length=3, max_length=3)] | None = None
    unit: Literal["mm"] = "mm"

    @model_validator(mode="after")
    def _zero(self):
        if self.value and 0 in self.value:
            known = ", ".join(f"{side} {v:g} mm" for side, v in zip(("length", "width", "height"), self.value) if v)
            return _unknown(self, f"known: {known}; the rest " if known else "")
        return self


class Count(Text):
    value: int | None = None


class Cases(Text):
    value: list[str] | None = None


class Dimension(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
    name: str = Field(max_length=60, description="what is measured, e.g. 'hole spacing', 'tube bore', 'outer width'")
    value: float
    unit: Literal["mm"] = "mm"
    tolerance: str = Field("", max_length=30, description="only if the user gave one, e.g. 'H7' or '+0.1/-0'; else empty")

    @model_validator(mode="after")
    def _tolerance(self):
        # Real runs 2026-12-20/21: "':[±0.1 mm]'" and "And" were stored. A tolerance is a number or a fit (H7):
        # stray brackets go, and text with no digit is no tolerance.
        t = self.tolerance.strip(" :[]'\"")
        self.tolerance = t if any(c.isdigit() for c in t) else ""
        return self


class Dims(Text):
    value: list[Dimension] | None = None

    @model_validator(mode="after")
    def _zero(self):
        if self.value and any(d.value == 0 for d in self.value):
            self.value = [d for d in self.value if d.value] or None
            if self.value is None:
                return _unknown(self)
        return self


class Interface(BaseModel):
    """One place where the part touches something (2026-12-14, user). The same record serves CAD (where the
    holes or bore go), FEA (role: which faces are held, where the load enters) and manufacturing (hole sizes)."""
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
    name: str = Field(max_length=60, description="which side of the part, e.g. 'wall side', 'shelf side', 'clamp'")
    # Real run 2026-12-21 (baac3509): touches 'screws' for the drone frame side.
    touches: str = Field(max_length=80, description="the object on the other side, e.g. 'brick wall', 'wood board', "
                                                    "'22 mm handlebar', 'phone back'. Never the screws or bolts "
                                                    "that fasten it: those go in 'screw'")
    kind: Literal["screw holes", "bore", "contact face"] = Field(
        description="screw holes: fastened with screws or bolts; bore: wraps around a tube or pin; "
                    "contact face: only rests against it or holds it")
    role: Literal["fixed", "load"] = Field(description="fixed: this side is held still (screwed to the wall, "
                                                       "clamped to the frame); load: the weight comes in here")
    count: int | None = Field(None, description="screw holes: how many; else null")
    diameter: float | None = Field(None, description="mm: the hole or bore diameter; null if unknown")
    spacing: float | None = Field(None, description="mm: distance between hole centres; null if one hole or unknown")
    screw: str | None = Field(None, max_length=40, description="e.g. 'M4', 'wood screw 4 x 30'; null if none")
    # Real run 2026-12-21 (baac3509): "threaded M4" was lost on the way to the CAD.
    # Real run 2026-12-21 (baac3509): "camera on the side face" had no field, so an L could not be told from a plate.
    faces: str = Field("", max_length=60, description="where this side sits or which way it faces, in the user's "
                                                       "words, e.g. 'underside', 'side face', 'hanging down'; '' if "
                                                       "they didn't say")
    threaded: bool = Field(False, description="true only if the user says these holes are threaded or tapped (the "
                                              "screw turns into this part); false: the screw passes through")

    @model_validator(mode="after")
    def _zero(self):                # a 0 is the model's placeholder for unknown, never a real hole (see _unknown)
        for f in ("count", "diameter", "spacing"):
            if getattr(self, f) == 0:
                setattr(self, f, None)
        return self


def interface_text(i: dict) -> str:
    """One line for people: 'wall side: 2 screw holes, d 4.5 mm, 60 mm apart, M4 on brick wall (fixed)'."""
    nums = ", ".join(t for t in (f"d {i['diameter']:g} mm" if i.get("diameter") else "",
                                 f"{i['spacing']:g} mm apart" if i.get("spacing") else "", i.get("screw") or "") if t)
    count = f"{i['count']} " if i.get("count") else ""
    return f"{i['name']}: {count}{i['kind']}{', ' + nums if nums else ''} on {i['touches']} ({i['role']})"


class Interfaces(Text):
    value: Annotated[list[Interface], Field(max_length=8)] | None = None


class Spec(BaseModel):
    """What the part must do. Nothing about how it is made in detail: that is the BOM's job."""
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)   # 'finish' has a default
    part_type: Text = Field(description="the specific kind of part, e.g. phone holder, shelf bracket, "
                                        "camera mount, motor mount. Never just 'mount'.")
    connects_to: Text = Field(description="what it attaches to and how, e.g. '22 mm bike handlebar, clamp', "
                                          "'wall, 2 screws'. NOT the item it holds (that is 'holds').")
    holds: Text = Field(description="the item the part carries, as exactly as the user named it, "
                                    "e.g. 'iPhone 13', 'GoPro Hero 11', 'three books'. "
                                    "A part may hold nothing (a cover, a foot): then 'nothing'.")
    load_case: Cases = Field(description="what it must survive, one or more cases from this menu only: "
                                         + ", ".join(data.load_cases()))
    # The saved name stays 'safety_factor'; it is the LOAD factor (2026-12-16, tester: users read 'safety').
    safety_factor: Factor = Field(description="the LOAD factor: how many times the carried weight the worst load "
                                              "case puts on the part (e.g. hard landing x4). Not a safety margin: "
                                              "the CAD adds that on top. Code suggests it from the load case (a rule "
                                              "of thumb); only fill it if the user states or confirms a factor")
    interfaces: Interfaces = Field(description="every place the part touches something: at least one 'fixed' "
                                               "(how it is held) and one 'load' (where the weight comes in). Hole "
                                               "patterns from the user or the mounting patterns list; 'estimated' "
                                               "until the user states ('given') or confirms ('accepted') them")
    # Real run 2026-12-20: "milled from aluminium" was stored as 'aluminium' and the finish was lost.
    made_with: Text = Field(description="manufacturing method and material in the user's words, keeping the "
                                        "method word, e.g. 'milled aluminium', '3D print, PETG', or 'any method' "
                                        "if the user wants all methods compared. A finish goes in 'finish'")
    finish: Text = Field(default_factory=Text, description="surface finish or coating ONLY if the user names one, in their words, e.g. "
                                     "'powder coated black', 'anodised'. Not named: 'missing' (none); do not ask "
                                     "for it")
    carried_mass: Mass = Field(description="mass ONE piece carries, in grams. If several identical pieces share "
                                           "one load (2 brackets under a shelf board, 4 table legs): the total "
                                           "divided by their number")
    mass_limit: Mass = Field(description="largest allowed mass of ONE finished part itself (not what it holds), "
                                         "in grams. If the user only says 'as light as possible', suggest a number")
    # 2026-12-16 (user): the space the user names (e.g. the gap under a drone), never a machine's bed. Not named
    # = no limit: leave it 'missing' and don't ask. A part too big for a machine is cut into parts instead.
    size_limit: Size = Field(description="the space the part must fit in, ONLY if the user names one: length, "
                                         "width, height in mm. Never a machine's size. Not named: 'missing' (no "
                                         "limit); do not ask for it")
    # Not wall thickness (real run 2026-12-20: asked, answered, lost): the CAD sizes walls from the strength check.
    key_dimensions: Dims = Field(description="the few measures the part must hit, e.g. hole spacing, tube bore, "
                                             "an outer size, in mm; how many depends on the user's level. Never a "
                                             "wall thickness: the CAD sizes walls from the load. Never the size "
                                             "limit's sides: that is a maximum, not a size to hit")
    quantity: Count = Field(description="how many pieces")


# The form given to Ollama ("serialization" = the shape of a complete answer, all keys present).
FORM = Spec.model_json_schema(mode="serialization")

# Changes only (2026-12-14, user): every field is null = unchanged. A spec answer drops from ~600 tokens (20 s)
# to ~100, and a retry repeats only the small part. Code merges, then checks the WHOLE spec as before.
Patch = create_model("Patch", __config__=ConfigDict(json_schema_serialization_defaults_required=True),
                     **{n: (f.annotation | None, Field(None, description=f.description))
                        for n, f in Spec.model_fields.items()})
PATCH_FORM = Patch.model_json_schema(mode="serialization")


def merge(current: dict, answer: str) -> tuple[Spec | None, list[str], list[str]]:
    """A changes-only answer applied to the current spec -> (whole spec, changed field names, errors)."""
    try:
        patch = Patch.model_validate_json(answer)
    except ValidationError as error:
        return None, [], errors_of(error)
    # A 'missing' for a field that already has a value is a slip, not a change: it would wipe a known value.
    # shortcut: a user who wants a value removed must give a new one; add an explicit 'clear' if that's needed.
    changed = [n for n, v in patch if v is not None
               and not (v.status == "missing" and current.get(n, {}).get("value") not in (None, "", []))]
    whole = {n: {"status": "missing"} for n in Spec.model_fields} | \
            {n: v for n, v in current.items() if n in Spec.model_fields} | \
            {n: _cleared(getattr(patch, n).model_dump()) for n in changed}
    try:
        return Spec.model_validate(whole), changed, []
    except ValidationError as error:
        return None, changed, errors_of(error)


def _cleared(field: dict) -> dict:
    """'missing' with a value ('PETG', 1, 'missing'): code clears the value. Real runs 2026-12-16: told to fix
    it, the model sent it back unchanged 3 runs in a row and each write failed. Status 'missing' is what it meant."""
    return field | {"value": None} if field.get("status") == "missing" else field


def slips(answer: str) -> list[str]:
    """Fields the answer marks 'missing' but gives a value (merge() clears them): for the log."""
    try:
        return [n for n, v in json.loads(answer).items()
                if isinstance(v, dict) and v.get("status") == "missing" and v.get("value") not in (None, "", [])]
    except (ValueError, AttributeError):
        return []


def errors_of(error: ValidationError) -> list[str]:
    """A form error as plain sentences ('field.sub: what is wrong'), the way the model gets them to fix."""
    return [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()]


def parse(text: str, form: type[BaseModel] = Spec) -> tuple[BaseModel | None, list[str]]:
    """A model's JSON answer -> the form (spec, purpose, tree, BOM...), or the reasons it doesn't fit.
    One function for every form (audit 2026-12-16: there were four identical copies)."""
    try:
        return form.model_validate_json(text), []
    except ValidationError as error:
        return None, errors_of(error)


# where a quote may be cut into pieces. Real run 2026-12-16: "they are fixed  motor mount…" (two spaces) quoted as
# "they are fixed, motor mount…" was refused; a comma join is fine: every piece must still be their words.
QUOTE_PIECES = re.compile(r"\.\.\.|\u2026|(?<=[.!?;,])\s+")


def _norm(text: str) -> str:
    """Compare quotes ignoring case, spacing, surrounding quote marks and a copied 'user:' label."""
    text = " ".join(text.lower().split()).strip("\"'‘’“”")
    return text.removeprefix("user:").strip()


def _bare(piece: str) -> str:
    """A quoted piece without punctuation at its ends: 'I need 1 piece.' matches '...I need 1 piece, printed'."""
    return _norm(piece).strip(" .,;:!?")


# A label the model puts before the quote: "user said: '...'", "the user said '...'", "User: ...". Real run
# 2026-12-16 (session 00a25300): the words were exact, the label wasn't, 16 rejects in 4 turns. Only the label
# goes: the words after it are still checked one by one, so an invented quote still fails.
LABEL = re.compile(r"^\s*(?:the\s+)?user(?:\s+(?:said|says|wrote|writes))?\s*(?::\s*|(?=[\"'‘“]))", re.I)


def unstored(user_text: str, sections: list[dict]) -> list[str]:
    """The user's sentences that no field quotes (2026-12-21: wall thickness, 'milled', 'threaded', 'deburred',
    'side face' were each said, had no field, and vanished unnoticed). Every value quotes the user's exact words,
    so this is a check on the app's own format, not on product words. Short replies and questions are skipped."""
    said = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", user_text) if s.strip()]
    pieces = [_bare(p) for sec in sections for v in sec.values() if isinstance(v, dict)
              for p in QUOTE_PIECES.split(LABEL.sub("", str(v.get("evidence") or ""), count=1)) if len(_bare(p)) > 3]
    return [s for s in said if len(s.split()) >= 4 and "?" not in s and not any(p in _bare(s) or _bare(s) in p
                                                                                 for p in pieces)]


def quotes(evidence: str, user_text: str) -> bool:
    """True if every piece of the evidence is the user's exact words (pieces: '...', whole sentences)."""
    evidence = LABEL.sub("", evidence, count=1)
    said, pieces = _norm(user_text), [_bare(p) for p in QUOTE_PIECES.split(evidence) if _bare(p)]
    return bool(pieces) and all(p in said for p in pieces)


def check_fields(form: BaseModel, user_text: str = "") -> list[str]:
    """Rules for every value-with-evidence field of any form (spec, configuration, ...).
    user_text = everything the user said; if given, each 'given' value's evidence must be a quote
    from it (stops invented 'user said ...'). Fields that are not Text (e.g. lists) are skipped."""
    errors = []
    said = _norm(user_text)
    for name, v in form:
        if not isinstance(v, Text):
            continue
        if isinstance(v, (Mass, Factor)) and v.value is not None and v.value < 0:
            errors.append(f"{name}: {v.value} can't be negative")
        # Real run 2026-12-14: "about 5 kg of books" was recorded as 5 g, and the design load came out 0.1 N.
        if isinstance(v, Mass) and v.value and (kg := re.search(r"(\d+(?:[.,]\d+)?)\s*kg\b", v.evidence)) \
                and v.value == float(kg[1].replace(",", ".")):
            errors.append(f"{name}: the evidence says {kg[1]} kg, that is {float(kg[1].replace(',', '.')) * 1000:g} g; "
                          "the unit is grams")
        empty = v.value in (None, "", [])
        if v.status == "missing":
            if not empty:
                errors.append(f"{name}: status is 'missing' but it has a value; use 'given', 'accepted' or 'estimated'")
            continue
        if empty:
            errors.append(f"{name}: status is '{v.status}' but 'value' is empty; write the value into "
                          "'value' (or use status 'missing' if it is really unknown)")
            continue
        if not v.evidence.strip():
            errors.append(f"{name}: needs evidence (the user's exact words, or how it was estimated)")
        # Quotes may be shortened with '...' or join sentences in any order (real run 2026-12-14), but every
        # piece must be the user's exact words: invented text is still refused.
        elif v.status in ("given", "accepted") and said and not quotes(v.evidence, user_text):
            errors.append(f"{name}: evidence {v.evidence!r} is not what the user said. Copy only their words, "
                          "character for character, typos included (no label like 'user said', no spelling "
                          "fixes); you may join whole sentences or shorten with '...'. If the user "
                          "accepted the assistant's suggestion, use status 'accepted' and quote their words of "
                          "acceptance")
        # A number the user only said 'okay' to is their acceptance, not their requirement (real run 2026-12-14:
        # a 1500 g limit with evidence 'okay' was 'given'). Counts are skipped: users write 'two'.
        elif v.status == "given" and isinstance(v, (Mass, Size, Dims)) and not re.search(r"\d", v.evidence):
            errors.append(f"{name}: evidence {v.evidence!r} has no number, so the user didn't state this value: if "
                          "they accepted the assistant's suggestion, use status 'accepted'; if you worked it out, 'estimated'")
    return errors


def _grams(text: str) -> list[float]:
    """Masses written in a text, in grams: '1.2 kg' -> 1200, '120 g' -> 120."""
    return [float(n.replace(",", ".")) * (1000 if unit.lower() == "kg" else 1)
            for n, unit in re.findall(r"(\d+(?:[.,]\d+)?)\s*(kg|g)\b", text, re.I)]


ALL_WORDS = re.compile(r"\b(all|both|every\w*|each)\b", re.I)


def _value_in(value, evidence: str) -> bool:
    """Does the quote state this value? A number of it, or (for text) one of its longer words."""
    said, text = _norm(evidence), str(value)
    numbers = re.findall(r"\d+(?:\.\d+)?", text)
    if numbers:
        return any(re.search(rf"(?<![\d.]){re.escape(f'{float(n):g}')}(?![\d])", said) for n in numbers)
    return any(w in said for w in re.findall(r"[a-z]{4,}", text.lower()))


def reused_quotes(form: BaseModel, changed: set[str] | None = None) -> tuple[list[str], list[str]]:
    """(errors, old) for one quote used as evidence for several fields. Fine when each field's own value is in
    it ("a 500 g payload box": holds AND carried_mass, real run 2026-12-16). Not fine for an acceptance like
    "yes accesptable" that states neither value. Only fields changed in this write are errors; old ones (from
    before this rule) come back as 'old', to confirm with the user, never to block the write."""
    by_quote: dict[str, list[tuple[str, Text]]] = {}
    for name, v in form:
        if isinstance(v, Text) and v.status in ("given", "accepted") and not ALL_WORDS.search(v.evidence or ""):
            key = re.sub(r"^\s*\d+[.)]\s*", "", _norm(v.evidence or ""))
            by_quote.setdefault(key, []).append((name, v))
    errors, old = [], []
    for key, fields in by_quote.items():
        bad = [n for n, v in fields if not _value_in(v.value, v.evidence)]
        if len(fields) < 2 or not key or not bad:
            continue
        names = " and ".join(n for n, _ in fields)
        if mine := [n for n in bad if changed is None or n in changed]:
            errors.append(f"{', '.join(mine)}: the evidence {fields[0][1].evidence!r} is also used for "
                          f"{names} and doesn't state this value. Quote the user's words that state it; if they "
                          "never said it, set status 'missing' AND value null, so it is asked")
        else:
            old.append(f"{names} both rest on {fields[0][1].evidence!r}")
    return errors, old




def check(spec: Spec, user_text: str = "", changed: set[str] | None = None) -> list[str]:
    """The spec's rules: the field rules above, plus ranges, the load-case menu and key dimensions by level.
    changed: the fields this write changed; rules added after a session started judge only those (real run
    2026-12-16: old answers failed every new write and the session was stuck). None = judge every field."""
    errors = check_fields(spec, user_text) + reused_quotes(spec, changed)[0]
    new = lambda *names: changed is None or any(n in changed for n in names)   # rules added later: never on old values
    v = spec.carried_mass
    # Real run 2026-12-16: carried_mass 20 g with the reason "approx. 120 g per rotor arm": a value must be a
    # number its own reason gives. One right answer, so code checks it.
    if new("carried_mass") and v.value and (said_g := _grams(v.evidence)) and \
            not any(abs(v.value - g) <= 0.01 * g for g in said_g):
        errors.append(f"carried_mass: {v.value:g} g is not a number its evidence gives "
                      f"({', '.join(f'{g:g} g' for g in said_g)}). Write the working in the evidence so the result is "
                      f"in it, e.g. 'drone 1200 g x 2 thrust / 6 arms = 400 g', or use the number it gives")
    if bad := [c for c in spec.load_case.value or [] if c not in data.load_cases()]:
        errors.append(f"load_case: {bad} not in the menu; use only: {', '.join(data.load_cases())}")
    # How many key dimensions per level is guidance in the prompt (levels.py), not a refusal (2026-12-14).
    dims = spec.key_dimensions.value or []
    sides = spec.interfaces.value or []
    roles = {i.role for i in sides}
    # Physics, so universal: a part nothing holds can't be checked for strength, and a carried weight must
    # come in somewhere. CAD places the holes from these; FEA uses them as supports and load faces.
    if sides and "fixed" not in roles:
        errors.append("interfaces: none is 'fixed'; say how the part is held (screwed, clamped, resting on...)")
    if sides and spec.carried_mass.value and "load" not in roles:
        errors.append("interfaces: none has role 'load'; say where the carried weight comes in")
    if spec.interfaces.status == "given" and any(i.count or i.diameter or i.spacing for i in sides) \
            and not re.search(r"\d", spec.interfaces.evidence):
        errors.append("interfaces: the numbers aren't in the user's words; if you looked them up, use 'estimated'")
    if (f := spec.safety_factor.value) is not None and f < 1:
        errors.append(f"safety_factor: {f:g} would design for less than the load; it must be 1 or more")
    errors += [f"key_dimensions: {d.name} = {d.value} mm must be more than 0" for d in dims if d.value <= 0]
    s, q = spec.size_limit, spec.quantity
    if s.value and not all(x > 0 for x in s.value):
        # Real run 2026-12-14: a 1250 mm cap here fought the auditor over the user's "4000". Large is not wrong:
        # it is asked (to_confirm), and CAD checks the real machines.
        errors.append(f"size_limit: every side must be more than 0 mm, got {s.value}")
    if q.value is not None and q.value < 1:
        errors.append(f"quantity: {q.value} must be 1 or more")
    # 2026-12-21: the lab's tooling sheet has taps M3 to M12. A thread it can't cut is asked about now, in the spec,
    # not found later by a CAD that can't change the screw.
    taps = data.tool("Thread Taps")
    for i in sides if new("interfaces") and taps and taps["sizes"] else []:
        m = re.search(r"\bM(\d+(?:\.\d)?)(?![\d.])", i.screw or "")
        if i.threaded and m and not min(taps["sizes"]) <= float(m[1]) <= max(taps["sizes"]):
            errors.append(f"interfaces: {i.name} wants a threaded M{m[1]}; the lab's taps are M{min(taps['sizes']):g} "
                          f"to M{max(taps['sizes']):g} (lab tooling sheet): ask the user for a thread in that range, "
                          "or a through hole with a nut")
    return errors


def missing(form: BaseModel) -> list[str]:
    """Fields the orchestrator still has to ask the user about (any form)."""
    return [name for name, v in form if isinstance(v, Text) and v.status == "missing"]


def to_confirm(spec: dict) -> dict[str, str]:
    """Values the user must confirm before approval, each with why. Not universal, so asked, never assumed
    (2026-12-14): looked-up interfaces, the rule-of-thumb load factor, unusually large numbers."""
    get = lambda f: spec.get(f, {})
    ask = {}
    if get("interfaces").get("status") == "estimated":
        ask["interfaces"] = ("these are looked up or worked out, ask them to check them on their part: "
                             + "; ".join(map(interface_text, get("interfaces")["value"] or [])))
    if get("safety_factor").get("status") == "estimated":
        ask["safety_factor"] = (f"load factor {get('safety_factor')['value']:g} x is a rule of thumb "
                                f"({get('safety_factor')['evidence']}); the CAD adds a safety margin on top")
    for f, high in UNUSUAL.items():
        if isinstance(v := get(f).get("value"), (int, float)) and v > high and get(f).get("status") not in ("given", "accepted"):
            ask[f] = f"{v:g} is unusually large for a lab part: ask them whether it is right"
    if clash := face_conflicts(spec):
        ask["size_limit"] = "; ".join(clash)
    return ask


def face_conflicts(spec: dict) -> list[str]:
    """Holes that need a bigger face than the size limit allows, with any method (real run 2026-12-14: screws
    200 mm apart need a 214.8 mm face, the limit was 200 mm; found only at CAD, after 47 minutes). Checked here,
    while the spec is open. The method isn't chosen yet: only a clash with every method's rules counts."""
    from core import cad, features              # here: both import this module
    faces = (spec.get("interfaces") or {}).get("value") or []
    if not (spec.get("size_limit") or {}).get("value") or not all(isinstance(i, dict) for i in faces):
        return []                               # nothing to check, or an older spec with interfaces as text
    rules = data.method_rules()
    mildest = min(rules, key=lambda m: (rules[m]["edge_factor"], rules[m]["hole_extra_mm"]))   # smallest faces:
    return cad.conflicts(spec, features.features(spec, mildest)[0])                         # it clashes = all do


def suggest_factor(spec: dict, cases_changed: bool = False) -> dict | None:
    """Code's suggestion for the load factor: the worst load case's rule of thumb from data/load_cases.csv.
    Only while the user hasn't stated or confirmed a factor; the user is then asked (to_confirm).
    cases_changed: the load cases changed in this write. A confirmed factor below the new worst case is asked
    again (audit 2026-12-16: 1.5 accepted for 'static load', then 'drop' (8x) added: the load stayed at 1.5x).
    Only on that change, so a user who re-confirms their lower factor is not asked again and again."""
    cases = [c for c in spec.get("load_case", {}).get("value") or [] if c in data.load_cases()]
    if not cases:
        return None
    worst = max(cases, key=lambda c: data.load_cases()[c]["factor"])
    factor, mine = data.load_cases()[worst]["factor"], spec.get("safety_factor", {})
    if mine.get("status") in ("given", "accepted"):
        if not cases_changed or (mine.get("value") or 0) >= factor:
            return None
        return {"value": factor, "status": "estimated",
                "evidence": f"rule of thumb for {worst}, data/load_cases.csv, not verified; was {mine['value']:g} "
                            f"before {worst} was added"}
    return {"value": factor, "status": "estimated",
            "evidence": f"rule of thumb for {worst}, data/load_cases.csv, not verified"}


def design_load(spec: dict) -> dict | None:
    """Code, not a model: the load the part must carry = carried weight x 9.81 x the load factor.
    Feeds the FEA later. None until both are known."""
    mass, factor = spec.get("carried_mass", {}).get("value"), spec.get("safety_factor", {})
    if not mass or not factor.get("value"):
        return None
    newton = mass / 1000 * 9.81 * factor["value"]
    newton = round(newton, 1 if newton >= 1 else 3)     # 3 g x 1.5 was 0.0 N at 1 decimal (2026-12-16)
    return {"value": newton, "unit": "N", "status": "estimated",
            "evidence": f"code: {mass:g} g x 9.81 m/s2 x {factor['value']:g} (load factor, {factor.get('status')})"}
