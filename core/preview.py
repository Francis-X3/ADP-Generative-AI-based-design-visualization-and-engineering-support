"""How the part is made, as a short step-by-step picture story (2026-12-16, user: "a video as simple graphics
where next steps show what is happening"). Code, not a model: it draws the AI's building blocks and the steps
approach.py wrote, so the pictures can't show anything the checks didn't see.

Flat 2D views (clearest for 'what happens now'): printing from the side with the print axis up, milling and
the assembled laser part from the front, laser plates laid out flat on the sheet. Each step is one or more
frames with the caption 'Step i of n: what. Why: reason.' (plus what a frame adds) drawn underneath; frames() feeds the app's
Back/Next player, gif() writes the same frames as an animation beside the CAD files.
shortcut: holes aren't drawn yet (the outline is enough to follow the steps); add them from features.py if users ask.
"""
import textwrap
from math import cos, pi, sin

from PIL import Image, ImageDraw, ImageFont

from core import blocks

W, AREA, CAP = 720, 380, 100          # picture width, drawing height, caption strip height (px)
BLUE, DARK, GHOST, GREY, RED = "#60a5fa", "#1e3a8a", "#cbd5e1", "#9ca3af", "#dc2626"


def _font():
    try:
        return ImageFont.load_default(size=15)
    except TypeError:                  # Pillow before 10.1 has one fixed size
        return ImageFont.load_default()


def _blank() -> Image.Image:
    return Image.new("RGBA", (W, AREA), (0, 0, 0, 0))


def _mapper(b: tuple, margin: int = 30, frame: tuple = (0, 0, W, AREA)):
    """mm -> pixels, the whole box b fitted in the frame (left, top, width, height in px), y pointing up.
    Returns (to, px per mm)."""
    x0, y0, x1, y1 = b
    left, top, w, h = frame
    s = min((w - 2 * margin) / ((x1 - x0) or 1), (h - 2 * margin) / ((y1 - y0) or 1))
    ox, oy = left + (w - s * (x1 - x0)) / 2, top + (h + s * (y1 - y0)) / 2
    return (lambda x, y: (ox + s * (x - x0), oy - s * (y - y0))), s


def _draw(img, shapes, to, s, fill=None, line=DARK, width=2) -> Image.Image:
    d = ImageDraw.Draw(img)
    for sh in shapes:
        if sh[0] == "poly":
            d.polygon([to(*p) for p in sh[1]], fill=fill, outline=line, width=width)
        else:
            (px, py), r, ri = to(*sh[1]), sh[2] * s, sh[3] * s
            d.ellipse([px - r, py - r, px + r, py + r], fill=fill, outline=line, width=width)
            if ri:
                d.ellipse([px - ri, py - ri, px + ri, py + ri], fill="white", outline=line, width=width)
    return img


def _rect(img, to, x0, y0, x1, y1, fill, line=None) -> Image.Image:
    (a, b), (c, d) = to(x0, y1), to(x1, y0)
    ImageDraw.Draw(img).rectangle([a, b, c, d], fill=fill, outline=line)
    return img


def _stack(*layers: Image.Image) -> Image.Image:
    out = Image.new("RGBA", (W, AREA), "white")
    for layer in layers:
        out.alpha_composite(layer)
    return out


def _why(why: list[str], i: int) -> str:
    return f" Why: {why[i]}." if -len(why) <= i < len(why) else ""


