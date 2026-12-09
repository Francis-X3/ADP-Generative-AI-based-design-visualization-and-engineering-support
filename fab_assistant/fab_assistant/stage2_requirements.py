"""
Stage 2: Understand the idea (text prompt -> requirements sheet).  Version 2.

Run on the Pod with the venv active:
    python stage2_requirements.py

Changes from version 1 (fixes the question loop):
- Each question is asked one at a time, so every answer is tied to its question.
- Answered and skipped questions are stored in code and sent to the model
  as a fixed list on every round.
- Questions that were already asked are removed in code, even if reworded.
- At most MAX_ROUNDS rounds of questions; then the sheet goes to confirmation.
- Answering "unknown" (or leaving it empty) is accepted and recorded as an
  assumption instead of being asked again.
"""

import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Literal, Optional

import ollama
from pydantic import BaseModel, ValidationError, model_validator

MODEL = "qwen3.8:27b"
OUT_FILE = Path("/workspace/output/requirements.json")
MAX_ROUNDS = 3
# e.g. "100 Ncm", "20rpm", "90 deg", "5.5 mm" (not "Nema 17" or "Type 22")
NUMBER_WITH_UNIT = re.compile(r"\d+(?:\.\d+)?\s*(?:Ncm|Nm|rpm|mm|degrees?|deg|°|N|g|kg)\b",
                              re.IGNORECASE)
SIMILARITY_LIMIT = 0.75   # questions more similar than this count as repeats


class Dimension(BaseModel):
    feature: str
    value: Optional[float] = None
    unit: Literal["mm", "deg", "rpm", "Ncm", "N", "g", "s", "count"]
    status: Literal["given", "estimated", "missing"]

    @model_validator(mode="after")
    def value_matches_status(self):
        if self.status in ("given", "estimated") and self.value is None:
            raise ValueError(f"'{self.feature}' is marked {self.status} but has no value")
        if self.status == "missing" and self.value is not None:
            raise ValueError(f"'{self.feature}' is marked missing but has a value")
        return self


class RequirementsSheet(BaseModel):
    product: str
    function: str
    parts_identified: list[str]
    dimensions: list[Dimension]
    material: Optional[str] = None
    quantity: int = 1
    constraints: list[str]
    assumptions: list[str]
    open_questions: list[str]

    @model_validator(mode="after")
    def numbers_and_material_in_right_place(self):
        problems = []
        for c in self.constraints:
            if NUMBER_WITH_UNIT.search(c):
                problems.append(f"Constraint '{c}' contains a number with a unit; "
                                "move it to dimensions with value, unit and status")
            if self.material is None and "material" in c.lower():
                problems.append(f"Constraint '{c}' names a material but the "
                                "material field is empty; fill the material field")
        if problems:
            raise ValueError("; ".join(problems))
        return self


SYSTEM_PROMPT = """You turn a product idea into a requirements sheet for fabrication.
Rules:
- Use status "given" only for values the user stated explicitly.
- Use "estimated" only when the user's words clearly imply a size.
- Use "missing" with value null for anything needed but unknown. Never invent values.
- Every dimension has a unit: mm for lengths, deg for angles, rpm for speeds,
  Ncm for torques, N for forces, g for masses, s for times, count for numbers.
- If the user names a material, put it in the "material" field.
- assumptions: only things you assumed. Do not claim calculations you did not
  show; if a calculation is still needed (e.g. gear ratio), list it as an assumption
  that it will be calculated in a later step.
- constraints: loads, environment, fits, weight limits, anything the user mentioned.
- You receive a list of questions already asked, with the user's answers.
  Use every answer in the sheet. NEVER ask a question from that list again,
  in any wording. If the answer was "unknown", record a reasonable default
  in "assumptions" and move on.
- Put every number the user gives (sizes, angles, speeds, torques, forces, masses)
  into dimensions with its unit, never into constraints.
- If an answer contradicts something the user said earlier (for example two
  different torque values), do not choose one. Keep the earlier value, and ask a
  question that quotes both values and asks which is correct.
- open_questions: 0 to 3 NEW questions about the user's needs only: what the product
  must do, sizes, interfaces to other parts, loads, environment, quantity.
  Never ask the user to calculate, check compatibility, or choose gear ratios;
  later steps do that. Asking nothing is fine and preferred when the sheet is usable.
Answer only with the JSON object."""


