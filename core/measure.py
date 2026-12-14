"""Code measures the AI's part (2026-12-14): everything the checks need, worked out from the blocks.

Gives the Shape summary (method rules, approach) and the sections along the load path (strength).
The AI only names the load path; where each section is, its size and its lever arm are measured here.

The load: the carried weight pulls down (-z): the AI builds the part with z pointing up as it is used.
The moment at a section = the load x its distance from the load point, measured across the pull.
"""
from core import data
from core.blocks import DIRS, Block, Part, box
from core.checks import Shape
from core.strength import Section

AXES = "xyz"
TOL = 0.01


def face_centre(b: Block, face: str) -> list[float]:
    lo, hi = box(b)
    n, sign = DIRS[face]
    c = [(l + h) / 2 for l, h in zip(lo, hi)]
    c[n] = hi[n] if sign > 0 else lo[n]
    return c


def face_axes(b: Block, face: str) -> tuple[int, int]:
    """(long side, short side) of a face: a hole pattern's row runs along the long side."""
    lo, hi = box(b)
    others = [m for m in range(3) if m != DIRS[face][0]]
    return tuple(sorted(others, key=lambda m: -(hi[m] - lo[m])))


def long_axis(b: Block) -> int:
    if b.kind == "cylinder":
        return AXES.index(b.axis)
    lo, hi = box(b)
    return max(range(3), key=lambda m: hi[m] - lo[m])


def wall(b: Block) -> float:
    if b.kind == "box":
        return min(b.size)
    if b.kind == "wedge":
        return b.size[2]
    return (b.size[0] - b.size[2]) / 2 if b.size[2] else b.size[0]


def shape(part: Part, feats: list[dict], process: str) -> Shape:
    """The Shape summary of the part as the AI composed it (pieces B and C read this)."""
    rules, blocks = data.method_rules()[process], {b.name: b for b in part.blocks}
    corners = [box(b) for b in part.blocks]
    lo = [min(c[0][m] for c in corners) for m in range(3)]
    hi = [max(c[1][m] for c in corners) for m in range(3)]
    by_name = {f["name"]: f for f in feats}
    placed = [(by_name[p.interface], p) for p in part.places if p.interface in by_name]
    flat = all(b.kind != "cylinder" for b in part.blocks)          # laser: only boxes and wedges are plates
    radius = rules["min_inside_radius_mm"] if len(part.blocks) > 1 and rules["min_inside_radius_mm"] else None
    return Shape(
        size_mm=tuple(round(h - l, 2) for l, h in zip(lo, hi)),
        min_wall_mm=min(wall(b) for b in part.blocks),
        holes_mm=[f.get("hole_d") or f.get("bore_d") for f, _ in placed if f.get("hole_d") or f.get("bore_d")],
        min_inside_radius_mm=radius,                               # the CAD build rounds inside corners to this
        plates_mm=[wall(b) for b in part.blocks] if flat else [],
        plate_names=[b.name for b in part.blocks] if flat else [],
        stress_axes={AXES[a] for n in part.load_path if n in blocks for a in _stressed(blocks[n])},
        support_free_up={AXES[a] for a in range(3) if any(_supported(part.blocks, a, s) for s in (1, -1))},
        hole_dirs={p.face[1] for f, p in placed if f["kind"] == "screw holes"})


def _stressed(b: Block) -> list[int]:
    return [DIRS[d.strip()][0] for d in b.legs.split(",")] if b.kind == "wedge" else [long_axis(b)]


def _supported(blocks: list[Block], a: int, sign: int) -> bool:
    """With axis a pointing up (sign +1) or down (-1): does every block stand on the bed or fully on a block
    below it? shortcut: wedges and cylinders count as self-supporting once joined (45 deg ribs, round
    undersides); a box resting on two blocks at once counts as hanging. FEA-free, rough on purpose."""
    bottom = lambda b: min(sign * box(b)[0][a], sign * box(b)[1][a])
    top = lambda b: max(sign * box(b)[0][a], sign * box(b)[1][a])
    bed = min(bottom(b) for b in blocks)
    for b in blocks:
        if bottom(b) <= bed + TOL or b.kind != "box":
            continue
        lo, hi = box(b)
        under = [c for c in blocks if c is not b and abs(top(c) - bottom(b)) <= TOL and
                 all(box(c)[0][m] <= lo[m] + TOL and hi[m] <= box(c)[1][m] + TOL for m in range(3) if m != a)]
        if not under:
            return False
    return True


def sections(part: Part, feats: list[dict]) -> list[Section]:
    """Where the part could break, along the AI's load path, each with its lever arm measured from the load."""
    blocks, by_name = {b.name: b for b in part.blocks}, {f["name"]: f for f in feats}
    where = {by_name[p.interface]["role"]: p for p in part.places if p.interface in by_name}
    if "load" not in where or "fixed" not in where:
        return []
    load = face_centre(blocks[where["load"].block], where["load"].face)
    path = [blocks[n] for n in part.load_path if n in blocks]
    out = []
    for a, b in zip(path, path[1:]):                              # each joint, on both sides
        (alo, ahi), (blo, bhi) = box(a), box(b)
        joint = [(max(x, y) + min(u, v)) / 2 for x, y, u, v in zip(alo, blo, ahi, bhi)]
        out += [s for blk in (a, b) for s in _cut(blk, joint, load, f"{blk.name} where it joins "
                                                                   f"{(b if blk is a else a).name}")]
    fixed = where["fixed"]
    f, held = by_name[fixed.interface], blocks[fixed.block]
    out += _cut(held, face_centre(held, fixed.face), load, f"{held.name} at the {fixed.interface}",
                holes=(f, face_axes(held, fixed.face)))
    return out


def _cut(b: Block, at: list[float], load: list[float], name: str, holes=None) -> list[Section]:
    """The block's section at point `at`, across its long axis, for each way the load bends it."""
    if b.kind == "wedge":                     # a rib is not counted: on the safe side
        return []
    r = [p - q for p, q in zip(load, at)]
    n, lo, hi = long_axis(b), *box(b)
    out = []
    for m, lever in ((0, abs(r[1])), (1, abs(r[0]))):            # the pull is -z: bending about x and about y
        if lever < TOL or m == n:             # nothing to bend, or a twist about the long axis
            continue                          # shortcut: twisting isn't checked by hand; the FEA covers it
        if b.kind == "cylinder":
            out.append(Section(name, round(lever, 1), b.size[0], b.size[0], inner_mm=b.size[2]))
            continue
        k = 3 - n - m
        width = hi[m] - lo[m]
        if holes:                             # screw holes across the width make it narrower
            f, (u, v) = holes
            across = len({round(p[0 if m == u else 1], 3) for p in f.get("holes", [])}) if m in (u, v) else 0
            width -= across * f.get("hole_d", 0)
        out.append(Section(name + (" (bending about x)" if m == 0 else ""), round(lever, 1),
                           round(width, 2), round(hi[k] - lo[k], 2)))
    return out
