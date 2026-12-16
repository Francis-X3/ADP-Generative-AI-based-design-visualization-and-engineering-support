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
from core.llm import ask, chat, tool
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
    "- When the spec is approved, call write_cad: it designs three concepts before any method is chosen; "
    "the user picks one in the left panel by how it looks.\n"
    # Real run 2026-12-16: "I'll create a different bracket…", then it waited for "okay" with nothing to confirm.
    "- When the user asks for a different, new or changed model, call write_cad in the same turn (mode "
    "'concepts' for new designs, 'change' to change the picked one). Never announce it and wait.\n"
    "- When the CAD is approved, call write_bom: the manufacturing page compares every method for that shape.\n"
    "- If the auditor still disagrees, tell the user in one sentence and ask them to check.\n"
    "- Never mention code checks, errors, retries or tools to the user. Just ask for what is still needed.\n"
    "- The user approves a stage with the button in the left panel or in their own words (typed or "
    "spoken), e.g. 'that looks right, go ahead'. Only then call approve, with their exact words. Never "
    "approve on your own, and not when they only answered a question. If something is still open, say what.\n"
    "- Never claim a purpose, tree, spec, model or comparison was made or changed unless a tool said so.\n"
    # Real run 2026-12-16: "the wall thickness is 4 mm" was listed as spec, but it was only its own suggestion.
    # Logs 2026-12-16: 30 nudges, a whole extra round each, mostly "I've updated…" / "I'll create…" with no tool.
    "- Call the tool FIRST, in the same message; only then tell the user what it reported. Never write "
    "'I'll create…' or 'I've updated…' without that tool call.\n"
    "- When you sum up the spec, list only values the tool reported; call your own ideas suggestions.\n"
    # Real run 2026-12-16: "can it be lower without hurting the model?" got "25 mm" with no calculation behind it.
    "- A number you suggest yourself (a spacing, a thickness) is a guess: say it is untested until the CAD's "
    "strength check, which runs after the spec is approved.\n"
    "- If the spec must be approved again before the model is built, say exactly that: 'Nothing is built "
    "yet: approve the spec in the left panel and the model is built right after.'"
)

TOOLS = [tool("choose_path",
              "Record the way in: 'assembly' = an object made of several parts, 'part' = one single part.",
              # 2026-12-16: "a one-piece monocoque body" became an assembly; the model now reasons it out first.
              makes="first think: what will the lab actually make? 'one solid piece' (bought things like motors "
                    "or electronics only attach to it) or 'separate pieces: ...' (list them)",
              path="'part' if the lab makes one solid piece, 'assembly' if it makes several separate pieces",
              reason="what the user said that shows it"),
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
              "Manufacturing: hand the approved CAD model to the BOM specialist, who compares the methods for "
              "that shape, picks hardware and recommends one (checked by code and by an auditor). Only works "
              "once the CAD is approved.",
              reason="why the comparison is needed now"),
         tool("write_cad",
              "After the spec is approved: design the part. The part composer drafts it from simple building "
              "blocks; code checks it is one solid piece, sizes the holes, checks the strength and writes the "
              "files. No method is chosen yet: that comes after the CAD is approved.",
              reason="why the model is needed now, or what the user asked to change",
              mode="'concepts' = three new, structurally different designs to pick from; 'change' = change "
                   "the picked model"),
         tool("approve",
              "The user approved the current stage in their own words in their NEWEST message. Code checks the "
              "words and the same rules as the approve button.",
              stage="'config' (the purpose), 'spec', 'cad' or 'bom' (manufacturing)",
              user_words="the user's exact words that approve it")]

# Our code runs the tools. The model only names one; it can't run anything else.
RUN = {"choose_path": lambda args, conversation, project, level: choose_path(args, project, conversation),
       "write_config": lambda args, conversation, project, level: write_config(conversation, project),
       "write_tree": lambda args, conversation, project, level: write_tree(conversation, project),
       "write_spec": lambda args, conversation, project, level: write_spec(conversation, project, level),
       "write_bom": lambda args, conversation, project, level: write_bom(project),
       "write_cad": lambda args, conversation, project, level: composer.write_cad(
           args.get("reason", ""), project, conversation, level, args.get("mode", "")),
       "approve": lambda args, conversation, project, level: approve(args, conversation, project)}


