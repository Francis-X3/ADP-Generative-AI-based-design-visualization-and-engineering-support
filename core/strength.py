"""Strength check by hand formula, for any part (CAD piece D, 2026-12-14). Code, not a model.

The model: the part is held at its 'fixed' interface and the load comes in at its 'load' interface, so it
bends like a beam clamped at one end (a cantilever). The bending is largest where it is held. measure.py
finds the sections (where it could break) along the AI's load path: width b across the bending, thickness
t in the bending direction, and the lever arm L from that section to the load.

  moment     M = F x L                      (N mm)
  stress     s = M / W,  W = b t^2 / 6      (MPa = N/mm^2)
  sag        d = F L^3 / (3 E I),  I = b t^3 / 12

F is the spec's design load, which already holds the load factor, so a section passes when s <= strength.
Also (review 2026-12-16: each of these passed impossible parts before):
  two-way bending   s = F L1 / W1 + F L2 / W2   (the corner sees both)
  twisting          tau = T / (0.208 b t^2) for a rectangle (the square's factor: on the safe side),
                    T r / J for a circle; passes when tau <= strength / sqrt(3)
  column            crushing s = F / A; buckling of a post standing under the load (fixed base, free top):
                    P_cr = pi^2 E I_min / (4 L^2), passes when F x margin <= P_cr
There is no FEA yet: these hand formulas are the only strength check.
Sections are rectangles or (hollow) circles; a rib in the load path is checked as a plate (see measure.py).
"""
from dataclasses import dataclass
from math import hypot, pi, sqrt


@dataclass
class Section:
    name: str           # e.g. 'wall leg at the bend'
    lever_mm: float     # distance from this section to where the load comes in
    width_mm: float     # b: across the load
    thick_mm: float     # t: in the load direction (bending depth)
    inner_mm: float | None = None   # round section: width = outer diameter, inner diameter (0 = solid)
    kind: str = "bend"              # 'bend', 'twist' (about the block's long axis) or 'column' (load along it)
    lever2_mm: float = 0.0          # bend: the second bending direction at the same place (box sections)
    width2_mm: float = 0.0
    thick2_mm: float = 0.0
    length_mm: float = 0.0          # column: its free length
    compressed: bool = False        # column: the load presses on it (it can buckle) rather than pulls

    def area(self) -> float:
        if self.inner_mm is None:
            return self.width_mm * self.thick_mm
        return pi * (self.width_mm ** 2 - self.inner_mm ** 2) / 4

    def least_inertia(self) -> float:
        """The smallest second moment of area: a column buckles the weak way."""
        if self.inner_mm is None:
            b, t = sorted((self.width_mm, self.thick_mm), reverse=True)
            return b * t ** 3 / 12
        return self.modulus()[1]

    def modulus(self) -> tuple[float, float]:
        """(W, I): section modulus and second moment of area. Rectangle, or a (hollow) circle."""
        if self.inner_mm is None:
            return self.width_mm * self.thick_mm ** 2 / 6, self.width_mm * self.thick_mm ** 3 / 12
        d, i = self.width_mm, self.inner_mm
        inertia = pi * (d ** 4 - i ** 4) / 64
        return inertia / (d / 2), inertia


def check(sections: list[Section], load_n: float, strength_mpa: float, e_mpa: float,
          margin: float = 1.0) -> list[dict]:
    """Each section with its stress, how much of the strength it uses, and the sag; worst first.
    strength_mpa is the allowed stress (strength / margin); margin is used again for buckling."""
    rows = []
    for s in sections:
        w, inertia = s.modulus()
        sag, lever = 0.0, s.lever_mm
        if s.kind == "twist":
            torque = load_n * s.lever_mm
            if s.inner_mm is None:
                b, t = sorted((s.width_mm, s.thick_mm), reverse=True)
                stress = torque / (0.208 * b * t * t)
            else:
                stress = torque * (s.width_mm / 2) / (2 * inertia)          # J = 2 I for a circle
            uses = stress / (strength_mpa / sqrt(3))
            how = f"twist {load_n:g} N x {s.lever_mm:g} mm"
        elif s.kind == "column":
            stress = load_n / s.area()
            uses = stress / strength_mpa
            how = f"{load_n:g} N / A {s.area():.0f} mm2"
            if s.compressed and s.length_mm:
                critical = pi ** 2 * e_mpa * s.least_inertia() / (4 * s.length_mm ** 2)
                if (buckle := load_n * margin / critical) > uses:
                    uses, how = buckle, f"buckles at {critical:.1f} N (needs {load_n * margin:g} N with the margin)"
        else:
            stress = load_n * s.lever_mm / w
            sag = load_n * s.lever_mm ** 3 / (3 * e_mpa * inertia)
            how = f"{load_n:g} N x {s.lever_mm:g} mm / W {w:.0f} mm3"
            if s.lever2_mm:                                               # the corner sees both directions
                w2, i2 = s.width2_mm * s.thick2_mm ** 2 / 6, s.width2_mm * s.thick2_mm ** 3 / 12
                stress += load_n * s.lever2_mm / w2
                sag = hypot(sag, load_n * s.lever2_mm ** 3 / (3 * e_mpa * i2))
                lever = hypot(s.lever_mm, s.lever2_mm)
                how += f" + {load_n:g} N x {s.lever2_mm:g} mm / W {w2:.0f} mm3"
            uses = stress / strength_mpa
        rows.append({"section": s.name, "stress_mpa": round(stress, 1), "uses": round(uses, 2),
                     "ok": uses <= 1, "sag_mm": round(sag, 2), "lever_mm": round(lever, 1), "how": how})
    return sorted(rows, key=lambda r: -r["uses"])


def thickness_for(load_n: float, lever_mm: float, width_mm: float, strength_mpa: float) -> float:
    """The thinnest section that holds: t = sqrt(6 F L / (b x strength)), rounded up to 0.1 mm.
    Tells the AI how thick a block must be; the method's minimum wall (checks.py) may make it thicker."""
    t = sqrt(6 * load_n * lever_mm / (width_mm * strength_mpa))
    return -(-round(t * 10, 6) // 1) / 10
