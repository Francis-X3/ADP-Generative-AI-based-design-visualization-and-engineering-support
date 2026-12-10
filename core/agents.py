"""Specialist agents: each is one instruction + the audit loop (code check, then Gemma).
Quick check on WS2 with the real models:  python -m core.agents
"""
import json
import re

from pydantic import BaseModel

from core import bom, configuration, data, tree
from core.audit import audited
from core.levels import DEFAULT, spec_rules
from core.schemas import FORM, Spec, check, design_load, missing, parse, to_confirm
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
    "- If a part was picked from the BOM tree, start from it: part_type = its name, quantity = its count, "
    "holds = what hangs on it, connects_to = the box or drone it sits on, made_with = its material class. "
    "These are 'estimated' with evidence 'from the BOM tree: ...' until the user confirms or changes them.\n"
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
    "load_case holds only cases that really apply to this part (e.g. crash and vibration for an arm, not "
    "heat for a mount far from motors), and is 'given' only if the user chose them.",
    "mounting matches what the part holds or attaches to (e.g. a 2207 motor -> 16 x 16 mm, M3) and comes "
    "from the mounting patterns list, unless the user said otherwise.",
    "Every 'given' value really is what the user said, and nothing the user said was left out or ignored.",
    "Every 'estimated' value is reasonable and its evidence explains how it was estimated.",
    "Nothing was guessed: anything the user did not say and that can't be worked out is 'missing'.",
    "Values taken from the BOM tree fit the picked part: the right part, its count, what it holds, what it "
    "connects to and its material class. Say if any of them does not work for this part.",
]


def read_images(paths: list[str], user_text: str, project: Project) -> tuple[str, list[str]]:
    """Qwen vision describes the images once, Gemma checks the description against the same images.
    Later agents only use this text, never the images themselves."""
    task = f"The user wrote: {user_text}\n\nDescribe the attached image(s)."
    return audited("image_reader", task, project, system=IMAGE_READER, images=paths, caller="app")


def _from_chat(conversation: list[dict], section: str, project: Project) -> tuple[str, str]:
    """What a form-filling specialist gets from the chat: (everything the user said, the task's start).
    A real run without the 'NEWEST message' lines copied the current spec unchanged for 4 turns."""
    user_text = "\n".join(m["content"] for m in conversation if m["role"] == "user")
    chat_text = "\n".join(f"{m['role']}: {m['content']}" for m in conversation if m["role"] in ("user", "assistant"))
    asked = next((m["content"] for m in reversed(conversation[:-1]) if m["role"] == "assistant"), "nothing yet")
    return user_text, (f"Conversation:\n{chat_text}\n\n"
                       f"Current {section} (empty = first time):\n{json.dumps(project.sections[section], indent=1)}\n\n"
                       f"The assistant last asked: {asked}\n"
                       f"The user's NEWEST message: {conversation[-1]['content']}\n\n"
                       f"Update the {section} with the newest message first, then check the rest of the "
                       "conversation. Fields the conversation doesn't settle must be 'missing'.")


def _write_fields(section: str, form, by: str, project: Project) -> int:
    """Write each field of an audited form into the design; returns the version before writing.
    Only changed fields become new versions on the timeline."""
    before = project.version
    for name, v in form:
        if isinstance(v, BaseModel):
            project.set(section, name, v.model_dump(), by=by, why=v.evidence or "not known yet, the user will be asked")
    return before


def _report(section: str, form, before: int, conversation: list[dict], objections: list[str],
            project: Project) -> str:
    """The part of a report every form-filling specialist sends back to the orchestrator."""
    report = f"{section.capitalize()} written (design version {project.version})."
    if project.version == before and len(conversation) > 1:      # checked by code: the answer changed nothing
        report += (f" Nothing in the {section} changed from the user's newest message. Don't ask the same "
                   "question again: tell the user what you understood and ask them to say it as the field needs.")
    if todo := missing(form):
        # Say WHAT is needed per field, so the orchestrator asks the right question instead of 'is this correct?'
        first = todo[0]
        report += (f" Still missing: {', '.join(todo)}. Ask the user about {first} as the level rules say. "
                   f"{first} needs: {type(form).model_fields[first].description.rstrip('.')}. "
                   f"So far: {getattr(form, first).evidence or 'nothing said'}.")
    if objections:
        report += f" The auditor still disagrees: {objections[0]}"
    return report


