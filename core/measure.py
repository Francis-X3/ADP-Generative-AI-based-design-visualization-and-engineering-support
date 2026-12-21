"""Code measures the AI's part (2026-12-14): everything the checks need, worked out from the blocks.

Gives the Shape summary (method rules, approach) and the sections along the load path (strength).
The AI only names the load path; where each section is, its size and its lever arm are measured here.

The load: the carried weight pulls down (-z): the AI builds the part with z pointing up as it is used.
The moment at a section = the load x its distance from the load point, measured across the pull.
"""
from core import data
from math import hypot

from core.blocks import DIRS, Block, Part, box, joined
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
    rules, blocks = data.rules(process), {b.name: b for b in part.blocks}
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
    """Where the part could break, along the AI's load path, each with its lever arm measured from the load.
    Review 2026-12-16: also the real contact patch at each joint, vertical blocks as columns (crushing and
    buckling), and twisting; before, these passed a 2 mm post under any load and arms resting on a sliver."""
    blocks, by_name = {b.name: b for b in part.blocks}, {f["name"]: f for f in feats}
    where = {by_name[p.interface]["role"]: p for p in part.places if p.interface in by_name}
    if "load" not in where or "fixed" not in where:
        return []
    load = face_centre(blocks[where["load"].block], where["load"].face)
    fixed = where["fixed"]
    f, held = by_name[fixed.interface], blocks[fixed.block]
    pressed = load[2] > face_centre(held, fixed.face)[2] + TOL     # the load stands on the support: it pushes
    path = [blocks[n] for n in part.load_path if n in blocks]
    # A rib (wedge) counts only when it is the only link between its neighbours: with a direct joint beside it,
    # it is extra stiffness (on the safe side); alone, it carries everything (review 2026-12-16).
    path = [b for i, b in enumerate(path) if not (b.kind == "wedge" and 0 < i < len(path) - 1
                                                   and joined(path[i - 1], path[i + 1], 1.0))]
    out = []
    for b in path:
        out += _column(b, pressed)
    for a, b in zip(path, path[1:]):                              # each joint, on both sides
        (alo, ahi), (blo, bhi) = box(a), box(b)
        joint = [(max(x, y) + min(u, v)) / 2 for x, y, u, v in zip(alo, blo, ahi, bhi)]
        out += [s for blk in (a, b) for s in _cut(blk, joint, load, f"{blk.name} where it joins "
                                                                   f"{(b if blk is a else a).name}")]
        out += _patch(a, b, joint, load)
    out += _cut(held, face_centre(held, fixed.face), load, f"{held.name} at the {fixed.interface}",
                holes=(f, face_axes(held, fixed.face)))
    return out


def _column(b: Block, pressed: bool) -> list[Section]:
    """A block standing upright (long axis z) carries the load along its length: crushed or pulled, and it can
    buckle when pressed. shortcut: fixed base, free top (the worst case); one block at a time."""
    if long_axis(b) != 2:
        return []
    lo, hi = box(b)
    name, length = f"{b.name} as a column", hi[2] - lo[2]
    if b.kind == "cylinder":
        return [Section(name, 0, b.size[0], b.size[0], inner_mm=b.size[2], kind="column", length_mm=length,
                        compressed=pressed)]
    return [Section(name, 0, round(hi[0] - lo[0], 2), round(hi[1] - lo[1], 2), kind="column",
                    length_mm=round(length, 2), compressed=pressed)]


def _patch(a: Block, b: Block, at: list[float], load: list[float]) -> list[Section]:
    """The area where two blocks really touch, when it is smaller than both blocks: the material there is all
    that holds them together (an arm resting on a sliver of a post)."""
    (alo, ahi), (blo, bhi) = box(a), box(b)
    ext = [min(u, v) - max(x, y) for x, y, u, v in zip(alo, blo, ahi, bhi)]
    flat = [m for m in range(3) if abs(ext[m]) <= TOL]
    if len(flat) != 1:
        return []                                                 # an edge, an overlap, or no contact
    c, plane = flat[0], [m for m in range(3) if m != flat[0]]
    if not any(ext[j] < min(ahi[j] - alo[j], bhi[j] - blo[j]) - TOL for j in plane):
        return []                                                 # a full joint: the block cuts cover it
    name, r, out, bends = f"contact {a.name}-{b.name} ({ext[plane[0]]:g} x {ext[plane[1]]:g} mm)", \
        [p - q for p, q in zip(load, at)], [], []
    if c == 2:                                                    # a flat contact carries the load across it
        out.append(Section(name + " pressed", 0, round(ext[0], 2), round(ext[1], 2), kind="column"))
    for m, lever in ((0, abs(r[1])), (1, abs(r[0]))):
        if lever < TOL:
            continue
        if m == c:
            out.append(Section(name + " twisting", round(lever, 1), round(ext[plane[0]], 2),
                               round(ext[plane[1]], 2), kind="twist"))
        else:
            bends.append((round(lever, 1), round(ext[m], 2), round(ext[3 - c - m], 2)))
    out += _bend(name, bends)
    return out


def _bend(name: str, bends: list[tuple]) -> list[Section]:
    """One section for one or two bending directions at the same place (the corner sees both)."""
    if not bends:
        return []
    (l1, w1, t1), *more = bends
    if not more:
        return [Section(name, l1, w1, t1)]
    l2, w2, t2 = more[0]
    return [Section(name + " (both ways)", l1, w1, t1, lever2_mm=l2, width2_mm=w2, thick2_mm=t2)]


def _cut(b: Block, at: list[float], load: list[float], name: str, holes=None) -> list[Section]:
    """The block's section at point `at`, across its long axis, for each way the load bends or twists it."""
    r = [p - q for p, q in zip(load, at)]
    n, (lo, hi) = long_axis(b), box(b)
    out, bends, levers = [], [], []
    for m, lever in ((0, abs(r[1])), (1, abs(r[0]))):            # the pull is -z: bending about x and about y
        if lever < TOL:
            continue
        if m == n:                            # a moment about the long axis twists the block
            if b.kind == "cylinder":
                out.append(Section(name + " (twisting)", round(lever, 1), b.size[0], b.size[0],
                                   inner_mm=b.size[2], kind="twist"))
            else:
                u, v = [x for x in range(3) if x != n]
                out.append(Section(name + " (twisting)", round(lever, 1), round(hi[u] - lo[u], 2),
                                   round(hi[v] - lo[v], 2), kind="twist"))
            continue
        if b.kind == "cylinder":
            levers.append(lever)
            continue
        k = 3 - n - m
        width = hi[m] - lo[m]
        if holes:                             # screw holes across the width make it narrower
            f, (u, v) = holes
            across = len({round(p[0 if m == u else 1], 3) for p in f.get("holes", [])}) if m in (u, v) else 0
            width -= across * f.get("hole_d", 0)
        thick = hi[k] - lo[k]
        if b.kind == "wedge":                 # shortcut: a rib as a plate of half its depth (it tapers to 0)
            thick /= 2
        bends.append((round(lever, 1), round(width, 2), round(thick, 2)))
        about = m
    if levers:                                # a round section bends about the resultant: one lever
        out.append(Section(name, round(hypot(*levers), 1), b.size[0], b.size[0], inner_mm=b.size[2]))
    if len(bends) == 1 and about == 0:        # keep the old names: '(bending about x)' for that direction
        name += " (bending about x)"
    return out + _bend(name, bends)
