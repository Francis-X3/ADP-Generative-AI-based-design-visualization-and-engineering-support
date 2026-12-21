"""The part composer (2026-12-14): the AI writes the part as building blocks; code checks, sizes and builds.

Limits: the composer only places boxes, cylinders and wedges (blocks.py). Code repairs small slips and checks
every answer (one solid piece, interfaces fit, size limit, strength), sending problems back at most 3 times
(audit.MAX_FIXES). Placing boxes by coordinates is hard for a language model: a fix can break something else.
"""
import json
import re

from pydantic import ValidationError

from core import blocks, cad, data, features
from core.agents import APP_SAYS, write_spec
from core.audit import audited
from core.schemas import to_confirm
from core.levels import DEFAULT
from core.schemas import errors_of
from core.strength import thickness_for

COMPOSER = (
    "You design one part as a few simple building blocks: box, cylinder, wedge (a triangular rib). "
    "First write doubts: read the spec like an engineer and ask about values that make no sense together or "
    "with what the part touches. Then design with the spec as it is (the user answers the doubts later).\n"
    "Give sizes and positions in mm, with z pointing UP as the part is used: the carried weight pulls down.\n"
    # Real run 2026-12-16: a bracket under a drone got its payload on a side face 4 times in a row, and the
    # drone holes on a face a column stood on, while one flat plate (holes on top, payload below) fit.
    "- Before any block, decide for EACH interface which way it faces, and write why in its place's 'toward', "
    "quoting the spec: the "
    "fixed interface faces what the part attaches to (under something -> +z; on a wall -> the wall side); the "
    "load interface faces the held item (hanging below -> -z; resting on top -> +z). Interfaces on opposite "
    "sides of one plate is often the simplest part: try that first.\n"
    "- Every block must sit flat against another block with a shared face (never only an edge or a corner): "
    "the part must be ONE solid piece, nothing hanging in free air.\n"
    "- Place every interface of the spec on an OUTER face of a block that is big enough for its holes "
    "(the face sizes needed are given). A bore goes on the end face of a cylinder along its axis.\n"
    # Real runs 2026-12-21 (baac3509, finding 40): no leg ever hung down; the composer grew blocks until a side face
    # fit instead. Connect by faces: the model says what touches what, code places it (blocks.py 'grow').
    "- Place the FIRST block with size and at, and grow null. Every other box GROWS out of a face of an earlier block: give "
    "'grow' (that block, its face = the direction it grows, the edge it lines up with or '' for centred, length, "
    "thickness, width or 0 for as wide) and write zeros in its size and at; code places it, touching. Example "
    "(no product): a wall standing on the +y edge of a base plate = grow {block: 'base', face: '+z', flush: "
    "'+y', length: 20, thickness: 3, width: 0}. Cylinders and wedges still use size and at.\n"
    "- Sizes the user gives ('40 x 30 x 3 mm') are lengths, not axes: with grow, the length runs out of the "
    "face and the thickness across it. An interface's 'faces' (the user's words) says which way its face "
    "points; if no face of your blocks points that way, grow a block that does.\n"
    # Real run 2026-12-21 (baac3509): an L's second leg stacked on the top face, over the drone holes, in 2 of 3.
    "- An interface's face stays free: no other block sits on it, because the thing it touches goes there. A "
    "second leg leaves from an edge of that block or from its opposite face.\n"
    "- load_path: the blocks the weight runs through, from the block with the load interface to the block "
    "with the fixed interface.\n"
    "- Use as few blocks as the job needs; make walls at least the method's minimum. Use the thickness "
    "guide for blocks in the load path.\n"
    # 2026-12-14, user: "do these parts even make sense": a block per interface, glued beside the arm, with steps.
    "- Put each interface on a block the load already runs through; never add a block only to carry an "
    "interface. If a face is too small, make that block bigger.\n"
    "- Blocks that touch line up: give them the same width and the same start and end where they meet, so "
    "there are no steps; never put two bars side by side along their length (make one wider block).\n"
    "- Code sizes all holes and bores itself: never add blocks for holes.\n"
    "- reason: say in plain words what each block does."
)

# Gemma's review of the blocks was taken out 2026-12-16 (log review): it reads coordinates as plain numbers,
# all 4 of its CAD objections were false, and following one broke a working model. Code checks the geometry
# exactly; a later step lets the image model look at the drawing instead.


