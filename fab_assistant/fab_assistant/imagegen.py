"""
Optional illustrations, two kinds:

  create_svg()           Qwen writes an SVG schematic. Fast, no extra model, no extra
                         GPU memory, editable; flat style, simple shapes only.
  create_illustration()  Stable Diffusion XL picture (PNG). Realistic look, but
                         details are invented; needs extra packages and GPU memory.

Stable Diffusion XL notes:

Illustrations show the general look of a product. They are NOT to scale and not
technically accurate (tooth counts, hole positions, proportions are invented by
the image model). Use them for communication only.

Install once (about 3 GB of packages; the model downloads ~7 GB on first use):
    pip install -r requirements-image.txt

GPU memory: Qwen + Gemma already use most of the card, so this module asks Ollama
to unload them first, runs SDXL, then frees the memory again. The next model call
reloads Qwen/Gemma automatically (takes a few seconds).
"""

import gc
import json
from datetime import datetime
from pathlib import Path

import ollama

MODEL_ID = "stabilityai/stable-diffusion-xl-base-1.0"
HF_CACHE = "/workspace/hf_cache"          # keep the download on the persistent volume

PROMPT_INSTRUCTIONS = """Write one prompt for an image generator that shows the product
described below as a clean product illustration: studio lighting, plain white
background, three-quarter view, realistic materials matching the stated material.
Describe shape, parts and colour only. No text, labels, dimensions or people.
Maximum 60 words. Reply with the prompt only."""

NEGATIVE = "text, labels, watermark, people, hands, blurry, distorted, cluttered background"


def write_prompt(generator: str, description: str) -> str:
    r = ollama.chat(model=generator, think=False, options={"temperature": 0.4},
                    messages=[{"role": "system", "content": PROMPT_INSTRUCTIONS},
                              {"role": "user", "content": description}])
    return r["message"]["content"].strip().strip('"')


def unload_ollama_models() -> None:
    """Ask Ollama to release GPU memory (models reload on their next use)."""
    try:
        for m in ollama.ps().models:
            ollama.generate(model=m.model, prompt="", keep_alive=0)
    except Exception as e:      # an unload failure should not stop the illustration
        print(f"(could not unload Ollama models: {e})")


def render(prompt: str, out_dir: Path, steps: int = 30) -> Path:
    import torch
    from diffusers import StableDiffusionXLPipeline

    pipe = StableDiffusionXLPipeline.from_pretrained(
        MODEL_ID, torch_dtype=torch.float16, variant="fp16",
        use_safetensors=True, cache_dir=HF_CACHE).to("cuda")
    try:
        image = pipe(prompt=prompt, negative_prompt=NEGATIVE,
                     num_inference_steps=steps, width=1024, height=1024).images[0]
    finally:
        del pipe
        gc.collect()
        torch.cuda.empty_cache()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"illustration_{datetime.now().strftime('%H%M%S')}.png"
    image.save(path)
    (path.with_suffix(".txt")).write_text(prompt)
    return path


def create_illustration(generator: str, request: str, outputs: dict, out_dir: Path) -> Path:
    """Prompt from the session's request and approved outputs, then render."""
    description = "Request: " + request
    if outputs.get("requirements"):
        description += "\nRequirements: " + json.dumps(outputs["requirements"])
    if outputs.get("bom"):
        description += "\nParts: " + json.dumps([p["name"] for p in outputs["bom"]["parts"]])
    prompt = write_prompt(generator, description)
    print(f"[illustration] prompt: {prompt}")
    unload_ollama_models()
    return render(prompt, out_dir)


# ------------------------------------------------------------------ SVG schematic
import re
import xml.etree.ElementTree as ET

SVG_PROMPT = """Draw the product below as a clean SVG schematic for a fabrication report.
- Output ONLY the SVG element: <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600">...</svg>
- Use rect, circle, ellipse, line, polyline, polygon, path, text, g only.
- Show the main parts and how they fit together (an exploded or side view is fine),
  with short text labels for each part.
- If VERIFIED DATA contains sizes (diameters, tooth counts, lengths), keep the drawn
  proportions consistent with them. Do not write numbers that are not in the data.
- White background, dark grey outlines, at most three fill colours. No scripts."""

ALLOWED_TAGS = {"svg", "g", "rect", "circle", "ellipse", "line", "polyline", "polygon",
                "path", "text", "tspan", "title", "desc", "defs", "marker", "lineargradient",
                "stop"}


def _local(tag: str) -> str:
    return tag.split("}")[-1].lower()


def sanitize_svg(text: str) -> str:
    """Extract the <svg> element, check it parses, and drop anything executable."""
    m = re.search(r"<svg[\s\S]*?</svg>", text)
    if not m:
        raise ValueError("no <svg> element in the answer")
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    root = ET.fromstring(m.group(0))          # raises ParseError if malformed
    for parent in list(root.iter()):
        for child in list(parent):
            if _local(child.tag) not in ALLOWED_TAGS:
                parent.remove(child)
    for el in root.iter():
        for attr in list(el.attrib):
            a = _local(attr)
            if a.startswith("on") or (a == "href" and not el.attrib[attr].startswith("#")):
                del el.attrib[attr]
    if not root.get("viewBox"):
        root.set("viewBox", "0 0 800 600")
    return ET.tostring(root, encoding="unicode")


def create_svg(generator: str, request: str, outputs: dict, out_dir: Path) -> Path:
    data = "Request: " + request
    for key in ("requirements", "bom", "design"):
        if outputs.get(key):
            data += f"\nVERIFIED DATA ({key}): " + json.dumps(outputs[key])
    messages = [{"role": "system", "content": SVG_PROMPT}, {"role": "user", "content": data}]
    error = None
    for _ in range(2):
        r = ollama.chat(model=generator, messages=messages, think=False,
                        options={"temperature": 0.2, "num_ctx": 16384})
        answer = r["message"]["content"]
        try:
            svg = sanitize_svg(answer)
            break
        except (ValueError, ET.ParseError) as e:
            error = e
            messages += [{"role": "assistant", "content": answer},
                         {"role": "user", "content": f"The SVG is invalid ({e}). "
                                                     "Return one complete, valid SVG."}]
    else:
        raise RuntimeError(f"Could not produce a valid SVG: {error}")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"schematic_{datetime.now().strftime('%H%M%S')}.svg"
    path.write_text(svg)
    return path
