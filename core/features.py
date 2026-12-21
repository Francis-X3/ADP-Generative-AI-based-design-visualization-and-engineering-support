"""Interfaces -> features: the holes, bores and pads any part needs (CAD piece A, 2026-12-14).

The AI only says which block face an interface sits on. Code, not a model: each number says where
it came from (a standard, the user's spec, or a rule of thumb in data/method_rules.csv).
"""
import re

from core import data

# ISO 273 clearance holes, medium series (mm): a standard, so universal.
ISO_273 = {2: 2.4, 2.5: 2.9, 3: 3.4, 4: 4.5, 5: 5.5, 6: 6.6, 8: 9.0, 10: 11.0, 12: 13.5}
# ISO 261 coarse pitch (mm): a threaded hole is drilled to the tap drill, thread minus pitch (ISO 2306).
ISO_261 = {2: 0.4, 2.5: 0.45, 3: 0.5, 4: 0.7, 5: 0.8, 6: 1.0, 8: 1.25, 10: 1.5, 12: 1.75}
WOOD_EXTRA = 0.5    # rule of thumb: a wood screw passes a hole 0.5 mm wider than its thread


def clearance(screw: str | None) -> tuple[float, str] | None:
    """The hole a screw passes through, e.g. 'M4' -> 4.5 mm (ISO 273), 'wood screw 4 x 30' -> 4.5 mm."""
    if m := re.search(r"\bM(\d+(?:\.\d)?)(?![\d.])", screw or ""):     # 'M2.5x6', 'M3x8' (review 2026-12-16)
        size = float(m[1])
        return (ISO_273[size], f"ISO 273 clearance for M{m[1]}") if size in ISO_273 else None
    if m := re.search(r"(\d+(?:[.,]\d+)?)\s*x\s*\d+", screw or ""):
        d = float(m[1].replace(",", "."))
        return d + WOOD_EXTRA, f"screw {d:g} mm + {WOOD_EXTRA} mm (rule of thumb)"
    return None


def tap_drill(screw: str | None) -> tuple[float, str, str] | None:
    """A threaded hole: (tap drill, source, thread), e.g. 'M4' -> 3.3 mm (M4 minus its 0.7 mm pitch)."""
    if (m := re.search(r"\bM(\d+(?:\.\d)?)(?![\d.])", screw or "")) and (size := float(m[1])) in ISO_261:
        return round(size - ISO_261[size], 2), f"ISO 261/2306 tap drill for M{m[1]}", f"M{m[1]}"
    return None


def pattern(count: int, spacing: float | None) -> list[tuple[float, float]]:
    """Hole centres around (0, 0). 4 holes: a square (motor and board patterns); else one row.
    shortcut: rectangles and circles of holes need a second spacing; add it when a real part needs one."""
    if count == 1 or not spacing:
        return [(0.0, 0.0)][:count]
    if count == 4:
        h = spacing / 2
        return [(-h, -h), (h, -h), (-h, h), (h, h)]
    return [((i - (count - 1) / 2) * spacing, 0.0) for i in range(count)]


def feature(interface: dict, process: str) -> dict:
    """One interface as a feature for the chosen method. 'missing' lists what CAD still needs from the user."""
    rules = data.rules(process)
    i, out = interface, {"name": interface["name"], "role": interface["role"], "kind": interface["kind"],
                         "missing": [], "evidence": []}
    extra = rules["hole_extra_mm"]
    if i["kind"] == "contact face":                 # the block it sits on gives its size (nothing to drill)
        return out
    if i["kind"] == "bore":
        if not i.get("diameter"):
            out["missing"].append(f"{i['name']}: the diameter it goes around")
            return out
        out["bore_d"] = round(i["diameter"] + extra, 2)
        out["evidence"].append(f"bore {i['diameter']:g} mm + {extra:g} mm for {process}")
        out["min_wall"] = rules["min_wall_mm"]
        return out
    # screw holes
    # Real run 2026-12-21 (baac3509): 'threaded M4' became a 4.3 mm clearance hole. A thread is drilled to the tap
    # drill and tapped; a diameter in the spec is then the screw's clearance, not the hole.
    tapped = tap_drill(i.get("screw")) if i.get("threaded") else None
    hole = tapped[:2] if tapped else (i["diameter"], "from the spec") if i.get("diameter") else clearance(i.get("screw"))
    if i.get("threaded") and not tapped:
        out["missing"].append(f"{i['name']}: the metric thread size (e.g. M4) for the threaded holes")
    if not i.get("count"):
        out["missing"].append(f"{i['name']}: how many screws")
    if not hole:
        out["missing"].append(f"{i['name']}: the screw size or hole diameter")
    if (i.get("count") or 1) > 1 and not i.get("spacing"):
        out["missing"].append(f"{i['name']}: the distance between the holes")
    if out["missing"]:
        return out
    d = round(hole[0] + extra, 2)
    edge = round(rules["edge_factor"] * d, 1)
    holes = pattern(i["count"], i.get("spacing"))
    xs, ys = [x for x, _ in holes], [y for _, y in holes]
    if tapped:
        out["thread"] = tapped[2]
    out |= {"hole_d": d, "holes": holes, "edge": edge,
            "pad": (round(max(xs) - min(xs) + 2 * edge, 1), round(max(ys) - min(ys) + 2 * edge, 1))}
    out["evidence"] += [f"hole {hole[0]:g} mm ({hole[1]}) + {extra:g} mm for {process}",
                        f"edge distance {rules['edge_factor']:g} x hole ({rules['source']})"]
    return out


def features(spec: dict, process: str) -> tuple[list[dict], list[str]]:
    """All interfaces of the spec as features, and everything still missing before a model can be built."""
    made = [feature(i, process) for i in ((spec.get("interfaces") or {}).get("value") or [])]
    return made, [m for f in made for m in f["missing"]] or ([] if made else [
        "where the part touches other things: for each place, what it touches, whether it is screwed on or only "
        "rests there, and for screws how many, their size (e.g. M4) and the distance between them"])
