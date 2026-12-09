"""
Fabrication assistant: the complete flow in one entry point.

    source /workspace/fab_assistant/start.sh
    python fab_assistant.py                   # new session
    python fab_assistant.py --thread gearbox  # resume or name a session

Flow (slide "LangGraph"):
  Input -> Requirement -> Router -> Bill of Material -> Design -> Manufacturing -> Output
                                +-> Design or Manufacturing directly (single-step requests)

Every stage runs the loop from slide "Evaluator and Optimizer loop":
  generate (Qwen) -> code check -> LLM critic (Gemma 4) -> human review -> next
       ^----------------- errors / critique / corrections ---------------'

Helper modules (same folder): stage2_requirements.py, stage3_parts.py, gear_check.py,
machines.py, machining.py, advisor.py, machines.json, tools_library.json
"""

import argparse
import json
import os
import uuid
from pathlib import Path
from typing import Literal, Optional, TypedDict

import ollama
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ValidationError

import advisor
import machines as mdb
from stage2_requirements import RequirementsSheet, SYSTEM_PROMPT as REQ_PROMPT
from stage3_parts import PartsList, SYSTEM_PROMPT as BOM_PROMPT, check_parts

# ------------------------------------------------------------------ configuration
GENERATOR = os.environ.get("GENERATOR", "qwen3.8:27b")
EVALUATOR = os.environ.get("EVALUATOR", "gemma4:26b")   # or gemma4:31b
NUM_CTX = 16384            # set explicitly: Ollama's default context is too small
HERE = Path(__file__).parent
OUT_ROOT = Path(os.environ.get("OUT_ROOT", "/workspace/output/sessions"))
STAGES = ["requirements", "bom", "design", "manufacturing"]

# Levels of AI autonomy (roles after Feng, McDonald & Zhang 2025, "Levels of Autonomy
# for AI Agents"). Manufacturing is reviewed at every level: errors there have
# physical costs (Parasuraman, Sheridan & Wickens 2000).
#   review       stages always shown to the user
#   max_attempts automatic generate attempts before the user sees remaining problems
AUTONOMY = {
    "operator": {
        "label": "Operator: you lead",
        "description": "Every stage is shown to you. The assistant drafts once and shows "
                       "you every problem the checks and the critic find; you decide "
                       "what to change.",
        "review": set(STAGES), "max_attempts": 1},
    "collaborator": {
        "label": "Collaborator: you work together",
        "description": "Every stage is shown to you after the assistant has fixed what "
                       "it can. Discuss it in the chat, edit it directly, or approve.",
        "review": set(STAGES), "max_attempts": 3},
    "consultant": {
        "label": "Consultant: the assistant leads",
        "description": "You confirm the requirements and the manufacturing plan. Parts "
                       "list and design run on their own and come to you only when "
                       "problems remain.",
        "review": {"requirements", "manufacturing"}, "max_attempts": 3},
    "approver": {
        "label": "Approver: you sign off",
        "description": "The assistant runs on its own and asks you only when it is "
                       "unsure (problems left, open questions) and for the final "
                       "manufacturing release.",
        "review": {"manufacturing"}, "max_attempts": 3},
}
DEFAULT_AUTONOMY = "collaborator"


def level(state) -> dict:
    return AUTONOMY.get(state.get("autonomy") or DEFAULT_AUTONOMY, AUTONOMY[DEFAULT_AUTONOMY])


def event(state, stage: str, who: str, text: str) -> list:
    """Append to the session's activity log (shown in the interface)."""
    return state.get("events", []) + [{"stage": stage, "who": who, "text": text}]


class State(TypedDict, total=False):
    thread: str
    request: str
    images: list[str]      # paths of images attached to the request
    image_notes: dict      # what the vision step read from the images
    target: str
    mode: Literal["full", "single"]
    route_reason: str
    outputs: dict          # stage -> approved output
    draft: dict            # current stage output, not yet approved
    feedback: list[str]    # errors / critique / corrections for the generator
    issues: list[str]      # problems left when the loop gave up
    attempts: int
    autonomy: str          # key of AUTONOMY
    events: list           # activity log: who did what at which stage
    report: str


