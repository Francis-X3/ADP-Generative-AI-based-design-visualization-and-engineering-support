"""The audit loop: a Qwen agent does the work, code checks it, Gemma audits it, Qwen fixes it.

Order matters: exact code checks first (cheap, always right), Gemma second (judgement).
  - code check: up to MAX_FIXES retries; if the work still breaks the rules, it is refused
    (nothing invalid ever reaches the design or the user)
  - Gemma: at most MAX_ROUNDS audits; if it still disagrees after the last one, the user
    gets the work together with Gemma's open objections and decides
Every step is logged: code rejections as "reject", verdicts as "agree" / "disagree".
"""
import re
from typing import Callable

from core import data
from core.llm import ask
from core.state import Project

MAX_ROUNDS = 3
MAX_FIXES = 3

AUDITOR = (
    "You audit another AI's work for a hobbyist designing a part in a lab. "
    "Compare the work with the task and with the images, if any are attached. "
    "First line: AGREE or DISAGREE. Then one reason per line. "
    "Disagree only about real problems: wrong facts, something the task asks for is missing, "
    "or a value that the input does not support. The user's own choices win: never object to a method, "
    "material or name the user chose, never shorten or rename what they called something, and never argue "
    "about wording alone. "
    # Real runs 2026-12-16: it took the assistant's 'The bracket must…' as the user's request and pushed an honest
    # all-'missing' spec into an invented value; it wanted dimensions from sketches that had none.
    "Only the user's own messages state facts; the assistant's words are only suggestions. A field the user "
    "never stated is rightly 'missing' (or 'estimated' with its working): never object to that, and never ask "
    "for a value nobody gave."
)

# Real run 2026-12-16: the user said "Made by 3D printing"; Gemma wanted composite arms and aluminium mounts,
# 3 wasted rounds. Code drops an objection whose every reason names a method or material the user didn't choose
# (the words come from the lab's own data files, so a new material or method is covered without code).


def overrules_user(verdict: str, user_said: str) -> bool:
    """Every reason in the objection names a method or material the user did not choose, while the user chose one."""
    CHOICES = data.choice_words()
    if not CHOICES.search(user_said):
        return False
    reasons = [line for line in verdict.replace("DISAGREE", "", 1).splitlines() if line.strip(" .*-:#")]
    mine = {w.lower()[:5] for w in CHOICES.findall(user_said)}
    return bool(reasons) and all(any(w.lower()[:5] not in mine for w in CHOICES.findall(r)) for r in reasons)


CUT_OFF = ("Your last answer was cut off at the length limit because one value kept repeating itself. Answer "
           "again from the start: every text value short (evidence and reasons under 200 characters), never "
           "repeat a phrase, and close the JSON.")


def _make(agent: str, task: str, project: Project, system: str, images: list[str],
          schema: dict | None, validate: Callable[[str], list[str]] | None, caller: str) -> str:
    """One answer from the agent that passes the code checks."""
    answer, seen = ask(agent, task, project, system=system, images=images, schema=schema, caller=caller), set()
    for _ in range(MAX_FIXES):
        errors = validate(answer) if validate else []
        if not errors:
            return answer
        project.record("code_check", agent, "reject", "; ".join(errors))
        # Real runs 2026-12-16: an answer seen before (unchanged, or A/B/A/B swapping) gets the same errors
        # again; an empty answer after the length cut means it spent everything thinking (3.5 min a try).
        # Another try can't help either way: stop and report the real error now.
        key = " ".join(answer.split())
        if key in seen or not key:
            why = "it sent an answer it had sent before" if key else "its answer was empty: it ran out of length"
            project.record("code_check", agent, "stopped", f"{why}: retrying can't help")
            raise RuntimeError(f"{agent} could not pass the code check ({why}): {'; '.join(errors)}")
        seen.add(key)
        if any("EOF while parsing" in e for e in errors):
            # Real run 2026-12-14: one value repeated itself until the length limit, 4 times (~5 min). Sending
            # the broken answer back only invites the same loop: ask fresh, with a length rule instead.
            answer = ask(agent, f"{task}\n\n{CUT_OFF}", project, system=system, images=images, schema=schema,
                         caller="code_check")
            continue
        answer = ask(agent, f"{task}\n\nYour answer:\n{answer}\n\nThe code check found these problems:\n- "
                            + "\n- ".join(errors) + "\nFix them and answer again.",
                     project, system=system, images=images, schema=schema, caller="code_check")
    errors = validate(answer)
    if errors:
        project.record("code_check", agent, "reject", "; ".join(errors))
        raise RuntimeError(f"{agent} could not pass the code check: {'; '.join(errors)}")
    return answer


def audited(agent: str, task: str, project: Project, system: str = "", images: list[str] = (),
            schema: dict | None = None, validate: Callable[[str], list[str]] | None = None,
            checklist: list[str] = (), caller: str = "orchestrator",
            present: Callable[[str], str] = lambda answer: answer, review: bool = True,
            user_said: str = "") -> tuple[str, list[str]]:
    """Run one task through the loop. Returns (answer, open objections; empty = Gemma agrees).
    schema: force the answer into a JSON form. validate: code check, returns problems as sentences.
    checklist: concrete questions Gemma must answer one by one (a small model misses what it isn't asked).
    caller: who handed out the task (shown in the call log).
    present: how Gemma sees the answer, e.g. a changes-only answer merged into the whole spec.
    review=False: code checks only, no Gemma (where code checks everything that matters, e.g. CAD geometry).
    user_said: the user's words; an objection that only overrules their method or material is dropped."""
    answer = _make(agent, task, project, system, images, schema, validate, caller)
    if not review:
        return answer, []
    auditor = AUDITOR
    if checklist:
        auditor += ("\nGo through this checklist one item at a time. If ANY item fails, DISAGREE and say which.\n"
                    + "\n".join(f"{i}. {item}" for i, item in enumerate(checklist, 1)))
    for round_no in range(1, MAX_ROUNDS + 1):
        verdict = ask("auditor", f"Task given to the other AI:\n{task}\n\nIts answer:\n{present(answer)}",
                      project, system=auditor, caller=agent, images=images)
        agrees = verdict.strip().lstrip("*# ").upper().startswith("AGREE")
        project.record("auditor", agent, "agree" if agrees else "disagree", f"round {round_no}: {verdict}")
        if not agrees and overrules_user(verdict, user_said):
            project.record("code", "auditor", "dropped", "the objection overrules the user's own method or material")
            return answer, []
        if agrees:
            return answer, []
        if round_no == MAX_ROUNDS:
            return answer, [verdict]
        answer = _make(agent, f"{task}\n\nYour earlier answer:\n{answer}\n\nAn auditor disagreed:\n{verdict}\n\n"
                              "Write a corrected answer. If you think a point of the auditor is wrong, "
                              "keep your version and say why.",
                       project, system, images, schema, validate, caller="auditor")
