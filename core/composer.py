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
from core.levels import DEFAULT
from core.schemas import errors_of
from core.strength import thickness_for

COMPOSER = (
    "You design one part as a few simple building blocks: box, cylinder, wedge (a triangular rib). "
    "First write doubts: read the spec like an engineer and ask about values that make no sense together or "
    "with what the part touches. Then design with the spec as it is (the user answers the doubts later).\n"
    "Give sizes and positions in mm, with z pointing UP as the part is used: the carried weight pulls down.\n"
    "- Every block must sit flat against another block with a shared face (never only an edge or a corner): "
    "the part must be ONE solid piece, nothing hanging in free air.\n"
    "- Place every interface of the spec on an OUTER face of a block that is big enough for its holes "
    "(the face sizes needed are given). A bore goes on the end face of a cylinder along its axis.\n"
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
              ("part_type", "holds", "connects_to", "size_limit", "key_dimensions", "interfaces")}
    text = (f"The part (from the approved spec):\n{json.dumps(wanted, indent=1)}\n\n"
            + (f"No method chosen yet: design it so any lab method can make it, sized for {record['material']}; "
               if record["process"] == data.ANY else f"Made by {record['process']} in {record['material']}; ")
            + f"minimum wall {rules['min_wall_mm']:g} mm.\n"
            f"Interfaces and the faces they need:\n{sides}\n\n"
            f"Thickness guide (code, for {record['load_n']:g} N incl. the load factor):\n{guide}\n")
    if current:
        text += f"\nThe current model:\n{json.dumps(current, indent=1)}\n"
    return text + (f"\nWhat to change: {change}\n" if change else "") + "\nWrite the part."


def write_cad(change: str, project, conversation: list[dict] | None = None, level: str = DEFAULT,
              mode: str = "") -> str:
    """The orchestrator's tool. mode 'concepts': three different parts to pick from (the default before a
    model is picked); 'change': change the picked model. AI composes, code checks, repairs and builds."""
    if project.status["spec"] != "approved":         # real run 2026-12-16: the user never heard why nothing was built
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
    if current or project.sections["cad"].get("concepts"):
        said = [m["content"] for m in conversation or [] if m["role"] == "user" and not m["content"].startswith(APP_SAYS)]
        change = "the user's own words, newest last: " + " / ".join(said[-3:]) if said else change
    feats, _ = features.features(spec, cad.inputs(spec, bom)[0]["process"])
    least = max(r["min_wall_mm"] for r in data.method_rules().values())
    folder = cad.ROOT / project.id / "cad" / f"v{project.version + 1}"
    try:
        if mode == "change":
            part = _compose(task(spec, bom, change, current), spec, bom, feats, least, project)
            return cad.write_cad(project, part) + _doubts(part)
        return _concepts(change, spec, bom, feats, least, project, folder)
    except RuntimeError as error:
        last = getattr(error, "problems", [])
        if not current:     # never delete a working model (real run 2026-12-16): only an empty tab shows why
            project.set("cad", "model", {"problems": ["The last try failed: " + p for p in last]}, by="code",
                        why="the composer could not pass the code check")
        if conflicts := [p for p in last if CONFLICT.search(p)]:
            # A design conflict is the user's decision, not the assistant's mistake: show the numbers.
            raise RuntimeError("the design conflicts with the spec: " + "; ".join(conflicts) + ". Tell the user these "
                               "numbers in plain words and ask what they want: allow more (e.g. a bigger size "
                               "limit), or a different shape (they can describe one).") from None
        raise


# Code problems that are real conflicts with the spec, not the composer's slips.
CONFLICT = re.compile(r"over the size limit|of the allowed stress|fits no .* machine")
CONCEPTS = 3
# 2026-12-16 (user): each concept gets its own structure up front, so the three differ by design, not by luck.
STRUCTURES = ["the simplest shape that does the job, as few blocks as possible.",
              "the same job made stiffer and lighter: thinner walls carried by a brace or rib (a wedge) where "
              "the load bends the part.",
              "a different load path: think where the force enters and where the part is held, and route it "
              "another way than the concepts above (e.g. split it over two supports, or turn the main block)."]


def _compose(text: str, spec: dict, bom: dict, feats: list, least: float, project) -> dict:
    """One part from the composer: code repairs slips and sends the rest back (audit). Raises RuntimeError with
    .problems = the newest code problems when all tries fail."""
    last: list[str] = []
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
        repaired[answer] = part.model_dump_json()
        last[:] = cad.design(spec, bom, part.model_dump())["problems"]
        return list(last)

    try:
        answer, _ = audited("part_composer", text, project, system=COMPOSER, schema=blocks.FORM,
                            validate=validate, review=False)
    except RuntimeError as error:
        error.problems = list(last)
        raise
    return json.loads(repaired.get(answer, answer))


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
            continue
        record = cad.build(project, part, folder / f"concept{k}") | {"name": f"Concept {len(made) + 1}"}
        made.append(record)
    if not made:
        raise failed[-1]
    project.set("cad", "concepts", made, by="code", why=f"{len(made)} concepts for the user to pick from")
    project.set("cad", "model", {"pick": "pick one of the concepts in the left panel"}, by="code",
                why="the user picks a concept by how it looks")
    report = f"{len(made)} concepts built. " + " ".join(f"{c['name']}: {c['part']['reason']}; "
                                                        + cad.summary(c).removeprefix("Model built: ") for c in made)
    if failed:
        report += f" {len(failed)} more could not pass the code checks."
    return (report + "".join(_doubts(c["part"]) for c in made[:1]) + " Ask the user to look at the concepts "
            "in the left panel and pick one by how it looks; then they approve it.")


def _doubts(part: dict) -> str:
    return (" The composer doubts some spec values; ask the user about them in plain words: " + " ".join(d)
            if (d := part.get("doubts")) else "")