# ------------------------------------------------------------------ model calls
def llm_json(model: str, system: str, user: str, schema: dict) -> dict:
    r = ollama.chat(model=model, format=schema, think=False,
                    options={"temperature": 0, "num_ctx": NUM_CTX},
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}])
    return json.loads(r["message"]["content"])


def llm_text(model: str, system: str, user: str) -> str:
    r = ollama.chat(model=model, think=False,
                    options={"temperature": 0.2, "num_ctx": NUM_CTX},
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}])
    return r["message"]["content"]


def with_feedback(user: str, state: State) -> str:
    if state.get("feedback"):
        user += ("\n\nYour previous output had these problems. Fix all of them:\n- "
                 + "\n- ".join(state["feedback"]))
        if state.get("draft"):
            user += "\n\nPrevious output:\n" + json.dumps(state["draft"])
    return user


def request_text(state: State) -> str:
    """The user's request plus what was read from attached images."""
    text = state["request"]
    if state.get("image_notes"):
        text += ("\n\nINFORMATION READ FROM ATTACHED IMAGES (machine-read, may contain "
                 "errors; treat dimensions as 'estimated' unless the user confirms them):\n"
                 + json.dumps(state["image_notes"], indent=1))
    return text


def machine_db() -> dict:
    return json.loads((HERE / "machines.json").read_text())


# ------------------------------------------------------------------ image reading
class SeenDimension(BaseModel):
    feature: str
    value: float
    unit: str
    how: Literal["printed_on_image", "estimated_from_image"]


class ImageNotes(BaseModel):
    description: str           # what the images show, in plain words
    parts_seen: list[str]
    dimensions: list[SeenDimension]
    text_on_image: list[str]   # labels, notes, title block entries
    unclear: list[str]         # what could not be read with certainty


IMAGE_PROMPT = """Describe the attached images for a fabrication assistant: what the
object is, its parts and how they connect, and any features (holes, slots, threads,
fillets). List dimensions only if a number is printed on the image
('printed_on_image') or the scale is clear ('estimated_from_image'). Copy any text
or labels. Put everything you cannot read with certainty in 'unclear'.
Never invent numbers."""


def read_images(state: State) -> dict:
    """Vision step: Qwen reads the images once; later stages use the text result."""
    if not state.get("images"):
        return {}
    print(f"[images] reading {len(state['images'])} image(s) ({GENERATOR})...")
    r = ollama.chat(model=GENERATOR, format=ImageNotes.model_json_schema(), think=False,
                    options={"temperature": 0, "num_ctx": NUM_CTX},
                    messages=[{"role": "system", "content": IMAGE_PROMPT},
                              {"role": "user", "content": "User's request:\n" + state["request"],
                               "images": state["images"]}])
    notes = json.loads(r["message"]["content"])
    save_stage(state, "image_notes", notes)
    return {"image_notes": notes}


# ------------------------------------------------------------------ requirements
def gen_requirements(state: State) -> dict:
    return llm_json(GENERATOR, REQ_PROMPT,
                    with_feedback(f"Product idea:\n{request_text(state)}", state),
                    RequirementsSheet.model_json_schema())


def check_requirements(draft: dict, state: State) -> list[str]:
    try:
        RequirementsSheet.model_validate(draft)
    except ValidationError as e:
        return [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]
    return []


# ------------------------------------------------------------------ router
ROUTER_SCHEMA = {"type": "object", "required": ["target", "mode", "reason"], "properties": {
    "target": {"enum": ["bom", "design", "manufacturing"]},
    "mode": {"enum": ["full", "single"]},
    "reason": {"type": "string"}}}