def task(spec: dict, bom: dict, change: str, current: dict | None) -> str:
    """Everything the composer needs, worked out by code: face sizes, minimum wall, a thickness guide."""
    record, made = cad.inputs(spec, bom)
    rules = data.rules(record["process"])
    sides = "\n".join(f"- {f['name']} ({f['role']}, {f['kind']}" + (f", needs a face of at least "
                      f"{f['pad'][0]:g} x {f['pad'][1]:g} mm" if "pad" in f else "")
                      + (f", bore {f['bore_d']:g} mm" if "bore_d" in f else "") + ")" for f in made)
    widths = sorted({round(f["pad"][1]) for f in made if "pad" in f} or {20})
    guide = "\n".join(f"- {w} mm wide, load {lever} mm away: at least {thickness_for(record['load_n'], lever, w, cad.allowed(record)):g} mm thick"
                      for w in widths for lever in (25, 50, 100, 150))
    wanted = {k: (spec.get(k) or {}).get("value") for k in
              ("part_type", "holds", "connects_to", "size_limit", "mass_limit", "key_dimensions", "interfaces")}
    text = (f"The part (from the approved spec):\n{json.dumps(wanted, indent=1)}\n\n"
            + (f"No method chosen yet: design it so any lab method can make it, sized for {record['material']}; "
               if record["process"] == data.ANY else f"Made by {record['process']} in {record['material']}; ")
            + f"minimum wall {rules['min_wall_mm']:g} mm.\n"
            f"Interfaces and the faces they need:\n{sides}\n\n"
            f"Thickness guide (code, for {record['load_n']:g} N incl. the load factor):\n{guide}\n"
            # Real run 2026-12-20: twice a solid block filling the 90 x 90 x 30 mm space (656 g, 60 g allowed).
            "size_limit and mass_limit are maximums, never sizes to fill: start from what the interfaces need "
            "(their faces and spacing) and the thickness guide, and add material only where the load runs.\n")
    if current:
        text += f"\nThe current model:\n{json.dumps(current, indent=1)}\n"
    if (spec.get("key_dimensions") or {}).get("status") == "estimated":
        # Real run 2026-12-20 (aeb82221): an estimated 90 x 90 plate (the size limit) beat the user's 60 x 60.
        text += "\nThe key_dimensions are the assistant's estimate, not the user's: a size the user gives wins.\n"
    return text + (f"\nWhat to change: {change}\nA shape the user describes in their own words is the shape: the "
                   "same blocks, sizes and faces. Check your answer against it before you send it.\n"
                   if change else "") + "\nWrite the part."


