"""The orchestrator: talks with the user and decides when to call a specialist.

How a turn works (the "agent loop"):
  1. Qwen gets the chat, the design's status and a list of tools it may use.
  2. If it asks for a tool, OUR code runs it and hands back the result; Qwen continues.
  3. When it answers in plain text, the turn is over.
Limits: it can only use the tools listed in TOOLS, and at most MAX_STEPS tool rounds per turn,
so it can never loop forever. Every request and result is in the call log.
"""
import re

from core import cad, composer, configuration
from core.agents import APP_SAYS, write_bom, write_config, write_spec, write_tree
from core.levels import DEFAULT, rules
from core.llm import chat, tool
from core.schemas import Spec, quotes, to_confirm
from core.state import Project

# A first message can need 4 rounds: way in, purpose, tree (assembly) or spec (one part), then spec.
MAX_STEPS = 4

ORCHESTRATOR = (
    "You are the orchestrator of a design assistant for parts and objects made in a lab. There are two "
    "ways in: an object made of several parts ('assembly'), or one single part ('part').\n"
    "- First the way in: if the user's first message makes it clear, call choose_path; if not, ask.\n"
    "- Then the purpose: call write_config with every new answer about what the user makes, what it is "
    "for, where it is used and what it attaches to. Never fill it in yourself.\n"
    "- Assembly only: when the purpose is approved, call write_tree: it breaks the object down into a BOM "
    "tree. If the user asks to change the tree (add, remove or change a box), call write_tree again. The "
    "user picks ONE part to make in the tree (left panel). Only then go on with that part's spec.\n"
    "- One part: there is no tree. Once the purpose is recorded, go on with the spec.\n"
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
    "- Never mention code checks, errors, retries or tools to the user. Just ask for what is still needed.\n"
    "- The user approves a stage with the button in the left panel or in their own words (typed or "
    "spoken), e.g. 'that looks right, go ahead'. Only then call approve, with their exact words. Never "
    "approve on your own, and not when they only answered a question. If something is still open, say what.\n"
    "- Never claim a purpose, tree, spec or comparison was made or changed unless a tool said so."
)

TOOLS = [tool("choose_path",
              "Record the way in: 'assembly' = an object made of several parts, 'part' = one single part.",
              path="'assembly' or 'part'", reason="what the user said that shows it"),
         tool("write_config",
              "Hand the conversation to the purpose specialist: it records what the user makes, what it is "
              "for, where it is used and what it attaches to (checked by code and by an auditor). Use it "
              "whenever the user gave new details about these.",
              reason="what the user just said that the purpose needs"),
         tool("write_tree",
              "Assembly only. Hand the approved purpose to the BOM tree specialist, who breaks the object into "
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
              reason="why the BOM is needed now"),
         tool("write_cad",
              "After the method is approved: build the CAD model. The part composer drafts the part from simple "
              "building blocks; code checks it is one solid piece, sizes the holes, checks the method's rules "
              "and the strength, and writes the files.",
              reason="why the model is needed now, or what the user asked to change"),
         tool("approve",
              "The user approved the current stage in their own words in their NEWEST message. Code checks the "
              "words and the same rules as the approve button.",
              stage="'config' (the purpose), 'spec', 'bom' or 'cad'", user_words="the user's exact words that approve it")]

# Our code runs the tools. The model only names one; it can't run anything else.
RUN = {"choose_path": lambda args, conversation, project, level: choose_path(args, project),
       "write_config": lambda args, conversation, project, level: write_config(conversation, project),
       "write_tree": lambda args, conversation, project, level: write_tree(conversation, project),
       "write_spec": lambda args, conversation, project, level: write_spec(conversation, project, level),
       "write_bom": lambda args, conversation, project, level: write_bom(project),
       "write_cad": lambda args, conversation, project, level: composer.write_cad(args.get("reason", ""), project, conversation, level),
       "approve": lambda args, conversation, project, level: approve(args, conversation, project)}


