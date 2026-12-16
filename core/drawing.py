"""Visual guides as SVG, drawn by code from the recorded design (decided 2026-12-14).
Every line and number comes from an approved or recorded value: the drawing can't show anything the data
doesn't say. Simple shapes only; real views come from the CAD model in stage 3."""
import re
from html import escape

from core import data

SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)(?:\s*x\s*(\d+(?:\.\d+)?))?")
FASTENERS = {h["kind"] for h in data.hardware().values()} | {"nut and bolt"}   # screws, nuts, inserts, plugs...
MAKE, BUY, INK = "#dbeafe", "#e5e7eb", "#374151"


def _svg(width: int, height: int, body: list[str]) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" font-family="Helvetica, Arial, sans-serif" font-size="12">'
            + '<rect width="100%" height="100%" fill="white"/>'    # readable in the app's dark theme too
            + "".join(body) + "</svg>")


def _text(x: float, y: float, text: str, **attrs: str) -> str:
    extra = "".join(f' {k.replace("_", "-")}="{v}"' for k, v in attrs.items())
    return f'<text x="{x:g}" y="{y:g}" fill="{INK}"{extra}>{escape(str(text))}</text>'


def parts_board(tree: dict) -> str:
    """All boxes of the BOM tree side by side. A size in the name ('600 x 200 x 18 mm') is drawn to scale;
    fasteners are a small circle with their count; parts without a size get a plain box marked 'size: in spec'."""
    nodes = tree.get("nodes", [])
    sized = [(n, SIZE.search(n["name"])) for n in nodes if n["kind"] not in FASTENERS]
    longest = max((float(m[1]) for _, m in sized if m), default=1)
    scale = min(1.0, 360 / longest)                         # the longest part is at most 360 px wide
    body, x, y, row_h, width = [], 10, 10, 0, 760
    for n, m in sized:
        w, h = (max(float(m[1]) * scale, 30), max(float(m[2]) * scale, 12)) if m else (110, 60)
        if x + w > width - 10:                              # next row
            x, y, row_h = 10, y + row_h + 44, 0
        fill = MAKE if n["make_buy"] == "make" else BUY
        body += [f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="4" fill="{fill}" stroke="{INK}"/>',
                 _text(x, y + h + 15, f"{n['count']} x {n['name']}", font_weight="bold"),
                 _text(x, y + h + 30, "" if m else "size: in the spec", fill_opacity="0.6")]
        x, row_h = x + max(w, 8 * len(n["name"]) + 30) + 20, max(row_h, h)
    y += row_h + 64
    fasteners = [n for n in nodes if n["kind"] in FASTENERS]
    if fasteners:
        body.append(_text(10, y, "Fasteners", font_weight="bold"))
    for i, n in enumerate(fasteners):
        cx, cy = 22 + (i % 3) * 250, y + 26 + (i // 3) * 34
        body += [f'<circle cx="{cx}" cy="{cy}" r="8" fill="{BUY}" stroke="{INK}"/>',
                 _text(cx + 16, cy + 4, f"{n['count']} x {n['name']}")]
    height = y + 30 + ((len(fasteners) + 2) // 3) * 34
    body.append(_text(10, height - 6, "blue = made in the lab, grey = bought. Sizes only where the tree names them.",
                      font_size="10", fill_opacity="0.7"))
    return _svg(width, height, body)


def _dim(x1: float, y1: float, x2: float, y2: float, label: str) -> list[str]:
    """A dimension line with end ticks and its label in the middle."""
    tick = (0, 5) if y1 == y2 else (5, 0)
    return [f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" stroke="{INK}"/>',
            *(f'<line x1="{px - tick[0]:g}" y1="{py - tick[1]:g}" x2="{px + tick[0]:g}" y2="{py + tick[1]:g}" '
              f'stroke="{INK}"/>' for px, py in ((x1, y1), (x2, y2))),
            _text((x1 + x2) / 2 + (8 if x1 == x2 else 0), (y1 + y2) / 2 - (6 if y1 == y2 else 0), label,
                  text_anchor="start" if x1 == x2 else "middle")]


def size_box(spec: dict) -> str | None:
    """The picked part's allowed size as a top view (length x width) with dimension lines, its height as a
    label, and its key dimensions listed. None until size_limit is known."""
    size = (spec.get("size_limit") or {}).get("value")
    if not size:
        return None
    length, width, height = size
    scale = min(420 / length, 220 / width)
    w, h, x, y = length * scale, width * scale, 40, 40
    name = (spec.get("part_type") or {}).get("value") or "part"
    body = [_text(x, 20, f"{name}: largest allowed size (top view)", font_weight="bold"),
            f'<rect x="{x}" y="{y}" width="{w:g}" height="{h:g}" fill="{MAKE}" stroke="{INK}" stroke-dasharray="6 4"/>',
            _text(x + w / 2, y + h / 2 + 4, f"height {height:g} mm", text_anchor="middle"),
            *_dim(x, y + h + 18, x + w, y + h + 18, f"{length:g} mm"),
            *_dim(x + w + 18, y, x + w + 18, y + h, f"{width:g} mm")]
    dims = (spec.get("key_dimensions") or {}).get("value") or []
    top = y + h + 56
    body += [_text(x, top + i * 18, f"{d['name']}: {d['value']:g} mm {d.get('tolerance', '')}".strip())
             for i, d in enumerate(dims)]
    if dims:
        body.insert(-len(dims), _text(x, top - 18, "Key dimensions", font_weight="bold"))
    return _svg(int(x + w + 110), int(top + len(dims) * 18 + 10), body)


def sheet(part: dict, title: str = "", width: int = 760) -> str:
    """The part as a technical drawing (2026-12-16, user): front, from the left and from above, ISO first-angle
    (the view from the left sits right of the front view, the view from above below it), one scale for all,
    the outer sizes dimensioned. Drawn from the AI's building blocks, so it works without CadQuery.
    shortcut: outlines only, no holes or hidden lines yet; the CadQuery views show the holes."""
    from core import blocks                       # here: drawing.py is also used before any part exists
    lo = [min(blocks.box(blocks.Block.model_validate(b))[0][a] for b in part["blocks"]) for a in range(3)]
    hi = [max(blocks.box(blocks.Block.model_validate(b))[1][a] for b in part["blocks"]) for a in range(3)]
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    sx, sy, sz = x1 - x0, y1 - y0, z1 - z0
    m, gap, top = 60, 70, 46                      # margin for dimensions, space between views, title height
    s = min((width - 2 * m - gap) / ((sx + sy) or 1), 420 / ((sz + sy) or 1))
    fl, ft = m, top + 30                          # front view: left, top (px)
    sl, tt = fl + sx * s + gap, ft + sz * s + gap  # side view left, top view top

    views = {"front": ((0, 2), lambda h, v: (fl + (h - x0) * s, ft + (z1 - v) * s)),
             "from the left": ((1, 2), lambda h, v: (sl + (y1 - h) * s, ft + (z1 - v) * s)),
             "from above": ((0, 1), lambda h, v: (fl + (h - x0) * s, tt + (y1 - v) * s))}
    body = [_text(m, 24, title or "part", font_weight="bold", font_size="15"),
            _text(width - 16, 24, "first-angle projection · sizes in mm · not to scale", text_anchor="end",
                  font_size="11")]
    for name, ((h, v), to) in views.items():
        for sh in blocks.outline(part, h, v):
            if sh[0] == "poly":
                pts = " ".join(f"{px:.1f},{py:.1f}" for px, py in (to(*p) for p in sh[1]))
                body.append(f'<polygon points="{pts}" fill="{MAKE}" stroke="{INK}" stroke-width="1.4"/>')
            else:
                (px, py), r, ri = to(*sh[1]), sh[2] * s, sh[3] * s
                body.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{r:.1f}" fill="{MAKE}" stroke="{INK}" stroke-width="1.4"/>')
                if ri:
                    body.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{ri:.1f}" fill="white" stroke="{INK}"/>')
    # Outer sizes: width above the front view, height left of it, depth under the view from the left.
    body += _dim(fl, ft - 14, fl + sx * s, ft - 14, f"{sx:g}")
    body += _dim(fl - 16, ft, fl - 16, ft + sz * s, "")
    body.append(_text(fl - 22, ft + sz * s / 2, f"{sz:g}", text_anchor="end"))
    body += _dim(sl, ft + sz * s + 16, sl + sy * s, ft + sz * s + 16, f"{sy:g}")
    body += [_text(fl, ft + sz * s + 16, "front", font_size="11", fill_opacity="0.7"),
             _text(sl, ft - 8, "from the left", font_size="11"),
             _text(fl, tt + sy * s + 18, "from above", font_size="11")]
    return _svg(width, int(tt + sy * s + 34), body)
