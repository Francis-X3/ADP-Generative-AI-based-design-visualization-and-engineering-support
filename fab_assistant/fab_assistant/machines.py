"""
Load and check machines.json, and filter machines that can physically make a part.

    python machines.py          # validates the file and prints a summary

The filter is plain code on purpose: size and material limits are facts,
so the LLM only chooses among machines that already passed these checks.
"""

import json
from itertools import permutations
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel

DB_FILE = Path(__file__).with_name("machines.json")


class Machine(BaseModel):
    id: str
    name: str
    process: str
    data_status: Literal["real", "placeholder"]
    source: str
    available: bool
    requires_supervision: bool
    work_envelope_mm: dict[str, Optional[float]]
    materials: list[str]
    tolerance_mm: Optional[float]
    min_feature_mm: Optional[float]
    process_params: dict
    design_rules: list[str]
    notes: str = ""


class MachineDB(BaseModel):
    schema_version: str
    facility: str
    machines: list[Machine]


def load_db(path: Path = DB_FILE) -> MachineDB:
    return MachineDB.model_validate(json.loads(path.read_text()))


def fits(machine: Machine, size_mm: tuple[float, float, float]) -> Optional[bool]:
    """True/False if the part's bounding box fits; None if the data is missing."""
    env = machine.work_envelope_mm
    if machine.process == "cnc_turning":
        d, length = env.get("max_diameter"), env.get("max_length")
        if d is None or length is None:
            return None
        s = sorted(size_mm)                 # two cross dims + length
        return max(s[0], s[1]) <= d and s[2] <= length
    x, y, z = env.get("x"), env.get("y"), env.get("z")
    if x is None or y is None:
        return None
    if machine.process == "laser_cutting":  # flat part: thickness is smallest dim
        a, b, _ = sorted(size_mm, reverse=True)
        return (a <= x and b <= y) or (a <= y and b <= x)
    if z is None:
        return None
    return any(p[0] <= x and p[1] <= y and p[2] <= z for p in permutations(size_mm))


def candidates(db: MachineDB, size_mm: tuple[float, float, float],
               material: Optional[str] = None) -> list[dict]:
    """Machines that may make the part, with the reason others were excluded."""
    result = []
    for m in db.machines:
        if not m.available:
            continue
        ok = fits(m, size_mm)
        mat_ok = material is None or material.lower() in [x.lower() for x in m.materials]
        result.append({"id": m.id, "process": m.process, "fits": ok,
                       "material_ok": mat_ok, "data_status": m.data_status})
    return result


if __name__ == "__main__":
    db = load_db()
    print(f"{db.facility}: {len(db.machines)} machines loaded")
    for m in db.machines:
        missing = [k for k, v in m.work_envelope_mm.items() if v is None]
        flag = f"  <- envelope incomplete: {missing}" if missing else ""
        print(f"  {m.id:12} {m.process:15} {m.data_status:12}{flag}")
    print("\nExample: 120 x 40 x 5 mm part")
    for c in candidates(db, (120, 40, 5)):
        print("  ", c)
