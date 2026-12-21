"""The CAD stage (2026-12-14): the AI's building blocks + pieces A-D -> a checked model and its files.

Who does what (user: no hardcoded shapes):
  the part composer (AI) writes the part as building blocks (blocks.py) from the spec;
  code checks the blocks (one solid piece, interfaces fit), sizes the holes and bores (features.py),
  measures the part (measure.py), picks the approach, checks the method rules and the strength;
  export() (CadQuery, on WS2) builds the solid (build.py) and writes STEP / STL / DXF and SVG views.
"""
import math
from pathlib import Path
from types import SimpleNamespace

from pydantic import ValidationError

from core import approach, blocks, checks, data, features, measure, preview, strength
from core.schemas import errors_of


def inputs(spec: dict, bom: dict) -> tuple[dict, list[dict]]:
    """What the CAD needs from the spec and the method, and what is still missing (questions).
    No method chosen yet (2026-12-16: CAD comes before manufacturing): 'any method', the design rules every
    method can make, and the material the user named (else printed PETG); manufacturing checks the real one."""
    process = bom.get("chosen_method") or data.ANY
    row = next((r for r in bom.get("comparison", []) if r["method"] == process), {})
    if process == data.ANY:             # 2026-12-16 (user): the method the user named sets the CAD's rules
        material, values_for, why, named = data.design_material(((spec.get("made_with") or {}).get("value")) or "")
        process = values_for if named else data.ANY
        row = {"material": material, "values": data.properties(material, values_for), "why": why}
    # Data, never a question: looked up again here, so a comparison made before the values existed still works.
    values = row.get("values") or data.properties(row.get("material", ""), process)
    load = (spec.get("design_load") or {}).get("value")
    made, missing = features.features(spec, process)
    if not values:      # a material without data: the lab adds it to data/reference.csv, the user can't answer it
        missing.append(f"(for the lab, not the user) data/reference.csv has no stiffness and strength for "
                       f"{row.get('material', 'this material')}")
    if load is None:
        missing.append("the design load (the carried mass and the load factor)")
    missing += conflicts(spec, made)
    return {"process": process, "material": row.get("material"), "values": values, "load_n": load,
            "missing": missing, **({"material_why": row["why"]} if "why" in row else {})}, made


def conflicts(spec: dict, made: list[dict]) -> list[str]:
    """Spec answers that no shape can meet: the AI can't fix them, only the user (real run 2026-12-14:
    screws 200 mm apart need a 214.8 mm face, the size limit was 200 mm; 6 tries were spent on it)."""
    limit = sorted((spec.get("size_limit") or {}).get("value") or [], reverse=True)
    out = []
    for f in made:
        if "pad" in f and len(limit) == 3 and not (max(f["pad"]) <= limit[0] and min(f["pad"]) <= limit[1]):
            # Real run 2026-12-14: "closer holes, or a bigger size limit?" got "bigger" with no number, 3 times.
            closer = round(max(f["pad"]) - limit[0], 1)
            out.append(f"{f['name']}: its holes need a face of {f['pad'][0]:g} x {f['pad'][1]:g} mm (hole spacing "
                       f"plus edge distance), more than the size limit {' x '.join(f'{v:g}' for v in limit)} mm "
                       f"allows. Ask for a number: the holes at least {max(closer, 0):g} mm closer together, or a "
                       f"size limit whose longest side is at least {max(f['pad']):g} mm (e.g. "
                       f"{math.ceil(max(f['pad']) / 10) * 10:g} mm)")
    return out


