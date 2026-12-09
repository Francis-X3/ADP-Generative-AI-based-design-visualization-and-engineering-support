"""Specialist agents: each is one instruction + the audit loop (code check, then Gemma).
Quick check on WS2 with the real models:  python -m core.agents
"""
import json
import re

from core import bom, data
from core.audit import audited
from core.schemas import FORM, Spec, check, missing, parse
from core.state import Project

# made_with may leave the choice open: the BOM compares all methods anyway.
ANY_METHOD = re.compile(r"\b(any|all|every|open|compare)\b", re.IGNORECASE)

IMAGE_READER = (
    "You read photos and sketches for someone designing a drone part. Describe in plain words:\n"
    "- what the image shows (part, drone, sketch)\n"
    "- every dimension written on it, with unit, marked 'given'\n"
    "- sizes you can only judge by eye, marked 'estimated' (a photo without a scale can't be measured)\n"
    "- anything you could not read with certainty\n"
    "Never invent numbers."
)

SPEC_SPECIALIST = (
    "You are the spec specialist. From the conversation, fill in the spec of ONE drone part.\n"
    "- status 'given': the user said it or accepted a suggestion. evidence = the user's exact words, "
    "copied letter for letter from their messages.\n"
    "- status 'estimated': only for values you can work out from what the user said "
    "(e.g. a GoPro weighs about 120 g). evidence = how you worked it out.\n"
    "- status 'missing': not known yet. Leave value empty. Never guess: the user will be asked. "
    "evidence = what exactly is still needed, e.g. 'user gave a 200 mm motor diagonal; height and "
    "footprint (length x width) still needed'.\n"
    "- Convert units yourself (20 cm = 200 mm). A range like '300 to 400 g' is 'estimated' at its upper end.\n"
    "- carried_mass is the weight of the item in 'holds' (e.g. the motor), NOT the part's own weight. "
    "mass_limit is the part's own maximum weight (e.g. 'keep it at 50 g' -> 50).\n"
    "- If the user leaves the method open ('any method', 'compare all', 'I don't mind'), made_with = "
    "'any method', status 'given'.\n"
    "Start from the current spec and apply the user's NEWEST message first: it usually answers the "
    "question the assistant just asked. Keep all other values unless the conversation changes them."
)


# What Gemma must check on every spec. Each item is a mistake seen in a real run or a rule we decided.
SPEC_CHECKLIST = [
    "part_type names a specific kind of part (e.g. 'camera mount'), not just 'mount' or 'holder'.",
    "connects_to is the drone side the part attaches to (frame, arm, stack), NOT the item it holds. "
    "If the user said what it attaches to, connects_to must not be 'missing'.",
    "holds is the item the part carries, named as exactly as the user did (model, not just brand), "
    "and carried_mass belongs to that item.",
    "load_case names forces or conditions to survive (crashes, vibration, heat), not where the part is used. "
    "If the user said nothing about that, load_case must be 'missing'.",
    "Every 'given' value really is what the user said, and nothing the user said was left out or ignored.",
    "Every 'estimated' value is reasonable and its evidence explains how it was estimated.",
    "Nothing was guessed: anything the user did not say and that can't be worked out is 'missing'.",
]


def read_images(paths: list[str], user_text: str, project: Project) -> tuple[str, list[str]]:
    """Qwen vision describes the images once, Gemma checks the description against the same images.
    Later agents only use this text, never the images themselves."""
    task = f"The user wrote: {user_text}\n\nDescribe the attached image(s)."
    return audited("image_reader", task, project, system=IMAGE_READER, images=paths, caller="app")


def write_spec(conversation: list[dict], project: Project) -> str:
    """Fill or update the spec from the chat, audited, then write each field into the design.
    Returns a short report for the orchestrator: what is still missing, and any open objections."""
    user_text = "\n".join(m["content"] for m in conversation if m["role"] == "user")
    chat_text = "\n".join(f"{m['role']}: {m['content']}" for m in conversation if m["role"] in ("user", "assistant"))
    # A real run without this copied the current spec unchanged for 4 turns: point at what is new.
    asked = next((m["content"] for m in reversed(conversation[:-1]) if m["role"] == "assistant"), "nothing yet")
    task = (f"Conversation:\n{chat_text}\n\n"
            f"Current spec (empty = first time):\n{json.dumps(project.sections['spec'], indent=1)}\n\n"
            f"The assistant last asked: {asked}\n"
            f"The user's NEWEST message: {conversation[-1]['content']}\n\n"
            "Update the spec with the newest message first, then check the rest of the conversation. "
            "Fields the conversation doesn't settle must be 'missing'.")

    def validate(answer: str) -> list[str]:
        spec, errors = parse(answer)
        return errors or check(spec, user_text)

    answer, objections = audited("spec_specialist", task, project, system=SPEC_SPECIALIST,
                                 schema=FORM, validate=validate, checklist=SPEC_CHECKLIST)
    spec = Spec.model_validate_json(answer)
    before = project.version
    for name, v in spec:              # only changed fields become new versions on the timeline
        project.set("spec", name, v.model_dump(), by="spec_specialist",
                    why=v.evidence or "not known yet, the user will be asked")

    report = f"Spec written (design version {project.version})."
    if project.version == before and len(conversation) > 1:      # checked by code: the answer changed nothing
        report += (" Nothing in the spec changed from the user's newest message. Don't ask the same question "
                   "again: tell the user what you understood and ask them to say it as the field needs.")
    made_with = spec.made_with
    if made_with.status != "missing" and not data.find(made_with.value) and not ANY_METHOD.search(made_with.value):
        report += (f" '{made_with.value}' is not available in the lab (FlowFactory). Tell the user and offer "
                   f"these options: {data.options()}.")      # checked by code, not by a model
    if todo := missing(spec):
        # Say WHAT is needed per field, so the orchestrator asks the right question instead of 'is this correct?'
        first = todo[0]
        report += (f" Still missing: {', '.join(todo)}. Ask the user about {first} only, with a suggestion. "
                   f"{first} needs: {Spec.model_fields[first].description.rstrip('.')}. "
                   f"So far: {getattr(spec, first).evidence or 'nothing said'}.")
    if objections:
        report += f" The auditor still disagrees: {objections[0]}"
    return report


