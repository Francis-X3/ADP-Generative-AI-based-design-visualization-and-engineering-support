"""The orchestrator: talks with the user and decides when to call a specialist.

How a turn works (the "agent loop"):
  1. Qwen gets the chat, the design's status and a list of tools it may use.
  2. If it asks for a tool, OUR code runs it and hands back the result; Qwen continues.
  3. When it answers in plain text, the turn is over.
Limits: it can only use the tools listed in TOOLS, and at most MAX_STEPS tool rounds per turn,
so it can never loop forever. Every request and result is in the call log.
"""
from core.agents import write_bom, write_config, write_spec, write_tree
from core.levels import DEFAULT, rules
from core.llm import chat, tool
from core.schemas import Spec
from core.state import Project

# Path 2's first message can need 4 rounds: way in, configuration, tree, spec.
MAX_STEPS = 4

ORCHESTRATOR = (
    "You are the orchestrator of a design assistant for drones. There are two ways in: design a whole "
    "drone ('drone'), or make one part for a drone the user already has ('part').\n"
    "- First the way in: if the user's first message makes it clear, call choose_path; if not, ask.\n"
    "- Then the configuration (which kind of drone): call write_config with every new answer about the "
    "mission ('drone') or about the user's own drone and the part ('part'). Never fill it in yourself.\n"
    "- When the configuration is approved, call write_tree: it breaks the drone down into a BOM tree. "
    "If the user asks to change the tree (add, remove or change a box), call write_tree again.\n"
    "- The user picks ONE part to make in the tree (left panel). Only then go on with that part's spec.\n"
    "- When the user describes the part or gives new or changed details, call write_spec. "
    "Never write spec values yourself.\n"
    "- After write_spec, ask about the missing field(s) exactly as 'How to ask' below says for this "
    "user's level. The tool report says what form each field needs (e.g. 'length, width and height "
    "in mm'). Never ask 'Is this correct?' about a value the tool did not store.\n"
    "- Every answer the user gives is new information: call write_spec again before asking anything.\n"
    "- If a field is still missing after the user answered, don't repeat the question: say what part "
    "is still unclear and offer a concrete suggestion.\n"
    "- If the user asks for something the spec has no field for, say so once in plain words and "
    "carry on; never ask them to confirm it again and again.\n"
    "- When the spec is approved and the methods are not compared (or must be again), call write_bom.\n"
    "- If the auditor still disagrees, tell the user in one sentence and ask them to check.\n"
    "- Never claim a configuration, tree, spec or comparison was made or changed unless a tool said so."
)

TOOLS = [tool("choose_path",
              "Record the way in: 'drone' = design a whole drone, 'part' = make one part for a drone the "
              "user already has.",
              path="'drone' or 'part'", reason="what the user said that shows it"),
         tool("write_config",
              "Hand the conversation to the configuration specialist: for 'drone' it collects the mission "
              "and ranks 2-3 drone configurations; for 'part' it records the user's drone and the part "
              "(checked by code and by an auditor). Use it whenever the user gave new mission or drone details.",
              reason="what the user just said that the configuration needs"),
         tool("write_tree",
              "Hand the approved configuration to the BOM tree specialist, who breaks the drone down into "
              "components and pieces (name, count, make or buy, material class), checked by code and by an "
              "auditor. Also use it when the user asks to change the tree.",
              reason="why the tree is needed now, or the change the user asked for"),
         tool("write_spec",
              "Hand the conversation to the spec specialist, who fills in or updates the part's spec "
              "(checked by code and by an auditor). Use it whenever the user gave new or changed details.",
              reason="what the user just said that the spec needs"),
         tool("write_bom",
              "Hand the approved spec of the picked part to the BOM specialist, who compares 3D printing, milling and laser "
              "cutting, picks hardware and recommends a method (checked by code and by an auditor). "
              "Only works once the spec is approved.",
              reason="why the BOM is needed now")]

# Our code runs the tools. The model only names one; it can't run anything else.
RUN = {"choose_path": lambda args, conversation, project, level: choose_path(args, project),
       "write_config": lambda args, conversation, project, level: write_config(conversation, project),
       "write_tree": lambda args, conversation, project, level: write_tree(conversation, project),
       "write_spec": lambda args, conversation, project, level: write_spec(conversation, project, level),
       "write_bom": lambda args, conversation, project, level: write_bom(project)}


def choose_path(args: dict, project: Project) -> str:
    """The way in. Can't switch once the configuration has started: its fields belong to one path."""
    path = args.get("path")
    if path not in ("drone", "part"):
        return f"choose_path needs path 'drone' or 'part', got {path!r}."
    if project.path and path != project.path and project.sections["config"]:
        return (f"The configuration was already started for '{project.path}'. To switch, the user starts a "
                "new session. Tell the user.")
    project.choose_path(path, by="orchestrator", why=args.get("reason") or "from the conversation")
    return f"Way in recorded: {path}. Now call write_config with what the user said."


def _last_change(project: Project, section: str, by: str | None = None) -> int:
    return max((c.version for c in project.timeline if c.section == section and by in (None, c.by)), default=0)