def choose_path(args: dict, project: Project, conversation: list[dict] = ()) -> str:
    """The way in. Can't switch once the purpose has started: its fields belong to one path."""
    path = args.get("path")
    if path not in ("assembly", "part"):
        return f"choose_path needs path 'assembly' or 'part', got {path!r}."
    if project.path and path != project.path and project.sections["config"]:
        return (f"The purpose was already started for '{project.path}'. To switch, the user starts a "
                "new session. Tell the user.")
    why = "; ".join(x for x in (args.get("makes"), args.get("reason")) if x) or "from the conversation"
    project.choose_path(path, by="orchestrator", why=why)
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
    after = {"config": "write_tree" if project.path == "assembly" else "write_spec", "spec": "write_cad",
             "cad": "write_bom"}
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
        tool = {"config": "write_config", "spec": "write_spec", "cad": "write_cad", "bom": "write_bom"}[stage]
        return (f"Not approved: {stage} still misses {', '.join(missing)}. The user's words answer your question: "
                f"call {tool} now so their answer is recorded. Don't mention this to the user.")
    if not (judged := means_yes(stage, conversation, project))[0]:
        return f"Not approved: {judged[1]} Ask plainly: 'Shall I approve the {STAGE_NAMES.get(stage, stage)} and go on?'"
    project.approve(stage, by="user")           # raises if an earlier stage isn't approved
    project.record("user", "state", "approved in chat", f"{stage}: {words!r}")
    return (f"The user approved {stage} ({words!r}). Call {after[stage]} now." if stage in after
            else f"The user approved {stage} ({words!r}). The design is complete for now.")


STAGE_NAMES = {"config": "purpose", "spec": "specification", "cad": "CAD model", "bom": "manufacturing choice"}
APPROVAL_JUDGE = ("You judge one thing: did the user approve? It counts only if the assistant's message asked them "
                  "to approve or to go on, and the user's reply clearly means yes to THAT. 'no' to 'anything "
                  "else?', a question ('ok what next?'), or keeping one value ('keep it') is not an approval of "
                  "the whole stage. First line: YES or NO. Second line: one short reason.")


def means_yes(stage: str, conversation: list[dict], project: Project) -> tuple[bool, str]:
    """Real run 2026-12-16: 'no' (to 'anything else?') approved the spec. The meaning decides, not a word list:
    a small model reads the assistant's question and the reply (a few seconds, only when approving)."""
    asked = next((m["content"] for m in reversed(conversation[:-1]) if m["role"] == "assistant"), "(nothing)")
    verdict = ask("auditor", f"Stage: {STAGE_NAMES.get(stage, stage)}\nThe assistant's last message: {asked}\n"
                  f"The user's reply: {conversation[-1]['content']}", project, system=APPROVAL_JUDGE, caller="orchestrator")
    reason = (verdict.strip().splitlines() or [""])[-1].strip()
    return verdict.strip().lstrip("*# ").upper().startswith("YES"), reason or "the reply does not clearly approve."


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


def failed_status(project: Project) -> str:
    """Real run 2026-12-16: after write_spec failed, 'try again' re-ran write_config. The status names the tool
    that failed last and did not succeed since, so the model re-runs that one (its choice, told the fact)."""
    for e in reversed(project.log):
        if e.action == "tool_result" and not e.detail.startswith(f"{e.caller} failed"):
            return ""                            # something succeeded after the failure
        if e.action == "failed tool":
            return (f"Last time {e.detail} failed. If the user asks to try again (or to go on), call {e.detail} "
                    "again, not another tool.")
    return ""


def design_status(project: Project) -> str:
    """A few lines about the design, so the orchestrator knows what to do next."""
    spec, lines = project.sections["spec"], [failed_status(project), config_status(project), tree_status(project)]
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
    # 2026-12-16 (user): spec -> CAD -> manufacturing (section "bom").
    if project.status["spec"] != "approved":
        lines.append("CAD: designed once the user approves the spec in the left panel." if not todo else "")
        return "\n".join(line for line in lines if line)
    lines.append(cad_status(project))
    if project.status["cad"] != "approved":
        lines.append("Manufacturing: compared once the user approves the CAD.")
    elif not project.sections["bom"]:
        lines.append("Manufacturing: not compared yet. Call write_bom.")
    elif _last_change(project, "cad") > _last_change(project, "bom", by="bom_specialist"):
        lines.append("Manufacturing: the model changed after the comparison. Call write_bom to compare again.")
    elif project.status["bom"] == "approved":
        lines.append("Manufacturing: approved. The design is complete for now.")
    else:
        lines.append(f"Manufacturing: compared, chosen method {project.sections['bom'].get('chosen_method')}. "
                     "Ask the user to compare the methods in the left panel, check the chosen method's "
                     "material values (typical, not verified) and approve.")
    return "\n".join(line for line in lines if line)


