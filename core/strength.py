"""Strength check by hand formula, for any part (CAD piece D, 2026-12-14). Code, not a model.

The model: the part is held at its 'fixed' interface and the load comes in at its 'load' interface, so it
bends like a beam clamped at one end (a cantilever). The bending is largest where it is held. measure.py
finds the sections (where it could break) along the AI's load path: width b across the bending, thickness
t in the bending direction, and the lever arm L from that section to the load.

  moment     M = F x L                      (N mm)
  stress     s = M / W,  W = b t^2 / 6      (MPa = N/mm^2)
  sag        d = F L^3 / (3 E I),  I = b t^3 / 12

F is the spec's design load, which already holds the load factor, so a section passes when s <= strength.
This is the first check; the FEA (CalculiX) checks the real shape later.
Sections are rectangles or (hollow) circles; a rib isn't counted, which is on the safe side.
"""
from dataclasses import dataclass
from math import pi, sqrt


@dataclass
class Section:
    name: str           # e.g. 'wall leg at the bend'
    lever_mm: float     # distance from this section to where the load comes in
    width_mm: float     # b: across the load
    thick_mm: float     # t: in the load direction (bending depth)
    inner_mm: float | None = None   # round section: width = outer diameter, inner diameter (0 = solid)

    def modulus(self) -> tuple[float, float]:
        """(W, I): section modulus and second moment of area. Rectangle, or a (hollow) circle."""
        if self.inner_mm is None:
            return self.width_mm * self.thick_mm ** 2 / 6, self.width_mm * self.thick_mm ** 3 / 12
        d, i = self.width_mm, self.inner_mm
        inertia = pi * (d ** 4 - i ** 4) / 64
        return inertia / (d / 2), inertia


def check(sections: list[Section], load_n: float, strength_mpa: float, e_mpa: float) -> list[dict]:
    """Each section with its stress, how much of the strength it uses, and the sag; worst first."""
    rows = []
    for s in sections:
        moment = load_n * s.lever_mm
        w, inertia = s.modulus()
        stress, sag = moment / w, load_n * s.lever_mm ** 3 / (3 * e_mpa * inertia)
        rows.append({"section": s.name, "stress_mpa": round(stress, 1), "uses": round(stress / strength_mpa, 2),
                     "ok": stress <= strength_mpa, "sag_mm": round(sag, 2),
                     "how": f"{load_n:g} N x {s.lever_mm:g} mm / W {w:.0f} mm3"})
    return sorted(rows, key=lambda r: -r["uses"])


def thickness_for(load_n: float, lever_mm: float, width_mm: float, strength_mpa: float) -> float:
    """The thinnest section that holds: t = sqrt(6 F L / (b x strength)), rounded up to 0.1 mm.
    Tells the AI how thick a block must be; the method's minimum wall (checks.py) may make it thicker."""
    t = sqrt(6 * load_n * lever_mm / (width_mm * strength_mpa))
    return -(-round(t * 10, 6) // 1) / 10