def router(state: State) -> Command:
    r = llm_json(GENERATOR,
                 "Decide where a fabrication request needs help. target: 'bom' (parts list), "
                 "'design' (CAD guidance), 'manufacturing' (machine, tools, parameters). "
                 "mode: 'single' if the user only needs that step (e.g. a machining "
                 "parameter question), 'full' if they need the whole path from idea to part.",
                 f"Request:\n{request_text(state)}\n\nRequirements:\n"
                 + json.dumps(state["outputs"]["requirements"]), ROUTER_SCHEMA)
    if r["mode"] == "full":
        r["target"] = "bom"
    print(f"\n[router] {r['mode']} -> {r['target']} ({r['reason']})")
    return Command(update={"target": r["target"], "mode": r["mode"],
                           "route_reason": r["reason"]},
                   goto=f"{r['target']}_generate")


# ------------------------------------------------------------------ bill of materials
def gen_bom(state: State) -> dict:
    req = state["outputs"]["requirements"]
    return llm_json(GENERATOR, BOM_PROMPT,
                    with_feedback("Requirements sheet:\n" + json.dumps(req), state),
                    PartsList.model_json_schema())


def check_bom(draft: dict, state: State) -> list[str]:
    try:
        pl = PartsList.model_validate(draft)
    except ValidationError as e:
        return [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]
    errors, warnings, gear_report = check_parts(pl, state["outputs"]["requirements"])
    draft["gear_report"], draft["warnings"] = gear_report, warnings
    return errors


# ------------------------------------------------------------------ design
class Dim(BaseModel):
    feature: str
    value: float
    unit: str
    source: Literal["requirements", "bom", "calculated", "design_choice"]


class PartDesign(BaseModel):
    part_id: str
    machine_id: str
    cad_steps: list[str]
    design_rules_applied: list[str]
    critical_dimensions: list[Dim]


class DesignPlan(BaseModel):
    parts: list[PartDesign]
    general_notes: list[str]


DESIGN_PROMPT = """You give CAD design guidance for each part that will be made.
- Choose machine_id for each part from MACHINES only, matching the part's shape:
  flat constant-thickness parts -> laser, rotational parts -> lathe,
  complex 3D shapes -> FDM or mill.
- cad_steps: concrete steps in the user's CAD software (sketch, extrude, revolve,
  fillet...). For gear teeth, use a gear generator tool instead of drawing them.
- design_rules_applied: the chosen machine's design_rules you applied, and how.
- critical_dimensions: source 'requirements' or 'bom' only for values copied from
  those; 'calculated' for values derived; 'design_choice' for your own choices."""


def gen_design(state: State) -> dict:
    outs = state["outputs"]
    parts = (outs.get("bom", {}).get("parts")
             or [{"id": p, "source": "make"} for p in outs["requirements"]["parts_identified"]])
    user = ("REQUIREMENTS:\n" + json.dumps(outs["requirements"])
            + "\n\nPARTS TO MAKE:\n" + json.dumps([p for p in parts if p.get("source") == "make"])
            + "\n\nMACHINES:\n" + json.dumps(machine_db()["machines"]))
    if outs.get("bom", {}).get("gear_report"):
        user += "\n\nVERIFIED GEAR DATA:\n" + json.dumps(outs["bom"]["gear_report"])
    return llm_json(GENERATOR, DESIGN_PROMPT, with_feedback(user, state),
                    DesignPlan.model_json_schema())


def check_design(draft: dict, state: State) -> list[str]:
    try:
        plan = DesignPlan.model_validate(draft)
    except ValidationError as e:
        return [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]
    problems = []
    db = mdb.load_db()
    machines = {m.id: m for m in db.machines}
    bom = state["outputs"].get("bom")
    bom_parts = {p["id"]: p for p in bom["parts"]} if bom else {}
    if bom:
        missing = [i for i, p in bom_parts.items()
                   if p["source"] == "make" and i not in {d.part_id for d in plan.parts}]
        if missing:
            problems.append(f"No design for parts to make: {missing}")
    allowed = json.dumps(state["outputs"])
    for d in plan.parts:
        m = machines.get(d.machine_id)
        if m is None:
            problems.append(f"{d.part_id}: machine '{d.machine_id}' is not in machines.json")
            continue
        size = bom_parts.get(d.part_id, {}).get("size_mm")
        if size and mdb.fits(m, (size["x"], size["y"], size["z"])) is False:
            problems.append(f"{d.part_id}: does not fit machine '{m.id}'")
        for dim in d.critical_dimensions:
            if dim.source in ("requirements", "bom") and advisor.ungrounded(str(dim.value), allowed):
                problems.append(f"{d.part_id}: '{dim.feature}' = {dim.value} is marked as "
                                f"from {dim.source} but is not there; mark it design_choice")
    return problems


