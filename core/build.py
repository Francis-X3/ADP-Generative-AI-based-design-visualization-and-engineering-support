"""Blocks -> one CadQuery solid, with the holes and rounded inside corners (2026-12-14). WS2 only.

Everything here follows from the Part and the features: no shape is fixed in code.
  each block becomes a box, a (hollow) cylinder or a triangular wedge;
  they are joined into one solid (cad.py refuses anything that falls apart);
  each interface's holes go through the block it sits on, from its face, as sized by features.py;
  inside corners get the method's radius (milling: the end mill can't cut a sharp inside corner).
"""
from core import data
from core.blocks import DIRS, Block, Part, box
from core.measure import face_axes, face_centre

AXIS = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}


def solid(part: Part, feats: list[dict], process: str):
    """(the part as a cadquery Workplane, problems). Problems: corners that couldn't be rounded."""
    import cadquery as cq
    body = _fuse([block(b) for b in part.blocks])
    tools = holes(part, feats)
    if tools:
        body = body.cut(_fuse(tools))
    problems = []
    radius = data.method_rules()[process]["min_inside_radius_mm"]
    if radius and len(part.blocks) > 1:
        body, problems = _round_inside(body, radius)
    return cq.Workplane("XY").add(body.clean()), problems


def plates(part: Part, feats: list[dict]):
    """Laser cutting: each block as a flat plate with its own holes, laid in XY for the DXF."""
    import cadquery as cq
    tools = holes(part, feats)
    out = []
    for b in part.blocks:
        piece = block(b)
        mine = [t for t in tools if t.intersect(piece).Volume() > 0]
        if mine:
            piece = piece.cut(_fuse(mine))
        thin = _thin_axis(b)
        if thin == 0:
            piece = piece.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 1, 0), -90)
        elif thin == 1:
            piece = piece.rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 90)
        bb = piece.BoundingBox()
        piece = piece.translate(cq.Vector(-bb.xmin, -bb.ymin, -bb.zmin))
        out.append((b.name, cq.Workplane("XY").add(piece)))
    return out


def block(b: Block):
    import cadquery as cq
    if b.kind == "box":
        return cq.Solid.makeBox(*b.size, pnt=cq.Vector(*b.at))
    if b.kind == "cylinder":
        d, length, inner = b.size
        axis = cq.Vector(*AXIS[b.axis])
        tube = cq.Solid.makeCylinder(d / 2, length, cq.Vector(*b.at), axis)
        return tube.cut(cq.Solid.makeCylinder(inner / 2, length, cq.Vector(*b.at), axis)) if inner else tube
    (i, si), (j, sj) = (DIRS[d.strip()] for d in b.legs.split(","))
    k = 3 - i - j
    corner = cq.Vector(*b.at)
    leg = lambda axis, sign, length: corner + cq.Vector(*[sign * length if n == axis else 0 for n in range(3)])
    points = [corner, leg(i, si, b.size[0]), leg(j, sj, b.size[1]), corner]
    wire = cq.Wire.makePolygon(points)
    return cq.Solid.extrudeLinear(wire, [], cq.Vector(*[b.size[2] if n == k else 0 for n in range(3)]))


def holes(part: Part, feats: list[dict]) -> list:
    """One cylinder per screw hole: from the interface's face, through the block it sits on (not beyond)."""
    import cadquery as cq
    blocks, by_name = {b.name: b for b in part.blocks}, {f["name"]: f for f in feats}
    tools = []
    for p in part.places:
        f, b = by_name.get(p.interface), blocks.get(p.block)
        if not f or not b or not f.get("holes"):
            continue
        n, sign = DIRS[p.face]
        u, v = face_axes(b, p.face)
        lo, hi = box(b)
        depth = hi[n] - lo[n]
        centre = face_centre(b, p.face)
        for du, dv in f["holes"]:
            at = list(centre)
            at[u] += du
            at[v] += dv
            at[n] += sign * 0.01                      # start just outside the face
            inward = cq.Vector(*[-sign if m == n else 0 for m in range(3)])
            tools.append(cq.Solid.makeCylinder(f["hole_d"] / 2, depth + 0.02, cq.Vector(*at), inward))
    return tools


def _fuse(shapes):
    first, *rest = shapes
    return first.fuse(*rest).clean() if rest else first


def _thin_axis(b: Block) -> int:
    if b.kind == "wedge":
        return 3 - sum(DIRS[d.strip()][0] for d in b.legs.split(","))
    return min(range(3), key=lambda m: b.size[m])


def _round_inside(body, radius: float):
    """Round every inside (concave) edge. An edge is inside if a point just off it, between its two faces'
    outward normals, lies inside the solid. If the rounding fails, the sharp model is kept and said so."""
    import cadquery as cq
    inside = []
    for edge in body.Edges():
        faces = edge.ancestors(body, "Face").Faces()     # the faces of the body that meet at this edge
        if len(faces) != 2:
            continue
        mid = edge.positionAt(0.5)
        out = faces[0].normalAt(mid) + faces[1].normalAt(mid)
        if out.Length < 1e-6:
            continue
        probe = mid + out.normalized() * 0.05
        if body.isInside(probe, 1e-4):
            inside.append(edge)
    if not inside:
        return body, []
    try:
        return body.fillet(radius, inside), []
    except Exception as error:                        # OCC refuses some fillets (e.g. radius too big for a wall)
        return body, [f"the inside corners couldn't be rounded to {radius:g} mm ({type(error).__name__}): "
                      "make the walls next to the corners thicker"]
