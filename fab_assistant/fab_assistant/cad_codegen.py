"""
Generate CAD Python code with Qwen for FreeCAD or Rhino/Grasshopper.

Run on the Pod with the venv active:
    python cad_codegen.py

1. Choose the target (freecad / grasshopper).
2. Describe the part.
3. The code is printed and saved under /workspace/cad_out/.
4. Paste it into the CAD software. If it fails, paste the error message
   back here and the model fixes the code. Type 'done' to finish.
"""

import re
from datetime import datetime
from pathlib import Path

import ollama

MODEL = "qwen3.8:27b"
OUT_DIR = Path("/workspace/cad_out")

PROMPTS = {
    "freecad": """You write Python scripts for FreeCAD 1.x, run in its Python console.
Rules:
- Start with: import FreeCAD as App, Part
- Create a new document: doc = App.newDocument("Part")
- Build solids with the Part module (Part.makeBox, Part.makeCylinder,
  Part.makePolygon, Part.Face, extrude, fuse, cut). Do not use addons or workbenches
  that are not installed by default.
- Units are millimetres. Put every dimension in a named variable at the top.
- End with Part.show(shape) and doc.recompute().
- Return one complete script in a single ```python block, then a short list of
  assumptions you made.""",

    "grasshopper": """You write Python 3 code for the Script component in Grasshopper (Rhino 8).
Rules:
- Use only Rhino.Geometry (import Rhino.Geometry as rg). No rhinoscriptsyntax,
  no document changes; Grasshopper shows what the component outputs.
- The component has no inputs. Assign the final geometry (a Brep, or a list of
  Breps) to the output variable a.
- Units are millimetres. Put every dimension in a named variable at the top.
- Use a tolerance of 0.01 for Boolean operations and check results for None.
- Return one complete script in a single ```python block, then a short list of
  assumptions you made.""",
}


def extract_code(text: str) -> str:
    match = re.search(r"```python\s*\n(.*?)```", text, re.DOTALL)
    return match.group(1).strip() if match else text.strip()


def ask(messages: list[dict]) -> str:
    response = ollama.chat(
        model=MODEL,
        messages=messages,
        think=True,   # reasoning helps with geometry; only the answer is shown
        options={"temperature": 0.2, "num_ctx": 16384},
    )
    return response["message"]["content"]


def main() -> None:
    target = ""
    while target not in PROMPTS:
        target = input("Target (freecad / grasshopper): ").strip().lower()
    description = input("Describe the part:\n> ")

    messages = [
        {"role": "system", "content": PROMPTS[target]},
        {"role": "user", "content": description},
    ]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    version = 1

    while True:
        print("\nGenerating... (this can take a minute)")
        answer = ask(messages)
        messages.append({"role": "assistant", "content": answer})

        code = extract_code(answer)
        stamp = datetime.now().strftime("%H%M%S")
        path = OUT_DIR / f"{target}_{stamp}_v{version}.py"
        path.write_text(code)

        print("\n" + answer)
        print(f"\nSaved code to {path}")

        feedback = input("\nPaste an error message or a change request "
                         "(or type 'done'):\n> ").strip()
        if feedback.lower() == "done":
            return
        messages.append({"role": "user", "content":
                         "The script gave this result or needs this change. "
                         f"Return the full corrected script.\n\n{feedback}"})
        version += 1


if __name__ == "__main__":
    main()