def _print(record: dict) -> list[tuple[str, list]]:
    how, part = record["approach"], record["part"]
    up = "xyz".index(how.get("up", "z"))
    side = next(a for a in range(3) if a != up)
    shapes = blocks.outline(part, side, up)
    x0, y0, x1, y1 = blocks.extent(shapes)
    to, s = _mapper((x0 - 15, y0 - 6, x1 + 15, y1 + 20))
    bed = _rect(_blank(), to, x0 - 15, y0 - 4, x1 + 15, y0, "#374151")
    ghost, solid = _draw(_blank(), shapes, to, s, line=GHOST), _draw(_blank(), shapes, to, s, fill=BLUE)
    # A part printed lying down shows only a flat bar from the side: a small view from above shows what each
    # layer looks like (what the nozzle draws).
    above = blocks.outline(part, side, 3 - side - up)
    box = (W - 200, 8, 192, 120)
    to2, s2 = _mapper(blocks.extent(above), 10, (box[0], box[1] + 20, box[2], box[3] - 20))   # under its label
    inset = _blank()
    ImageDraw.Draw(inset).rectangle([box[0], box[1], box[0] + box[2], box[1] + box[3]], fill="white", outline=GHOST)
    ImageDraw.Draw(inset).text((box[0] + 6, box[1] + 3), "each layer, from above", fill=GREY, font=_font())
    layer_ghost = _draw(inset.copy(), above, to2, s2, line=GHOST)
    layer = _draw(inset.copy(), above, to2, s2, fill=BLUE)
    layers = []
    for share in (0.25, 0.5, 0.75, 1.0):
        cut = int(to(0, y0 + share * (y1 - y0))[1])
        img = _stack(bed, ghost)
        img.alpha_composite(solid, dest=(0, cut), source=(0, cut))
        img.alpha_composite(layer)
        nx, ny = to((x0 + x1) / 2, y0 + share * (y1 - y0))
        ImageDraw.Draw(img).polygon([(nx, ny - 2), (nx - 8, ny - 18), (nx + 8, ny - 18)], fill="#111827")  # nozzle
        layers.append((img, f" Now {share * (y1 - y0):g} of {y1 - y0:g} mm high."))
    done = "done, take it off the bed" + (f"; {how['steps'][1]}" if len(how["steps"]) > 1 else "")
    return [(f"{how['steps'][0]}.{_why(how['why'], 0)}", [_stack(bed, ghost, layer_ghost)]),
            (f"printing layer by layer.{_why(how['why'], 1)}", layers),
            (f"{done}.", [_stack(bed, solid)])]


def _mill(record: dict) -> list[tuple[str, list]]:
    how, part = record["approach"], record["part"]
    shapes = blocks.outline(part, 0, 2)                                         # from the front
    x0, y0, x1, y1 = blocks.extent(shapes)
    m = 3                                                                # a little extra stock all round
    sx0, sy0, sx1, sy1 = x0 - m, y0 - m, x1 + m, y1 + m
    to, s = _mapper((sx0 - 14, sy0 - 4, sx1 + 14, sy1 + 30))
    jaws = _rect(_blank(), to, sx0 - 10, sy0, sx0, sy0 + 0.6 * (sy1 - sy0), "#374151")
    _rect(jaws, to, sx1, sy0, sx1 + 10, sy0 + 0.6 * (sy1 - sy0), "#374151")
    solid = _draw(_blank(), shapes, to, s, fill=BLUE)

    def stock(alpha: int) -> Image.Image:
        img = _blank()
        _rect(img, to, sx0, sy0, sx1, sy1, (156, 163, 175, alpha), line=GREY)
        return img

    def tool(x: float) -> Image.Image:                                  # the end mill coming down from above
        return _rect(_blank(), to, x - 3, y1, x + 3, y1 + 25, "#111827")

    cutting = [_stack(stock(a), solid, jaws, tool(x)) for a, x in ((200, x0), (120, (x0 + x1) / 2), (40, x1))]
    saw = _why(how["why"], 0) if len(how["why"]) > 1 else ""
    return [(f"{how['steps'][0]} (block {sx1 - sx0:g} x {sy1 - sy0:g} mm from the front).{saw}",
             [_stack(stock(255))]),
            (f"{how['steps'][-1]}.{_why(how['why'], -1)}", cutting),
            (f"finished part: {' x '.join(f'{v:g}' for v in record['size_mm'])} mm.", [_stack(solid)])]


def _flat(b: blocks.Block) -> tuple[tuple, float]:
    """A plate as cut from the sheet, at (0, 0): its outline and its thickness (mm)."""
    if b.kind == "cylinder":
        return ("circle", (b.size[0] / 2, b.size[0] / 2), b.size[0] / 2, b.size[2] / 2), b.size[1]
    if b.kind == "wedge":
        return ("poly", [(0, 0), (b.size[0], 0), (0, b.size[1])]), b.size[2]
    a, c, t = sorted(b.size, reverse=True)
    return ("poly", [(0, 0), (a, 0), (a, c), (0, c)]), t


def _path(shape: tuple) -> list[tuple[float, float]]:
    """The beam's path around one outline, closed."""
    if shape[0] == "poly":
        return [*shape[1], shape[1][0]]
    (cx, cy), r = shape[1], shape[2]
    return [(cx + r * cos(2 * pi * k / 36), cy + r * sin(2 * pi * k / 36)) for k in range(37)]