# ------------------------------------------------------------------ manufacturing
class Setting(BaseModel):
    name: str
    value: float
    unit: str
    source: Literal["machine_data", "requirements", "model_suggestion"]


class ProcessInstructions(BaseModel):
    part_id: str
    machine_id: str
    steps: list[str]
    settings: list[Setting]
    checks_after_production: list[str]


class OtherProcesses(BaseModel):
    parts: list[ProcessInstructions]


OTHER_PROMPT = """Write fabrication instructions for each part on its assigned machine
(3D printing or laser cutting). Use the machine's data for settings where it exists
(source 'machine_data'); otherwise mark the value 'model_suggestion'.
Include orientation, supports, material, and checks after production where relevant."""

MACHINING = {"cnc_milling", "cnc_turning"}


def gen_manufacturing(state: State) -> dict:
    outs = state["outputs"]
    machines = {m["id"]: m for m in machine_db()["machines"]}
    design = outs.get("design", {}).get("parts", [])
    procs = {d["part_id"]: machines[d["machine_id"]] for d in design if d["machine_id"] in machines}
    draft = {"machining": None, "other_processes": []}

    machined = [p for p, m in procs.items() if m["process"] in MACHINING]
    if not design or machined:
        text = request_text(state) + "\nRequirements: " + json.dumps(outs["requirements"])
        if machined:
            text += "\nParts to machine: " + json.dumps(
                [d for d in design if d["part_id"] in machined])
        if state.get("feedback"):
            text += "\nCorrections: " + "; ".join(state["feedback"])
        draft["machining"] = advisor.build_plan(advisor.extract_job(text))

    others = [d for d in design if procs.get(d["part_id"], {}).get("process") not in MACHINING]
    if others:
        user = ("PARTS:\n" + json.dumps(others) + "\n\nMACHINES:\n"
                + json.dumps({d["machine_id"]: machines[d["machine_id"]] for d in others})
                + "\n\nREQUIREMENTS:\n" + json.dumps(outs["requirements"]))
        draft["other_processes"] = llm_json(GENERATOR, OTHER_PROMPT, with_feedback(user, state),
                                            OtherProcesses.model_json_schema())["parts"]
    return draft


def check_manufacturing(draft: dict, state: State) -> list[str]:
    problems = []
    plan = draft.get("machining")
    if plan:
        if "error" in plan:
            problems.append(plan["error"])
        tool_ids = {t["id"] for t in advisor.mc.load_tools()}
        for op in plan.get("operations", []):
            tid = op.get("parameters", {}).get("tool_id")
            if tid and tid not in tool_ids:
                problems.append(f"tool '{tid}' is not in the tool library")
    machine_ids = {m["id"]: m for m in machine_db()["machines"]}
    for p in draft.get("other_processes", []):
        try:
            pi = ProcessInstructions.model_validate(p)
        except ValidationError as e:
            problems.append(str(e).splitlines()[0])
            continue
        m = machine_ids.get(pi.machine_id)
        if m is None:
            problems.append(f"{pi.part_id}: machine '{pi.machine_id}' not in machines.json")
            continue
        for s in pi.settings:
            if s.source == "machine_data" and advisor.ungrounded(str(s.value), json.dumps(m)):
                problems.append(f"{pi.part_id}: '{s.name}' = {s.value} is marked machine_data "
                                "but is not in the machine entry")
    return problems


# ------------------------------------------------------------------ critic (Gemma 4)
CRITIC_RUBRIC = {
    "requirements": "Does the sheet capture everything the user said, without invented "
                    "values? Are contradictions or essential gaps left unasked?",
    "bom": "Are standard parts bought, not made? Are parts missing for the product to "
           "work (fasteners, bearings, shafts)? Are sizes plausible for the requirements?",
    "design": "Is each machine choice suitable for the part's shape and material? Do "
              "CAD steps follow the machine's design rules? Any unsafe or impossible step?",
    "manufacturing": "Are tools, sequence and settings suitable for the material and "
                     "machine? Are warnings (placeholder data, missing info) carried through?",
}


