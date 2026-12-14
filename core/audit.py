"""The audit loop: a Qwen agent does the work, code checks it, Gemma audits it, Qwen fixes it.

Order matters: exact code checks first (cheap, always right), Gemma second (judgement).
  - code check: up to MAX_FIXES retries; if the work still breaks the rules, it is refused
    (nothing invalid ever reaches the design or the user)
  - Gemma: at most MAX_ROUNDS audits; if it still disagrees after the last one, the user
    gets the work together with Gemma's open objections and decides
Every step is logged: code rejections as "reject", verdicts as "agree" / "disagree".
"""
from typing import Callable

from core.llm import ask
from core.state import Project

MAX_ROUNDS = 3
MAX_FIXES = 3

AUDITOR = (
    "You audit another AI's work for a hobbyist designing a part in a lab. "
    "Compare the work with the task and with the images, if any are attached. "
    "First line: AGREE or DISAGREE. Then one reason per line. "
    "Disagree only about real problems: wrong facts, something the task asks for is missing, "
    "or a value that the input does not support."
)


CUT_OFF = ("Your last answer was cut off at the length limit because one value kept repeating itself. Answer "
           "again from the start: every text value short (evidence and reasons under 200 characters), never "
           "repeat a phrase, and close the JSON.")


def _make(agent: str, task: str, project: Project, system: str, images: list[str],
          schema: dict | None, validate: Callable[[str], list[str]] | None, caller: str) -> str:
    """One answer from the agent that passes the code checks."""
    answer = ask(agent, task, project, system=system, images=images, schema=schema, caller=caller)
    for _ in range(MAX_FIXES):
        errors = validate(answer) if validate else []
        if not errors:
            return answer
        project.record("code_check", agent, "reject", "; ".join(errors))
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
            present: Callable[[str], str] = lambda answer: answer) -> tuple[str, list[str]]:
    """Run one task through the loop. Returns (answer, open objections; empty = Gemma agrees).
    schema: force the answer into a JSON form. validate: code check, returns problems as sentences.
    checklist: concrete questions Gemma must answer one by one (a small model misses what it isn't asked).
    caller: who handed out the task (shown in the call log).
    present: how Gemma sees the answer, e.g. a changes-only answer merged into the whole spec."""
    answer = _make(agent, task, project, system, images, schema, validate, caller)
    auditor = AUDITOR
    if checklist:
        auditor += ("\nGo through this checklist one item at a time. If ANY item fails, DISAGREE and say which.\n"
                    + "\n".join(f"{i}. {item}" for i, item in enumerate(checklist, 1)))
    for round_no in range(1, MAX_ROUNDS + 1):
        verdict = ask("auditor", f"Task given to the other AI:\n{task}\n\nIts answer:\n{present(answer)}",
                      project, system=auditor, caller=agent, images=images)
        agrees = verdict.strip().lstrip("*# ").upper().startswith("AGREE")
        project.record("auditor", agent, "agree" if agrees else "disagree", f"round {round_no}: {verdict}")
        if agrees:
            return answer, []
        if round_no == MAX_ROUNDS:
            return answer, [verdict]
        answer = _make(agent, f"{task}\n\nYour earlier answer:\n{answer}\n\nAn auditor disagreed:\n{verdict}\n\n"
                              "Write a corrected answer. If you think a point of the auditor is wrong, "
                              "keep your version and say why.",
                       project, system, images, schema, validate, caller="auditor")
