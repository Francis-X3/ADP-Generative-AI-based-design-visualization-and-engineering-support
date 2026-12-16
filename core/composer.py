"""The part composer (2026-12-14): the AI writes the part as building blocks; code checks, sizes and builds.

Limits: the composer only places boxes, cylinders and wedges (blocks.py). Code checks every answer
(one solid piece, interfaces fit, method rules, size limit, strength) and sends problems back, at most
3 times (audit.MAX_FIXES); then Gemma reviews whether the shape makes sense for what the part does.
"""
import json

from pydantic import ValidationError

from core import blocks, cad, data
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

CHECKLIST = [
    "The shape does what the spec says the part is for: it holds what it must hold and attaches to what it "
    "must attach to.",
    "The fixed interface sits on the face that really meets what the part attaches to (e.g. a wall side on "
    "the face against the wall), and the load interface where the held item really rests.",
    "z points up as the part is used: the weight pulls down (-z) and the held item sits on top or hangs.",
    "Every block has a purpose named in the reason; there are no extra blocks.",
    "The load path follows the blocks the weight really passes through, load side first.",
    # Real run 2026-12-14: 3 rounds of "z position is incorrect, overlaps" on a part code had already passed.
    "Code has ALREADY checked positions, contact between blocks, face sizes, the size limit and strength with real "
    "numbers: do not object to those. Judge only whether the shape suits its purpose.",
]


def task(spec: dict, bom: dict, change: str, current: dict | None) -> str:
    """Everything the composer needs, worked out by code: face sizes, minimum wall, a thickness guide."""
    record, made = cad.inputs(spec, bom)
    rules = data.method_rules()[record["process"]]
    sides = "\n".join(f"- {f['name']} ({f['role']}, {f['kind']}" + (f", needs a face of at least "
                      f"{f['pad'][0]:g} x {f['pad'][1]:g} mm" if "pad" in f else "")
                      + (f", bore {f['bore_d']:g} mm" if "bore_d" in f else "") + ")" for f in made)
    widths = sorted({round(f["pad"][1]) for f in made if "pad" in f} or {20})
    guide = "\n".join(f"- {w} mm wide, load {lever} mm away: at least {thickness_for(record['load_n'], lever, w, cad.allowed(record)):g} mm thick"
                      for w in widths for lever in (25, 50, 100, 150))
    wanted = {k: (spec.get(k) or {}).get("value") for k in
              ("part_type", "holds", "connects_to", "size_limit", "key_dimensions", "interfaces")}
    text = (f"The part (from the approved spec):\n{json.dumps(wanted, indent=1)}\n\n"
            f"Made by {record['process']} in {record['material']}; minimum wall {rules['min_wall_mm']:g} mm.\n"
            f"Interfaces and the faces they need:\n{sides}\n\n"
            f"Thickness guide (code, for {record['load_n']:g} N incl. the load factor):\n{guide}\n")
    if current:
        text += f"\nThe current model:\n{json.dumps(current, indent=1)}\n"
    return text + (f"\nWhat to change: {change}\n" if change else "") + "\nWrite the part."


def write_cad(change: str, project, conversation: list[dict] | None = None, level: str = DEFAULT) -> str:
    """The orchestrator's tool: compose (AI + code checks + Gemma), then cad.write_cad builds and reports."""
    if project.status["bom"] != "approved":
        return "CAD needs the approved method first. Ask the user to approve the method."
    if conversation and (project.sections["cad"].get("model") or {}).get("missing") and \
            not conversation[-1]["content"].startswith(APP_SAYS):          # an Approve click answers nothing
        # CAD asked the user last time, so the newest message answers it: the answers are spec values, and the
        # spec specialist records them. Real run 2026-12-14: told to call write_spec, the orchestrator called
        # write_cad again 3 times and "220 x 20 x 400" was never recorded.
        report = write_spec(conversation, project, level)
        if project.status["spec"] != "approved":
            return (f"{report} The spec changed: ask the user to check and approve the spec, then the method; "
                    "the model is built after that.")
    spec, bom = project.sections["spec"], project.sections["bom"]
    if cad.inputs(spec, bom)[0]["missing"]:
        return cad.write_cad(project)                  # asks the user first; no model can be composed yet
    current = (project.sections["cad"].get("model") or {}).get("part")

    last: list[str] = []                                # the newest code problems, shown if all tries fail

    def validate(answer: str) -> list[str]:
        last[:] = _problems(answer)
        return list(last)

    def _problems(answer: str) -> list[str]:
        try:                                            # pydantic's errors include 'EOF while parsing' for a
            part = blocks.Part.model_validate_json(answer)   # cut-off answer: audit retries those fresh
        except ValidationError as error:
            return errors_of(error)
        return cad.design(spec, bom, part.model_dump())["problems"]

    def present(answer: str) -> str:
        rec = cad.design(spec, bom, json.loads(answer))
        worst = rec.get("strength", [{}])[0] if rec.get("strength") else {}
        return (f"{answer}\n\nMeasured by code: {' x '.join(f'{s:g}' for s in rec.get('size_mm', []))} mm; "
                f"weakest place {worst.get('section', '-')} uses {worst.get('uses', 0):.0%} of the allowed stress (strength / safety margin).")

    try:
        answer, objections = audited("part_composer", task(spec, bom, change, current), project, system=COMPOSER,
                                     schema=blocks.FORM, validate=validate, checklist=CHECKLIST, present=present)
    except RuntimeError:
        # Real run 2026-12-14: the orchestrator told the user the wrong reason. The CAD tab shows code's own.
        project.set("cad", "model", {"problems": ["The last try failed: " + p for p in last]}, by="code",
                    why="the composer could not pass the code check")
        raise
    part = json.loads(answer)
    report = cad.write_cad(project, part)
    if doubts := part.get("doubts"):
        report += (" The composer doubts some spec values; ask the user about them in plain words: "
                   + " ".join(doubts))
    return report + (f" The auditor still disagrees: {objections[0]}" if objections else "")
