"""Method rules checked on any model (CAD piece B, 2026-12-14). Code, not a model.

Every part is summed up in the same few numbers (Shape), measured by code from the AI's building blocks
(measure.py). The checks only read those, so they work for any part; the CAD stage compares the size with
the real CadQuery solid.
"""
from dataclasses import dataclass, field

from core import bom, data


@dataclass
class Shape:
    size_mm: tuple[float, float, float]           # bounding box of ONE piece
    min_wall_mm: float                            # thinnest wall, leg, rib or plate
    holes_mm: list[float] = field(default_factory=list)   # every hole and bore diameter, as made
    min_inside_radius_mm: float | None = None     # smallest inside corner radius; None: no inside corners
    plates_mm: list[float] = field(default_factory=list)  # laser cutting: the thickness of each flat plate
    needs_support: bool = False                   # 3D printing: overhangs in the chosen print orientation
    # For the best approach (piece C). Axes are the model's x, y, z.
    stress_axes: set[str] = field(default_factory=set)    # where the bending stress runs (fixed side -> load)
    support_free_up: set[str] = field(default_factory=set)  # axes that can point up in the printer, no support
    hole_dirs: set[str] = field(default_factory=set)      # directions holes are drilled (milling setups)
    plate_names: list[str] = field(default_factory=list)  # laser: what each plate is, same order as plates_mm


def check(shape: Shape, process: str, material: str = "") -> tuple[list[str], dict]:
    """(problems, facts). Each problem says what to change; facts are what passed (machine, stock)."""
    rules, problems, facts = data.method_rules()[process], [], {}
    if shape.min_wall_mm < rules["min_wall_mm"]:
        problems.append(f"thinnest wall {shape.min_wall_mm:g} mm is under {rules['min_wall_mm']:g} mm for "
                        f"{process}: make it thicker")
    if process == "milling" and shape.min_inside_radius_mm is not None \
            and shape.min_inside_radius_mm < rules["min_inside_radius_mm"]:
        problems.append(f"inside corner radius {shape.min_inside_radius_mm:g} mm: the end mill needs at least "
                        f"{rules['min_inside_radius_mm']:g} mm")
    if process == "laser cutting":
        if not shape.plates_mm:
            problems.append("laser cutting makes flat plates only: split the part into plates (tab and slot)")
        elif shape.holes_mm and min(shape.holes_mm) < max(shape.plates_mm):
            problems.append(f"hole {min(shape.holes_mm):g} mm is smaller than the {max(shape.plates_mm):g} mm "
                            "plate: the laser can't cut it cleanly; use a bigger hole or a thinner plate")
    if process == "3D printing" and shape.needs_support:
        # A fact, not a problem (2026-12-14): support costs time and material, but prints fine.
        facts["support"] = "needed in the best orientation (removed after printing)"
    size = list(shape.plates_mm and _flat(shape) or shape.size_mm)
    fits = {n: data.fits(size, n) for n, m in data.machines().items() if m["process"] == process}
    facts["machine"] = next((n for n, ok in fits.items() if ok), None)
    if not facts["machine"] and False in fits.values() and None not in fits.values():
        problems.append(f"{' x '.join(f'{s:g}' for s in size)} mm fits no {process} machine: make it smaller "
                        "or split it")
    if process == "milling" and "EN AW-2007" in (material or "EN AW-2007"):   # the lab's milling stock
        stock = bom.stock_profile(list(shape.size_mm))
        if stock:
            facts["stock"] = f"{stock[0]:g} x {stock[1]:g} mm profile, {stock[2]:g} mm long"
        else:
            problems.append("no aluminium profile in stock is big enough: make it smaller or ask for a block")
    return problems, facts


def _flat(shape: Shape) -> list[float]:
    """Laser: each plate lies flat, so the sheet is the two largest sides by the plate thickness.
    shortcut: checks the bounding box of the whole part, an upper bound for every plate."""
    a, b = sorted(shape.size_mm)[1:]
    return [a, b, max(shape.plates_mm)]


class Missing(Exception):
    """The part needs an answer from the user before it can be sized (a question, never a guess)."""