def choose_path(args: dict, project: Project) -> str:
    """The way in. Can't switch once the purpose has started: its fields belong to one path."""
    path = args.get("path")
    if path not in ("assembly", "part"):
        return f"choose_path needs path 'assembly' or 'part', got {path!r}."
    if project.path and path != project.path and project.sections["config"]:
        return (f"The purpose was already started for '{project.path}'. To switch, the user starts a "
                "new session. Tell the user.")
    project.choose_path(path, by="orchestrator", why=args.get("reason") or "from the conversation")
    return f"Way in recorded: {path}. Now call write_config with what the user said."


def _changed_this_turn(project: Project, stage: str) -> bool:
    """Did a specialist change this stage since the user's newest message?"""
    for e in reversed(project.log):
        if e.caller == "user" and e.action == "ask" and e.detail != "(continue)":
            return False
        if e.action == "set" and e.caller != "code" and e.detail.startswith(f"{stage}."):
            return True
    return False


def approve(args: dict, conversation: list[dict], project: Project) -> str:
    """Approval by chat or voice (2026-12-14). Same rules as the button, plus: the words must be the user's own,
    from their newest message, so the model can't approve on its own or reuse an old 'yes'."""
    stage, words = args.get("stage"), (args.get("user_words") or "").strip()
    if stage not in ("config", "spec", "bom", "cad"):
        return "approve needs stage 'config', 'spec', 'bom' or 'cad'. The tree is approved by picking a part in it."
    after = {"config": "write_tree" if project.path == "assembly" else "write_spec", "spec": "write_bom",
             "bom": "write_cad"}
    if project.status[stage] == "approved":       # e.g. the button already did it ("I approved the specification.")
        return f"{stage} is already approved." + (f" Call {after[stage]} now." if stage in after else "")
    if conversation[-1]["content"].startswith(APP_SAYS):
        return "Not approved: that message was written by the app for a click, not by the user. Ask them."
    if not quotes(words, conversation[-1]["content"]):
        return (f"Not approved: {words!r} is not in the user's newest message. Ask them whether they approve.")
    if stage == "cad" and (open_ := cad.blocking(project.sections["cad"].get("model", {}))):
        return f"Not approved: {'; '.join(open_)}."
    if stage == "spec" and (open_ := to_confirm(project.sections["spec"])):
        return f"Not approved: the user must first confirm {'; '.join(f'{f}: {w}' for f, w in open_.items())}."
    if _changed_this_turn(project, stage):      # real run 2026-12-14: "yes the fit is okay" set a value AND approved
        return (f"Not approved: the user's newest message was an answer and was just recorded in {stage}. They have "
                f"not seen the result yet: show it in short and ask whether they approve.")
    if missing := project.missing(stage):        # real run 2026-12-14: 'okay that works' answered a question
        tool = {"config": "write_config", "spec": "write_spec", "bom": "write_bom"}[stage]
        return (f"Not approved: {stage} still misses {', '.join(missing)}. The user's words answer your question: "
                f"call {tool} now so their answer is recorded. Don't mention this to the user.")
    project.approve(stage, by="user")           # raises if an earlier stage isn't approved
    project.record("user", "state", "approved in chat", f"{stage}: {words!r}")
    return (f"The user approved {stage} ({words!r}). Call {after[stage]} now." if stage in after
            else f"The user approved {stage} ({words!r}). The design is complete for now.")


def _last_change(project: Project, section: str, by: str | None = None) -> int:
    return max((c.version for c in project.timeline if c.section == section and by in (None, c.by)), default=0)


WAYS = {"assembly": "an object made of several parts", "part": "one single part"}


def config_status(project: Project) -> str:
    """One line about the way in and the purpose."""
    if project.path is None:
        return ("Way in: not decided. If the user's message makes it clear, call choose_path; otherwise ask "
                "whether they make an object of several parts or one single part.")
    way, config, status = WAYS[project.path], project.sections["config"], project.status["config"]
    if not config:
        return f"Way in: {way}. Purpose: not started. Call write_config with what the user said."
    if status == "approved":
        return f"Way in: {way}. Purpose: approved ({configuration.name(config)})."
    if not project.missing("config"):
        return f"Way in: {way}. Purpose: complete. Ask the user to check it in the left panel and approve."
    return f"Way in: {way}. Purpose: in progress. Call write_config with every new answer."


