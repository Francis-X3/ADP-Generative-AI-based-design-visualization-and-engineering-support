"""Specialist agents: each is one instruction + the audit loop (code check, then Gemma).
Quick check on WS2 with the real models:  python -m core.agents
"""
import json
import re

from pydantic import BaseModel

from core import bom, configuration, data, tree
from core.audit import audited
from core.levels import DEFAULT, spec_rules
from core.schemas import (PATCH_FORM, slips, Spec, reused_quotes, check, check_fields, design_load, merge, missing, parse, suggest_factor,
                          to_confirm, unstored)
from core.state import DEPENDS_ON, NOT_NEEDED, Project

# made_with may leave the choice open: the BOM compares all methods anyway.
ANY_METHOD = re.compile(r"\b(any|all|every|open|compare)\b", re.IGNORECASE)

IMAGE_READER = (
    "You read photos and sketches for someone designing a part or object. Describe in plain words:\n"
    "- what the image shows (a part, the thing it attaches to, a sketch)\n"
    "- every dimension written on it, with unit, marked 'given'\n"
    "- sizes you can only judge by eye, marked 'estimated' (a photo without a scale can't be measured)\n"
    "- anything you could not read with certainty\n"
    "Never invent numbers."
)

# Real run 2026-12-16: "evidence = their exact words" was read as "write who said it": 'user said: ...' 16
# times. Small models follow an example better than a rule, so both form prompts show one.
EVIDENCE_RULES = (
    "- Evidence for 'given' is ONLY the user's words, copied character for character, typos included. No label, "
    "no quote marks, no spelling fixes. Shorten with '...' if needed.\n"
    "  User wrote: it doesmt attach to anything it is an independent part\n"
    "  RIGHT evidence: it doesmt attach to anything\n"
    "  WRONG evidence: user said: 'it does not attach to anything'\n"
    "- A value nobody gave: value null, status 'missing'. Never write the word 'missing' or 'unknown' as the value.\n"
)

SPEC_SPECIALIST = (
    "You are the spec specialist. From the conversation, fill in the spec of ONE part.\n"
    "- status 'given': the user stated the value themselves. evidence = the user's exact words, copied "
    "letter for letter from their messages.\n"
    f"{EVIDENCE_RULES}"
    "- status 'accepted': the assistant suggested the value and the user agreed. evidence = their words of "
    "acceptance (e.g. 'okay all of them sound fine'), never the assistant's suggestion.\n"
    "- A value you don't know is 'missing' with value null. Never write 0 for unknown.\n"
    "- status 'estimated': only for values you can work out from what the user said "
    "(e.g. a typical smartphone weighs about 200 g). evidence = how you worked it out.\n"
    "- status 'missing': not known yet. Leave value empty. Never guess: the user will be asked. "
    "evidence = what exactly is still needed, e.g. 'user gave a 200 mm length; width and height "
    "still needed'.\n"
    "- Sizes in mm: convert yourself (20 cm = 200 mm). Masses: write the number as the user said it and set "
    "unit 'g' or 'kg'; code converts. A range like '300 to 400 g' is 'estimated' at its upper end.\n"
    # 2026-12-16 (user: reasoning, not product word lists): a rotor arm got 20 g (the motor's weight) and 2 N.
    "- Think about the FORCE first: what does the held item do to the part? It may only weigh (a phone, books), "
    "or also push or pull (a motor's thrust, a spring, a person leaning, a clamp). carried_mass is the largest "
    "of these, as grams (thrust in g, force in N x 102); write the working in the evidence. Choose a load "
    "case for every way that force comes in.\n"
    "- carried_mass is the weight of the item in 'holds' (e.g. the phone, the books), NOT the part's own weight. "
    "mass_limit is the part's own maximum weight (e.g. 'keep it at 50 g' -> 50).\n"
    "- If the user leaves the method open ('any method', 'compare all', 'I don't mind'), made_with = "
    "'any method', status 'given'.\n"
    "- If a part was picked from the BOM tree, code has already written part_type and quantity from it: "
    "change them only if the user says otherwise. Start the rest from it: holds = what hangs on it, "
    "connects_to = the box or object it sits on, made_with = its material class, 'estimated' with evidence "
    "'from the BOM tree: ...' until the user confirms or changes them.\n"
    "- interfaces: one entry per place the part touches something. Mark which side is held ('fixed') and "
    "where the weight comes in ('load'); e.g. a shelf bracket: wall side = screw holes, fixed; shelf side = "
    "contact face or screw holes, load. Numbers the user states are 'given'; numbers you look up (mounting "
    "patterns list) or work out are 'estimated' until the user confirms them ('accepted', with their "
    "words). Unknown numbers are null, never 0.\n"
    "Start from the current spec and apply the user's NEWEST message first: it usually answers the "
    "question the assistant just asked.\n"
    "- Answer with CHANGES ONLY: a field you don't change is null. If the current spec is empty, fill "
    "every field you can (status 'missing' where unknown). Never repeat an unchanged field."
)