def llm_critic(stage: str, draft: dict, state: State) -> list[str]:
    r = llm_json(EVALUATOR,
                 f"You are a strict reviewer of the '{stage}' output of a fabrication "
                 f"assistant. Check: {CRITIC_RUBRIC[stage]} List only concrete, fixable "
                 "problems with the content. Do not list style issues, and do not repeat "
                 "warnings the output already states. Return an empty list if it is sound.",
                 json.dumps({"request": request_text(state),
                             "approved_earlier": state.get("outputs", {}), "output": draft}),
                 {"type": "object", "required": ["problems"],
                  "properties": {"problems": {"type": "array", "items": {"type": "string"}}}})
    return r["problems"]


# ------------------------------------------------------------------ stage nodes
STAGE_FUNCS = {"requirements": (gen_requirements, check_requirements),
               "bom": (gen_bom, check_bom),
               "design": (gen_design, check_design),
               "manufacturing": (gen_manufacturing, check_manufacturing)}


def next_node(state: State, stage: str) -> str:
    if stage == "requirements":
        return "router"
    if state.get("mode") == "single":
        return "output"
    i = STAGES.index(stage)
    return f"{STAGES[i + 1]}_generate" if i + 1 < len(STAGES) else "output"


def save_stage(state: State, stage: str, data: dict) -> None:
    folder = OUT_ROOT / state["thread"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stage}.json").write_text(json.dumps(data, indent=2))


def make_nodes(stage: str):
    gen_fn, check_fn = STAGE_FUNCS[stage]

    def generate(state: State) -> dict:
        attempt = state.get("attempts", 0) + 1
        print(f"[{stage}] generating (attempt {attempt}, {GENERATOR})...")
        why = " after feedback" if state.get("feedback") else ""
        return {"draft": gen_fn(state), "attempts": attempt,
                "events": event(state, stage, "assistant",
                                f"Drafted (attempt {attempt}{why})")}

    def code_check(state: State) -> Command:
        draft = dict(state["draft"])
        errors = check_fn(draft, state)
        if errors and state["attempts"] < level(state)["max_attempts"]:
            print(f"[{stage}] code check: {len(errors)} error(s) -> regenerate")
            for e in errors:
                print(f"   - {e}")
            return Command(update={"feedback": errors, "draft": draft,
                                   "events": event(state, stage, "checks",
                                                   f"Code check found {len(errors)} "
                                                   "problem(s); redrafting")},
                           goto=f"{stage}_generate")
        if errors:
            return Command(update={"issues": errors, "draft": draft}, goto=f"{stage}_review")
        return Command(update={"draft": draft}, goto=f"{stage}_critic")

    def critic(state: State) -> Command:
        print(f"[{stage}] critic ({EVALUATOR})...")
        problems = llm_critic(stage, state["draft"], state)
        if problems and state["attempts"] < level(state)["max_attempts"]:
            print(f"[{stage}] critic: {len(problems)} problem(s) -> regenerate")
            for p in problems:
                print(f"   - {p}")
            return Command(update={"feedback": problems,
                                   "events": event(state, stage, "critic",
                                                   f"Critic raised {len(problems)} "
                                                   "point(s); redrafting")},
                           goto=f"{stage}_generate")
        return Command(update={"issues": problems}, goto=f"{stage}_review")

    def needs_review(state: State) -> bool:
        if stage in level(state)["review"] or state.get("issues"):
            return True
        # Escalation: the assistant is unsure what the user wants
        return stage == "requirements" and bool(state["draft"].get("open_questions"))

    def approve(state: State, draft: dict, extra: dict, how: str) -> Command:
        save_stage(state, stage, draft)
        nxt = next_node(state, stage)
        return Command(update={**extra,
                               "outputs": {**state.get("outputs", {}), stage: draft},
                               "draft": {}, "feedback": [], "issues": [], "attempts": 0,
                               "events": event(state, stage, how[0], how[1])},
                       goto=nxt)

    def review(state: State) -> Command:
        if not needs_review(state):
            return approve(state, state["draft"], {},
                           ("assistant", f"Approved automatically "
                                         f"({level(state)['label'].split(':')[0]} level)"))
        answer = interrupt({"stage": stage, "output": state["draft"],
                            "issues": state.get("issues", [])})
        # The interface sends a dict; the terminal version sends plain text
        if not isinstance(answer, dict):
            text = str(answer).strip()
            answer = ({"action": "approve"} if text.lower() == "ok"
                      else {"action": "change", "text": text})
        extra = {"autonomy": answer["autonomy"]} if answer.get("autonomy") in AUTONOMY else {}

        if answer["action"] == "approve":
            return approve(state, state["draft"], extra, ("user", "Approved"))

        if answer["action"] == "edit":           # user edited the output directly
            edited = dict(answer["draft"])
            errors = check_fn(edited, state)     # human edits are checked by code too
            if errors:
                return Command(update={**extra, "draft": edited, "issues": errors,
                                       "events": event(state, stage, "checks",
                                                       f"Your edit has {len(errors)} "
                                                       "problem(s) to look at")},
                               goto=f"{stage}_review")
            return approve(state, edited, extra, ("user", "Edited and approved"))

        # change request from the chat or the correction box
        return Command(update={**extra, "feedback": [f"User correction: {answer['text']}"],
                               "attempts": 0,
                               "events": event(state, stage, "user",
                                               f"Asked for a change: {answer['text']}")},
                       goto=f"{stage}_generate")

    return generate, code_check, critic, review