def tree_status(project: Project) -> str:
    """One line about the BOM tree and the picked part."""
    t = project.sections["tree"]
    if project.path == "part":
        return "BOM tree: none, one part only."
    if not t:
        return ("BOM tree: not built yet. Call write_tree." if project.status["config"] == "approved"
                else "BOM tree: waits for the purpose.")
    if _last_change(project, "config") > _last_change(project, "tree", by="tree_specialist"):
        return "BOM tree: the purpose changed after the tree was built. Call write_tree to rebuild it."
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
    confirm = to_confirm(spec)          # the same rule that hides the app's approve button
    lines.append(f"Spec: {project.status['spec']}. "
                 + (f"Still missing: {', '.join(todo)}. " if todo else "Nothing missing. ")
                 + ("The user must confirm: " + "; ".join(f"{f}: {w}" for f, w in confirm.items()) + ". "
                    if confirm else "")
                 + ("Ready: the user can approve it (button or in their own words)."
                    if not todo and not confirm and project.status["spec"] != "approved" else ""))
    # shortcut: "Methods" is v1's comparison (section "bom"); the process specialist replaces it in step (e).
    if project.status["spec"] != "approved":
        lines.append("Methods: compared once the user approves the spec in the left panel." if not todo else "")
    elif not project.sections["bom"]:
        lines.append("Methods: not compared yet. Call write_bom.")
    elif _last_change(project, "spec") > _last_change(project, "bom", by="bom_specialist"):
        lines.append("Methods: the spec changed after the comparison. Call write_bom to compare again.")
    elif project.status["bom"] == "approved":
        lines.append("Methods: approved.")
        lines.append(cad_status(project))
    else:
        lines.append(f"Methods: compared, chosen method {project.sections['bom'].get('chosen_method')}. "
                     "Ask the user to compare the methods in the left panel, check the chosen method's "
                     "material values (typical, not verified) and approve.")
    return "\n".join(line for line in lines if line)


def cad_status(project: Project) -> str:
    """One line about the CAD model."""
    model = project.sections["cad"].get("model")
    if not model:
        return "CAD: not built yet. Call write_cad."
    if _last_change(project, "bom") > _last_change(project, "cad"):
        return "CAD: the method changed after the model was built. Call write_cad again."
    if project.status["cad"] == "approved":
        return "CAD: approved. The design is complete for now."
    if open_ := cad.blocking(model):
        return f"CAD: can't be approved yet: {'; '.join(open_)}."
    return "CAD: built. Ask the user to check the views in the left panel and approve."


def run_tool(name: str, args: dict, conversation: list[dict], project: Project,
             level: str = DEFAULT) -> str:
    """Our code, not the model, runs the tool. Failures go back to the model as text it can explain."""
    if name not in RUN:
        return f"Unknown tool {name!r}. Available: {list(RUN)}"
    try:
        return RUN[name](args, conversation, project, level)
    except (RuntimeError, ValueError) as error:    # ValueError: e.g. a change without a reason
        return f"{name} failed: {error}"


NUDGE = ("(Note from the code, not the user:) You answered without calling write_spec. If the user's newest "
         "message gives, changes or accepts any value, call write_spec now, or it is lost. If it only asks a "
         "question, give the same answer again.")


def _spec_open(project: Project, prompt: str = "") -> bool:
    """The spec is being filled in (purpose and tree approved, spec not yet), or the user gives a number for
    an approved spec. Real run 2026-12-14: "increase the size limit to 250*40*400" got "I have updated the size
    limit" with no write_spec: nothing changed. A changed approved spec goes back to the user to re-check."""
    s = project.status
    if s["config"] != "approved" or s["tree"] != "approved":
        return False
    return s["spec"] != "approved" or any(c.isdigit() for c in prompt)


