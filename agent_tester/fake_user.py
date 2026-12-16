"""The AI user: Gemma plays a person who knows ONLY what their answer sheet says.

Why an AI and not a fixed script: the assistant asks in a different order every run, so a fixed list of
messages falls out of step. Limits: Gemma's wording changes from run to run, and it could make up facts.
Guard: code checks every number it sends; a number that is on neither the sheet nor in the assistant's last
message is reported as a TESTER problem, so a failure is never blamed on the agent for the fake user's lie.
"""
import re

from core import llm
from core.state import Project

# Its own entry, so the app's agent list stays as it is. Same Gemma as the auditor (already loaded on WS2).
llm.AGENTS["test_user"] = {"model": "gemma3:12b", "think": None, "max_tokens": 300}

RULES = (
    "You play a person using a design assistant to make something in a lab. You are NOT an assistant.\n"
    "Your answer sheet below is everything you know. Rules:\n"
    "- Answer the assistant's newest question with the facts from your sheet. Short: 1-2 sentences, plain words.\n"
    "- Never make up a fact or a number. If the sheet doesn't say, write: I don't know, what do you suggest?\n"
    "- If the assistant suggests a value that the sheet doesn't cover, accept it: okay, use that.\n"
    "- If something the assistant shows differs from your sheet, correct it with the sheet's value.\n"
    "- When the app panel says a stage is ready to approve and what it shows matches your sheet, approve it in "
    "your own words, e.g. 'That looks right, go ahead.'\n"
    "- Write only your message, nothing else."
)

NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def message(sheet: dict, chat: list[dict], panel: str, scratch: Project) -> str:
    """The fake user's next message. scratch: a separate project, so its calls stay out of the tested log."""
    recent = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in chat[-6:])
    prompt = (f"ANSWER SHEET:\n- " + "\n- ".join(sheet["facts"]) + f"\n\nAPP PANEL: {panel}\n\n"
              f"CONVERSATION SO FAR:\n{recent}\n\nYour next message:")
    text = llm.ask("test_user", prompt, scratch, system=RULES, caller="tester").strip()
    return text.strip('"') or "I don't know, what do you suggest?"


def invented(text: str, sheet: dict, last_reply: str) -> list[str]:
    """Numbers in the fake user's message that come from neither the sheet nor the assistant's last reply."""
    known = set(NUMBER.findall(" ".join(sheet["facts"]) + " " + last_reply))
    return [n for n in NUMBER.findall(text) if n not in known]
