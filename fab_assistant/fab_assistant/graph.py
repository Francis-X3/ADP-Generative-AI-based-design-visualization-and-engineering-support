"""
Fabrication assistant as a LangGraph graph (skeleton).

Your flowchart, mapped to LangGraph:
  Routing agent        -> router node (+ conditional edges)
  Requirement/BOM/...  -> one set of nodes per stage
  EO agent             -> generate -> check loop (evaluator-optimizer)
  QR                   -> review node with interrupt() (human refines or approves)
  json between stages  -> the shared graph state

Each stage:  generate --> check --(problems, < MAX_ATTEMPTS)--> generate
                                --(ok, or attempts used up)--> review
             review   --(correction)--> generate
                      --(ok)----------> next stage, or END

Run without a model (stub outputs) to see the flow:
    USE_LLM=0 python graph.py
Then replace the stub generate functions with your stage 2 / stage 3 code.
"""

import json
import os
from pathlib import Path
from typing import Literal, Optional, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

import advisor
from machining import load_tools

USE_LLM = os.environ.get("USE_LLM", "1") == "1"
MODEL = "qwen3.8:27b"
MAX_ATTEMPTS = 3
STAGES = ["requirements", "bom", "design", "manufacturing"]
MACHINES_FILE = Path(__file__).with_name("machines.json")


class State(TypedDict, total=False):
    request: str                      # what the user typed
    target: str                       # stage the user needs
    mode: Literal["full", "single"]   # whole process, or one step only
    outputs: dict                     # stage name -> confirmed json output
    draft: dict                       # current stage's unconfirmed output
    feedback: list[str]               # problems / corrections for the generator
    issues: list[str]                 # problems left after the check loop
    attempts: int


# ----------------------------------------------------------------- model helpers
def llm_json(system: str, user: str, schema: dict) -> dict:
    import ollama
    r = ollama.chat(model=MODEL, format=schema, think=False,
                    options={"temperature": 0, "num_ctx": 16384},
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}])
    return json.loads(r["message"]["content"])


# ----------------------------------------------------------------- router
ROUTER_SCHEMA = {"type": "object", "required": ["target", "mode"], "properties": {
    "target": {"enum": STAGES},
    "mode": {"enum": ["full", "single"]}}}


def router(state: State) -> dict:
    """Decide where the user needs help: one step only, or the whole process."""
    if USE_LLM:
        r = llm_json(
            "Classify a fabrication request. target: the step the user needs "
            "(requirements, bom = parts list, design = CAD guidance, manufacturing = "
            "machine, tools, parameters). mode: 'single' if they only need that step, "
            "'full' if they want help from idea to finished product.",
            state["request"], ROUTER_SCHEMA)
    else:  # simple keyword fallback for testing without a model
        text = state["request"].lower()
        r = {"target": "requirements", "mode": "full"}
        for stage, words in {"manufacturing": ["mill", "cutting", "feed", "tool bit"],
                             "design": ["cad", "solidworks", "model it"],
                             "bom": ["parts list", "bill of material"]}.items():
            if any(w in text for w in words):
                r = {"target": stage, "mode": "single"}
                break
    print(f"[router] target={r['target']} mode={r['mode']}")
    # Requirements always runs first: it captures the request as structured data,
    # so a jump to a later step still has the inputs that step needs.
    return {**r, "outputs": {}, "feedback": [], "attempts": 0}


def next_stage(state: State, finished: str) -> str:
    if state["mode"] == "single":
        if finished == "requirements" and state["target"] != "requirements":
            return state["target"]                  # skip the steps in between
        return END
    i = STAGES.index(finished)
    return STAGES[i + 1] if i + 1 < len(STAGES) else END


# ----------------------------------------------------------------- stage logic
# Each stage has generate (model proposes) and check (code verifies).
# Replace the stubs with your real stage scripts.

def gen_requirements(state: State) -> dict:
    # Plug in: stage2_requirements.ask_model(...)
    return {"product": state["request"], "material": "aluminium",
            "dimensions": [{"feature": "pocket depth", "value": 5, "unit": "mm"}]}


def check_requirements(draft: dict, state: State) -> list[str]:
    # Plug in: the pydantic validation from stage 2
    return [] if draft.get("product") else ["product is empty"]


def gen_bom(state: State) -> dict:
    # Plug in: stage3_parts.ask_model(...)
    return {"parts": [{"id": "plate", "source": "make", "material": "aluminium"}]}


def check_bom(draft: dict, state: State) -> list[str]:
    # Plug in: stage3_parts.check_parts(...) incl. gear_check
    return [] if draft.get("parts") else ["parts list is empty"]


def gen_design(state: State) -> dict:
    return {"steps": ["Sketch the outline", "Extrude", "Cut pocket"]}


def check_design(draft: dict, state: State) -> list[str]:
    return [] if draft.get("steps") else ["no design steps"]