def write_cad(change: str, project, conversation: list[dict] | None = None, level: str = DEFAULT,
              mode: str = "") -> str:
    """The orchestrator's tool. mode 'concepts': three different parts to pick from (the default before a
    model is picked); 'change': change the picked model. AI composes, code checks, repairs and builds."""
    if project.status["spec"] != "approved":         # real run 2026-12-16: the user never heard why nothing was built
        if open_ := to_confirm(project.sections["spec"]):
            # Real run 2026-12-16 (c0321a44): sent to the approve button while it was hidden ("nothing i saw").
            return ("Nothing was built: the spec is not approved, and its approve button stays hidden until the user "
                    "confirms these: " + "; ".join(f"{f}: {w}" for f, w in open_.items()) + ". Show them in short "
                    "and ask the user whether they are right; their yes is recorded when you call approve.")
        return ("Nothing was built: the spec is not approved" + (" (it changed after the user approved it)"
                if project.status["spec"] == "needs_recheck" else "") + ". Tell the user exactly: 'Nothing is "
                "built yet: approve the spec in the left panel and the model is built right after.' Do not call "
                "write_spec for this.")
    if conversation and (project.sections["cad"].get("model") or {}).get("missing") and \
            not conversation[-1]["content"].startswith(APP_SAYS):          # an Approve click answers nothing
        # CAD asked the user last time, so the newest message answers it: the answers are spec values, and the
        # spec specialist records them. Real run 2026-12-14: told to call write_spec, the orchestrator called
        # write_cad again 3 times and "220 x 20 x 400" was never recorded.
        report = write_spec(conversation, project, level)
        if project.status["spec"] != "approved":
            return (f"{report} The spec changed: ask the user to check and approve the spec; the model is "
                    "built after that.")
    spec, bom = project.sections["spec"], {}            # CAD before the method (2026-12-16): any method
    if cad.inputs(spec, bom)[0]["missing"]:
        return cad.write_cad(project)                  # asks the user first; no model can be composed yet
    model = project.sections["cad"].get("model") or {}
    current = model.get("part")
    if mode not in ("concepts", "change"):          # no picked model yet: three concepts to pick from
        mode = "change" if current else "concepts"
    # Real run 2026-12-16: the orchestrator's retelling ("a new design was created") was vague and false;
    # the composer gets the user's own words when it redoes or changes a model.
    # Real run 2026-12-20 (aeb82221): after all concepts failed there was no model, so "one flat plate 60 x 60 x 4,
    # no ribs" never reached the composer. A failed try counts too.
    if current or project.sections["cad"].get("concepts") or model.get("problems"):
        said = [m["content"] for m in conversation or [] if m["role"] == "user" and not m["content"].startswith(APP_SAYS)]
        change = "the user's own words, newest last: " + " / ".join(said[-3:]) if said else change
    feats, _ = features.features(spec, cad.inputs(spec, bom)[0]["process"])
    least = data.rules(cad.inputs(spec, bom)[0]["process"])["min_wall_mm"]   # the same rule as cad.design (2026-12-16)
    folder = cad.ROOT / project.id / "cad" / f"v{project.version + 1}"
    try:
        if mode == "change":
            part = _compose(task(spec, bom, change, current), spec, bom, feats, least, project)
            return cad.write_cad(project, part) + _doubts(part)
        return _concepts(change, spec, bom, feats, least, project, folder)
    except RuntimeError as error:
        last = getattr(error, "problems", [])
        if not current:     # never delete a working model (real run 2026-12-16): only an empty tab shows why
            project.set("cad", "model", {"problems": ["Did not pass: " + p for p in last]}, by="code",
                        why="the composer could not pass the code check")
        if conflicts := [p for p in last if CONFLICT.search(p)]:
            # A design conflict is the user's decision, not the assistant's mistake: show the numbers.
            raise RuntimeError("the design conflicts with the spec: " + "; ".join(conflicts) + ". Tell the user these "
                               "numbers in plain words and ask what they want: more strength room (a stronger "
                               "material, a lower load factor), or a different shape (they can describe one).") from None
        if last:
            # Real run 2026-12-16: told 'internal issues, not caused by your input', the user could not help;
            # told 'over the size limit', they raised it to 2000 mm, though the interfaces fit (cad.inputs
            # already asks when they don't). The truth: the shape was not found; the spec is fine.
            raise RuntimeError("no shape was found that passes the checks (the spec is fine: every interface fits "
                               "it). What did not fit: " + " | ".join(last) + ". Tell the user this, the closest "
                               "first, in plain words (which face or block, not code words), that the spec does "
                               "not need to change, and " + _next_ask(last, feats, project)) from None
        raise


SHAPE_ASKED = "shape question"              # log action: the user was asked to describe the shape


def _next_ask(problems: list[str], feats: list[dict], project) -> str:
    """What to ask after a failed design (real run 2026-12-20, aeb82221): the user was asked where the interfaces
    go when a name slip was the cause, then asked the same again after describing it exactly. Only a problem that
    names an interface is about placement (code's own message forms). The question is asked once: the log says
    whether it was (review 2026-12-21: 'try again' alone was taken for a description and it was never asked)."""
    placement = any(f"{n}:" in p or f"'{n}'" in p or f"{n} on " in p or f"{n} is a bore" in p
                    for p in problems for n in (f["name"] for f in feats))
    if placement and any(e.action == SHAPE_ASKED for e in project.log):
        return ("say what did not fit. They were already asked to describe the shape and their words went into this "
                "try: do not ask again; ask whether to try again, or which other face an interface could go on.")
    if placement:
        project.record("code", "part_composer", SHAPE_ASKED, "the user is asked to describe the shape")
        return ("ask: try again, or describe the shape in their own words (which face each interface is on, e.g. "
                "'one plate, one interface on each side').")
    return "ask whether to try again. The shape's placement was not the problem: do not ask them where the interfaces go."