def cad_status(project: Project) -> str:
    """One line about the CAD model."""
    model = project.sections["cad"].get("model")
    # Real run 2026-12-16: after the approval it said "three concepts have been created" without calling write_cad.
    if not model or not ((model.get("part") or {}).get("blocks") or model.get("pick")):
        return ("CAD: not built yet. Call write_cad now (mode 'concepts'); it asks the user first if something is "
                "missing. Never say a model was made before write_cad reports it.")
    if _last_change(project, "spec") > _last_change(project, "cad"):
        return "CAD: the spec changed after the model was built. Call write_cad again."
    if project.status["cad"] == "approved":
        return "CAD: approved."
    if model.get("pick"):
        return ("CAD: concepts built. Ask the user to pick one in the left panel by how it looks, or to say what "
                "they want different (then call write_cad with mode 'concepts').")
    if open_ := cad.blocking(model):
        return f"CAD: can't be approved yet: {'; '.join(open_)}."
    return "CAD: built. Ask the user to check the drawing in the left panel and approve."


def run_tool(name: str, args: dict, conversation: list[dict], project: Project,
             level: str = DEFAULT) -> str:
    """Our code, not the model, runs the tool. Failures go back to the model as text it can explain."""
    if name not in RUN:
        return f"Unknown tool {name!r}. Available: {list(RUN)}"
    try:
        return RUN[name](args, conversation, project, level)
    except (RuntimeError, ValueError) as error:    # ValueError: e.g. a change without a reason
        if "is also used for" in str(error) and "doesn't state this value" in str(error):
            # Only the user can settle which question a short answer answered (real run 2026-12-16).
            fields = re.findall(r"(?:^|; |: )([a-z_, ]+): the evidence", str(error))
            return (f"{name} failed: {error}\nOnly the user can settle this. Ask them to answer these one per line, "
                    f"by name: {', '.join(fields) or 'the fields above'}. Never say 'try again'.")
        if "could not pass the code check" in str(error):
            # Real run 2026-12-16: told only "failed", the model guessed that facts were missing and asked the
            # user "what does it attach to?" 3 times; the real cause was its own formatting.
            return (f"{name} failed: {error}\nThis is the assistant's own mistake in an internal check, not "
                    "missing information. Tell the user in one plain sentence that an internal check failed and "
                    "it could not be recorded this time, and that they can send 'try again'. Do not ask them to "
                    "rephrase, repeat, or use exact words, and do not invent questions.")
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
    # Real run 2026-12-16: "build cad model" with a spec to re-approve was pushed into a useless 40 s write_spec.
    return s["spec"] == "draft" or any(c.isdigit() for c in prompt)


CLAIM_NUDGE = ("(Note from the code, not the user:) You said you changed or built something, but you called no "
               "tool, so nothing changed. Call the tool that does it now (write_spec for spec values, write_cad for "
               "the model). If the user gave no value (e.g. 'bigger' without a number), ask them for it instead.")
# Real runs 2026-12-14: "I have increased the size limit", "The CAD model is now built", with no tool call.
CLAIM = re.compile(r"\b(I have|I've|I)\s+(now\s+)?(updated|changed|increased|decreased|reduced|adjusted|set|"
                   r"recorded|saved|built|created|added|removed)\b|\bnow (built|updated|ready)\b|"
                   r"\b(has|have) been (\w+ )?(updated|changed|increased|built|created|recorded)\b|"
                   # Real run 2026-12-16: "I'll create a different bracket", then it waited for "okay".
                   r"\bI('ll| will)\s+(now\s+)?(create|build|make|design|draw|redo|update|change)\b", re.I)


BUILT = re.compile(r"\b(model|cad|part|it)\b[^.]{0,40}\b(is|has been|was)\s+(now\s+|\w+ly\s+)?(built|ready|created)\b", re.I)
UNCHANGED_NUDGE = ("(Note from the code, not the user:) The tool said nothing changed, but you said it was updated. "
                   "Tell the user honestly that nothing changed and what is still needed, as the tool's report says.")


def _nudge(reply: str, called: set, project: Project, prompt: str, results: list[str] = ()) -> tuple[str, str] | None:
    """Code's check of an answer with no tool call: (note to the orchestrator, log line), or None."""
    if not called and CLAIM.search(reply):
        return CLAIM_NUDGE, "said it changed something without calling a tool"
    # Real run 2026-12-16: the tool said "Nothing in the spec changed", the reply "I've updated it to 2.8 mm".
    if CLAIM.search(reply) and any("Nothing in the spec changed" in r for r in results):
        return UNCHANGED_NUDGE, "said it updated something the tool did not change"
    if "write_spec" not in called and _spec_open(project, prompt):
        return NUDGE, "answered without write_spec in the spec stage"
    return None


def _cad_missing(project: Project) -> bool:
    """The spec is approved but no model files exist."""
    cad_ = project.sections.get("cad", {})
    return project.status["spec"] == "approved" and not (cad_.get("model") or {}).get("files") \
        and not cad_.get("concepts")


