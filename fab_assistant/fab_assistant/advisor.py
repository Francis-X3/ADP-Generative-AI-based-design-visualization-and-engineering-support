"""
Machining advisor: answers a machining question with tools and parameters.

    python advisor.py
    python advisor.py "I want to mill a pocket in aluminium 6060 on the CMX 600 V ..."

Pipeline:
  1. Model extracts the job (material, machine, operations, sizes) as JSON.
  2. Code builds the plan from machines.json and tools_library.json:
     machine lookup, tool choice, passes, spindle speed and feed, warnings.
  3. Model writes the answer for the user using ONLY the plan.
  4. Code checks that every number in the answer exists in the plan or the
     question; if not, the model rewrites once, then remaining ones are flagged.
Output is printed and saved to /workspace/output/answers/.
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

import ollama
from pydantic import BaseModel

import machining as mc

MODEL = "qwen3.8:27b"
HERE = Path(__file__).parent
OUT_DIR = Path("/workspace/output/answers")
DEFAULT_MILL_DIAMETER_MM = 10
SLENDER_LIMIT = 4            # length/diameter above which tailstock support is advised


# ------------------------------------------------------------- 1. extract the job
class Operation(BaseModel):
    type: Literal["pocket", "slot", "contour", "face_mill", "drill",
                  "rough_turn", "finish_turn", "groove"]
    start_diameter_mm: Optional[float] = None
    end_diameter_mm: Optional[float] = None
    length_mm: Optional[float] = None
    width_mm: Optional[float] = None
    depth_mm: Optional[float] = None
    spacing_mm: Optional[float] = None
    count: Optional[int] = None


class Job(BaseModel):
    material: str
    machine_name: Optional[str] = None
    process: Literal["milling", "turning"]
    operations: list[Operation]
    missing_info: list[str]


EXTRACT_PROMPT = """Extract the machining job from the user's question as JSON.
- material: exactly as the user wrote it (e.g. "aluminium 6060").
- machine_name: as written, or null.
- operations: in machining order. Reducing a diameter on a lathe = "rough_turn"
  followed by "finish_turn", both with start and end diameter and length.
  Grooves = "groove" with width, depth, spacing, count if given.
  Milling without details = one "pocket" operation.
- Copy only numbers the user gave. Leave unknown fields null.
- missing_info: details needed for an exact answer that the user did not give
  (e.g. tool diameter, feature size, groove depth, workholding). Max 4 items."""


def extract_job(question: str) -> Job:
    r = ollama.chat(model=MODEL, format=Job.model_json_schema(), think=False,
                    options={"temperature": 0, "num_ctx": 8192},
                    messages=[{"role": "system", "content": EXTRACT_PROMPT},
                              {"role": "user", "content": question}])
    return Job.model_validate_json(r["message"]["content"])


# ------------------------------------------------------------- 2. build the plan (code only)
def find_machine(name: Optional[str], process: str) -> tuple[dict, list[str]]:
    machines = json.loads((HERE / "machines.json").read_text())["machines"]
    wanted = "cnc_milling" if process == "milling" else "cnc_turning"
    notes = []
    if name:
        words = set(re.findall(r"[a-z0-9]+", name.lower()))
        for m in machines:
            if m["process"] == wanted and words & set(re.findall(r"[a-z0-9]+", m["name"].lower())) - {"cnc", "example"}:
                return m, notes
        notes.append(f"'{name}' is not in the PTW machine database; limits taken from "
                     "the closest machine of the same type")
    fallback = next(m for m in machines if m["process"] == wanted)
    return fallback, notes


def build_plan(job: Job) -> dict:
    lib = mc.load_library()
    warnings, assumptions = [], []
    material = mc.match_material(job.material, lib)
    if material is None:
        return {"error": f"No cutting data for '{job.material}' in the tool library."}

    machine, machine_notes = find_machine(job.machine_name, job.process)
    warnings += machine_notes
    limits = machine["process_params"]
    if machine["data_status"] == "placeholder":
        warnings.append(f"Machine '{machine['name']}' uses placeholder data")

    plan = {"material": {"as_given": job.material, "group": material,
                         "notes": lib["materials"][material]["notes"]},
            "machine": {"id": machine["id"], "name": machine["name"],
                        "data_status": machine["data_status"],
                        "spindle_rpm_max": limits.get("spindle_rpm_max")},
            "operations": []}

    for op in job.operations:
        tools = mc.tools_for(lib, op.type, material, job.process)
        if not tools:
            warnings.append(f"No tool in the library for '{op.type}' in {material}")
            continue
        step = {"operation": op.type}

        if job.process == "milling":
            fitting = [t for t in tools if not op.width_mm or t["diameter_mm"] <= op.width_mm]
            if not op.width_mm:
                assumptions.append(f"Feature size not given: assumed a "
                                   f"{DEFAULT_MILL_DIAMETER_MM} mm tool fits")
                fitting = [t for t in tools if t["diameter_mm"] <= DEFAULT_MILL_DIAMETER_MM]
            tool = max(fitting or tools, key=lambda t: t["diameter_mm"])
            step["parameters"] = mc.milling_parameters(tool, material, limits)
            step["alternatives"] = [mc.milling_parameters(t, material, limits)
                                    for t in tools if t is not tool]

        else:  # turning
            tool = tools[0]
            d_start = op.start_diameter_mm
            d_end = op.end_diameter_mm or d_start
            if op.type == "rough_turn" and d_start and d_end:
                step["passes"] = mc.turning_passes(
                    d_start, d_end, tool["cutting_data"][material]["ap_max_mm"])
                step["parameters"] = mc.turning_parameters(tool, material, d_start, limits)
            elif op.type == "finish_turn" and d_end:
                step["parameters"] = mc.turning_parameters(tool, material, d_end, limits)
            elif op.type == "groove":
                d = d_end or next((o.end_diameter_mm for o in job.operations
                                   if o.end_diameter_mm), None)
                if d:
                    step["parameters"] = mc.turning_parameters(tool, material, d, limits)
                if op.width_mm:
                    length = next((o.length_mm for o in job.operations if o.length_mm), None)
                    step["groove_plan"] = mc.groove_plan(
                        op.width_mm, tool["insert_width_mm"], op.spacing_mm, length)
                if op.depth_mm is None:
                    warnings.append("Groove depth not given; needed to plan the plunges")
                elif op.depth_mm > tool["max_groove_depth_mm"]:
                    warnings.append(f"Groove depth exceeds the insert's maximum of "
                                    f"{tool['max_groove_depth_mm']} mm")
            else:
                warnings.append(f"Not enough sizes given to calculate '{op.type}'")

            length = op.length_mm
            if length and d_start and length / d_start > SLENDER_LIMIT:
                warnings.append(f"Length/diameter = {length / d_start:.1f}: support the part "
                                "with the tailstock to prevent deflection and chatter")
        warnings += step.get("parameters", {}).get("notes", [])
        plan["operations"].append(step)

    if any("placeholder" in json.dumps(s) for s in plan["operations"]):
        warnings.append("Cutting data are placeholder starting values; confirm with the "
                        "tool manufacturer's catalogue before machining")
    plan["warnings"] = list(dict.fromkeys(warnings))   # remove duplicates, keep order
    plan["assumptions"] = assumptions
    plan["open_questions"] = job.missing_info
    return plan


# ------------------------------------------------------------- 3. write the answer
ANSWER_PROMPT = """You are a machining advisor in a university lab. Answer the user's
question using ONLY the facts and numbers in PLAN. Never add a number that is not
in PLAN or in the question. Structure:
1. One-sentence summary of the approach.
2. Recommended tools (and why, briefly, using the material notes).
3. A markdown table per operation: tool, spindle speed, feed, cutting speed, and
   passes/plunges where given.
