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

Connect by faces (2026-12-21, finding 40): a box may 'grow' out of a face of an earlier block instead of
giving size and at. The model says what touches what and which way ("the side leg hangs from the top leg's
-z face, flush with its -y edge, 30 long, 3 thick"); code works out size and at, so the block always
touches its parent. shortcut: boxes only; cylinders and wedges still use coordinates.
"""
import math
import re
from typing import Annotated, Literal

from core import data
from pydantic import BaseModel, ConfigDict, Field, model_validator

Axis = Literal["x", "y", "z"]
Face = Literal["+x", "-x", "+y", "-y", "+z", "-z"]
Vec = Annotated[list[float], Field(min_length=3, max_length=3)]


_DIRS = ("+x", "-x", "+y", "-y", "+z", "-z")
LEG_PAIRS = ["", *(f"{a},{b}" for a in _DIRS for b in _DIRS if a[1] != b[1])]   # 24 valid pairs, or none


class _Form(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class Grow(_Form):
    block: str = Field(description="the earlier block this one grows out of")
    face: Face = Field(description="that block's face it grows out of = the direction it grows, e.g. '-z' hangs down")
    flush: Literal["", "+x", "-x", "+y", "-y", "+z", "-z"] = Field(
        "", description="an edge of that face it lines up with, e.g. '-y' = along the face's low-y edge; '' = centred")
    length: float = Field(gt=0, description="how far it sticks out of the face, mm")
    thickness: float = Field(gt=0, description="mm, across the flush edge (centred: across the face's narrower side)")
    width: float = Field(0, ge=0, description="mm, the third side; 0 = as wide as the block it grows out of")

    @model_validator(mode="after")
    def _flush(self):
        if self.flush and self.flush[1] == self.face[1]:
            raise ValueError(f"grow: flush {self.flush!r} runs along the grow direction {self.face!r}; it must be an "
                             f"edge of the face, on another axis (or '' for centred)")
        return self


class Block(_Form):
    name: str = Field(max_length=40, description="what it is, e.g. 'wall plate', 'arm', 'rib', 'hub'")
    kind: Literal["box", "cylinder", "wedge"]
    size: Vec = Field(description="box: x, y, z lengths; cylinder: diameter, length, inner diameter (0 = "
                                  "solid); wedge: leg 1, leg 2, thickness. mm")
    at: Vec = Field(description="box: lowest corner; cylinder: centre of its base; wedge: the corner where its "
                                "two legs meet (the legs run away from it). mm")
    axis: Axis = Field("z", description="cylinder: the axis it runs along; else 'z'")
    # A fixed list (real run 2026-12-16: 9 rejects for 'no', 'yes', '+x,-x'): the form only offers valid pairs.
    legs: str = Field("", description="wedge: the two leg directions, e.g. '+x,-z'; else ''",
                      json_schema_extra={"enum": LEG_PAIRS})   # the model's form offers only these
    grow: Grow | None = Field(None, description="box only: grow out of an earlier block's face; code then works out "
                                                "size and at (write zeros there). null = placed by size and at")

    @model_validator(mode="before")
    @classmethod
    def _no_legs(cls, data):
        if isinstance(data, dict) and data.get("kind") != "wedge":
            data = {**data, "legs": ""}          # legs mean nothing on a box or cylinder
        return data

    @model_validator(mode="after")
    def _legs(self):
        # Real run 2026-12-16: legs 'no' crashed repair() (it runs before check) and killed the turn. Checked on
        # reading, so a bad wedge is a normal 'fix this' message to the model.
        dirs = [d.strip() for d in self.legs.split(",")]
        if self.grow and self.kind != "box":
            raise ValueError(f"{self.name}: only a box can grow out of another block; give this {self.kind} "
                             "size and at, and grow null")
        if self.kind == "wedge" and (len(dirs) != 2 or any(d not in DIRS for d in dirs) or DIRS[dirs[0]][0] == DIRS[dirs[1]][0]):
            raise ValueError(f"{self.name}: legs are the two directions the wedge's sides run from its corner "
                             f"'at', on two different axes, e.g. '+x,-z' = one side along +x, one down -z "
                             f"(got {self.legs!r})")
        return self


class Place(_Form):
    interface: str = Field(description="the interface's name from the spec")
    # 2026-12-16 (real run): a part 'under my drone' got its drone holes on a side face. Written BEFORE the face,
    # so the face follows from the spec's words; the reviewer checks this line against the spec.
    toward: str = Field("", max_length=200, description=(
        "BEFORE choosing the face: where the thing this interface touches lies, seen from the part, quoting the "
        "spec's words, and so which way the face points (z is up), e.g. \"the shelf rests on it ('sits on "
        "top') -> +z\""))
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

    @model_validator(mode="before")
    @classmethod
    def _roots(cls, data):
        """Real run 2026-12-21 (dfb255f6, finding 41): the form asks every field, so the model wrote a dummy grow on
        the first block (parent '' or length 0) and all 3 concepts failed. The first block is the start: nothing
        comes before it to grow from. A grow with no parent named means 'not grown'. Both are read as null here,
        before the grow form's own checks. Later: a non-box with a real size and at keeps them (finding 42)."""
        if isinstance(data, dict) and isinstance(data.get("blocks"), list):
            data = {**data, "blocks": [dict(b) for b in data["blocks"]]}
            for i, b in enumerate(data["blocks"]):
                g = b.get("grow")
                if isinstance(g, dict) and (i == 0 or not str(g.get("block") or "").strip() or
                                            (b.get("kind") != "box" and any(b.get("size") or []))):
                    b["grow"] = None
        return data

    @model_validator(mode="after")
    def _grown(self):
        """Grown blocks get their size and at from their parent, in list order (a parent comes first)."""
        plain = lambda s: re.sub(r"[\s_-]+", "", s).lower()
        done: dict[str, Block] = {}
        for b in self.blocks:
            if g := b.grow:
                parent = done.get(plain(g.block))
                if not parent:
                    raise ValueError(f"{b.name}: grows out of {g.block!r}, which is not a block listed before it")
                b.at, b.size = _grow(box(parent), g)
            done[plain(b.name)] = b
        return self


FORM = Part.model_json_schema(mode="serialization")
DIRS = {"+x": (0, 1), "-x": (0, -1), "+y": (1, 1), "-y": (1, -1), "+z": (2, 1), "-z": (2, -1)}


def _grow(parent: tuple[list[float], list[float]], g: Grow) -> tuple[list[float], list[float]]:
    """(at, size) of a box grown out of a parent's face: on the face, 'length' outward; 'thickness' at the flush
    edge (or centred across the face's narrower side); 'width' the rest, centred (0 = the parent's)."""
    (plo, phi), (n, sign) = parent, DIRS[g.face]
    lo, hi = list(plo), list(phi)
    lo[n], hi[n] = (phi[n], phi[n] + g.length) if sign > 0 else (plo[n] - g.length, plo[n])
    side = [a for a in range(3) if a != n]
    t = DIRS[g.flush][0] if g.flush else min(side, key=lambda a: phi[a] - plo[a])
    w = next(a for a in side if a != t)
    if g.flush:
        lo[t], hi[t] = (phi[t] - g.thickness, phi[t]) if DIRS[g.flush][1] > 0 else (plo[t], plo[t] + g.thickness)
    else:
        mid = (plo[t] + phi[t]) / 2
        lo[t], hi[t] = mid - g.thickness / 2, mid + g.thickness / 2
    if g.width:
        mid = (plo[w] + phi[w]) / 2
        lo[w], hi[w] = mid - g.width / 2, mid + g.width / 2
    return [round(v, 3) for v in lo], [round(b - a, 3) for a, b in zip(lo, hi)]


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


def outline(part: dict, h: int, v: int) -> list[tuple]:
    """Each block as seen along the third axis (a view for drawings and the how-it's-made pictures): ('poly', points) or ('circle', centre, radius, inner radius)."""
    out = []
    for raw in part["blocks"]:
        b = Block.model_validate(raw)
        legs = [DIRS[d.strip()] for d in b.legs.split(",")] if b.kind == "wedge" else []
        if b.kind == "cylinder" and "xyz".index(b.axis) == 3 - h - v:          # seen end on: a circle
            out.append(("circle", (b.at[h], b.at[v]), b.size[0] / 2, b.size[2] / 2))
        elif legs and {axis for axis, _ in legs} == {h, v}:                     # a rib seen flat: a triangle
            pts = [(b.at[h], b.at[v])]
            for (axis, sign), length in zip(legs, b.size[:2]):
                p = [b.at[h], b.at[v]]
                p[0 if axis == h else 1] += sign * length
                pts.append(tuple(p))
            out.append(("poly", pts))
        else:                                                                   # its outline: a rectangle
            lo, hi = box(b)
            out.append(("poly", [(lo[h], lo[v]), (hi[h], lo[v]), (hi[h], hi[v]), (lo[h], hi[v])]))
    return out


def extent(shapes: list[tuple]) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for s in shapes:
        if s[0] == "poly":
            xs += [p[0] for p in s[1]]
            ys += [p[1] for p in s[1]]
        else:
            (cx, cy), r = s[1], s[2]
            xs += [cx - r, cx + r]
            ys += [cy - r, cy + r]
    return min(xs), min(ys), max(xs), max(ys)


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


def volume(part) -> float:
    """Material volume in cm3 from the blocks (a wedge is half its box). shortcut: holes and overlaps are not
    subtracted, so a few % high; the CAD solid gives the exact value once CadQuery builds it."""
    total = 0.0
    for b in part.blocks:
        if b.kind == "cylinder":
            total += 3.14159 / 4 * (b.size[0] ** 2 - b.size[2] ** 2) * b.size[1]
        else:
            total += b.size[0] * b.size[1] * b.size[2] * (0.5 if b.kind == "wedge" else 1)
    return round(total / 1000, 2)


def face_size(b: Block, face: str) -> tuple[float, float]:
    """The two side lengths of a block face (for a cylinder end: its diameter twice)."""
    lo, hi = box(b)
    n = DIRS[face][0]
    return tuple(hi[m] - lo[m] for m in range(3) if m != n)


def covered(b: Block, face: str, pad: list[float], others: list[Block]) -> str | None:
    """The name of a block standing on this face so that the hole pad no longer fits on the free rest of it.
    shortcut: blocks as their outer boxes, one covering block at a time; enough for plates and columns."""
    lo, hi = box(b)
    n, sign = DIRS[face]
    plane = hi[n] if sign > 0 else lo[n]
    u, v = [m for m in range(3) if m != n]
    need = sorted(pad)
    for o in others:
        if o.name == b.name:
            continue
        olo, ohi = box(o)
        if abs((olo[n] if sign > 0 else ohi[n]) - plane) > TOL:
            continue                                         # not standing on this face
        cu = (max(lo[u], olo[u]), min(hi[u], ohi[u]))
        cv = (max(lo[v], olo[v]), min(hi[v], ohi[v]))
        if cu[1] - cu[0] <= TOL or cv[1] - cv[0] <= TOL:
            continue                                         # touches only an edge, or not at all
        free = [(cu[0] - lo[u], hi[v] - lo[v]), (hi[u] - cu[1], hi[v] - lo[v]),
                (hi[u] - lo[u], cv[0] - lo[v]), (hi[u] - lo[u], hi[v] - cv[1])]
        if not any(all(x <= y + 0.05 for x, y in zip(need, sorted(r))) for r in free):
            return o.name
    return None


def blind(b: Block, back: str, f: dict, others: list[Block]) -> str | None:
    """The block standing on the back of a hole pattern right where a screw head and its driver go (a circle of
    one hole diameter around each hole), if any. Hole positions as build.py cuts them: along the face's long side."""
    lo, hi = box(b)
    n, sign = DIRS[back]
    plane = hi[n] if sign > 0 else lo[n]
    long_, short = sorted((m for m in range(3) if m != n), key=lambda m: -(hi[m] - lo[m]))
    centre, r = [(l + h) / 2 for l, h in zip(lo, hi)], f.get("hole_d", 0)
    for o in others:
        olo, ohi = box(o)
        if o.name == b.name or abs((olo[n] if sign > 0 else ohi[n]) - plane) > TOL:
            continue
        for u, v in f.get("holes") or []:
            p = {long_: centre[long_] + u, short: centre[short] + v}
            if all(olo[m] < p[m] + r - TOL and p[m] - r + TOL < ohi[m] for m in (long_, short)):
                return o.name
    return None


def _round_face(b: Block, f: dict) -> str:
    """Holes on a round end face: each needs its edge distance to the outside and to the bore (review 2026-12-16:
    a square pattern on a tube end passed as if the face were square, and broke into the bore)."""
    holes = f.get("holes") or []
    if not holes:
        return ""
    edge = f.get("edge") or (min(f["pad"]) / 2 - max(max(abs(u), abs(v)) for u, v in holes))   # hole centre to edge
    r = max(math.hypot(u, v) for u, v in holes)
    outer, inner = b.size[0] / 2, b.size[2] / 2
    if r + edge > outer + 0.05:
        return (f"its holes sit {r:.1f} mm from the centre and need {edge:.1f} mm to the edge, more than the "
                f"{b.size[0]:g} mm diameter allows: make the cylinder at least {2 * (r + edge):.1f} mm wide")
    if inner and min(math.hypot(u, v) for u, v in holes) - edge < inner - 0.05:
        return (f"its holes come within {edge:.1f} mm of the {b.size[2]:g} mm bore: make the bore smaller or the "
                "cylinder wider")
    return ""


def _loose_leg(b: Block, others: list[Block], least: float) -> str:
    """A wedge braces only when BOTH flat leg faces sit against blocks (real run 2026-12-16: a rib's legs ran
    the wrong way from its corner and it hung below the part, touching one block). Geometry, any part."""
    (i, si), (j, sj) = (DIRS[d.strip()] for d in b.legs.split(","))
    k = 3 - i - j
    span = {i: sorted((b.at[i], b.at[i] + si * b.size[0])), j: sorted((b.at[j], b.at[j] + sj * b.size[1])),
            k: (b.at[k], b.at[k] + b.size[2])}
    for n, s, leg in ((j, sj, i), (i, si, j)):        # the face across axis n holds the leg along the other axis
        plane, ok = b.at[n], False
        for o in others:
            lo, hi = box(o)
            outside = lo[n] < plane - TOL if s > 0 else hi[n] > plane + TOL    # o reaches the free side
            on = lo[n] - TOL <= plane <= hi[n] + TOL
            if on and outside and all(min(hi[m], span[m][1]) - max(lo[m], span[m][0]) >= least - TOL
                                      for m in (leg, k)):
                ok = True
                break
        if not ok:
            side = ("-" if s > 0 else "+") + "xyz"[n]
            return (f"its leg along {'+' if (si if leg == i else sj) > 0 else '-'}{'xyz'[leg]} touches no block on "
                    f"its {side} side, so it braces nothing. A wedge's corner 'at' {b.at} is where its two legs "
                    f"meet and the legs '{b.legs}' run away from it: put the corner where the two blocks it "
                    "braces meet, each leg flat along one of them")
    return ""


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
            # Real run 2026-12-16: 28 rejects, the model wrote cylinders like boxes ([18, 18, 60]) and the bare
            # 'inner must be smaller' never told it how its numbers were read.
            d, length, inner = b.size
            errors.append(f"{b.name}: a cylinder's size is [diameter, length, inner diameter], so {b.size} reads "
                          f"as diameter {d:g}, length {length:g}, inner {inner:g}: a hole wider than the cylinder. "
                          f"A solid one {d:g} wide and {max(length, inner):g} long is [{d:g}, {max(length, inner):g}, 0]")
    if errors:
        return errors
    # One solid piece: every block must reach the first one through shared faces.
    done, todo = {names[0]}, list(names[1:])
    while todo and (nxt := next((n for n in todo if any(joined(blocks[n], blocks[j], least) for j in done)), None)):
        done.add(nxt)
        todo.remove(nxt)
    errors += [f"{n}: hangs in free air (it shares no face of at least {least:g} x {least:g} mm with the rest); "
               "move it so it sits flat against another block" for n in todo]
    errors += [f"{b.name}: {loose}" for b in part.blocks if b.kind == "wedge"
               and (loose := _loose_leg(b, [o for o in part.blocks if o is not b], least))]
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
        fits = lambda face: all(x <= y + 0.05 for x, y in zip(sorted(f["pad"]), sorted(face_size(b, face))))
        if "pad" in f and not fits(p.face):
            # Real run 2026-12-16: 'make it bigger' sent it over the size limit and back (40 -> 43.6 -> 40),
            # while the same block's +z face already fit. Name the faces that fit: geometry, any product.
            other = [d for d in DIRS if fits(d)]
            errors.append(f"{p.interface}: its holes need {f['pad'][0]:g} x {f['pad'][1]:g} mm but {p.block}'s "
                          f"{p.face} face is {' x '.join(f'{s:g}' for s in face_size(b, p.face))} mm: "
                          + (f"its {' and '.join(other)} faces fit; use the one that faces what this interface "
                             "touches, or add a block whose face points that way, or make the block bigger"
                             if other else "make it bigger, or add a block whose face points the way it needs"))
        if f["kind"] == "screw holes" and fits(p.face):
            # Review 2026-12-16: the holes go through the block; a block right behind them makes them blind.
            back = ("-" if p.face[0] == "+" else "+") + p.face[1]
            if behind := blind(b, back, f, part.blocks):
                errors.append(f"{p.interface}: {behind} sits behind {p.block}'s holes (its {back} face), so the "
                              "screws can't go through: move it off the holes, or put the holes elsewhere")
            if b.kind == "cylinder" and p.face[1] == b.axis and (ring := _round_face(b, f)):
                errors.append(f"{p.interface}: {ring}")
        if "pad" in f and fits(p.face) and (cover := covered(b, p.face, f["pad"], part.blocks)):
            # Real run 2026-12-16: the drone holes sat on the base's top face, under the column standing there.
            errors.append(f"{p.interface}: {cover} covers {p.block}'s {p.face} face, where its holes go: put "
                          f"them on a free outer face, or move {cover} off that face")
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
            # Real run 2026-12-21 (baac3509): an L (40 x 40 top leg, 40 mm wide leg hanging down) was called a
            # doubled bar 4 times. Doubled bars share most of a face; an L or T shares only a strip.
            shared = math.prod(over[m] for m in range(3) if m != normal)
            face = lambda s: math.prod(s.size[m] for m in range(3) if m != normal)
            if la == lb != normal and over[la] > SIDE_LENGTH * min(a.size[la], b.size[lb]) \
                    and shared >= SIDE_FACE * max(face(a), face(b)):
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


SNAP_MM = data.setting("snap_mm")     # a gap up to this is a slip, not a design idea (data/settings.csv)
SIDE_LENGTH, SIDE_FACE = (float(data.setting(n)) for n in ("side_by_side_length", "side_by_side_face"))


def _gap(a: Block, b: Block, least: float) -> tuple[int, float] | None:
    """(axis, move) that makes block a sit flat on block b, if a misses b along one axis by at most SNAP_MM
    and they line up (at least `least` mm) on the other two."""
    (alo, ahi), (blo, bhi) = box(a), box(b)
    apart = [(n, blo[n] - ahi[n] if blo[n] > ahi[n] else bhi[n] - alo[n] if alo[n] > bhi[n] else 0.0)
             for n in range(3)]
    gaps = [(n, g) for n, g in apart if abs(g) > TOL]
    if len(gaps) != 1 or abs(gaps[0][1]) > SNAP_MM:
        return None
    n = gaps[0][0]
    if any(min(ahi[m], bhi[m]) - max(alo[m], blo[m]) < least - TOL for m in range(3) if m != n):
        return None
    return gaps[0]


def _route(part: Part, start: str, end: str, least: float) -> list[str] | None:
    """The shortest chain of blocks sharing faces from start to end: the way the load runs."""
    blocks, seen, todo = {b.name: b for b in part.blocks}, {start: [start]}, [start]
    while todo:
        name = todo.pop(0)
        if name == end:
            return seen[name]
        for other in blocks:
            if other not in seen and joined(blocks[name], blocks[other], least):
                seen[other] = seen[name] + [other]
                todo.append(other)
    return None


def repair(part: Part, feats: list[dict], least: float) -> tuple[Part, list[str]]:
    """Slips code fixes itself instead of sending them back (real run 2026-12-14: 17 of 22 composer answers
    were rejected, often for a block a few mm off its neighbour or a load path in the wrong order).
    A block that misses another by up to SNAP_MM is moved flush; the load path is worked out from the
    geometry. Bigger problems still go back to the AI. Returns the repaired part and what code changed."""
    part, notes = part.model_copy(deep=True), []
    blocks = part.blocks
    # Real run 2026-12-20 (aeb82221): 'drone_frame_interface' for the spec's 'drone frame interface' failed 2 of 3
    # concepts. Names that differ only in case, spaces, '_' or '-' are the same name: code writes the spec's.
    plain = lambda s: re.sub(r"[\s_-]+", "", s).lower()
    spec_names = {plain(f["name"]): f["name"] for f in feats}
    block_names = {plain(b.name): b.name for b in blocks}
    for p in part.places:
        for attr, known in (("interface", spec_names), ("block", block_names)):
            if (right := known.get(plain(getattr(p, attr)))) and right != getattr(p, attr):
                notes.append(f"{attr} name {getattr(p, attr)!r} read as {right!r}")
                setattr(p, attr, right)
    reached = {blocks[0].name}
    changed = True
    while changed:
        changed = False
        for b in blocks:
            if b.name in reached:
                continue
            if any(joined(b, o, least) for o in blocks if o.name in reached):
                reached.add(b.name)
                changed = True
                continue
            for o in (o for o in blocks if o.name in reached):
                if fix := _gap(b, o, least):
                    n, move = fix
                    b.at[n] = round(b.at[n] + move, 3)
                    notes.append(f"moved {b.name} {move:+g} mm along {'xyz'[n]} to sit flat on {o.name}")
                    reached.add(b.name)
                    changed = True
                    break
    roles = {f["name"]: f["role"] for f in feats}
    where = {}
    for p in part.places:
        where.setdefault(roles.get(p.interface), p.block)
    names = {b.name for b in blocks}
    if where.get("load") in names and where.get("fixed") in names:
        route = _route(part, where["load"], where["fixed"], least)
        if route and route != part.load_path:
            notes.append(f"load path set from the geometry: {' -> '.join(route)}")
            part.load_path = route
    return part, notes
