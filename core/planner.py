"""Extra plan steps from the user's own words (2026-12-21, piece 4 of 'How to make it').

The code plan (core/howto.py) knows the geometry and the lab's machines, but not what the user asked for in words:
"all edges deburred", "threaded holes stay free of coating" (real run baac3509: stored, then dropped). A model
reads those words and adds the missing steps; code keeps it honest:
  - a step from the user cites their exact words (checked against the spec's evidence, like every spec value);
  - any other step is marked 'common practice: check with the lab' (e.g. cleaning before a coat): never a fact;
  - a step names a lab machine or 'by hand', and no number that isn't in the plan.
Agentic limit: it can only add what the words or common practice give; it doesn't know the lab's own procedures.
"""
import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core import data
from core.audit import audited
from core.schemas import errors_of, quotes

PRACTICE = "common practice: check with the lab"


class Extra(BaseModel):
    # Every key required in the form the model fills (as in schemas.py): a skipped user_words would turn the
    # user's own request into 'common practice' (review 2026-12-21).
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
    after: int = Field(description="the number of the plan step this step comes after (0 = before the first)")
    operation: str = Field(max_length=120, description="what to do, in a few plain words")
    machine: str = Field(max_length=80, description="a machine named in the plan or the lab list, or 'by hand'")
    user_words: str = Field("", max_length=200, description="the user's exact words this step comes from; "
                                                            "'' if it is common practice instead")


class Extras(BaseModel):
    steps: list[Extra] = Field(max_length=6, description="only steps the plan lacks; [] if none")


SYSTEM = ("You check a manufacturing plan against what the user asked for in their own words. Add only steps the "
          "plan lacks: ones the user's words ask for (deburring, masking, cleaning, checking a size they gave), "
          "with their exact words in 'user_words'; or steps the plan's own process needs by common practice (e.g. "
          "cleaning and degreasing before a coat), with user_words ''. Never repeat a step the plan has, never add "
          "a number the plan doesn't give, and never name a machine that is not in the plan or the lab list "
          "(otherwise 'by hand'). No missing step: return no steps.")
CHECKLIST = ["Does each step with user_words really follow from those words?",
             "Is each step without user_words something the plan's process truly needs, not a nice-to-have?",
             "Does any step repeat one the plan already has?"]


def _said(spec: dict) -> str:
    """The user's own words in the spec: every value's evidence (what they said, quoted on entry)."""
    return " ".join(str(v.get("evidence") or "") for v in spec.values() if isinstance(v, dict))


def extra_steps(plan: dict, spec: dict, project) -> list[dict]:
    """The steps to add, each as a plan step with 'after' (its place) and a source saying where it comes from."""
    said = _said(spec)
    machines = {s["machine"] for s in plan["steps"]} | set(data.machines()) | {"by hand"}
    numbers = set(re.findall(r"\d+(?:\.\d+)?", json.dumps(plan)))

    def validate(answer: str) -> list[str]:
        try:
            steps = Extras.model_validate_json(answer).steps
        except ValidationError as error:
            return errors_of(error)
        errors = []
        for s in steps:
            if s.user_words and not quotes(s.user_words, said):
                errors.append(f"'{s.operation}': {s.user_words!r} is not the user's exact words")
            if s.machine not in machines:
                errors.append(f"'{s.operation}': {s.machine!r} is no lab machine: use one from the list or 'by hand'")
            if extra := set(re.findall(r"\d+(?:\.\d+)?", s.operation)) - numbers:
                errors.append(f"'{s.operation}': the numbers {sorted(extra)} are not in the plan")
            if not 0 <= s.after <= len(plan["steps"]):
                errors.append(f"'{s.operation}': after must be 0 to {len(plan['steps'])}")
        return errors

    steps = "\n".join(f"{i}. [{s['stage']}] {s['machine']}: {s['operation']}" for i, s in enumerate(plan["steps"], 1))
    task = (f"The plan ({plan['method']}, {plan['material']}, {plan['quantity']} pieces):\n{steps}\n\n"
            f"Lab machines: {', '.join(sorted(data.machines()))}\n\nThe user's own words:\n{said}")
    answer, _ = audited("process_planner", task, project, system=SYSTEM, schema=Extras.model_json_schema(mode="serialization"),
                        validate=validate, checklist=CHECKLIST)
    return [{"after": s.after, "stage": "finish" if s.after >= len(plan["steps"]) else plan["steps"][max(s.after - 1, 0)]["stage"],
             "machine": s.machine, "operation": s.operation, "tool": "-",
             "source": f"your words: '{s.user_words}'" if s.user_words else PRACTICE}
            for s in Extras.model_validate_json(answer).steps]


def merge(plan: dict, extras: list[dict]) -> dict:
    """The plan with the extra steps in their places (a step after n goes right after step n)."""
    steps = list(plan["steps"])
    for _, e in sorted(enumerate(extras), key=lambda ie: (ie[1]["after"], ie[0]), reverse=True):   # ties keep order
        steps.insert(e["after"], {k: v for k, v in e.items() if k != "after"})
    return plan | {"steps": steps, "chain": list(dict.fromkeys(s["machine"] for s in steps if s["machine"] != "by hand"))}
