"""The best way to make a shape with the chosen method, and why (CAD piece C, 2026-12-14). Code, not a model.

Works for any part: it only reads the Shape summary (checks.py). The returned shape has needs_support
set for the chosen print orientation, so the method check (piece B) runs on the part as it will be made.
"""
from dataclasses import replace

from core import bom
from core.checks import Shape

AXES = ("x", "y", "z")


def best(shape: Shape, process: str, material: str = "") -> tuple[dict, Shape]:
    """({'steps': [...], 'why': [...]}, the shape as made)."""
    if process == "3D printing":
        return _print(shape)
    if process == "milling":
        return _mill(shape, material), shape
    if process == "laser cutting":
        return _laser(shape), shape
    return {"steps": [], "why": [f"no approach known for {process}"]}, shape


def _print(shape: Shape) -> tuple[dict, Shape]:
    """Printed layers hold well along the layer and about half across it (reference.csv): so the axis that
    points up should carry no bending stress. Strength first, then no support: a weak layer can break,
    support only costs time and finish."""
    calm = [a for a in AXES if a not in shape.stress_axes]
    free = [a for a in calm if a in shape.support_free_up]
    up = (free or calm or [a for a in AXES if a in shape.support_free_up] or ["z"])[0]
    why = []
    if up in calm:
        why.append(f"the bending stress runs along {', '.join(sorted(shape.stress_axes)) or 'no axis'}: with {up} "
                    "pointing up it runs along the layers, where the print is strongest")
    else:
        why.append("the stress runs in every direction: some of it crosses the layers; the strength check "
                   "uses the across-layer value for that reason")
    support = up not in shape.support_free_up
    why.append("needs support for this orientation (strength comes first)" if support
               else "no support needed in this orientation")
    steps = [f"print with the model's {up} axis pointing up", "holes are printed 0.2 mm oversize (method rules)"]
    return {"steps": steps, "why": why, "up": up}, replace(shape, needs_support=support)


def _mill(shape: Shape, material: str) -> dict:
    """From the smallest stock that fits; each hole direction is one clamping (setup) on a 3-axis machine."""
    steps, why = [], []
    if "EN AW-2007" in (material or "EN AW-2007") and (stock := bom.stock_profile(list(shape.size_mm))):
        steps.append(f"saw {stock[2]:g} mm off the {stock[0]:g} x {stock[1]:g} mm aluminium profile")
        why.append("the smallest profile in stock that holds the part: least material to remove")
    else:
        steps.append("cut a block a little larger than the part from the stock")
    setups = max(len(shape.hole_dirs), 1)
    steps.append(f"mill the outline, then the holes: {setups} clamping{'s' if setups > 1 else ''} "
                 f"(holes along {', '.join(sorted(shape.hole_dirs)) or 'one direction'})")
    why.append("a 3-axis machine reaches one direction per clamping")
    return {"steps": steps, "why": why}


def _laser(shape: Shape) -> dict:
    """No bending machine in the lab (machines.csv): a 3D shape is cut as flat plates joined by tab and slot."""
    if len(shape.plates_mm) <= 1:
        return {"steps": ["cut the part from one sheet"], "why": ["the part is one flat plate"]}
    names = shape.plate_names or [f"plate {n}" for n in range(1, len(shape.plates_mm) + 1)]
    steps = [f"cut {', '.join(f'{n} ({t:g} mm)' for n, t in zip(names, shape.plates_mm))}",
             "push the tabs through the slots, then screw, glue or weld the joints"]
    why = ["the lab has no bending machine, so the shape is built from flat plates",
           "tabs and slots line the plates up without a jig"]
    return {"steps": steps, "why": why}