4. Operation sequence as numbered steps.
5. Warnings and assumptions from PLAN.
6. Open questions the user should answer for an exact plan.
Mark values whose source says 'placeholder' as starting values to confirm."""

NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def numbers_in(text: str) -> set[float]:
    return {float(x.replace(",", "")) for x in NUMBER.findall(text)}


def ungrounded(answer: str, allowed_text: str) -> list[float]:
    allowed = numbers_in(allowed_text)
    bad = []
    for x in numbers_in(answer):
        if x <= 10 and x == int(x):       # list numbering, small counts
            continue
        if not any(abs(x - a) <= max(0.01 * abs(a), 0.01) for a in allowed):
            bad.append(x)
    return sorted(bad)


def write_answer(question: str, plan: dict) -> tuple[str, list[float]]:
    messages = [{"role": "system", "content": ANSWER_PROMPT},
                {"role": "user", "content": f"QUESTION:\n{question}\n\nPLAN:\n"
                                            + json.dumps(plan, indent=1)}]
    allowed_text = question + json.dumps(plan)
    for attempt in range(2):
        r = ollama.chat(model=MODEL, messages=messages, think=False,
                        options={"temperature": 0.2, "num_ctx": 16384})
        answer = r["message"]["content"]
        bad = ungrounded(answer, allowed_text)
        if not bad:
            return answer, []
        messages += [{"role": "assistant", "content": answer},
                     {"role": "user", "content": f"These numbers are not in PLAN: {bad}. "
                                                 "Rewrite the answer without them."}]
    return answer, bad


# ------------------------------------------------------------- main
def main() -> None:
    question = " ".join(sys.argv[1:]) or input("Machining question:\n> ")
    print("\n[1/3] Reading the question...")
    job = extract_job(question)
    print(json.dumps(job.model_dump(), indent=1))

    print("\n[2/3] Building the plan from the machine and tool libraries...")
    plan = build_plan(job)
    if "error" in plan:
        print(plan["error"])
        return

    print("[3/3] Writing the answer...\n")
    answer, bad = write_answer(question, plan)
    if bad:
        answer += ("\n\n> Unverified numbers (not found in the plan, check before use): "
                   + ", ".join(f"{x:g}" for x in bad))
    print(answer)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    (OUT_DIR / f"{stamp}_answer.md").write_text(f"**Question:** {question}\n\n{answer}")
    (OUT_DIR / f"{stamp}_plan.json").write_text(json.dumps(
        {"question": question, "job": job.model_dump(), "plan": plan}, indent=2))
    print(f"\nSaved to {OUT_DIR}/{stamp}_answer.md (and _plan.json)")


if __name__ == "__main__":
    main()
