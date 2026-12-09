"""
Stage 3a: Parts list (requirements sheet -> parts to make, buy, or reuse).

Run on the Pod with the venv active, from /workspace, after stage 2:
    python stage3_parts.py

Needs in /workspace: gear_check.py (for gear products)
Reads:  /workspace/output/requirements.json   (from stage 2)
Writes: /workspace/output/parts.json          (for stage 3b, process selection)

The model proposes the parts list. Code then checks it:
- every part to be made has a size, IDs are unique, interfaces point to real parts
- items from the requirements sheet are covered
- planetary gear numbers pass gear_check.py, and the ring fits the size limit
Errors go back to the model automatically; you review and confirm the result.
"""

import json
import re
from pathlib import Path
from typing import Literal, Optional

import ollama
from pydantic import BaseModel, Field, ValidationError, model_validator

from gear_check import check_planetary

MODEL = "qwen3.8:27b"
IN_FILE = Path("/workspace/output/requirements.json")
OUT_FILE = Path("/workspace/output/parts.json")
DEBUG_DIR = Path("/workspace/output/debug")   # raw model output of each attempt
MAX_FIX_ATTEMPTS = 3
ASSUMED_EFFICIENCY = 0.7   # rough value for a printed planetary stage; verify by test
HOUSING_WALL_MM = 5.0      # rough allowance around the ring gear for the size check


class Size(BaseModel):
    x: float = Field(gt=0)
    y: float = Field(gt=0)
    z: float = Field(gt=0)


class Part(BaseModel):
    id: str
    name: str
    quantity: int = Field(ge=1)
    source: Literal["make", "buy", "existing"]
    function: str
    size_mm: Optional[Size] = None
    material: Optional[str] = None
    interfaces: list[str]
    notes: str = ""

    @model_validator(mode="before")
    @classmethod
    def drop_empty_size_for_bought_parts(cls, data):
        if isinstance(data, dict) and data.get("source") != "make":
            size = data.get("size_mm")
            if isinstance(size, dict) and any((v or 0) <= 0 for v in size.values()):
                data["size_mm"] = None
        return data

    @model_validator(mode="after")
    def made_parts_need_size(self):
        if self.source == "make" and self.size_mm is None:
            raise ValueError(f"Part '{self.id}' is made in the lab but has no size_mm")
        return self


class PlanetarySet(BaseModel):
    z_sun: int = Field(ge=6)
    z_planet: int = Field(ge=6)
    z_ring: int = Field(ge=12)
    n_planets: int = Field(ge=2, le=6)
    module_mm: float = Field(gt=0)


class PartsList(BaseModel):
    parts: list[Part]
    planetary_gear_set: Optional[PlanetarySet] = None
    assumptions: list[str]


SYSTEM_PROMPT = """You turn a confirmed requirements sheet into a parts list for fabrication.
Rules:
- source: "make" for parts produced in the lab, "buy" for standard parts
  (screws, nuts, bearings, pins, shafts, springs, motors, electronics),
  "existing" for things the user already has or that the product attaches to.
- Never plan to make a standard part that can be bought.
- size_mm: approximate bounding box (x, y, z) for every "make" part. Use the
  sheet's dimensions; keep the assembly within any maximum size given.
- material: use the sheet's material for made parts unless a part clearly needs
  something else (e.g. steel pins); explain any change in notes.
- interfaces: ids of the parts this part connects to. Use short ids like "sun_gear".
- If the product contains a planetary gear set, fill planetary_gear_set:
  ring = sun + 2 * planet; (sun + ring) must be divisible by the number of planets;
  carrier ratio = 1 + ring / sun. Choose the ratio from the required output speed
  and torque, and a module suitable for the material and process.
  Otherwise leave planetary_gear_set null.
- assumptions: only what you assumed. Do not claim calculations you did not show.
Answer only with the JSON object."""


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", text.lower()))


def find_dimension(req: dict, *keywords: str) -> Optional[float]:
    for d in req.get("dimensions", []):
        name = d["feature"].lower()
        if all(k in name for k in keywords) and d.get("value") is not None:
            return d["value"]
    return None


def check_parts(pl: PartsList, req: dict) -> tuple[list[str], list[str], dict]:
    """Return (errors for the model to fix, warnings for the user, gear report)."""
    errors, warnings, gear_report = [], [], {}
    ids = [p.id for p in pl.parts]

    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        errors.append(f"Duplicate part ids: {sorted(duplicates)}")
    for p in pl.parts:
        unknown = [i for i in p.interfaces if i not in ids]
        if unknown:
            errors.append(f"Part '{p.id}' connects to unknown ids {unknown}")

    # Coverage: each item named in stage 2 should appear somewhere in the list
    all_text = " ".join(f"{p.name} {p.function} {p.notes}" for p in pl.parts)
    for item in req.get("parts_identified", []):
        if not words(item) & words(all_text):
            warnings.append(f"'{item}' from the requirements sheet is not in the list")

    # Gears: verified by code, never trusted from the model
    g = pl.planetary_gear_set
    if g:
        gear_report = check_planetary(g.z_sun, g.z_planet, g.z_ring,
                                      g.n_planets, g.module_mm)
        errors += [f"Gear set: {e}" for e in gear_report["errors"]]

        max_dia = find_dimension(req, "max", "diameter")
        ring_outer = g.module_mm * g.z_ring + 2 * HOUSING_WALL_MM
        gear_report["estimated_housing_diameter_mm"] = ring_outer
        if max_dia and ring_outer > max_dia:
            errors.append(f"Ring gear plus housing walls (~{ring_outer:.0f} mm) "
                          f"exceeds the maximum diameter of {max_dia:.0f} mm")

        ratio = gear_report["ratio_carrier_output"]
        out_speed = find_dimension(req, "output", "speed")
        out_torque = find_dimension(req, "output", "torque")
        if out_speed:
            gear_report["motor_speed_rpm"] = out_speed * ratio
        if out_torque:
            gear_report["motor_torque_needed_Ncm"] = round(
                out_torque / (ratio * ASSUMED_EFFICIENCY), 1)
            warnings.append(
                f"Motor must deliver ~{gear_report['motor_torque_needed_Ncm']} Ncm "
                f"while running at {gear_report.get('motor_speed_rpm', '?')} rpm "
                f"(assumes {ASSUMED_EFFICIENCY:.0%} gear efficiency). Check this "
                "against the motor's torque curve, not its holding torque.")
    return errors, warnings, gear_report


