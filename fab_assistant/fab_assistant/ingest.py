"""
Drawing ingestion prototype.

Flow:
  DXF        -> ezdxf (exact values, no AI)
  PDF        -> Docling text layer + page render -> Granite Vision -> JSON
  PNG/JPG    -> Granite Vision -> JSON
  JSON       -> validated with pydantic -> user confirms -> Qwen3.8-27B

Both models are called through an OpenAI-compatible endpoint
(vLLM, llama.cpp server, LM Studio and Ollama all provide one).
Verify the exact model IDs on Hugging Face before serving them.
"""

import base64
import io
import json
import sys
from pathlib import Path
from typing import Optional

from openai import OpenAI
from pydantic import BaseModel, ValidationError

VISION_URL = "http://localhost:8001/v1"
VISION_MODEL = "ibm-granite/granite-vision-4.1-4b"   # verify ID
REASON_URL = "http://localhost:8000/v1"
REASON_MODEL = "Qwen/Qwen3.8-27B"                    # verify ID


# ---------- Target schema: what every drawing must be reduced to ----------
class Dimension(BaseModel):
    value_mm: Optional[float]
    tolerance: Optional[str] = None      # e.g. "+0.1/-0.0", "H7"
    feature: Optional[str] = None        # e.g. "bore", "overall length"
    source_text: str                     # raw text as read from drawing


class DrawingInfo(BaseModel):
    part_name: Optional[str] = None
    material: Optional[str] = None
    units: str = "mm"
    scale: Optional[str] = None
    dimensions: list[Dimension] = []
    notes: list[str] = []
    unreadable: list[str] = []           # anything the extractor was unsure about
    extraction_method: str


# ---------- DXF: deterministic, preferred whenever available ----------
def from_dxf(path: Path) -> DrawingInfo:
    import ezdxf
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    dims, notes = [], []
    for d in msp.query("DIMENSION"):
        try:
            val = float(d.get_measurement())
        except Exception:
            val = None
        dims.append(Dimension(value_mm=val, source_text=d.dxf.get("text", "<>")))
    for t in msp.query("TEXT"):
        notes.append(t.dxf.text)
    for t in msp.query("MTEXT"):
        notes.append(t.plain_text())
    return DrawingInfo(dimensions=dims, notes=notes, extraction_method="ezdxf")


# ---------- PDF / image: vision model, constrained to the schema ----------
def render_pdf_page(path: Path, page: int = 0, scale: float = 3.0):
    import pypdfium2 as pdfium
    return pdfium.PdfDocument(str(path))[page].render(scale=scale).to_pil()


def pdf_text_layer(path: Path) -> str:
    """CAD-exported PDFs often contain real text; Docling recovers it."""
    from docling.document_converter import DocumentConverter
    return DocumentConverter().convert(str(path)).document.export_to_markdown()


def image_to_b64(img) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


VISION_PROMPT = """You are reading a mechanical engineering drawing.
Return ONLY a JSON object matching this schema, no prose, no markdown:
{schema}
Rules:
- Copy every dimension exactly as printed into source_text.
- Fill value_mm only if you can read the number unambiguously.
- Put anything you cannot read with certainty into "unreadable".
- Do not invent values. Leave fields null when absent.
Text layer extracted from the file (may be empty or partial):
{text_layer}"""


def from_image(img, text_layer: str = "", method: str = "vision") -> DrawingInfo:
    client = OpenAI(base_url=VISION_URL, api_key="none")
    schema = json.dumps(DrawingInfo.model_json_schema(), indent=1)
    resp = client.chat.completions.create(
        model=VISION_MODEL,
        temperature=0,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{image_to_b64(img)}"}},
                {"type": "text",
                 "text": VISION_PROMPT.format(schema=schema, text_layer=text_layer[:4000])},
            ],
        }],
    )
    raw = resp.choices[0].message.content.strip().strip("`").removeprefix("json").strip()
    data = json.loads(raw)
    data["extraction_method"] = method
    return DrawingInfo.model_validate(data)


def ingest(path: Path) -> DrawingInfo:
    ext = path.suffix.lower()
    if ext == ".dxf":
        return from_dxf(path)
    if ext == ".pdf":
        return from_image(render_pdf_page(path), pdf_text_layer(path), "docling+vision")
    if ext in {".png", ".jpg", ".jpeg"}:
        from PIL import Image
        return from_image(Image.open(path).convert("RGB"))
    raise ValueError(f"Unsupported file type: {ext}")


# ---------- Hand-off to the reasoning model ----------
def plan_with_qwen(info: DrawingInfo, printer_profile: dict) -> str:
    client = OpenAI(base_url=REASON_URL, api_key="none")
    resp = client.chat.completions.create(
        model=REASON_MODEL,
        messages=[
            {"role": "system", "content":
             "You plan FDM fabrication. Use only the printer profile and the "
             "confirmed drawing data. If data is missing, ask for it."},
            {"role": "user", "content":
             f"Printer profile:\n{json.dumps(printer_profile, indent=1)}\n\n"
             f"Drawing data (confirmed by user):\n{info.model_dump_json(indent=1)}"},
        ],
    )
    return resp.choices[0].message.content


if __name__ == "__main__":
    try:
        info = ingest(Path(sys.argv[1]))
    except (ValidationError, json.JSONDecodeError) as e:
        sys.exit(f"Extraction did not match schema: {e}")
    print(info.model_dump_json(indent=2))
    # Next step in the real app: show this to the user for confirmation
    # before calling plan_with_qwen().