WAYS = {"drone": "design a whole drone", "part": "make one part for a drone the user has"}


def config_status(project: Project) -> str:
    """One line about the way in and the configuration."""
    if project.path is None:
        return ("Way in: not decided. If the user's message makes it clear, call choose_path; otherwise ask "
                "whether they design a whole drone or make one part for a drone they have.")
    way, config, status = WAYS[project.path], project.sections["config"], project.status["config"]
    if not config:
        return f"Way in: {way}. Configuration: not started. Call write_config with what the user said."
    if status == "approved":
        what = config.get("chosen") or (config.get("drone_type") or {}).get("value")
        return f"Way in: {way}. Configuration: approved ({what})."
    if config.get("options"):
        return (f"Way in: {way}. Configuration: options ready, chosen {config.get('chosen')}. Ask the user to "
                "compare them in the left panel and approve.")
    return f"Way in: {way}. Configuration: in progress. Call write_config with every new answer."


def tree_status(project: Project) -> str:
    """One line about the BOM tree and the picked part."""
    t = project.sections["tree"]
    if not t:
        return ("BOM tree: not built yet. Call write_tree." if project.status["config"] == "approved"
                else "BOM tree: waits for the configuration.")
    if _last_change(project, "config") > _last_change(project, "tree", by="tree_specialist"):
        return "BOM tree: the configuration changed after the tree was built. Call write_tree to rebuild it."
    if project.status["tree"] == "approved":
        part = next(n["name"] for n in t["nodes"] if n["id"] == t["picked"])
        return f"BOM tree: done. Picked part: {part}. Work on its spec."
    return ("BOM tree: built. Ask the user to pick ONE part to make in the left panel. If they ask for "
            "changes, call write_tree.")


def design_status(project: Project) -> str:
    """A few lines about the design, so the orchestrator knows what to do next."""
    spec, lines = project.sections["spec"], [config_status(project), tree_status(project)]
    if not spec:
        lines.append("Spec: waits for a part picked from the BOM tree." if project.status["tree"] != "approved"
                     else "Spec: not started yet. Call write_spec with what the user said.")
        return "\n".join(lines)
    # A field the spec doesn't have yet (added to the form after this session started) counts as missing.
    todo = [name for name in Spec.model_fields if spec.get(name, {}).get("status", "missing") == "missing"]
    lines.append(f"Spec: {project.status['spec']}. "
                 + (f"Still missing: {', '.join(todo)}." if todo else "Nothing missing."))
    # shortcut: "Methods" is v1's comparison (section "bom"); the process specialist replaces it in step (e).
    if project.status["spec"] != "approved":
        lines.append("Methods: compared once the user approves the spec in the left panel." if not todo else "")
    elif not project.sections["bom"]:
        lines.append("Methods: not compared yet. Call write_bom.")
    elif _last_change(project, "spec") > _last_change(project, "bom", by="bom_specialist"):
        lines.append("Methods: the spec changed after the comparison. Call write_bom to compare again.")
    elif project.status["bom"] == "approved":
        lines.append("Methods: approved. The design is complete for now.")
    else:
        lines.append(f"Methods: compared, chosen method {project.sections['bom'].get('chosen_method')}. "
                     "Ask the user to compare the methods in the left panel and approve.")
    return "\n".join(line for line in lines if line)


def run_tool(name: str, args: dict, conversation: list[dict], project: Project,
             level: str = DEFAULT) -> str:
    """Our code, not the model, runs the tool. Failures go back to the model as text it can explain."""
    if name not in RUN:
        return f"Unknown tool {name!r}. Available: {list(RUN)}"
    try:
        return RUN[name](args, conversation, project, level)
    except (RuntimeError, ValueError) as error:    # ValueError: e.g. a change without a reason
        return f"{name} failed: {error}"


def respond(prompt: str, history: list[dict], project: Project, level: str = DEFAULT) -> str:
    """One user turn: the orchestrator may call tools, then answers in text."""
    conversation = list(history) + [{"role": "user", "content": prompt}]
    system = f"{ORCHESTRATOR}\n{rules(level)}\n{design_status(project)}"
    turns = list(history)
    message = chat("orchestrator", prompt, project, system=system, history=turns, tools=TOOLS, caller="user")
    turns.append({"role": "user", "content": prompt})
    for _ in range(MAX_STEPS):
        if not message.get("tool_calls"):
            return message.get("content") or "Sorry, I lost my train of thought. Could you say that again?"
        turns.append(message)
        for call in message["tool_calls"]:
            name = call["function"]["name"]
            result = run_tool(name, call["function"].get("arguments") or {}, conversation, project, level)
            project.record(name, "orchestrator", "tool_result", result)
            turns.append({"role": "tool", "tool_name": name, "content": result})
        system = f"{ORCHESTRATOR}\n{rules(level)}\n{design_status(project)}"     # the spec may have changed
        message = chat("orchestrator", None, project, system=system, history=turns, tools=TOOLS, caller="user")
    return message.get("content") or "I stopped after several steps. Please tell me how to continue."
