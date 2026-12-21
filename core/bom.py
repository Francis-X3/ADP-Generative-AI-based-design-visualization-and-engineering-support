"""The BOM form the BOM specialist fills in, its code checks, and the method comparison.

Who does what (judgement = specialist, one right answer = code):
  specialist: part size and volume estimate, which methods can make the shape and why,
              strength / time ratings, hardware per method, the recommendation
  code:       mass, stock profile and machine fit, always from data/, never from a model
"""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from core import data

METHODS = ("3D printing", "milling", "laser cutting")
Process = Literal["3D printing", "milling", "laser cutting"]
Rating = Literal["low", "medium", "high"]
SAW_ALLOWANCE_MM = 5          # extra length per milled piece, for sawing and facing the ends
# 'Not possible' must be about the shape. A real run ruled out milling for a missing M4 screw.
NOT_SHAPE = re.compile(r"catalog|hardware|insert|screw|bolt|\bM\d", re.IGNORECASE)


class _Form(BaseModel):
    # Every key required in the form Ollama gets (optional keys get skipped, see core/schemas.py).
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class HardwareLine(_Form):
    item: str = Field(description="id from the hardware catalog, e.g. 'screw_m3x8'")
    quantity: int
    purpose: str = Field(description="what it fastens, e.g. 'mount to frame top plate'")


class MethodOption(_Form):
    process: Process
    material: str = Field(description="a material the lab has for this method, e.g. 'PETG'")
    possible: bool = Field(description="can this method make this part's shape at all?")
    reason: str = Field(description="why it is possible or not")
    strength: Rating | None = Field(None, description="judgement, not measured")
    time: Rating | None = Field(None, description="production time, judgement: low = fast")
    rating_reason: str = Field("", description="one line: why these strength and time ratings")
    hardware: list[HardwareLine] = Field([], description="mounting hardware needed with THIS method")


class Bom(_Form):
    part_size_mm: Annotated[list[float], Field(min_length=3, max_length=3)] = Field(
        description="estimated length, width, height of the finished part in mm, within the spec's size_limit")
    volume_cm3: float = Field(description="estimated material volume of the finished part in cm3")
    volume_reason: str = Field(description="how the volume was estimated")
    methods: list[MethodOption] = Field(description="exactly one entry for each: 3D printing, milling, laser cutting")
    recommended: Process
    recommended_reason: str


FORM = Bom.model_json_schema(mode="serialization")


def _value(spec: dict, field: str):
    return (spec.get(field) or {}).get("value")


def _lab_row(m: MethodOption) -> dict | None:
    """The FlowFactory row for this method's material, or None if the lab doesn't have it."""
    return next((r for r in data.find(m.material) if r["process"] == m.process), None)


def check(bom: Bom, spec: dict) -> list[str]:
    """Rules the form can't express, as sentences for the specialist."""
    errors = []
    processes = [m.process for m in bom.methods]
    if sorted(processes) != sorted(METHODS):
        errors.append(f"methods: need exactly one entry each for {', '.join(METHODS)}, got {processes}")
    limit = _value(spec, "size_limit")
    if any(x <= 0 for x in bom.part_size_mm):
        errors.append("part_size_mm: every side must be above 0")
    elif limit and not all(p <= s for p, s in zip(sorted(bom.part_size_mm), sorted(limit))):
        errors.append(f"part_size_mm {bom.part_size_mm} is bigger than the spec's size_limit {limit}")
    box = bom.part_size_mm[0] * bom.part_size_mm[1] * bom.part_size_mm[2] / 1000
    if not 0 < bom.volume_cm3 <= box:
        errors.append(f"volume_cm3 {bom.volume_cm3} must be above 0 and at most the part's box ({box:.1f} cm3)")
    wanted = str(_value(spec, "made_with") or "").lower()
    for m in bom.methods:
        if not m.possible and (NOT_SHAPE.search(m.reason) or (wanted and wanted in m.reason.lower())):
            errors.append(f"{m.process}: 'not possible' must be about the shape only, not the user's material "
                          "or hardware. Judge it with this method's own lab material and the closest catalog parts")
        if not _lab_row(m):
            errors.append(f"{m.process}: the lab has no {m.material!r} for this method. Options: {data.options()}")
        if m.possible and not (m.strength and m.time and m.rating_reason.strip()):
            errors.append(f"{m.process}: a possible method needs strength, time and rating_reason")
        for h in m.hardware:
            if h.item not in data.hardware():
                errors.append(f"{m.process}: hardware {h.item!r} is not in the catalog. "
                              f"Use one of: {', '.join(data.hardware())}")
            if not 1 <= h.quantity <= 100:
                errors.append(f"{m.process}: quantity of {h.item} must be 1..100")
    if not any(m.process == bom.recommended and m.possible for m in bom.methods):
        errors.append(f"recommended {bom.recommended!r} must be one of the methods marked possible")
    return errors