# The app's own log line format ("[2ba34fe5] user -> orchestrator [ask] ..."): the app's format, not product words.
LOG_LINE = re.compile(r"\[([0-9a-f]{8})\] [\w-]+ -> [\w-]+ \[")


def pasted_log(prompt: str, project: Project) -> str:
    """Real run 2026-12-16: log lines pasted into the chat counted as the user's words, so every quote check
    passed against the app's own text. They are answered with a question and never used as evidence."""
    if not (found := LOG_LINE.findall(prompt)):
        return ""
    project.record("code", "user", "pasted log", f"{len(found)} log lines; not used as the user's words")
    others = sorted(set(found) - {project.id})
    where = f" from session {', '.join(others)}" if others else ""
    return (f"This looks like lines from the app's log{where}, not a request, so I did not use it. "
            + (f"To go back to that session, open it under 'Saved sessions' in the left panel. " if others else "")
            + "What would you like to do next?")


def respond(prompt: str, history: list[dict], project: Project, level: str = DEFAULT) -> str:
    """One user turn: the orchestrator may call tools, then answers in text."""
    if note := pasted_log(prompt, project):
        return note
    history = [m for m in history if not (m["role"] == "user" and LOG_LINE.search(m["content"]))]
    conversation = list(history) + [{"role": "user", "content": prompt}]
    system = f"{ORCHESTRATOR}\n{rules(level)}\n{design_status(project)}"
    turns = list(history)
    message = chat("orchestrator", prompt, project, system=system, history=turns, tools=TOOLS, caller="user")
    turns.append({"role": "user", "content": prompt})
    failed, called, nudged, results = set(), set(), False, []   # failed tools are not retried at once
    for _ in range(MAX_STEPS):
        if not message.get("tool_calls"):
            if not nudged and (note := _nudge(message.get("content") or "", called, project, prompt, results)):
                nudged = True                            # once per turn: a second miss is told to the user below
                project.record("code", "orchestrator", "nudge", note[1])
                turns += [message, {"role": "user", "content": note[0]}]
                message = chat("orchestrator", None, project, system=system, history=turns, tools=TOOLS,
                               caller="code")
                continue
            reply = message.get("content") or "Sorry, I lost my train of thought. Could you say that again?"
            if nudged and CLAIM.search(reply) and not any(
                    not r.startswith(tuple(f"{t} failed" for t in RUN)) and "changed from the user's newest" not in r
                    for r in results):
                # Real run 2026-12-16: nudged once, then it claimed "updated to 25 mm" again with nothing written.
                project.record("code", "user", "note", "a second claim with nothing changed: told the user")
                reply += "\n\n(From the code: nothing was changed in this step.)"
            no_model = not (project.sections.get("cad", {}).get("model") or {}).get("files") \
                and not project.sections.get("cad", {}).get("concepts")
            if "write_cad" not in called and no_model and (_cad_missing(project) or BUILT.search(reply)):
                # not tried yet, or it claims a build while a re-check holds it back (real run 2026-12-14)
                # Real run 2026-12-14: write_cad failed twice, then the reply said "the CAD model is now built".
                project.record("code", "user", "note", "no CAD model exists: told the user")
                reply += "\n\n(From the code: no CAD model is built yet.)"
            elif no_model and project.status["spec"] == "needs_recheck" and project.sections["cad"] \
                    and "approve" not in reply.lower():
                # Real run 2026-12-16: "build cad model" got "the spec has been updated", nothing was built and
                # nothing said why.
                project.record("code", "user", "note", "the CAD waits for the spec's approval: told the user")
                reply += ("\n\n(From the code: nothing is built yet. Approve the spec in the left panel; the model "
                          "is built right after.)")
            return reply
        turns.append(message)
        for call in message["tool_calls"]:
            name = call["function"]["name"]
            called.add(name)
            if name in failed:
                result = (f"{name} already failed in this turn; it was not run again. Tell the user in one "
                          "sentence what could not be done. Ask them something only if the failure above names "
                          "information that is missing; never invent a reason.")
            else:
                result = run_tool(name, call["function"].get("arguments") or {}, conversation, project, level)
                if result.startswith(f"{name} failed:"):
                    failed.add(name)
                    project.record("code", "orchestrator", "failed tool", name)   # 'try again' re-runs this one
            project.record(name, "orchestrator", "tool_result", result)
            results.append(result)
            turns.append({"role": "tool", "tool_name": name, "content": result})
        system = f"{ORCHESTRATOR}\n{rules(level)}\n{design_status(project)}"     # the spec may have changed
        message = chat("orchestrator", None, project, system=system, history=turns, tools=TOOLS, caller="user")
    return message.get("content") or "I stopped after several steps. Please tell me how to continue."