CLAIM_NUDGE = ("(Note from the code, not the user:) You said you changed or built something, but you called no "
               "tool, so nothing changed. Call the tool that does it now (write_spec for spec values, write_cad for "
               "the model). If the user gave no value (e.g. 'bigger' without a number), ask them for it instead.")
# Real runs 2026-12-14: "I have increased the size limit", "The CAD model is now built", with no tool call.
CLAIM = re.compile(r"\b(I have|I've|I)\s+(now\s+)?(updated|changed|increased|decreased|reduced|adjusted|set|"
                   r"recorded|saved|built|created|added|removed)\b|\bnow (built|updated|ready)\b|"
                   r"\b(has|have) been (\w+ )?(updated|changed|increased|built|created|recorded)\b", re.I)


def _nudge(reply: str, called: set, project: Project, prompt: str) -> tuple[str, str] | None:
    """Code's check of an answer with no tool call: (note to the orchestrator, log line), or None."""
    if not called and CLAIM.search(reply):
        return CLAIM_NUDGE, "said it changed something without calling a tool"
    if "write_spec" not in called and _spec_open(project, prompt):
        return NUDGE, "answered without write_spec in the spec stage"
    return None


def _cad_missing(project: Project) -> bool:
    """The method is approved but no model files exist."""
    return project.status["bom"] == "approved" and \
        not (project.sections.get("cad", {}).get("model") or {}).get("files")


def respond(prompt: str, history: list[dict], project: Project, level: str = DEFAULT) -> str:
    """One user turn: the orchestrator may call tools, then answers in text."""
    conversation = list(history) + [{"role": "user", "content": prompt}]
    system = f"{ORCHESTRATOR}\n{rules(level)}\n{design_status(project)}"
    turns = list(history)
    message = chat("orchestrator", prompt, project, system=system, history=turns, tools=TOOLS, caller="user")
    turns.append({"role": "user", "content": prompt})
    failed, called, nudged = set(), set(), False   # failed tools are not retried at once: the long wait repeats
    for _ in range(MAX_STEPS):
        if not message.get("tool_calls"):
            if not nudged and (note := _nudge(message.get("content") or "", called, project, prompt)):
                nudged = True                            # once per turn: a second miss is told to the user below
                project.record("code", "orchestrator", "nudge", note[1])
                turns += [message, {"role": "user", "content": note[0]}]
                message = chat("orchestrator", None, project, system=system, history=turns, tools=TOOLS,
                               caller="code")
                continue
            reply = message.get("content") or "Sorry, I lost my train of thought. Could you say that again?"
            no_model = not (project.sections.get("cad", {}).get("model") or {}).get("files")
            if "write_cad" not in called and no_model and (_cad_missing(project) or re.search(r"\bbuilt\b", reply, re.I)):
                # not tried yet, or it claims a build while a re-check holds it back (real run 2026-12-14)
                # Real run 2026-12-14: write_cad failed twice, then the reply said "the CAD model is now built".
                project.record("code", "user", "note", "no CAD model exists: told the user")
                reply += "\n\n(From the code: no CAD model is built yet.)"
            return reply
        turns.append(message)
        for call in message["tool_calls"]:
            name = call["function"]["name"]
            called.add(name)
            if name in failed:
                result = (f"{name} already failed in this turn; it was not run again. Tell the user in one "
                          "sentence what could not be done and ask them about it.")
            else:
                result = run_tool(name, call["function"].get("arguments") or {}, conversation, project, level)
                if result.startswith(f"{name} failed:"):
                    failed.add(name)
            project.record(name, "orchestrator", "tool_result", result)
            turns.append({"role": "tool", "tool_name": name, "content": result})
        system = f"{ORCHESTRATOR}\n{rules(level)}\n{design_status(project)}"     # the spec may have changed
        message = chat("orchestrator", None, project, system=system, history=turns, tools=TOOLS, caller="user")
    return message.get("content") or "I stopped after several steps. Please tell me how to continue."