def stock_profile(size_mm: list[float]) -> tuple[float, float, float] | None:
    """Smallest aluminium profile in stock that the part fits into, and the length to cut (mm)."""
    a, b, c = sorted(size_mm)
    fitting = [(p, q) for p, q in (sorted(x) for x in data.profiles()) if p >= a and q >= b]
    if not fitting:
        return None
    p, q = min(fitting, key=lambda pq: pq[0] * pq[1])
    return p, q, c + SAW_ALLOWANCE_MM


def tolerance(spec: dict, process: str, machine: str | None = None) -> str:
    """The spec's tightest number tolerance against the method's machine precision (lab machine sheet, 2026-12-21:
    mills about 0.01 mm, laser 0.1 mm). '' when the spec has no tolerance.
    shortcut: fits like 'H7' need the ISO 286 tables, so they are named, not compared; add the table if fits come up."""
    dims = [(d["name"], d["tolerance"]) for d in _value(spec, "key_dimensions") or [] if d.get("tolerance")]
    nums = [(float(n), name, t) for name, t in dims if not re.match(r"^[A-Za-z]{1,2}\d", t.strip())
            for n in re.findall(r"\d+(?:\.\d+)?", t) if float(n) > 0]
    fits = [f"{name} {t}" for name, t in dims if re.match(r"^[A-Za-z]{1,2}\d", t.strip())]
    lab = data.machines()
    held = (lab.get(machine) or {}).get("precision_mm") or min(
        (m["precision_mm"] for m in lab.values() if m["process"] == process and m["precision_mm"]), default=None)
    out = []
    if nums:
        tight, name, t = min(nums)
        out.append(f"tightest: {name} {t}; " + (f"the lab's {process} precision is not in the machine sheet: ask"
                                                 if held is None else
                                                 f"too tight for {process} (holds about {held:g} mm)" if tight < held
                                                 else f"{process} holds about {held:g} mm: fine"))
    if fits:
        out.append(f"fits {', '.join(fits)}: check against ISO 286 with the lab")
    return "; ".join(out)


def compare(bom: Bom, spec: dict) -> list[dict]:
    """One row per method with numbers calculated by code: machine fit, stock, mass per piece."""
    rows = []
    for m in bom.methods:
        row = {"method": m.process, "material": m.material, "possible": m.possible, "reason": m.reason,
               "strength": m.strength, "time": m.time, "rating_reason": m.rating_reason,
               "recommended": m.process == bom.recommended}
        lab = _lab_row(m)
        if not (m.possible and lab):
            rows.append(row)
            continue
        same = [n for n in lab["machines"] if data.machines().get(n, {}).get("process") == m.process]
        fit = {n: data.fits(bom.part_size_mm, n) for n in same}
        row["machine"] = (next((n for n, ok in fit.items() if ok), None)
                          or ("size unknown" if None in fit.values() else "none fits"))
        # Milling: the lab's alloy (FlowFactory row); otherwise the material the specialist named.
        named = lab["material"] if m.process == "milling" else m.material
        row["part_g"] = data.mass(bom.volume_cm3, named) or data.mass(bom.volume_cm3, lab["material"])
        # For CAD/FEA (2026-12-14): typical values, confirmed by the user when they approve the method.
        row["values"] = data.properties(named, m.process) or data.properties(lab["material"], m.process)
        if m.process == "milling" and "EN AW-2007" in lab["material"]:
            stock = stock_profile(bom.part_size_mm)
            row["stock"] = (f"{stock[0]:g} x {stock[1]:g} mm profile, {stock[2]:g} mm long" if stock
                            else "no profile in stock is big enough")
        row["tolerance"] = tolerance(spec, m.process, row["machine"])
        items = [(data.hardware()[h.item], h.quantity) for h in m.hardware if h.item in data.hardware()]
        row["hardware"] = ", ".join(f"{n} x {h['name']}" for h, n in items)
        row["hardware_g"] = round(sum(h["mass_g"] * n for h, n in items), 1)
        if row["part_g"] is not None:
            row["total_g"] = round(row["part_g"] + row["hardware_g"], 1)
            limit = _value(spec, "mass_limit")              # part + its hardware, per piece
            row["over_mass_limit"] = bool(limit and row["total_g"] > limit)
        rows.append(row)
    return rows