def build_messages(idea: str, qa: list[dict], sheet: Optional[RequirementsSheet],
                   corrections: list[str]) -> list[dict]:
    """Rebuild the request from scratch each round instead of a growing chat."""
    parts = [f"Product idea:\n{idea}"]
    if qa:
        parts.append("Questions already asked (do not ask these again):\n"
                     + json.dumps(qa, indent=1))
    if corrections:
        parts.append("Corrections from the user:\n- " + "\n- ".join(corrections))
    if sheet:
        parts.append("Current sheet:\n" + sheet.model_dump_json(indent=1))
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(parts)}]


def ask_model(messages: list[dict], retries: int = 2) -> RequirementsSheet:
    """Ask for the sheet; if it breaks a rule, send the error back and retry."""
    messages = list(messages)
    for attempt in range(retries + 1):
        response = ollama.chat(
            model=MODEL,
            messages=messages,
            format=RequirementsSheet.model_json_schema(),
            think=False,
            options={"temperature": 0, "num_ctx": 16384},
        )
        content = response["message"]["content"]
        try:
            return RequirementsSheet.model_validate_json(content)
        except ValidationError as e:
            if attempt == retries:
                raise
            print("(sheet broke a rule, asking the model to fix it)")
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content":
                          f"The sheet has these errors, return a corrected sheet:\n{e}"}]


STOPWORDS = {"what", "which", "is", "are", "the", "a", "an", "of", "for", "to",
             "do", "does", "you", "your", "it", "be", "should", "will", "on", "in",
             "by", "with", "how", "and", "or", "s", "there", "any", "need", "needs"}


def content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS}


def is_repeat(question: str, asked: list[str]) -> bool:
    """Same wording, or mostly the same content words, counts as a repeat."""
    q = question.lower().strip()
    q_words = content_words(question)
    for a in asked:
        if SequenceMatcher(None, q, a.lower().strip()).ratio() > SIMILARITY_LIMIT:
            return True
        a_words = content_words(a)
        if q_words and a_words and len(q_words & a_words) / len(q_words | a_words) >= 0.5:
            return True
    return False


# Fields every later stage needs. If empty, code asks, whatever the model chose.
REQUIRED_QUESTIONS = {
    "material": ("Which material should be used? "
                 "(Press Enter to let the assistant recommend one in a later step)"),
}


def required_questions(sheet: RequirementsSheet, asked: list[str]) -> list[str]:
    questions = []
    for field, question in REQUIRED_QUESTIONS.items():
        if getattr(sheet, field) is None and question not in asked:
            questions.append(question)
    return questions


def show(sheet: RequirementsSheet) -> None:
    print("\n--- Requirements sheet ---")
    print(json.dumps(sheet.model_dump(exclude={"open_questions"}), indent=2))


def main() -> None:
    idea = input("Describe the product you want to make:\n> ")
    qa: list[dict] = []
    corrections: list[str] = []
    sheet: Optional[RequirementsSheet] = None

    for round_no in range(1, MAX_ROUNDS + 2):
        try:
            sheet = ask_model(build_messages(idea, qa, sheet, corrections))
        except ValidationError as e:
            print(f"Model output did not match the sheet format:\n{e}")
            return
        show(sheet)

        asked = [item["question"] for item in qa]
        new_questions = required_questions(sheet, asked)
        covered = [f for f in REQUIRED_QUESTIONS if getattr(sheet, f) is None]
        new_questions += [q for q in sheet.open_questions
                          if not is_repeat(q, asked + new_questions)
                          and not any(f in q.lower() for f in covered)]
        if not new_questions or round_no > MAX_ROUNDS:
            break

        print(f"\nQuestions (round {round_no} of {MAX_ROUNDS}). "
              "Press Enter or type 'unknown' to skip one.")
        for q in new_questions:
            answer = input(f"\n{q}\n> ").strip() or "unknown"
            qa.append({"question": q, "answer": answer})

    while True:
        reply = input("\nType 'ok' to confirm, or describe a correction:\n> ").strip()
        if reply.lower() == "ok":
            break
        corrections.append(reply)
        sheet = ask_model(build_messages(idea, qa, sheet, corrections))
        show(sheet)

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(sheet.model_dump_json(indent=2))
    print(f"\nConfirmed and saved to {OUT_FILE}")
    print("Stage 2 is complete. The next stage (parts list and process "
          "selection) will read this file.")


if __name__ == "__main__":
    main()