# What Gemma must check on every spec. Each item is a mistake seen in a real run or a rule we decided.
SPEC_CHECKLIST = [
    "part_type names a specific kind of part (e.g. 'camera mount'), not just 'mount' or 'holder'.",
    "connects_to is what the part attaches to (a handlebar, a wall, a frame), NOT the item it holds. "
    "If the user said what it attaches to, connects_to must not be 'missing'.",
    "holds is the item the part carries, named as exactly as the user did (model, not just brand), "
    "and carried_mass belongs to that item.",
    "load_case holds only cases that really apply to this part (e.g. drop and vibration for a bike "
    "holder, static load for a shelf bracket, not heat far from any heat source), and is 'given' only if "
    "the user chose them.",
    "interfaces match connects_to and holds (e.g. a 22 mm handlebar -> a 22 mm bore, fixed; the phone "
    "side -> contact face, load), and their numbers come from the user or the mounting patterns list.",
    "Every 'given' value really is what the user said themselves; a value the user only agreed to is "
    "'accepted', not 'given'. Nothing the user said was left out or ignored.",
    "Every 'estimated' value is reasonable and its evidence explains how it was estimated.",
    "The changed fields reflect the user's NEWEST message: every value it gives or changes was changed.",
    "carried_mass is the largest force the held item puts on the part (a weight, or a push like a motor's "
    "thrust), and a load case covers every way it comes in.",
    "No interface contradicts what the user said about how the part joins its neighbours (e.g. 'one piece "
    "with X' while an interface screws it to X): if one does, the evidence must show the user chose it.",
    "carried_mass is what ONE piece carries: if several identical pieces share one load (2 brackets under "
    "one board), it is the total divided by their number; if each holds its own item, that item's mass.",
    "Nothing was guessed: anything the user did not say and that can't be worked out is 'missing'.",
    "Values taken from the BOM tree fit the picked part: the right part, its count, what it holds, what it "
    "connects to and its material class. Say if any of them does not work for this part.",
]


APP_SAYS = ("I picked the ", "I approved the ", "Approved the ", "Switched the method to ")   # app.py's click messages


def read_images(paths: list[str], user_text: str, project: Project) -> tuple[str, list[str]]:
    """Qwen vision describes the images once, Gemma checks the description against the same images.
    Later agents only use this text, never the images themselves."""
    task = f"The user wrote: {user_text}\n\nDescribe the attached image(s)."
    return audited("image_reader", task, project, system=IMAGE_READER, images=paths, caller="app")