# ------------------------------------------------------------------ chat
class ChatReply(BaseModel):
    reply: str
    change_request: Optional[str] = None


CHAT_PROMPT = """You are the fabrication assistant, talking with the user about the
stage they are looking at. You get the request, the approved outputs, and the stage
output under discussion.
- Answer questions using that data. Say plainly when the data does not contain the
  answer. Never invent numbers.
- When the user asks for an alternative, explain options and trade-offs briefly.
- If the user wants this stage's output changed, put a short, precise instruction for
  the change in change_request, and in reply say what will change. Never claim the
  change is already done.
- If CHANGES_ALLOWED is false, change_request must be null; explain that this stage is
  already approved and changes go through the stage currently under review.
- Plain text, short paragraphs, no emojis."""


def chat(values: dict, stage: str, message: str, history: list[dict],
         changes_allowed: bool) -> dict:
    outputs = values.get("outputs", {})
    data = {"request": request_text(values), "stage": stage,
            "approved_outputs": outputs,
            "stage_output": values.get("draft") if changes_allowed else outputs.get(stage),
            "open_problems": values.get("issues", []),
            "CHANGES_ALLOWED": changes_allowed}
    messages = [{"role": "system", "content": CHAT_PROMPT},
                {"role": "user", "content": "DATA:\n" + json.dumps(data)}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-10:]]
    messages.append({"role": "user", "content": message})
    r = ollama.chat(model=GENERATOR, messages=messages, format=ChatReply.model_json_schema(),
                    think=False, options={"temperature": 0.2, "num_ctx": NUM_CTX})
    reply = ChatReply.model_validate_json(r["message"]["content"])
    if not changes_allowed:
        reply.change_request = None
    return reply.model_dump()


# ------------------------------------------------------------------ output
REPORT_PROMPT = """Write the final answer for the user as a clear Markdown report, from
the APPROVED OUTPUTS only. Answer the user's request directly first. Then give, as far
as the outputs contain them: requirements summary, parts list, design steps per part,
manufacturing instructions with tools and parameters (tables), warnings and
assumptions, open questions. Never add a number that is not in the outputs or the
request. Mark values from placeholder data as starting values to confirm. Do not use emojis."""


