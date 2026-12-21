"""Method rules checked on any model (CAD piece B, 2026-12-14). Code, not a model.

Every part is summed up in the same few numbers (Shape), measured by code from the AI's building blocks
(measure.py). The checks only read those, so they work for any part; the CAD stage compares the size with
the real CadQuery solid.
"""
import math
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
    rules, problems, facts = data.rules(process), [], {}
    if shape.min_wall_mm < rules["min_wall_mm"]:
        problems.append(f"thinnest wall {shape.min_wall_mm:g} mm is under {rules['min_wall_mm']:g} mm for "
                        f"{process}: make it thicker")
    if process == "laser cutting":
        if not shape.plates_mm:
            problems.append("laser cutting makes flat plates only (the lab's laser has no rotary axis for tubes "
                            "or profiles): split the part into plates (tab and slot)")
        elif shape.holes_mm and min(shape.holes_mm) < max(shape.plates_mm):
            problems.append(f"hole {min(shape.holes_mm):g} mm is smaller than the {max(shape.plates_mm):g} mm "
                            "plate: the laser can't cut it cleanly; use a bigger hole or a thinner plate")
    if process == "milling":
        problems += _mill_tools(shape) + _not_for(process, material)
    if process == "3D printing" and shape.needs_support:
        # A fact, not a problem (2026-12-14): support costs time and material, but prints fine.
        facts["support"] = "needed in the best orientation (removed after printing)"
    size = list(shape.plates_mm and _flat(shape) or shape.size_mm)
    fits = {n: data.fits(size, n) for n, m in data.machines().items() if m["process"] == process}
    facts["machine"] = next((n for n, ok in fits.items() if ok), None)
    if not facts["machine"] and False in fits.values() and None not in fits.values():
        # 2026-12-16 (user): not a reason to reject. A big part is cut into parts before printing/making and
        # joined; other methods may make it in one piece. A fact for the user and the manufacturing step.
        facts["split"] = split(size, process)
    if process == "milling" and _stock(material):                               # the lab's milling stock
        stock = bom.stock_profile(list(shape.size_mm))
        if stock:
            facts["stock"] = f"{stock[0]:g} x {stock[1]:g} mm profile, {stock[2]:g} mm long"
        else:
            problems.append(_no_stock(list(shape.size_mm)))
    return problems, facts


def _mill_tools(shape: Shape) -> list[str]:
    """What the lab's milling tools can't make (tooling sheet, 2026-12-21): an inside corner tighter than the
    smallest end mill's radius, a hole smaller than the smallest drill and end mill. Geometry, any part."""
    end, drills = data.tool("End Mills"), data.tool("Twist Drills")
    smallest = min((min(t["sizes"]) for t in (end, drills) if t and t["sizes"]), default=None)
    out = []
    if end and end["sizes"] and shape.min_inside_radius_mm is not None and \
            shape.min_inside_radius_mm < min(end["sizes"]) / 2:
        out.append(f"inside corner radius {shape.min_inside_radius_mm:g} mm is under the lab's smallest end mill "
                   f"(Ø{min(end['sizes']):g}, radius {min(end['sizes']) / 2:g} mm): round it to at least that")
    if smallest is not None and shape.holes_mm and min(shape.holes_mm) < smallest:
        out.append(f"hole {min(shape.holes_mm):g} mm is smaller than the lab's smallest drill or end mill "
                   f"(Ø{smallest:g}): make it at least Ø{smallest:g}")
    return out


def _not_for(process: str, material: str) -> list[str]:
    """Materials the method's machines can't work (machines.csv 'not_for', from the lab's machine notes)."""
    banned = {w for m in data.machines().values() if m["process"] == process for w in m["not_for"]}
    return [f"the lab's {process} machines can't work {w} (lab machine sheet p. 42-44): choose another method or "
            "material" for w in sorted(banned) if material and w.lower() in material.lower()]


def _stock(material: str | None) -> bool:
    """Milled from the lab's aluminium stock (all EN AW-2007 profiles): any aluminium, or nothing named."""
    return not material or "EN AW-2007" in material or "alumin" in material.lower()


def _no_stock(size: list[float]) -> str:
    """Which stock comes closest, in numbers (real run 2026-12-20: 'no profile big enough' and the next try was 90
    wide again). A profile holds the part's two smaller sides; its length is cut to the longest."""
    a, b, _ = sorted(size)
    if not data.profiles():                                    # no profile sizes in the data at all
        return "no aluminium profile in stock is big enough: make it smaller or ask for a block"
    thick = [sorted(p) for p in data.profiles() if min(p) >= a]
    if not thick:
        p = max((sorted(p) for p in data.profiles()), key=lambda p: p[0])
        return (f"no aluminium profile in stock is big enough: the part's smallest side is {a:g} mm, the thickest "
                f"profile is {p[0]:g} x {p[1]:g} mm: keep one side within {p[0]:g} mm, or ask for a block")
    p = max(thick, key=lambda p: (p[1], -p[0]))      # widest, then the thinnest of those
    return (f"no aluminium profile in stock is big enough: the part needs {a:g} x {b:g} mm across, the widest profile "
            f"at least {a:g} mm thick is {p[0]:g} x {p[1]:g} mm: keep the part's middle side within {p[1]:g} mm, "
            "or ask for a block")


def split(size: list[float], process: str) -> str:
    """How to make a part bigger than every machine of this method: the fewest parts on its biggest machine,
    and the methods that make it in one piece. shortcut: equal cuts of the bounding box; where to cut (away from
    the load path) and how to join is the manufacturing step's job."""
    machines = {n: m for n, m in data.machines().items()           # only machines that make parts
                if m["stage"] == "make" and None not in (m["x_mm"], m["y_mm"], m["z_mm"])}
    parts = lambda m: math.prod(math.ceil(s / b) for s, b in zip(sorted(size), sorted([m["x_mm"], m["y_mm"], m["z_mm"]])))
    best = min((n for n, m in machines.items() if m["process"] == process), key=lambda n: parts(machines[n]))
    whole = sorted({m["process"] for n, m in machines.items() if m["process"] != process and data.fits(size, n)})
    return (f"too big for one {process} machine: cut into {parts(machines[best])} parts on the {best}, joined "
            "away from the load path" + (f"; in one piece by {', '.join(whole)}" if whole else ""))


def _flat(shape: Shape) -> list[float]:
    """Laser: each plate lies flat, so the sheet is the two largest sides by the plate thickness.
    shortcut: checks the bounding box of the whole part, an upper bound for every plate."""
    a, b = sorted(shape.size_mm)[1:]
    return [a, b, max(shape.plates_mm)]


class Missing(Exception):
    """The part needs an answer from the user before it can be sized (a question, never a guess)."""