def _from_chat(conversation: list[dict], section: str, project: Project) -> tuple[str, str]:
    """What a form-filling specialist gets from the chat: (everything the user said, the task's start).
    A real run without the 'NEWEST message' lines copied the current spec unchanged for 4 turns."""
    # Messages the app writes for a click ("I picked the wood board ... to design.") are not the user's words:
    # a real run 2026-12-14 used one as evidence for the screws and the material.
    # Real runs 2026-12-14: a click line labelled as a click was still quoted 6 times, because the task also
    # called it "the user's NEWEST message". Click lines are left out; the picked part comes from the tree hand-over.
    said = [m for m in conversation if m["role"] in ("user", "assistant")
            and not (m["role"] == "user" and m["content"].startswith(APP_SAYS))]
    user_text = "\n".join(m["content"] for m in said if m["role"] == "user")
    chat_text = "\n".join(f"{m['role']}: {m['content']}" for m in said)
    newest = ("(no new words: the user clicked a button in the app, e.g. picked a part or approved)"
              if conversation[-1]["content"].startswith(APP_SAYS) else conversation[-1]["content"])
    asked = next((m["content"] for m in reversed(conversation[:-1]) if m["role"] == "assistant"), "nothing yet")
    return user_text, (f"Conversation:\n{chat_text}\n\n"
                       f"Current {section} (empty = first time):\n{json.dumps(project.sections[section], indent=1)}\n\n"
                       f"The assistant last asked: {asked}\n"
                       f"The user's NEWEST message: {newest}\n\n"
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


def _users_words(conversation: list[dict]) -> str:
    """Everything the user typed, without the app's click messages."""
    return "\n".join(m["content"] for m in conversation if m["role"] == "user" and not m["content"].startswith(APP_SAYS))


def _report(section: str, form, before: int, conversation: list[dict], objections: list[str],
            project: Project) -> str:
    """The part of a report every form-filling specialist sends back to the orchestrator."""
    report = f"{section.capitalize()} written (design version {project.version})."
    if project.version != before:       # finding 43: "updated with 4x" was true but looked unproven to the judge
        report += f" This write changed the {section} (design version {before} -> {project.version})."
    if section == "spec" and (lost := unstored(_users_words(conversation),
                                               [project.sections["config"], project.sections["spec"]])):
        report += (" These sentences of the user are in no field: " + " | ".join(f"'{s}'" for s in lost[:5]) +
                   ". If one describes the part, tell the user in one line that it isn't stored yet and ask where it "
                   "belongs; if none does, say nothing about them.")
    if project.version == before and len(conversation) > 1:      # checked by code: the answer changed nothing
        report += (f" Nothing in the {section} changed from the user's newest message. Don't ask the same "
                   "question again: tell the user what you understood and ask them to say it as the field needs.")
    if todo := [f for f in missing(form) if f not in NOT_NEEDED.get(section, ())]:   # never asked for
        # Say WHAT is needed per field, so the orchestrator asks the right question instead of 'is this correct?'
        fields = type(form).model_fields
        report += (f" Still missing: {', '.join(todo)}. Ask the user about ALL of them in one message, as the "
                   "level rules say. " + " ".join(f"{f} needs: {fields[f].description.rstrip('.')} (so far: "
                                                  f"{getattr(form, f).evidence or 'nothing said'})." for f in todo))
    if project.status.get(section) == "needs_recheck":
        # Real run 2026-12-14: a changed approved spec, then "I have now built the CAD model": say what comes next.
        later = [s for s, need in DEPENDS_ON.items() if section in need and project.status.get(s) == "needs_recheck"]
        report += (f" The {section} was approved before and changed, so the user must check and approve it again"
                   + (f", then {', '.join(later)}" if later else "") + ". Nothing later is built until then.")
    if objections:
        report += f" The auditor still disagrees: {objections[0]}"
    return report


CAD_ASKS = {"interfaces", "size_limit"}      # the spec fields the CAD stage asks about before it can build


def _cad_missing(project: Project) -> list[str]:
    from core import cad                        # here: cad is a later stage that agents must not load at import
    return cad.inputs(project.sections["spec"], {})[0]["missing"]


def write_spec(conversation: list[dict], project: Project, level: str = DEFAULT) -> str:
    """Fill or update the spec from the chat, audited, then write each field into the design.
    The level changes how load cases and key dimensions are filled (core/levels.py).
    Returns a short report for the orchestrator: what is still missing, and any open objections."""
    picked = project.sections["tree"].get("picked")
    if picked and project.path != "part":
        _from_tree(project, picked)              # name and count: certain from the tree, so code writes them
    user_text, task = _from_chat(conversation, "spec", project)
    if picked and project.path != "part":       # the hand-over from the BOM tree; one part: the chat says it all
        task += f"\n\n{_picked_part(project, picked)}"
    patterns = "\n".join(f"- {m['kind']} {m['size_class']}: {m['pattern']}, {m['screw']}"
                         for m in data.mounting_patterns())
    task += f"\n\nMounting patterns list:\n{patterns}"

    current, was = dict(project.sections["spec"]), project.status["spec"]

    def validate(answer: str) -> list[str]:
        if cleared := slips(answer):
            project.record("code", "spec_specialist", "repair", f"status 'missing' with a value: cleared {', '.join(cleared)}")
        spec, changed, errors = merge(current, answer)
        if errors:
            return errors
        # The whole spec gets every rule except the quote check; changed fields get the quote check too
        # (unchanged ones passed it when they were written).
        return list(dict.fromkeys(check(spec, changed=set(changed))
                                  + check_fields([(n, getattr(spec, n)) for n in changed], user_text)))

    def present(answer: str) -> str:
        spec, changed, _ = merge(current, answer)
        return f"Changed fields: {', '.join(changed) or 'none'}\nThe whole spec after the change:\n{spec.model_dump_json(indent=1)}"

    answer, objections = audited("spec_specialist", task, project, system=f"{SPEC_SPECIALIST}\n{spec_rules(level)}",
                                 schema=PATCH_FORM, validate=validate, checklist=SPEC_CHECKLIST, present=present,
                                 user_said=user_text)
    spec, _, _ = merge(current, answer)
    before = _write_fields("spec", spec, "spec_specialist", project)
    cases_changed = (current.get("load_case") or {}).get("value") != spec.load_case.value   # really, not repeated
    if (factor := suggest_factor(project.sections["spec"], cases_changed)) and \
            factor != project.sections["spec"].get("safety_factor"):
        project.set("spec", "safety_factor", factor, by="code", why=factor["evidence"])
    if load := design_load(project.sections["spec"]):          # calculated by code, for the FEA later
        project.set("spec", "design_load", load, by="code", why=load["evidence"])
    spec, _, _ = merge(project.sections["spec"], "{}")          # the spec as stored, with code's values
    changed = {f for f, v in project.sections["spec"].items() if v != current.get(f)} - {"design_load", "safety_factor"}
    asked = (project.sections["cad"].get("model") or {}).get("missing")
    # Real run 2026-12-16: the CAD asked for the screws, the answers undid the spec approval, and "build cad
    # model" then built nothing. Answers to the CAD's own questions are the user's confirmation: approval stays.
    if was == "approved" and asked and changed and changed <= CAD_ASKS and \
            not _cad_missing(project):
        project.approve("spec", by="user")
        project.record("code", "state", "kept approved", f"answers to the CAD's questions: {', '.join(sorted(changed))}")
    report = _report("spec", spec, before, conversation, objections, project)
    if old := reused_quotes(spec, changed)[1]:           # from before the rule: the user settles them, never a retry loop
        report += (" Ask the user to confirm these separately, one line each (one earlier answer was used for "
                   "several): " + "; ".join(old) + ".")
    # Fix B (real run 2026-12-16): older values that break a newer rule never block a write; the user settles them.
    if older := [e for e in check(spec) if e not in check(spec, changed=changed) and "is also used for" not in e]:
        report += " Earlier answers break a newer check; ask the user about them in plain words: " + "; ".join(older)
    if project.status["spec"] == "approved" and asked and changed <= CAD_ASKS and changed:
        report += " These were the answers to the CAD's questions: the spec stays approved. Call write_cad now."
    if ask := to_confirm(project.sections["spec"]):             # not universal: the user decides (2026-12-14)
        report += (" The user must confirm these before the spec can be approved; ask in the same message as "
                   "any other question: " + "; ".join(f"{f}: {why}" for f, why in ask.items()) + ".")
    made_with = spec.made_with
    if made_with.status != "missing" and not data.find(made_with.value) and not ANY_METHOD.search(made_with.value):
        report += (f" '{made_with.value}' is not available in the lab (FlowFactory). Tell the user and offer "
                   f"these options: {data.options()}.")      # checked by code, not by a model
    return report


PURPOSE_SPECIALIST = (
    "You are the purpose specialist. Before anything is designed, you record what the user wants to make, "
    "what it is for, where it is used and what it attaches to. You don't design or choose anything.\n"
    "- object = the WHOLE thing in a few words (e.g. 'wall shelf'), even when it has several parts: never "
    "one part, never a list of parts.\n"
    "- status 'given' = the user said it (evidence = their exact words); 'accepted' = they agreed to a "
    "suggestion (evidence = their words of agreement); "
    "'estimated' only if it clearly follows from what they said (evidence = how); 'missing' otherwise. "
    "Never guess.\n"
    f"{EVIDENCE_RULES}"
    "- attaches_to: if the user says it attaches to nothing or stands alone, value 'nothing', status 'given'.\n"
    "- If the newest message adds no facts (e.g. 'try again'), keep every current value as it is.\n"
    "Start from the current purpose and apply the user's NEWEST message first."
)

PURPOSE_CHECKLIST = [
    "Every 'given' value really is what the user said; nothing the user said was ignored; nothing was guessed.",
    "object is the thing the user wants to make, in their words, not something it attaches to or holds. "
    "For something with several parts it is the WHOLE thing in a few words (e.g. 'wall shelf'): never one "
    "of its parts, never a list of its parts.",
    "attaches_to is what the object mounts on, not what it holds (that belongs in purpose).",
    # 2026-12-16: used_where = "under a drone" (a position), so "outdoors" was never asked.
    "used_where is the environment it works in (indoors, outdoors, heat, wet, dust...), not where it sits on "
    "another object; if the user never said the environment, it is 'missing'.",
    "The form has only these four fields, on purpose. Screws, sizes, loads and materials belong to the "
    "later spec: never ask for more fields or disagree because such a detail is not here.",
]


def write_config(conversation: list[dict], project: Project) -> str:
    """The purpose stage, audited. One form for both ways in; the user approves it (one part: code does)."""
    if project.path is None:
        return ("The way in is not known yet. Ask whether the user designs a whole object with several parts "
                "or makes one part, then call choose_path.")
    user_text, task = _from_chat(conversation, "config", project)

    def validate(answer: str) -> list[str]:
        result, errors = parse(answer, configuration.Purpose)
        return errors or check_fields(result, user_text)

    answer, objections = audited("config_specialist", task, project, system=PURPOSE_SPECIALIST,
                                 schema=configuration.FORM, validate=validate, checklist=PURPOSE_CHECKLIST,
                                 user_said=user_text)
    result = configuration.Purpose.model_validate_json(answer)
    before = _write_fields("config", result, "config_specialist", project)
    report = _report("config", result, before, conversation, objections, project)
    if missing(result):
        return report
    if project.path == "part":          # one part: nothing to pick, so code approves (decided 2026-12-10)
        project.approve("config", by="code")
        _one_part_tree(project)
        return report + " The purpose is recorded. Continue with the part's spec: call write_spec."
    return report + " Ask the user to check the purpose in the left panel and approve it."


def _one_part_tree(project: Project) -> None:
    """One part needs no BOM tree (decided 2026-12-13). Code writes a single box, so the spec's hand-over
    and the stage chain (config -> tree -> spec) stay the same for both ways in. No model call."""
    name = configuration.name(project.sections["config"])
    box = {"id": "part", "name": name, "count": 1, "level": 1, "parent": "", "make_buy": "make",
           "material_class": "", "kind": ""}       # the material is decided in the spec
    project.set("tree", "root", name, by="code", why="one part: the part is the whole object")
    project.set("tree", "nodes", [box], by="code", why="one part: no tree needed")
    project.set("tree", "picked", "part", by="code", why="the part the user came to make")
    project.approve("tree", by="code")


BOM_SPECIALIST = (
    "You are the BOM specialist. From the APPROVED spec and CAD model of one part, fill in the BOM form:\n"
    "- size and material volume of ONE finished piece: take the size from the model and add up its blocks' "
    "volumes (not the size_limit, not all pieces together: code multiplies by quantity).\n"
    "- judge EACH method (3D printing, milling, laser cutting) on its own, with the best lab material "
    "FOR THAT METHOD (e.g. aluminium for milling), never the user's made_with material.\n"
    "- 'possible' is about the SHAPE only. If a method could make a redesigned version (e.g. a flat-plate "
    "bracket for laser cutting), mark it possible and say what changes. The user's material choice or a "
    "screw missing from the catalog is never a reason for 'not possible'.\n"
    "- give strength and production time as low/medium/high (your judgement), and the hardware THIS "
    "method needs for the spec's interfaces, only from the hardware catalog (closest size if the exact one is missing).\n"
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
    "The hardware fits the spec's interfaces (e.g. M4 screws for a 22 mm clamp, M5 T-nuts for a 2020 "
    "profile), and heat-set inserts appear only for 3D printing.",
    "Strength and time ratings are consistent between methods (e.g. milled aluminium is stronger "
    "than printed plastic, but slower to make).",
]


def write_bom(project: Project) -> str:
    """Manufacturing: compare the methods for the approved CAD shape, audited; code adds the comparison.
    2026-12-16 (user): after the CAD, so the methods are judged on the real shape, not a guessed one."""
    if project.status["cad"] != "approved":
        return "The CAD is not approved yet. Ask the user to check and approve the model in the left panel first."
    spec, model = project.sections["spec"], project.sections["cad"].get("model") or {}
    shape = {"size_mm": model.get("size_mm"), "blocks": (model.get("part") or {}).get("blocks"),
             "reason": (model.get("part") or {}).get("reason")}
    catalog = "\n".join(f"{h['id']}: {h['name']}" for h in data.hardware().values())
    task = (f"Approved spec:\n{json.dumps(spec, indent=1)}\n\nThe approved CAD model (measured by code; estimate "
            f"the volume from these blocks):\n{json.dumps(shape, indent=1)}\n\nLab materials per method: {data.options()}\n\n"
            f"Hardware catalog (use these ids only):\n{catalog}\n\nFill in the BOM form.")

    def validate(answer: str) -> list[str]:
        result, errors = parse(answer, bom.Bom)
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


def _from_tree(project: Project, picked: str) -> None:
    """Code writes what the tree pick makes certain (2026-12-14, user): the part's name and count, as
    'estimated, from the BOM tree'. Only while still missing: the user's own words always win."""
    part = tree.neighbours(project.sections["tree"]["nodes"], picked)["part"]
    spec, why = project.sections["spec"], f"from the BOM tree: {part['count']} x {part['name']}"
    for field, value in (("part_type", part["name"]), ("quantity", part["count"])):
        if spec.get(field, {}).get("status", "missing") == "missing":
            project.set("spec", field, {"value": value, "status": "estimated", "evidence": why}, by="code", why=why)


def _picked_part(project: Project, picked: str) -> str:
    """The picked box and what surrounds it, as the spec specialist reads it."""
    t = project.sections["tree"]
    around = tree.neighbours(t["nodes"], picked)
    part, parent = around["part"], around["parent"]
    names = lambda boxes: ", ".join(f"{b['count']} x {b['name']}" for b in boxes) or "nothing"
    return (f"Part picked from the BOM tree: {part['count']} x {part['name']} "
            f"(make, {part['material_class'] or 'material not chosen yet'}).\n"
            f"It sits on: {parent['name'] if parent else t['root']}. Next to it: {names(around['siblings'])}.\n"
            f"Its own pieces: {names(around['children'])}."
            # 2026-12-14: each of 2 shelf brackets got the full 4 kg, so FEM would size every bracket for twice
            # the real load. Shared or not is a judgement per part, so the specialist decides and Gemma checks.
            + (f"\nThere are {part['count']} of this part. If they share ONE load (e.g. 2 brackets under one "
               f"board, 4 table legs), carried_mass = the total divided by {part['count']}, status 'estimated', "
               f"evidence 'total ... g shared by {part['count']}'. If each carries its own item, its full mass."
               if part["count"] > 1 else ""))


TREE_SPECIALIST = (
    "You are the BOM tree specialist. You break the user's object down into boxes. The object itself is "
    "level 0 and is NOT a box. Level 1 = its "
    "components, level 2 = the pieces of a level-1 component (e.g. the inserts and screws of a bracket).\n"
    "- Each box: name + count in the whole object, 'make' (built in the lab: plates, brackets, housings, "
    "mounts, arms, frames) or 'buy' (electronics, motors, bearings, batteries, screws, tubes).\n"
    "- 'make' boxes get a material CLASS only; 'buy' boxes a kind from the bought-parts list and their "
    "size class in the name (e.g. '608 bearing', 'M4 x 12 screw'). No brands, no prices.\n"
    "- Counts must fit the object as the purpose describes it (e.g. a four-legged table has 4 legs).\n"
    "- Boards and stock carry their size in the name: 'wood board 600 x 200 x 18 mm'. Screws and other "
    "fasteners carry size and type ('wood screw 4 x 40') and their TOTAL count: every joint gets its "
    "fasteners (e.g. 2 brackets with 2 wall screws and 2 board screws each = 4 + 4 screws).\n"
    "- Wood boards, plywood and MDF are ALWAYS 'buy' (kind 'wood board', bought cut to size, size in the "
    "name): the lab can't make wood.\n"
    "- Keep every choice the user made: parts they named, how they are made ('3D printed' = plastic, "
    "make), materials, counts and sizes. If they ask a question about the tree, answer it in 'reason'.\n"
    "- If the newest message asks to change the tree (add, remove, change a box), change only that and "
    "keep the rest exactly as it is."
)

TREE_CHECKLIST = [
    "The tree fits the object and its purpose: every component it needs is there, and counts make sense.",
    "make/buy is realistic for a hobby lab: electronics, motors, bearings and batteries are bought; "
    "plates, brackets, housings and mounts can be made.",
    "Each 'make' box's material class suits the part (e.g. plastic for a light holder, aluminium or "
    "steel for a part carrying a heavy load).",
    "Every joint has its fasteners, with total counts that add up; boards and stock have length x width "
    "x thickness in their name.",
    "If the user asked for a change, it was made and nothing else changed.",
    "Every part, material and making method the user named is in the tree as they said it. The user's "
    "choice stands even if you would choose differently: a strength worry is NOT a reason to disagree "
    "(the analysis checks strength later); mention it in one line instead.",
    "'buy' boxes have NO material class, by design: never disagree because a bought part has none.",
]


def write_tree(conversation: list[dict], project: Project) -> str:
    """Build or change the BOM tree from the approved configuration, audited. Report for the orchestrator."""
    if project.path == "part":
        return "One part has no BOM tree. Continue with its spec: call write_spec."
    if project.status["config"] != "approved":
        return "The purpose is not approved yet. Ask the user to check and approve it in the left panel first."
    config = project.sections["config"]
    root = configuration.name(config)
    facts = {k: v.get("value") for k, v in config.items() if isinstance(v, dict)}
    current = project.sections["tree"].get("nodes", [])
    said = "\n".join(f"- {m['content']}" for m in conversation if m["role"] == "user")
    task = (f"Object (level 0): {root}\nIts purpose: {json.dumps(facts)}\n"
            f"Bought-parts kinds: {tree.kinds()}\nMaterial classes for 'make': {', '.join(tree.MATERIAL_CLASSES)}\n\n"
            f"Current tree (empty = first time):\n{json.dumps(current, indent=1)}\n\n"
            # Real run 2026-12-14: only the 4-field purpose was sent, so "two 3D printed PETG brackets" was lost
            # and steel brackets were invented. Every user message goes in now.
            f"Everything the user said, oldest first:\n{said}\n\n"
            f"The user's NEWEST message: {conversation[-1]['content']}\n\nBuild the whole object's tree.")

    def validate(answer: str) -> list[str]:
        result, errors = parse(answer, tree.Tree)
        if errors:
            return errors
        result, notes = tree.repair(result)
        if notes:
            project.record("code", "tree_specialist", "repair", "; ".join(notes))
        repaired[answer] = result.model_dump_json()
        return tree.check(result, root)

    repaired: dict[str, str] = {}                # the AI's answer -> the same tree after code's repairs
    answer, objections = audited("tree_specialist", task, project, system=TREE_SPECIALIST,
                                 schema=tree.FORM, validate=validate, checklist=TREE_CHECKLIST,
                                 user_said=said, present=lambda a: repaired.get(a, a))   # Gemma sees the repaired tree
    result = tree.Tree.model_validate_json(repaired.get(answer, answer))
    project.set("tree", "root", root, by="code", why="from the approved purpose")
    project.set("tree", "nodes", [n.model_dump() for n in result.nodes], by="tree_specialist", why=result.reason)
    makes = [n for n in result.nodes if n.make_buy == "make"]
    report = (f"BOM tree written (design version {project.version}): {len(result.nodes)} boxes, {len(makes)} to make. "
              f"The specialist's reason (use it to answer the user's questions): {result.reason}")
    picked = project.sections["tree"].get("picked")
    if picked and picked not in [n.id for n in makes]:
        project.set("tree", "picked", None, by="code", why="the picked box is no longer a 'make' box in the tree")
        report += " The part the user had picked is gone: ask them to pick again."
    if project.status["tree"] != "approved":
        report += (f" Parts to make: {', '.join(n.name for n in makes)}. Ask the user to look at the tree in the "
                   "left panel (they can ask for changes) and pick ONE part to design.")
    if objections:
        report += f" The auditor still disagrees: {objections[0]}"
    return report


if __name__ == "__main__":
    demo = Project(id="spec-check")
    talk = [{"role": "user", "content": "I need a mount for my GoPro on my 5 inch quad. Print it in PETG please."}]
    print(write_spec(talk, demo))
    for name, v in demo.sections["spec"].items():
        print(f"  {name:13} {v['status']:9} {v['value']!s:20} <- {v['evidence']}")
    for e in demo.log:
        if e.action in ("reject", "agree", "disagree"):
            print(f"  [{e.action}] {e.detail[:150]}")