def output(state: State) -> dict:
    print("\n[output] writing the report...")
    data = json.dumps({"request": request_text(state), "outputs": state["outputs"]}, indent=1)
    report = llm_text(GENERATOR, REPORT_PROMPT, data)
    bad = advisor.ungrounded(report, data)
    if bad:
        report = llm_text(GENERATOR, REPORT_PROMPT,
                          data + f"\n\nYour previous report used numbers not in the data: "
                          f"{bad}. Do not use them.")
        bad = advisor.ungrounded(report, data)
        if bad:
            report += ("\n\n> Unverified numbers (check before use): "
                       + ", ".join(f"{x:g}" for x in bad))
    folder = OUT_ROOT / state["thread"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.md").write_text(f"**Request:** {state['request']}\n\n{report}")
    return {"report": report}


# ------------------------------------------------------------------ graph
def build_graph(checkpointer):
    g = StateGraph(State)
    for stage in STAGES:
        generate, code_check, critic, review = make_nodes(stage)
        g.add_node(f"{stage}_generate", generate)
        g.add_node(f"{stage}_check", code_check,
                   destinations=(f"{stage}_generate", f"{stage}_critic", f"{stage}_review"))
        g.add_node(f"{stage}_critic", critic,
                   destinations=(f"{stage}_generate", f"{stage}_review"))
        g.add_node(f"{stage}_review", review,
                   destinations=(f"{stage}_generate", "router", "output")
                   + tuple(f"{s}_generate" for s in STAGES))
        g.add_edge(f"{stage}_generate", f"{stage}_check")
    g.add_node("router", router, destinations=tuple(f"{s}_generate" for s in STAGES[1:]))
    g.add_node("output", output)
    g.add_node("read_images", read_images)
    g.add_edge(START, "read_images")
    g.add_edge("read_images", "requirements_generate")
    g.add_edge("output", END)
    return g.compile(checkpointer=checkpointer)


def make_checkpointer():
    """SQLite keeps sessions across restarts; falls back to memory if not installed."""
    try:
        import sqlite3
        from langgraph.checkpoint.sqlite import SqliteSaver
        OUT_ROOT.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(OUT_ROOT / "sessions.db", check_same_thread=False)
        return SqliteSaver(conn)
    except ImportError:
        from langgraph.checkpoint.memory import InMemorySaver
        print("(langgraph-checkpoint-sqlite not installed: sessions are not saved)")
        return InMemorySaver()


def show(payload: dict) -> None:
    print(f"\n===== Review: {payload['stage']} =====")
    print(json.dumps(payload["output"], indent=2))
    for i in payload["issues"]:
        print(f"  ! unresolved: {i}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--thread", default=None, help="session name (resumes if it exists)")
    ap.add_argument("--autonomy", choices=list(AUTONOMY), default=DEFAULT_AUTONOMY,
                    help="how much the assistant decides on its own")
    ap.add_argument("--image", action="append", default=[],
                    help="image file to attach (repeat for several)")
    args = ap.parse_args()
    thread = args.thread or uuid.uuid4().hex[:8]
    graph = build_graph(make_checkpointer())
    config = {"configurable": {"thread_id": thread}}

    snapshot = graph.get_state(config)
    if snapshot.next:
        print(f"Resuming session '{thread}' at {snapshot.next}")
        result = {"__interrupt__": snapshot.tasks[0].interrupts} if snapshot.tasks[0].interrupts \
            else graph.invoke(None, config)
    else:
        request = input("What do you need help with?\n> ")
        result = graph.invoke({"request": request, "thread": thread, "outputs": {},
                               "images": [str(Path(p).resolve()) for p in args.image],
                               "autonomy": args.autonomy, "events": [],
                               "feedback": [], "attempts": 0}, config)

    while "__interrupt__" in result:
        show(result["__interrupt__"][0].value)
        answer = input("\nType 'ok' to approve, or describe a correction:\n> ")
        result = graph.invoke(Command(resume=answer), config)

    print("\n" + "=" * 60 + "\n" + result.get("report", ""))
    print(f"\nSession '{thread}' saved in {OUT_ROOT / thread}/")


if __name__ == "__main__":
    main()