# Code problems that are real conflicts with the spec, not the composer's slips.
# Only stress is the user's to settle: a size-limit miss is the composer's, because cad.inputs asks the user first
# when an interface can't fit the limit (2026-12-16). Too big for a machine: cut into parts (checks.split).
CONFLICT = re.compile(r"of the allowed stress")
# 2026-12-16 (user): each concept gets its own structure up front, so the three differ by design, not by luck.
STRUCTURES = ["the simplest shape that does the job, as few blocks as possible.",
              # Real runs 2026-12-20/21 (6 in a row, findings 9/14/26/39/42): the brace failed every time.
              # User 2026-12-21: no brace in the first concepts; the strength check suggests one where it is needed.
              "the same job made lighter: thinner walls, less material where the load is small. No braces or ribs: "
              "if a corner turns out too weak, the strength check will say so.",
              "a different load path: think where the force enters and where the part is held, and route it "
              "another way than the concepts above (e.g. split it over two supports, or turn the main block)."]
CONCEPTS = min(int(data.setting("concepts")), len(STRUCTURES))   # data/settings.csv; one per structure at most


def _compose(text: str, spec: dict, bom: dict, feats: list, least: float, project) -> dict:
    """One part from the composer: code repairs slips and sends the rest back (audit). Raises RuntimeError with
    .problems = the problems of the closest try (fewest code problems, newest on a tie) when all tries fail.
    Real run 2026-12-20: the 3rd try missed the mass limit by 1.4 g; the 4th was far off and was the one reported."""
    last: list[str] = []
    best: list[list[str]] = []                          # the closest built try's problems (a parse error is not close)
    repaired: dict[str, str] = {}                       # the AI's answer -> the same part after code's repairs

    def validate(answer: str) -> list[str]:
        try:                                            # pydantic's errors include 'EOF while parsing' for a
            part = blocks.Part.model_validate_json(answer)   # cut-off answer: audit retries those fresh
        except ValidationError as error:
            last[:] = errors_of(error)
            return list(last)
        part, notes = blocks.repair(part, feats, least)
        if notes:
            project.record("code", "part_composer", "repair", "; ".join(notes))
        last[:] = cad.design(spec, bom, part.model_dump())["problems"]
        if (bare := _unbraced(part, last)) and not (left := cad.design(spec, bom, bare.model_dump())["problems"]):
            project.record("code", "part_composer", "repair", "removed braces that braced nothing; the part passes "
                           "without them: " + "; ".join(last))
            part, last[:] = bare, left
        repaired[answer] = part.model_dump_json()
        if not best or len(last) <= len(best[0]):
            best[:] = [list(last)]
        return list(last)

    try:
        # Code checks the geometry; the reviewer only checks the one thing code can't: does each interface face
        # what it touches, by the spec's words (2026-12-16, real run: drone holes on a side face 'under my drone').
        answer, objections = audited("part_composer", text, project, system=COMPOSER, schema=blocks.FORM,
                                     validate=validate, checklist=FACING_CHECKLIST, present=_directions)
    except RuntimeError as error:
        error.problems = best[0] if best else list(last)
        raise
    if objections:
        # Real run 2026-12-21 (baac3509): the reviewer said 3 times "a flat plate, the user said an L"; it was
        # built anyway and reported as "No problems". Still open after its rounds: a failed try, with the reasons.
        error = RuntimeError("the reviewer still objects")
        error.problems = [f"the reviewer still objects: {o}" for o in objections]
        raise error
    return json.loads(repaired.get(answer, answer))


def _unbraced(part: blocks.Part, problems: list[str]) -> blocks.Part | None:
    """The part without its braces, when every problem is one of its braces (real runs 2026-12-20/21: a brace
    that braced nothing failed concept 2 in 4 runs in a row). Only then: the caller keeps it if it passes, so
    the strength and mass checks decide whether a brace was needed. None if anything else is wrong too."""
    wedges = {b.name for b in part.blocks if b.kind == "wedge"}
    plain = lambda s: s.replace(" ", "").replace("_", "").replace("-", "").lower()
    if any(b.grow and plain(b.grow.block) in {plain(w) for w in wedges} for b in part.blocks):
        return None                                  # a box grows out of a brace: keep it (2026-12-21)
    if not problems or not wedges or any(pl.block in wedges for pl in part.places) or \
            not all(any(p.startswith(f"{w}:") for w in wedges) for p in problems):
        return None
    return part.model_copy(update={"blocks": [b for b in part.blocks if b.name not in wedges],
                                   "load_path": [n for n in part.load_path if n not in wedges]})