def _laser(record: dict) -> list[tuple[str, list]]:
    how, part = record["approach"], record["part"]
    plates, x, thick = [], 0.0, set()
    for raw in part["blocks"]:                                           # laid side by side, 10 mm apart
        shape, t = _flat(blocks.Block.model_validate(raw))
        x0, _, x1, _ = blocks.extent([shape])
        move = lambda p, dx=x - x0: (p[0] + dx, p[1])
        plates.append(("poly", [move(p) for p in shape[1]]) if shape[0] == "poly"
                      else ("circle", move(shape[1]), shape[2], shape[3]))
        x, thick = x + (x1 - x0) + 10, thick | {t}
    bx0, by0, bx1, by1 = blocks.extent(plates)
    to, s = _mapper((bx0 - 10, by0 - 10, bx1 + 10, by1 + 10))
    sheet = _rect(_blank(), to, bx0 - 10, by0 - 10, bx1 + 10, by1 + 10, "#e5e7eb", line=GREY)
    paths = [_path(p) for p in plates]
    total = sum(abs(complex(*b) - complex(*a)) for p in paths for a, b in zip(p, p[1:]))

    def beam(share: float) -> Image.Image:                               # the cut so far, and the beam's dot
        img, left, tip = _blank(), share * total, None
        d = ImageDraw.Draw(img)
        for p in paths:
            for a, b in zip(p, p[1:]):
                if left <= 0:
                    break
                step = abs(complex(*b) - complex(*a))
                tip = b if left >= step else (a[0] + (b[0] - a[0]) * left / step, a[1] + (b[1] - a[1]) * left / step)
                d.line([to(*a), to(*tip)], fill=RED, width=3)
                left -= step
        if tip:
            ex, ey = to(*tip)
            d.ellipse([ex - 5, ey - 5, ex + 5, ey + 5], fill=RED)
        return img

    sheets = " and ".join(f"{t:g} mm" for t in sorted(thick))
    story = [(f"lay the {'sheets' if len(thick) > 1 else 'sheet'} on the laser bed ({sheets} thick; "
              "shown together here).", [_stack(sheet)]),
             (f"{how['steps'][0]}.{_why(how['why'], 0)}", [_stack(sheet, beam(k / 4)) for k in (1, 2, 3, 4)]),
             ("take the parts out of the sheet.", [_stack(_draw(_blank(), plates, to, s, fill=BLUE))])]
    if len(how["steps"]) > 1:                                            # several plates: put them together
        shapes = blocks.outline(part, 0, 2)
        to2, s2 = _mapper(blocks.extent(shapes))
        story.append((f"{how['steps'][1]}.{_why(how['why'], 1)}", [_stack(_draw(_blank(), shapes, to2, s2, fill=BLUE))]))
    return story


STORIES = {"3D printing": _print, "milling": _mill, "laser cutting": _laser}


def frames(record: dict) -> list[tuple[Image.Image, int]]:
    """Every frame with its caption drawn underneath, and how long it shows (ms). Empty if nothing to show."""
    if record.get("process") not in STORIES or not record.get("part") or not record.get("approach", {}).get("steps"):
        return []
    story, font, out = STORIES[record["process"]](record), _font(), []
    for i, (text, pictures) in enumerate(story, 1):
        for k, picture in enumerate(pictures):         # a picture, or (picture, what this frame adds)
            picture, detail = picture if isinstance(picture, tuple) else (picture, "")
            lines = textwrap.wrap(f"Step {i} of {len(story)}: {text}{detail}", 88)[:5]
            img = Image.new("RGB", (W, AREA + CAP), "white")
            img.paste(picture.convert("RGB"), (0, 0))
            d = ImageDraw.Draw(img)
            d.line([(0, AREA), (W, AREA)], fill=GHOST, width=1)
            for n, line in enumerate(lines):
                d.text((14, AREA + 8 + 18 * n), line, fill="#111827", font=font)
            out.append((img, 2200 if k == len(pictures) - 1 else 900))   # linger on the last frame of a step
    return out


def gif(record: dict, path) -> str | None:
    """The frames as an animated GIF (plays anywhere, no extra install). Returns the path, or None."""
    if not (shots := frames(record)):
        return None
    images = [img for img, _ in shots]
    images[0].save(path, save_all=True, append_images=images[1:], duration=[ms for _, ms in shots], loop=0)
    return str(path)