def write_spec(conversation: list[dict], project: Project, level: str = DEFAULT) -> str:
    """Fill or update the spec from the chat, audited, then write each field into the design.
    The level changes how load cases and key dimensions are filled (core/levels.py).
    Returns a short report for the orchestrator: what is still missing, and any open objections."""
    user_text, task = _from_chat(conversation, "spec", project)
    if picked := project.sections["tree"].get("picked"):        # the hand-over from the BOM tree
        task += f"\n\n{_picked_part(project, picked)}"
    patterns = "\n".join(f"- {m['kind']} {m['size_class']}: {m['pattern']}, {m['screw']}"
                         for m in data.mounting_patterns())
    task += f"\n\nMounting patterns list:\n{patterns}"

    def validate(answer: str) -> list[str]:
        spec, errors = parse(answer)
        return errors or check(spec, user_text, level)

    answer, objections = audited("spec_specialist", task, project, system=f"{SPEC_SPECIALIST}\n{spec_rules(level)}",
                                 schema=FORM, validate=validate, checklist=SPEC_CHECKLIST)
    spec = Spec.model_validate_json(answer)
    before = _write_fields("spec", spec, "spec_specialist", project)
    if load := design_load(project.sections["spec"]):          # calculated by code, for the FEA later
        project.set("spec", "design_load", load, by="code", why=load["evidence"])
    report = _report("spec", spec, before, conversation, objections, project)
    if "mounting" in to_confirm(project.sections["spec"]):
        report += (f" The mounting '{spec.mounting.value}' is looked up, not known: ask the user to check it on "
                   "their part and confirm it (it can't be approved before).")
    made_with = spec.made_with
    if made_with.status != "missing" and not data.find(made_with.value) and not ANY_METHOD.search(made_with.value):
        report += (f" '{made_with.value}' is not available in the lab (FlowFactory). Tell the user and offer "
                   f"these options: {data.options()}.")      # checked by code, not by a model
    return report


CONFIG_SPECIALIST = (
    "You are the configuration specialist. You decide which KIND of drone fits, before any part is designed.\n"
    "- Fill the mission facts from the conversation. status 'given' = the user said it or accepted a "
    "suggestion (evidence = their exact words); 'estimated' only if it follows from what they said "
    "(e.g. a GoPro weighs about 150 g); 'missing' otherwise. Never guess.\n"
    "- Only when NO mission fact is missing: rank 2-3 configurations from the list, best first, each with "
    "a one-line reason tied to the mission. Long flight time or range favours winged types; hovering "
    "rules out pure fixed wing; a small take-off place rules out runway launches.\n"
    "Start from the current configuration and apply the user's NEWEST message first."
)

OWN_DRONE_SPECIALIST = (
    "You record the drone the user ALREADY HAS and the part they want to make for it. You don't design or "
    "choose anything. Match their drone to exactly one type from the list (e.g. '5 inch quad' -> "
    "'quadcopter'). status 'given' = the user said it (evidence = their exact words); 'missing' otherwise."
)

CONFIG_CHECKLIST = [
    "Every 'given' value really is what the user said; nothing the user said was ignored; nothing was guessed.",
    "hover is 'yes' if the user wants filming, inspection or holding still in the air.",
    "The options fit the mission: long flight time or range favours winged types (quadplane, tiltrotor, "
    "tailsitter, fixed wing); hovering rules out fixed wing; a small take-off place rules out runway launches.",
    "The first option is the best fit, and recommended_reason refers to the mission facts.",
]
OWN_DRONE_CHECKLIST = [
    "drone_type matches what the user said about their drone (e.g. '5 inch quad' -> quadcopter).",
    "part is the part the user wants to make, not the whole drone.",
    "Every 'given' value really is what the user said; nothing was guessed.",
]


def write_config(conversation: list[dict], project: Project) -> str:
    """The configuration stage, audited. Path 1: mission + ranked options; path 2: the user's drone recorded."""
    if project.path is None:
        return ("The way in is not known yet. Ask whether the user designs a whole drone or makes one part "
                "for a drone they already have, then call choose_path.")
    own = project.path == "part"
    form = configuration.OwnDrone if own else configuration.Mission
    user_text, task = _from_chat(conversation, "config", project)
    task += f"\n\nConfigurations list (use these types only):\n{configuration.table()}"

    def validate(answer: str) -> list[str]:
        result, errors = configuration.parse(answer, form)
        return errors or (configuration.check_own_drone if own else configuration.check_mission)(result, user_text)

    answer, objections = audited("config_specialist", task, project,
                                 system=OWN_DRONE_SPECIALIST if own else CONFIG_SPECIALIST,
                                 schema=configuration.OWN_DRONE_FORM if own else configuration.MISSION_FORM,
                                 validate=validate, checklist=OWN_DRONE_CHECKLIST if own else CONFIG_CHECKLIST)
    result = form.model_validate_json(answer)
    before = _write_fields("config", result, "config_specialist", project)
    report = _report("config", result, before, conversation, objections, project)
    if own:
        if not missing(result):             # path 2: recorded, not designed, so code approves (decided 2026-12-10)
            project.approve("config", by="code")
            report += " The user's drone is recorded. Continue with the part: call write_tree."
        return report
    if result.options:
        project.set("config", "options", [o.model_dump() for o in result.options], by="config_specialist",
                    why=result.recommended_reason)
        chosen = project.sections["config"].get("chosen")          # keep the user's own pick if still offered
        if chosen not in [o.type for o in result.options]:
            project.set("config", "chosen", result.options[0].type, by="config_specialist",
                        why=result.recommended_reason)
        report += (f" Options: {', '.join(o.type for o in result.options)}; recommended {result.options[0].type}. "
                   "Ask the user to compare them in the left panel, pick one, and approve.")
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
    "Mass and machine fit are calculated by code afterwards: don't estimate them."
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
                why="mass, stock and machine fit calculated from data/ for these estimates")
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