def ask_model(req: dict, corrections: list[str],
              previous: Optional[str] = None) -> PartsList:
    """Ask for the parts list; send validation and check errors back to the model."""
    user = "Requirements sheet:\n" + json.dumps(req, indent=1)
    if corrections:
        user += "\n\nCorrections from the user:\n- " + "\n- ".join(corrections)
    if previous:
        user += "\n\nPrevious parts list:\n" + previous
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user}]

    for attempt in range(1, MAX_FIX_ATTEMPTS + 1):
        response = ollama.chat(
            model=MODEL, messages=messages,
            format=PartsList.model_json_schema(),
            think=True,          # reasoning helps with gear numbers and sizes
            options={"temperature": 0, "num_ctx": 16384},
        )
        content = response["message"]["content"]
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        (DEBUG_DIR / f"stage3_attempt{attempt}.json").write_text(content)
        try:
            pl = PartsList.model_validate_json(content)
            errors, _, _ = check_parts(pl, req)
        except ValidationError as e:
            pl = None
            errors = [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
                      for err in e.errors()]
        if not errors:
            return pl
        print(f"(attempt {attempt}: {len(errors)} problem(s) found, asking the model to fix)")
        for e in errors:
            print(f"   - {e}")
        messages += [{"role": "assistant", "content": content},
                     {"role": "user", "content":
                      "Fix these problems and return the full corrected list:\n- "
                      + "\n- ".join(errors)}]
    raise RuntimeError("The model could not produce a valid parts list. "
                       "Check the problems above or simplify the request.")


def show(pl: PartsList, warnings: list[str], gear_report: dict) -> None:
    print("\n=== Parts list ===")
    print(f"{'ID':18} {'Qty':>3}  {'Source':8} {'Size (mm)':16} {'Material':10} Name")
    for p in pl.parts:
        size = (f"{p.size_mm.x:g}x{p.size_mm.y:g}x{p.size_mm.z:g}"
                if p.size_mm else "-")
        print(f"{p.id:18} {p.quantity:>3}  {p.source:8} {size:16} "
              f"{(p.material or '-'):10} {p.name}")
    for p in pl.parts:
        if p.notes:
            print(f"  note {p.id}: {p.notes}")

    if pl.planetary_gear_set:
        g = pl.planetary_gear_set
        print("\n=== Planetary gear set (checked by gear_check.py) ===")
        print(f"Teeth: sun {g.z_sun}, planets {g.n_planets} x {g.z_planet}, "
              f"ring {g.z_ring}; module {g.module_mm} mm")
        print(f"Ratio {gear_report['ratio_carrier_output']:.2f} : 1, "
              f"center distance {gear_report['center_distance_mm']} mm, "
              f"pitch diameters {gear_report['pitch_diameters_mm']}")
        print(f"Estimated housing diameter: "
              f"{gear_report['estimated_housing_diameter_mm']:.0f} mm")
        if "motor_speed_rpm" in gear_report:
            print(f"Motor speed needed: {gear_report['motor_speed_rpm']:.0f} rpm")

    if pl.assumptions:
        print("\nAssumptions:")
        for a in pl.assumptions:
            print(f"  - {a}")
    if warnings:
        print("\nWarnings:")
        for w in warnings:
            print(f"  ! {w}")


def main() -> None:
    req = json.loads(IN_FILE.read_text())
    print(f"Read requirements for: {req['product']}")
    print("Generating parts list... (this can take a minute)")

    corrections: list[str] = []
    pl = ask_model(req, corrections)
    while True:
        _, warnings, gear_report = check_parts(pl, req)
        show(pl, warnings, gear_report)
        reply = input("\nType 'ok' to confirm, or describe a correction:\n> ").strip()
        if reply.lower() == "ok":
            break
        corrections.append(reply)
        print("Updating parts list...")
        pl = ask_model(req, corrections, previous=pl.model_dump_json())

    result = pl.model_dump()
    result["gear_report"] = gear_report
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(result, indent=2))
    print(f"\nConfirmed and saved to {OUT_FILE}")
    print("Stage 3a is complete. Stage 3b (process selection) will read this file.")


if __name__ == "__main__":
    main()