def gen_manufacturing(state: State) -> dict:
    """Model reads the job; code builds the plan from the machine and tool libraries."""
    if USE_LLM:
        job = advisor.extract_job(state["request"])
    else:
        material = state["outputs"]["requirements"].get("material", "aluminium")
        job = advisor.Job(material=material, process="milling",
                          operations=[advisor.Operation(type="pocket")], missing_info=[])
    return advisor.build_plan(job)


def check_manufacturing(draft: dict, state: State) -> list[str]:
    """Grounding check: every tool and machine in the plan must exist in the libraries."""
    if "error" in draft:
        return [draft["error"]]
    problems = []
    tool_ids = {t["id"] for t in load_tools()}
    for op in draft.get("operations", []):
        tid = op.get("parameters", {}).get("tool_id")
        if tid and tid not in tool_ids:
            problems.append(f"tool '{tid}' is not in the tool library")
    if MACHINES_FILE.exists():
        machine_ids = {m["id"] for m in json.loads(MACHINES_FILE.read_text())["machines"]}
        if draft.get("machine", {}).get("id") not in machine_ids:
            problems.append("machine is not in machines.json")
    return problems


STAGE_FUNCS = {
    "requirements": (gen_requirements, check_requirements),
    "bom": (gen_bom, check_bom),
    "design": (gen_design, check_design),
    "manufacturing": (gen_manufacturing, check_manufacturing),
}


def llm_critic(stage: str, draft: dict, state: State) -> list[str]:
    """Second evaluator: the model reviews the draft against a rubric."""
    if not USE_LLM:
        return []
    r = llm_json(
        f"You review the '{stage}' output of a fabrication assistant. List concrete "
        "problems only: contradictions with the request or earlier outputs, values not "
        "supported by the given data, unsafe or impossible recommendations. "
        "Return an empty list if there are none. Do not suggest style changes.",
        json.dumps({"request": state["request"], "earlier": state["outputs"],
                    "draft": draft}),
        {"type": "object", "required": ["problems"],
         "properties": {"problems": {"type": "array", "items": {"type": "string"}}}})
    return r["problems"]


# ----------------------------------------------------------------- node factory
def make_nodes(stage: str):
    gen_fn, check_fn = STAGE_FUNCS[stage]

    def generate(state: State) -> dict:
        print(f"[{stage}] generate (attempt {state.get('attempts', 0) + 1})")
        # Real generators should include state["feedback"] in their prompt.
        return {"draft": gen_fn(state), "attempts": state.get("attempts", 0) + 1}

    def check(state: State) -> Command:
        problems = check_fn(state["draft"], state)          # code: hard rules
        if not problems:
            problems = llm_critic(stage, state["draft"], state)  # model: judgement
        if problems and state["attempts"] < MAX_ATTEMPTS:
            print(f"[{stage}] check found {len(problems)} problem(s), regenerating")
            return Command(update={"feedback": problems}, goto=f"{stage}_generate")
        return Command(update={"issues": problems}, goto=f"{stage}_review")

    def review(state: State) -> Command:
        answer = interrupt({"stage": stage, "output": state["draft"],
                            "unresolved_issues": state.get("issues", [])})
        if str(answer).strip().lower() != "ok":
            return Command(update={"feedback": [f"User correction: {answer}"],
                                   "attempts": 0}, goto=f"{stage}_generate")
        nxt = next_stage(state, stage)
        update = {"outputs": {**state["outputs"], stage: state["draft"]},
                  "draft": {}, "feedback": [], "issues": [], "attempts": 0}
        return Command(update=update, goto=END if nxt == END else f"{nxt}_generate")

    return generate, check, review


def build_graph():
    g = StateGraph(State)
    g.add_node("router", router)
    for stage in STAGES:
        generate, check, review = make_nodes(stage)
        g.add_node(f"{stage}_generate", generate)
        g.add_node(f"{stage}_check", check,
                   destinations=(f"{stage}_generate", f"{stage}_review"))
        g.add_node(f"{stage}_review", review,
                   destinations=tuple(f"{s}_generate" for s in STAGES) + (END,))
        g.add_edge(f"{stage}_generate", f"{stage}_check")
    g.add_edge(START, "router")
    g.add_edge("router", "requirements_generate")
    return g.compile(checkpointer=InMemorySaver())


# ----------------------------------------------------------------- terminal demo
def run(request: str, thread: str = "demo") -> None:
    graph = build_graph()
    config = {"configurable": {"thread_id": thread}}
    result = graph.invoke({"request": request}, config)
    while "__interrupt__" in result:
        payload = result["__interrupt__"][0].value
        print(f"\n--- Review: {payload['stage']} ---")
        print(json.dumps(payload["output"], indent=2))
        for issue in payload["unresolved_issues"]:
            print(f"  ! unresolved: {issue}")
        answer = input("Type 'ok' to approve, or describe a correction:\n> ")
        result = graph.invoke(Command(resume=answer), config)
    print("\nDone. Confirmed stages:", list(result["outputs"]))


if __name__ == "__main__":
    run(input("What do you need help with?\n> "))
