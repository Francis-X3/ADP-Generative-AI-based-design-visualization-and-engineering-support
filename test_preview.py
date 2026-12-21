"""Self-check for the how-it's-made pictures (core/preview.py). Run: python test_preview.py"""
import tempfile
from pathlib import Path

from PIL import Image

from core import cad, data, preview

spec = {"interfaces": {"value": [
            {"name": "wall side", "touches": "wall", "kind": "screw holes", "role": "fixed", "count": 2,
             "spacing": 60, "screw": "wood screw 4 x 30"},
            {"name": "board side", "touches": "wood board", "kind": "contact face", "role": "load"}]},
        "size_limit": {"value": [200, 40, 150]}, "design_load": {"value": 14.7}}
bom = lambda m, mat: {"chosen_method": m, "comparison": [{"method": m, "material": mat,
                                                           "values": data.properties(mat, m)}]}
part = {"blocks": [{"name": "wall plate", "kind": "box", "size": [8, 20, 100], "at": [0, 0, 0]},
                   {"name": "arm", "kind": "box", "size": [150, 20, 8], "at": [0, 0, 92]},
                   {"name": "rib", "kind": "wedge", "size": [60, 60, 4], "at": [8, 16, 92], "legs": "+x,-z"}],
        "places": [{"interface": "wall side", "block": "wall plate", "face": "-x"},
                   {"interface": "board side", "block": "arm", "face": "+z"}],
        "load_path": ["arm", "wall plate"], "reason": "an L"}

# Every method tells its story from the code's own steps: numbered, with the reasons, one picture size.
for method, material, steps in (("3D printing", "PETG", 3), ("milling", "EN AW-2007", 3),
                                ("laser cutting", "Structural Steel", 4)):
    record = cad.design(spec, bom(method, material), part)
    shots = preview.frames(record)
    assert shots and all(img.size == (preview.W, preview.AREA + preview.CAP) for img, _ in shots), method
    captions = " ".join(text for text, _ in preview.STORIES[method](record))
    assert all(step[:20] in captions for step in record["approach"]["steps"]), method     # every code step shown
    assert len(preview.STORIES[method](record)) == steps, method
    path = Path(tempfile.mkdtemp()) / "how.gif"
    assert preview.gif(record, path) == str(path)
    with Image.open(path) as gif:
        assert gif.n_frames == len(shots), method

# The printing layers are one step with growing height, not one step per layer.
story = preview.STORIES["3D printing"](cad.design(spec, bom("3D printing", "PETG"), part))
assert len(story[1][1]) == 4 and "20 of 20 mm" in story[1][1][-1][1]

# Nothing to show (no model yet, or a method without a story): no pictures, no crash.
assert preview.frames({}) == [] and preview.gif({"process": "casting"}, "x.gif") is None
print("ok: each method's steps as numbered pictures with reasons, saved as a GIF")