def design(spec: dict, bom: dict, part: dict) -> dict:
    """Everything about the AI's part that needs no CadQuery. 'problems' go back to the AI to fix."""
    record, made = inputs(spec, bom)
    if record["missing"]:
        return record | {"problems": []}
    try:
        p = sized(blocks.Part.model_validate(part), made)
    except ValidationError as error:
        return record | {"problems": errors_of(error)}
    process, least = record["process"], data.rules(record["process"])["min_wall_mm"]
    record |= {"part": p.model_dump(), "features": made}
    if errors := blocks.check(p, made, least):
        return record | {"problems": errors}
    how, shape = approach.best(measure.shape(p, made, process), process, record["material"])
    problems, facts = checks.check(shape, process, record["material"])
    if (limit := (spec.get("size_limit") or {}).get("value")) and \
            any(s > l + 0.05 for s, l in zip(sorted(shape.size_mm), sorted(limit))):
        problems.append(f"{' x '.join(f'{s:g}' for s in shape.size_mm)} mm is over the size limit "
                        f"{' x '.join(f'{v:g}' for v in limit)} mm")
    rows = strength.check(measure.sections(p, made), record["load_n"], allowed(record), record["values"]["E_mpa"],
                          margin(record))
    # User 2026-12-21: braces are not in the first concepts; a part of several blocks hears of one only here.
    brace = (", or brace the corner where it meets the next block (a wedge with its two leg faces flat on both)"
             if len(p.blocks) > 1 else "")
    problems += [f"{r['section']} uses {r['uses']:.0%} of the allowed stress (strength / safety margin "
                 f"{margin(record):g}; {r['how']}): make it thicker or wider there{brace}" for r in rows if not r["ok"]]
    # Review 2026-12-16: a beam sagging 74 mm on 200 mm passed. The limit is the method's (method_rules.csv).
    sag = data.rules(process)["max_sag_ratio"]
    problems += [f"{r['section']} sags {r['sag_mm']:g} mm, more than {sag:.0%} of its {r['lever_mm']:g} mm lever: "
                 "make it stiffer (thicker in the bending direction)" for r in rows
                 if r["sag_mm"] > sag * r["lever_mm"] + 0.05]
    volume = blocks.volume(p)              # mass: the aerospace number (2026-12-16), shown on every concept
    mass = data.mass(volume, record["material"] or "")
    # Real run 2026-12-16 (c0321a44): a solid 162.6 g block passed a 40 g limit, and the chat called it "within".
    # Checked here, while the shape can still change, not first on the manufacturing page.
    if mass and (cap := (spec.get("mass_limit") or {}).get("value")) and mass > cap:
        problems.append(f"about {mass:g} g from the blocks, over the {cap:g} g mass limit: {_lighter(p, mass, cap)}")
    return record | {"size_mm": list(shape.size_mm), "approach": how, "facts": facts, "strength": rows,
                     "volume_cm3": volume, "mass_g": mass, "problems": problems}


def margin(record: dict) -> float:
    """The safety margin on top of the load factor (user 2026-12-16: 2, as decided for stage 3). It covers what
    the hand formula and the unverified material values miss. Per method in data/method_rules.csv."""
    return data.rules(record["process"])["margin"]


def _lighter(part, mass: float, cap: float) -> str:
    """How much less material passes, by geometry (real run 2026-12-20: 'use less material' gave no amount and
    the 3rd try missed by 1.4 g). Names the heaviest block's thinnest side at the size that would pass."""
    cut = (mass - cap) / mass
    text = f"{cut:.1%} less material passes"
    heaviest = max(part.blocks, key=lambda b: blocks.volume(SimpleNamespace(blocks=[b])))
    share = blocks.volume(SimpleNamespace(blocks=[heaviest])) / blocks.volume(part)
    if heaviest.kind != "cylinder" and share > cut:     # that block alone can shed it
        axis = min(range(3), key=lambda i: heaviest.size[i])
        t = heaviest.size[axis]
        text += (f", e.g. '{heaviest.name}' {t:g} mm thick along {'xyz'[axis]} at "
                 f"{math.floor(t * (1 - cut / share) * 10) / 10:g} mm (if the strength still passes)")
    return text + "; or fewer or smaller blocks, open shapes instead of solid ones"


def allowed(record: dict) -> float:
    """The stress a section may reach: the material's strength divided by the margin (MPa)."""
    return record["values"]["strength_mpa"] / margin(record)


def sized(part: blocks.Part, feats: list[dict]) -> blocks.Part:
    """Code sets what features.py sized: a bore's diameter on the cylinder it is placed on."""
    bores = {p.block: f["bore_d"] for p in part.places for f in feats if f["name"] == p.interface and "bore_d" in f}
    return part.model_copy(update={"blocks": [b.model_copy(update={"size": [b.size[0], b.size[1], bores[b.name]]})
                                              if b.name in bores and b.kind == "cylinder" else b
                                              for b in part.blocks]})


def blocking(cad: dict) -> list[str]:
    """Why the CAD can't be approved yet (app button and chat approval use the same list)."""
    if not cad.get("files"):                    # "pick": concepts are built, the user picks one (2026-12-16)
        return [cad["pick"]] if cad.get("pick") else ["the model hasn't been built yet"]
    return cad.get("missing", []) + cad.get("problems", [])