BOM_SPECIALIST = (
    "You are the BOM specialist. From the APPROVED spec of one drone part, fill in the BOM form:\n"
    "- estimate the size and material volume of ONE finished piece (not the size_limit, not all pieces "
    "together: code multiplies by quantity). A bracket with 3 mm walls is mostly air.\n"
    "- judge EACH method (3D printing, milling, laser cutting) on its own, with the best lab material "
    "FOR THAT METHOD (e.g. aluminium for milling), never the user's made_with material.\n"
    "- 'possible' is about the SHAPE only. If a method could make a redesigned version (e.g. a flat-plate "
    "arm for laser cutting), mark it possible and say what changes. The user's material choice or a "
    "screw missing from the catalog is never a reason for 'not possible'.\n"
    "- give strength and production time as low/medium/high (your judgement), and the mounting "
    "hardware THIS method needs, only from the hardware catalog (closest size if the exact one is missing).\n"
    "- made_with only affects 'recommended': respect it unless it can't work; then say why.\n"
    "- the spec's mass_limit is the most one piece may weigh: prefer methods and shapes that stay under it.\n"
    "Mass, cost and machine fit are calculated by code afterwards: don't estimate them."
)

BOM_CHECKLIST = [
    "The recommended method matches the spec's made_with, or recommended_reason explains why it can't.",
    "'possible' is sensible: laser cutting only makes flat parts of constant thickness; milling can't "
    "make closed hollow shapes; 3D printing makes almost any shape. A method must NOT be marked "
    "impossible because of the user's material or missing hardware, only because of the shape.",
    "part_size_mm is the size of ONE piece, not simply the spec's size_limit.",
    "volume_cm3 is plausible for this part type and size (a mount or bracket is mostly empty space, "
    "not a solid block).",
    "The hardware fits connects_to and holds (e.g. M3 for a 30.5 mm stack, an M5 thumb screw for a "
    "GoPro), and heat-set inserts appear only for 3D printing.",
    "Strength and time ratings are consistent between methods (e.g. milled aluminium is stronger "
    "than printed plastic, but slower to make).",
]


def write_bom(project: Project) -> str:
    """Build the BOM from the approved spec, audited; code adds the comparison. Report for the orchestrator."""
    if project.status["spec"] != "approved":
        return "The spec is not approved yet. Ask the user to check and approve it in the left panel first."
    spec = project.sections["spec"]
    catalog = "\n".join(f"{h['id']}: {h['name']}" for h in data.hardware().values())
    task = (f"Approved spec:\n{json.dumps(spec, indent=1)}\n\nLab materials per method: {data.options()}\n\n"
            f"Hardware catalog (use these ids only):\n{catalog}\n\nFill in the BOM form.")

    def validate(answer: str) -> list[str]:
        result, errors = bom.parse(answer)
        return errors or bom.check(result, spec)

    answer, objections = audited("bom_specialist", task, project, system=BOM_SPECIALIST,
                                 schema=bom.FORM, validate=validate, checklist=BOM_CHECKLIST)
    result = bom.Bom.model_validate_json(answer)
    for name, value in result.model_dump().items():
        project.set("bom", name, value, by="bom_specialist", why=_bom_reason(name, result))
    project.set("bom", "comparison", bom.compare(result, spec), by="code",
                why="mass, cost, stock and machine fit calculated from data/ for these estimates")
    chosen = project.sections["bom"].get("chosen_method")       # keep the user's own pick if still possible
    if not any(m.process == chosen and m.possible for m in result.methods):
        project.set("bom", "chosen_method", result.recommended, by="bom_specialist", why=result.recommended_reason)

    report = (f"BOM written (design version {project.version}). Recommended: {result.recommended} "
              f"({result.recommended_reason}). The comparison of all methods is in the left panel; "
              "the user can switch method there, then approve.")
    if heavy := [r["method"] for r in project.sections["bom"]["comparison"] if r.get("over_mass_limit")]:
        report += f" Calculated by code: {', '.join(heavy)} would be over the mass limit. Tell the user."
    if objections:
        report += f" The auditor still disagrees: {objections[0]}"
    return report


def _bom_reason(field: str, result) -> str:
    return {"volume_cm3": result.volume_reason, "recommended": result.recommended_reason}.get(
        field, "BOM specialist's estimate from the approved spec")


if __name__ == "__main__":
    demo = Project(id="spec-check")
    talk = [{"role": "user", "content": "I need a mount for my GoPro on my 5 inch quad. Print it in PETG please."}]
    print(write_spec(talk, demo))
    for name, v in demo.sections["spec"].items():
        print(f"  {name:13} {v['status']:9} {v['value']!s:20} <- {v['evidence']}")
    for e in demo.log:
        if e.action in ("reject", "agree", "disagree"):
            print(f"  [{e.action}] {e.detail[:150]}")
