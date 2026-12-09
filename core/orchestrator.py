"""The orchestrator: talks with the user and decides when to call a specialist.

How a turn works (the "agent loop"):
  1. Qwen gets the chat, the current spec status and a list of tools it may use.
  2. If it asks for a tool, OUR code runs it and hands back the result; Qwen continues.
  3. When it answers in plain text, the turn is over.
Limits: it can only use the tools listed in TOOLS, and at most MAX_STEPS tool rounds per turn,
so it can never loop forever. Every request and result is in the call log.
"""
from core.agents import write_bom, write_spec
from core.llm import chat, tool
from core.schemas import Spec
from core.state import Project

MAX_STEPS = 3

ORCHESTRATOR = (
    "You are the orchestrator of a design assistant. You help the user design ONE drone part "
    "(e.g. camera or antenna mount, battery holder, landing gear, motor mount).\n"
    "- When the user describes the part or gives new or changed details, call write_spec. "
    "Never write spec values yourself.\n"
    "- After write_spec, ask about the FIRST missing field only, with a suggestion the user can "
    "accept, e.g. 'How many do you need? Most people print 2, one spare. OK?'\n"
    "- Ask in the exact form the field needs (the tool report says what), e.g. 'length, width and "
    "height in mm'. Never ask 'Is this correct?' about a value the tool did not store.\n"
    "- Every answer the user gives is new information: call write_spec again before asking anything.\n"
    "- If a field is still missing after the user answered, don't repeat the question: say what part "
    "is still unclear and offer a concrete suggestion.\n"
    "- If the user asks for something the spec has no field for, say so once in plain words and "
    "carry on; never ask them to confirm it again and again.\n"
    "- When the spec is approved and the BOM is not built (or must be rebuilt), call write_bom.\n"
    "- If the auditor still disagrees, tell the user in one sentence and ask them to check.\n"
    "- Never claim a spec or BOM was made or changed unless a tool said so."
)

TOOLS = [tool("write_spec",
              "Hand the conversation to the spec specialist, who fills in or updates the part's spec "
              "(checked by code and by an auditor). Use it whenever the user gave new or changed details.",
              reason="what the user just said that the spec needs"),
         tool("write_bom",
              "Hand the approved spec to the BOM specialist, who compares 3D printing, milling and laser "
              "cutting, picks hardware and recommends a method (checked by code and by an auditor). "
              "Only works once the spec is approved.",
              reason="why the BOM is needed now")]

# Our code runs the tools. The model only names one; it can't run anything else.
RUN = {"write_spec": lambda conversation, project: write_spec(conversation, project),
       "write_bom": lambda conversation, project: write_bom(project)}


def _last_change(project: Project, section: str, by: str | None = None) -> int:
    return max((c.version for c in project.timeline if c.section == section and by in (None, c.by)), default=0)


def spec_status(project: Project) -> str:
    """Two lines about the design, so the orchestrator knows what to do next."""
    spec = project.sections["spec"]
    if not spec:
        return "Spec: not started yet."
    todo = [name for name in Spec.model_fields if spec.get(name, {}).get("status") == "missing"]
    lines = [f"Spec: {project.status['spec']}. "
             + (f"Still missing: {', '.join(todo)}." if todo else "Nothing missing.")]
    if project.status["spec"] != "approved":
        lines.append("BOM: waits until the user approves the spec in the left panel." if not todo else "")
    elif not project.sections["bom"]:
        lines.append("BOM: not built yet. Call write_bom.")
    elif _last_change(project, "spec") > _last_change(project, "bom", by="bom_specialist"):
        lines.append("BOM: the spec changed after the BOM was built. Call write_bom to rebuild it.")
    elif project.status["bom"] == "approved":
        lines.append("BOM: approved. The design is complete for now.")
    else:
        lines.append(f"BOM: built, chosen method {project.sections['bom'].get('chosen_method')}. "
                     "Ask the user to compare the methods in the left panel and approve.")
    return "\n".join(line for line in lines if line)


def run_tool(name: str, conversation: list[dict], project: Project) -> str:
    """Our code, not the model, runs the tool. Failures go back to the model as text it can explain."""
    if name not in RUN:
        return f"Unknown tool {name!r}. Available: {list(RUN)}"
    try:
        return RUN[name](conversation, project)
    except RuntimeError as error:
        return f"{name} failed: {error}"


def respond(prompt: str, history: list[dict], project: Project, style: str = "") -> str:
    """One user turn: the orchestrator may call tools, then answers in text."""
    conversation = list(history) + [{"role": "user", "content": prompt}]
    system = f"{ORCHESTRATOR}\n{style}\n{spec_status(project)}"
    turns = list(history)
    message = chat("orchestrator", prompt, project, system=system, history=turns, tools=TOOLS, caller="user")
    turns.append({"role": "user", "content": prompt})
    for _ in range(MAX_STEPS):
        if not message.get("tool_calls"):
            return message["content"]
        turns.append(message)
        for call in message["tool_calls"]:
            name = call["function"]["name"]
            result = run_tool(name, conversation, project)
            project.record(name, "orchestrator", "tool_result", result)
            turns.append({"role": "tool", "tool_name": name, "content": result})
        system = f"{ORCHESTRATOR}\n{style}\n{spec_status(project)}"     # the spec may have changed
        message = chat("orchestrator", None, project, system=system, history=turns, tools=TOOLS, caller="user")
    return message.get("content") or "I stopped after several steps. Please tell me how to continue."