FACING_CHECKLIST = [
    "For each interface, does 'toward' say where the thing it touches lies, in the spec's own words?",
    "Does the face follow from 'toward': it points at the thing the interface touches (z is up, weight pulls -z)?",
    "Does any face contradict what the spec says about where the part sits (under, on top of, beside something)?"]


def _directions(answer: str) -> str:
    """What the reviewer sees: only the interface directions (code has already checked the geometry)."""
    try:
        places = json.loads(answer)["places"]
    except (ValueError, KeyError, TypeError):
        return answer
    return "Interface directions (the geometry is checked by code, not your job):\n" + "\n".join(
        f"- {p.get('interface')}: on {p.get('block')}'s {p.get('face')} face; toward: {p.get('toward') or '(empty)'}"
        for p in places)


def _concepts(change: str, spec: dict, bom: dict, feats: list, least: float, project, folder) -> str:
    """Three structurally different parts, built side by side; the user picks one by how it looks (user
    2026-12-16). shortcut: 3 composer runs one after another (minutes on WS2); run them in parallel if too slow."""
    made, failed, base = [], [], task(spec, bom, change, None)
    for k in range(1, CONCEPTS + 1):
        before = "".join(f"\n{n}. {c['part']['reason']}" for n, c in enumerate(made, 1))
        text = (base + f"\nThis is concept {k} of {CONCEPTS}: {STRUCTURES[k - 1]}"
                + (f"\nAlready designed (never the same shape resized):{before}" if made else ""))
        try:
            part = _compose(text, spec, bom, feats, least, project)
        except RuntimeError as error:
            failed.append(error)
            # Real run 2026-12-16: 2 of 3 failed and the panel showed 1 without a word. Kept for the panel.
            last = "; ".join(getattr(error, "problems", [])[:2]) or str(error)[:200]
            project.record("code", "part_composer", "concept failed", f"concept {k}: {last}")
            continue
        record = cad.build(project, part, folder / f"concept{k}") | {"name": f"Concept {len(made) + 1}"}
        made.append(record)
    if not made:
        # Every concept failed: the closest try of each, closest first (real run 2026-12-20: only the last showed).
        tries = sorted((e for e in failed if getattr(e, "problems", None)), key=lambda e: len(e.problems))
        if not tries:
            raise failed[-1]
        error = RuntimeError("no concept passed")
        error.problems = [f"concept {failed.index(e) + 1}'s closest try: " + "; ".join(e.problems) for e in tries]
        raise error
    project.set("cad", "concepts", made, by="code", why=f"{len(made)} concepts for the user to pick from")
    project.set("cad", "concepts_failed", [f"{s}: " + ("; ".join(getattr(e, "problems", [])[:2]) or str(e)[:200])
                                           for s, e in zip(STRUCTURES, failed)] if failed else [],
                by="code", why=f"{len(failed)} of {CONCEPTS} concepts found no shape that passes the checks")
    project.set("cad", "model", {"pick": "pick one of the concepts in the left panel"}, by="code",
                why="the user picks a concept by how it looks")
    report = f"{len(made)} concept{'s' if len(made) != 1 else ''} built. " + " ".join(f"{c['name']}: {c['part']['reason']}; "
                                                        + cad.summary(c).removeprefix("Model built: ") for c in made)
    if failed:
        report += (f" {len(failed)} of {CONCEPTS} concepts found no shape that passes the checks; tell the user, "
                   "and that they can ask for new concepts or describe a shape.")
    return (report + "".join(_doubts(c["part"]) for c in made[:1]) + " Ask the user to look at the concepts "
            "in the left panel and pick one by how it looks; then they approve it.")


def _doubts(part: dict) -> str:
    return (" The composer doubts some spec values; ask the user about them in plain words: " + " ".join(d)
            if (d := part.get("doubts")) else "")
