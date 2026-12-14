"""Building blocks: how the AI describes any part (2026-12-14, user: no hardcoded shapes).

The AI writes a Part: a few simple blocks placed in x/y/z (mm), which interface sits on which block face,
and the load path (the blocks the load runs through, from the load interface to the fixed one).
Code then checks the Part (here), sizes the holes (features.py), builds it (CadQuery, WS2), measures it
and runs the method rules and the strength formula. The AI never writes code and never sizes a hole.

Blocks (all edges along x, y, z):
  box       size = [x, y, z] lengths, at = its lowest corner
  cylinder  size = [diameter, length, inner diameter (0 = solid)], at = centre of its base, axis = x/y/z
  wedge     a triangle with legs along two axes, e.g. legs '+x,-z' from the corner 'at', size = [leg 1,
            leg 2, thickness]; the thickness runs along the third axis (positive). A rib or gusset.
"""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Axis = Literal["x", "y", "z"]
Face = Literal["+x", "-x", "+y", "-y", "+z", "-z"]
Vec = Annotated[list[float], Field(min_length=3, max_length=3)]


class _Form(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class Block(_Form):
    name: str = Field(max_length=40, description="what it is, e.g. 'wall plate', 'arm', 'rib', 'hub'")
    kind: Literal["box", "cylinder", "wedge"]
    size: Vec = Field(description="box: x, y, z lengths; cylinder: diameter, length, inner diameter (0 = "
                                  "solid); wedge: leg 1, leg 2, thickness. mm")
    at: Vec = Field(description="box: lowest corner; cylinder: centre of its base; wedge: the corner. mm")
    axis: Axis = Field("z", description="cylinder: the axis it runs along; else 'z'")
    legs: str = Field("", max_length=8, description="wedge: the two leg directions, e.g. '+x,-z'; else ''")


class Place(_Form):
    interface: str = Field(description="the interface's name from the spec")
    block: str = Field(description="the block it sits on")
    face: Face = Field(description="the face of that block it sits on, e.g. '-x' = the block's low-x side")


class Part(_Form):
    """A part made of blocks. z points up as the part is used: the carried weight pulls down (-z)."""
    # First on purpose: the model writes in this order, so it thinks about the spec before it designs (2026-12-14,
    # user: "don't hardcode this, tell the model to think in situations like this").
    doubts: list[str] = Field(default=[], max_length=5, description=(
        "BEFORE designing, think like an engineer about the spec: values that don't fit together or with the "
        "things the part touches (sizes, spacings, loads, what it holds), each as a short question for the "
        "user with the numbers. Empty if everything makes sense."))
    blocks: Annotated[list[Block], Field(min_length=1, max_length=12)]
    places: list[Place] = Field(description="every interface of the spec, each on one block face")
    load_path: list[str] = Field(description="block names the load runs through: from the block with the "
                                             "load interface to the block with the fixed interface")
    reason: str = Field(max_length=500, description="why this shape: what each block does, in plain words")


FORM = Part.model_json_schema(mode="serialization")
DIRS = {"+x": (0, 1), "-x": (0, -1), "+y": (1, 1), "-y": (1, -1), "+z": (2, 1), "-z": (2, -1)}


def box(b: Block) -> tuple[list[float], list[float]]:
    """The block's bounding box (low corner, high corner)."""
    if b.kind == "box":
        return list(b.at), [a + s for a, s in zip(b.at, b.size)]
    if b.kind == "cylinder":
        i, r = "xyz".index(b.axis), b.size[0] / 2
        lo = [a - r for a in b.at]
        hi = [a + r for a in b.at]
        lo[i], hi[i] = b.at[i], b.at[i] + b.size[1]
        return lo, hi
    (i, si), (j, sj) = (DIRS[d.strip()] for d in b.legs.split(","))
    k = 3 - i - j
    lo, hi = list(b.at), list(b.at)
    for axis, sign, length in ((i, si, b.size[0]), (j, sj, b.size[1]), (k, 1, b.size[2])):
        (lo if sign < 0 else hi)[axis] += sign * length
    return lo, hi


TOL = 0.01


def joined(a: Block, b: Block, least: float) -> bool:
    """Do two blocks share a real face (both sides at least `least` mm), so the part is solid there?
    Touching at an edge or a corner, or only in the empty part of a wedge's or cylinder's outer box,
    doesn't count: that is a part hanging in free air (user rule 2026-12-14)."""
    (alo, ahi), (blo, bhi) = box(a), box(b)
    lo, hi = [max(x, y) for x, y in zip(alo, blo)], [min(x, y) for x, y in zip(ahi, bhi)]
    if any(h < l - TOL for l, h in zip(lo, hi)):
        return False                                          # apart
    return all(_real(blk, lo, hi, least) for blk in (a, b))


def _real(b: Block, lo: list[float], hi: list[float], least: float) -> bool:
    """Is the shared region (lo..hi) on the block itself, not in the empty corners of its outer box?"""
    size = [h - l for l, h in zip(lo, hi)]
    face = lambda n: all(size[m] >= least - TOL for m in range(3) if m != n)    # a face across axis n
    if b.kind == "box":
        return sum(s >= least - TOL for s in size) >= 2
    if b.kind == "wedge":                     # only its two flat leg faces (through the corner) are solid sides
        legs = [DIRS[d.strip()][0] for d in b.legs.split(",")]
        return any(lo[n] - TOL <= b.at[n] <= hi[n] + TOL and face(n) for n in legs)
    k = "xyz".index(b.axis)                   # cylinder: an end face, or reaching into the round side
    ends = (b.at[k], b.at[k] + b.size[1])
    others = [m for m in range(3) if m != k]
    near = sum(max(lo[m] - b.at[m], b.at[m] - hi[m], 0) ** 2 for m in others) ** 0.5   # region to the axis
    if any(lo[k] - TOL <= e <= hi[k] + TOL for e in ends) and face(k) and near < b.size[0] / 2:
        return True
    return size[k] >= least - TOL and near <= b.size[0] / 2 - least


def face_size(b: Block, face: str) -> tuple[float, float]:
    """The two side lengths of a block face (for a cylinder end: its diameter twice)."""
    lo, hi = box(b)
    n = DIRS[face][0]
    return tuple(hi[m] - lo[m] for m in range(3) if m != n)


def check(part: Part, feats: list[dict], least: float = 1.0) -> list[str]:
    """Problems with the AI's Part, each saying what to change. feats: features.features() for the spec.
    least: the smallest joint between two blocks (the method's minimum wall)."""
    errors, names = [], [b.name for b in part.blocks]
    blocks = {b.name: b for b in part.blocks}
    if len(set(names)) < len(names):
        errors.append("two blocks have the same name: give each block its own name")
    for b in part.blocks:
        if min(b.size[:2] if b.kind == "cylinder" else b.size) <= 0:
            errors.append(f"{b.name}: every size must be above 0")
        if b.kind == "cylinder" and b.size[2] >= b.size[0]:
            errors.append(f"{b.name}: the inner diameter must be smaller than the outer one")
        if b.kind == "wedge":
            dirs = [d.strip() for d in b.legs.split(",")]
            if len(dirs) != 2 or any(d not in DIRS for d in dirs) or DIRS[dirs[0]][0] == DIRS[dirs[1]][0]:
                errors.append(f"{b.name}: legs must name two different axes, e.g. '+x,-z'")
    if errors:
        return errors
    # One solid piece: every block must reach the first one through shared faces.
    done, todo = {names[0]}, list(names[1:])
    while todo and (nxt := next((n for n in todo if any(joined(blocks[n], blocks[j], least) for j in done)), None)):
        done.add(nxt)
        todo.remove(nxt)
    errors += [f"{n}: hangs in free air (it shares no face of at least {least:g} x {least:g} mm with the rest); "
               "move it so it sits flat against another block" for n in todo]
    by_name = {f["name"]: f for f in feats}
    placed = [p.interface for p in part.places]
    errors += [f"interface {n!r} isn't placed on any block" for n in by_name if n not in placed]
    errors += [f"interface {n!r} is placed twice" for n in set(placed) if placed.count(n) > 1]
    where = {}
    for p in part.places:
        f, b = by_name.get(p.interface), blocks.get(p.block)
        if not f or not b:
            errors.append(f"{p.interface} on {p.block}: no such {'interface' if not f else 'block'}")
            continue
        where[f["role"]] = where.get(f["role"], p.block)
        if "pad" in f and not all(x <= y + 0.05 for x, y in zip(sorted(f["pad"]), sorted(face_size(b, p.face)))):
            errors.append(f"{p.interface}: its holes need {f['pad'][0]:g} x {f['pad'][1]:g} mm but {p.block}'s "
                          f"{p.face} face is {' x '.join(f'{s:g}' for s in face_size(b, p.face))} mm: make it bigger")
        if f["kind"] == "bore" and (b.kind != "cylinder" or p.face[1] != b.axis):
            errors.append(f"{p.interface} is a bore: place it on the end face of a cylinder along its axis")
    path = part.load_path
    if any(n not in blocks for n in path):
        errors.append(f"load_path names blocks that don't exist; the blocks are: {', '.join(names)}")
    elif path and ((where.get("load") and path[0] != where["load"]) or
                   (where.get("fixed") and path[-1] != where["fixed"])):
        errors.append(f"load_path must start at {where.get('load')} (load interface) and end at "
                      f"{where.get('fixed')} (fixed interface)")
    elif not path:
        errors.append("load_path is empty: name the blocks the load runs through")
    else:
        errors += [f"load_path: {a} and {b} share no face, so the load can't pass" for a, b in zip(path, path[1:])
                   if not joined(blocks[a], blocks[b], least)]
    return errors + tidy(part, least)


def tidy(part: Part, least: float) -> list[str]:
    """Sensible, not only valid (user, 2026-12-14: "do these parts even make sense"): for every two boxes that
    join, a bar doubled by a second bar beside it should be one block, and the faces should line up instead of
    leaving steps. General geometry, no part types. Wedges and cylinders are left alone."""
    out, boxes = [], [b for b in part.blocks if b.kind == "box"]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            if not joined(a, b, least):
                continue
            (alo, ahi), (blo, bhi) = box(a), box(b)
            over = [min(x, y) - max(u, v) for u, x, v, y in zip(alo, ahi, blo, bhi)]
            normal = min(range(3), key=lambda m: over[m])            # the axis they meet across
            la, lb = (max(range(3), key=lambda m: s.size[m]) for s in (a, b))
            if la == lb != normal and over[la] > 0.5 * min(a.size[la], b.size[lb]):
                out.append(f"{a.name} and {b.name} lie side by side along their length: make them one block "
                           "(wider or thicker), not two")
                continue
            for m in (m for m in range(3) if m != normal):
                same = abs(alo[m] - blo[m]) <= TOL and abs(ahi[m] - bhi[m]) <= TOL
                inside = (alo[m] - TOL <= blo[m] and bhi[m] <= ahi[m] + TOL) or \
                         (blo[m] - TOL <= alo[m] and ahi[m] <= bhi[m] + TOL)
                if not (same or inside):
                    out.append(f"{a.name} and {b.name} are offset along {'xyz'[m]} ({alo[m]:g}..{ahi[m]:g} vs "
                               f"{blo[m]:g}..{bhi[m]:g} mm), which leaves a step: line them up, or let one "
                               "cover the other fully")
    return out