def export(record: dict, folder: Path) -> tuple[dict, list[str]]:
    """Build the solid with CadQuery and write the files. Returns (files, problems). WS2 only."""
    import cadquery as cq                      # only here: the rest of the app runs without CadQuery
    from core import build
    p, made = blocks.Part.model_validate(record["part"]), record["features"]
    part, problems = build.solid(p, made, record["process"])
    # The real geometry has the last word (user rule 2026-12-14): one solid, nothing hanging in free air.
    if (pieces := len(part.solids().vals())) != 1:
        return {}, [f"the model falls apart into {pieces} pieces: every block must sit flat against another"]
    folder.mkdir(parents=True, exist_ok=True)
    files = {"STEP": folder / "part.step"}
    cq.exporters.export(part, str(files["STEP"]))
    files["STL"] = folder / "part.stl"          # the printer's file, and the app's 3D view for every method
    cq.exporters.export(part, str(files["STL"]), tolerance=0.05, angularTolerance=0.1)
    if record["process"] == "laser cutting":
        for name, plate in build.plates(p, made):
            files[f"DXF {name}"] = folder / f"{name.replace(' ', '_')}.dxf"
            cq.exporters.export(plate.faces("<Z"), str(files[f"DXF {name}"]), exportType="DXF")
    for view, direction in VIEWS.items():      # pictures for the app
        files[view] = folder / f"{view}.svg"
        # Real run 2026-12-14: the default 200 px left margin cut the picture off, dotted hidden edges and black
        # lines on the dark page were hard to read. Now: small margins, visible edges only, a white background.
        cq.exporters.export(part, str(files[view]), exportType="SVG",
                            opt={"projectionDir": direction, "showAxes": False, "showHidden": False,
                                 "width": 480, "height": 360, "marginLeft": 20, "marginTop": 20})
        files[view].write_text(on_white(files[view].read_text(encoding="utf-8")), encoding="utf-8")
    box = part.val().BoundingBox()
    if not _same(sorted((box.xlen, box.ylen, box.zlen)), sorted(record["size_mm"])):
        problems.append(f"the model is {box.xlen:.1f} x {box.ylen:.1f} x {box.zlen:.1f} mm but the blocks measure "
                        f"{' x '.join(f'{s:g}' for s in record['size_mm'])} mm: a bug in the CAD code, not your design")
    return {k: str(v) for k, v in files.items()}, problems


VIEWS = {"front": (0, -1, 0), "top": (0, 0, 1), "side": (1, 0, 0), "3D": (1, -1, 0.8)}


def _same(a: list[float], b: list[float], tol: float = 0.5) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def on_white(svg: str) -> str:
    """A white sheet behind the drawing, so black lines read in the app's dark and light looks."""
    start = svg.index(">", svg.index("<svg")) + 1
    return svg[:start] + '<rect width="100%" height="100%" fill="white"/>' + svg[start:]


ROOT = Path("sessions")     # the app's session folders; each build gets its own: sessions/<id>/cad/v<version>


def write_cad(project, part: dict | None = None) -> str:
    """The orchestrator's tool. part: the composer's blocks (the composer agent is the next piece).
    Code all the way after that: check, measure, build, save; the report goes back to the AI."""
    if project.status["spec"] != "approved":
        return "CAD needs the approved spec first. Ask the user to approve the spec."
    record, _ = inputs(project.sections["spec"], {})     # the CAD stage designs for any method (2026-12-16)
    if record["missing"]:
        project.set("cad", "model", record | {"problems": []}, by="code", why="still needs answers")
        return ("Before the model can be built, ask the user (in one message): " + "; ".join(record["missing"])
                + ". Then call write_spec with their answers.")
    if part is None:                    # composer.write_cad always passes one; only questions get here without
        return "No part was composed: call write_cad again."
    record = build(project, part, ROOT / project.id / "cad" / f"v{project.version + 1}")
    project.set("cad", "model", record, by="code", why=f"built for {record['process']}")
    if "size_mm" not in record:
        return "The model couldn't be checked: " + "; ".join(record["problems"])
    return summary(record) + (" Problems to tell the user: " + "; ".join(record["problems"]) + "." if record["problems"]
                              else " No problems. Ask the user to check the drawing in the left panel and approve "
                                   "the CAD; the manufacturing page comes after that.")


def build(project, part: dict, folder: Path) -> dict:
    """One part checked, measured and (on WS2) built into files in `folder`: the picked model or a concept."""
    record = design(project.sections["spec"], {}, part)       # the CAD stage designs for any method (2026-12-16)
    if "size_mm" in record and not record["problems"]:
        try:
            record["files"], extra = export(record, folder)
            record["problems"] += extra
        except ImportError:
            record["problems"].append("CadQuery isn't installed where the app runs, so no files were made")
        folder.mkdir(parents=True, exist_ok=True)       # the how-it's-made animation needs no CadQuery
        if made := preview.gif(record, folder / "how_it_is_made.gif"):
            record.setdefault("files", {})["how it's made (GIF)"] = made
    return record


def summary(record: dict) -> str:
    """Size, what it is made for and the weakest place, in one or two sentences for the orchestrator."""
    text = f"{' x '.join(f'{s:g}' for s in record['size_mm'])} mm, " + \
        (f"about {record['mass_g']:g} g, " if record.get("mass_g") else "")
    text += (f"designed so any method can make it, sized for {record['material']} ({record['material_why']}). "
             if record["process"] == data.ANY else
             f"designed for {record['process']} in {record['material']} ({record['material_why']}). "
             if "material_why" in record else
             f"{record['process']} in {record['material']}. How to make it: {'; '.join(record['approach']['steps'])}. ")
    if worst := (record["strength"] or [None])[0]:
        text += (f"Strength: the weakest place ({worst['section']}) uses {worst['uses']:.0%} of the allowed "
                 f"stress (strength / {margin(record):g}).")
    return "Model built: " + text