def _picked_part(project: Project, picked: str) -> str:
    """The picked box and what surrounds it, as the spec specialist reads it."""
    t = project.sections["tree"]
    around = tree.neighbours(t["nodes"], picked)
    part, parent = around["part"], around["parent"]
    names = lambda boxes: ", ".join(f"{b['count']} x {b['name']}" for b in boxes) or "nothing"
    return (f"Part picked from the BOM tree: {part['count']} x {part['name']} (make, {part['material_class']}).\n"
            f"It sits on: {parent['name'] if parent else t['root']}. Next to it: {names(around['siblings'])}.\n"
            f"Its own pieces: {names(around['children'])}.")


TREE_SPECIALIST = (
    "You are the BOM tree specialist. You break a drone configuration down into boxes: level 1 = the "
    "drone's components, level 2 = the pieces of a level-1 component (e.g. inserts and screws of an arm).\n"
    "- Each box: name + count in the whole drone, 'make' (built in the lab: frame plates, arms, mounts, "
    "brackets, fuselage, wing ribs) or 'buy' (electronics, propellers, batteries, screws, carbon tubes).\n"
    "- 'make' boxes get a material CLASS only; 'buy' boxes a kind from the bought-parts list and their "
    "size class in the name (e.g. '2207 motor'). No brands, no prices.\n"
    "- Counts must match the configuration: a quadcopter has 4 motors, 4 propellers, 4 arms.\n"
    "- If the newest message asks to change the tree (add, remove, change a box), change only that and "
    "keep the rest exactly as it is."
)

TREE_CHECKLIST = [
    "The tree fits the configuration: every typical component is there, and counts match it "
    "(e.g. 4 motors on a quadcopter, a wing on a quadplane).",
    "make/buy is realistic for a hobby lab: electronics, propellers and batteries are bought; frame, "
    "arms, mounts and brackets can be made.",
    "Each 'make' box's material class suits the part (e.g. plastic for a camera mount, aluminium or "
    "composite for a load-bearing arm).",
    "If the user asked for a change, it was made and nothing else changed.",
]


def write_tree(conversation: list[dict], project: Project) -> str:
    """Build or change the BOM tree from the approved configuration, audited. Report for the orchestrator."""
    if project.status["config"] != "approved":
        return "The configuration is not approved yet. Ask the user to pick and approve it in the left panel first."
    config, own = project.sections["config"], project.path == "part"
    drone_type = config.get("chosen") or config["drone_type"]["value"]
    root = drone_type if not own else f"{config['drone_size']['value']} {drone_type}".strip()
    facts = {k: v.get("value") for k, v in config.items() if isinstance(v, dict)}
    current = project.sections["tree"].get("nodes", [])
    task = (f"Configuration (level 0): {root}\nWhat is known: {json.dumps(facts)}\n"
            f"Typical components of a {drone_type}: {'; '.join(data.configurations()[drone_type]['components'])}\n"
            f"Bought-parts kinds: {tree.kinds()}\nMaterial classes for 'make': {', '.join(tree.MATERIAL_CLASSES)}\n\n"
            f"Current tree (empty = first time):\n{json.dumps(current, indent=1)}\n\n"
            f"The user's NEWEST message: {conversation[-1]['content']}\n\n"
            + (f"The user makes ONE part for their own drone: {facts.get('part')}. Give only that part as one "
               "level-1 'make' box and its level-2 pieces (inserts, screws). Not the rest of the drone."
               if own else "Build the whole drone's tree."))

    def validate(answer: str) -> list[str]:
        result, errors = tree.parse(answer)
        return errors or tree.check(result, project.path)

    answer, objections = audited("tree_specialist", task, project, system=TREE_SPECIALIST,
                                 schema=tree.FORM, validate=validate, checklist=TREE_CHECKLIST)
    result = tree.Tree.model_validate_json(answer)
    project.set("tree", "root", root, by="code", why="from the approved configuration")
    project.set("tree", "nodes", [n.model_dump() for n in result.nodes], by="tree_specialist", why=result.reason)
    makes = [n for n in result.nodes if n.make_buy == "make"]
    report = f"BOM tree written (design version {project.version}): {len(result.nodes)} boxes, {len(makes)} to make."
    picked = project.sections["tree"].get("picked")
    if own:                       # path 2: the part is already known, so code picks it and approves the tree
        part = next(n for n in result.nodes if n.level == 1)
        project.set("tree", "picked", part.id, by="code", why="the part the user came to make")
        project.approve("tree", by="code")
        report += f" The part is {part.name}. Continue with its spec: call write_spec."
    elif picked and picked not in [n.id for n in makes]:
        project.set("tree", "picked", None, by="code", why="the picked box is no longer a 'make' box in the tree")
        report += " The part the user had picked is gone: ask them to pick again."
    if not own and project.status["tree"] != "approved":
        report += (f" Parts to make: {', '.join(n.name for n in makes)}. Ask the user to look at the tree in the "
                   "left panel (they can ask for changes) and pick ONE part to design.")
    if objections:
        report += f" The auditor still disagrees: {objections[0]}"
    return report
