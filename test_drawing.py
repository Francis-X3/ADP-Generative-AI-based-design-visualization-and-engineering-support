"""Self-check for the code-drawn SVG guides. Run: python test_drawing.py"""
import xml.etree.ElementTree as ET

from core.drawing import parts_board, size_box

shelf = {"root": "wall shelf", "nodes": [
    {"id": "board", "name": "wood board 600 x 200 x 18 mm", "count": 1, "make_buy": "buy", "kind": "wood board"},
    {"id": "bracket", "name": "shelf bracket <printed>", "count": 2, "make_buy": "make", "kind": ""},
    {"id": "screw", "name": "wood screw 4 x 40", "count": 4, "make_buy": "buy", "kind": "screw"}]}
svg = parts_board(shelf)
ET.fromstring(svg)                                             # valid XML: names are escaped ('<printed>')
assert "1 x wood board 600 x 200 x 18 mm" in svg and "4 x wood screw 4 x 40" in svg
assert 'width="360"' in svg                                    # the longest part is drawn 360 px wide
assert "size: in the spec" in svg and "<circle" in svg         # bracket has no size; the screw is a fastener
print("ok: parts board: sizes from the names, counts, fasteners, escaped text")

spec = {"part_type": {"value": "wall bracket"}, "size_limit": {"value": [250, 100, 20]},
        "key_dimensions": {"value": [{"name": "arm length", "value": 200, "tolerance": "±0.5"}]}}
svg = size_box(spec)
ET.fromstring(svg)
assert "250 mm" in svg and "100 mm" in svg and "height 20 mm" in svg and "arm length: 200 mm ±0.5" in svg
assert size_box({"size_limit": {"value": None}}) is None      # nothing drawn before the size is known
print("ok: size box: dimension lines from size_limit, key dimensions listed, none without a size")

# System check 2026-12-14: every catalog hardware kind (insert, nut, standoff) is drawn as a fastener circle.
svg = parts_board({"nodes": [{"id": "i", "name": "M3 x 5 heat-set insert", "count": 8, "make_buy": "buy", "kind": "insert"}]})
assert "<circle" in svg and "<rect x=\"10\"" not in svg
print("ok: inserts and nuts are fasteners in the drawing")

# 2026-12-16: the drawing sheet, front / from the left / from above, first-angle, with the outer sizes.
from core.drawing import sheet
bracket = {"blocks": [{"name": "wall plate", "kind": "box", "size": [8, 20, 100], "at": [0, 0, 0]},
                      {"name": "arm", "kind": "box", "size": [150, 20, 8], "at": [0, 0, 92]},
                      {"name": "rib", "kind": "wedge", "size": [60, 60, 4], "at": [8, 8, 92], "legs": "+x,-z"},
                      {"name": "hub", "kind": "cylinder", "size": [10, 20, 4], "at": [100, 0, 50], "axis": "y"}]}
svg = sheet(bracket, "wall shelf bracket")
assert all(t in svg for t in (">front<", ">from the left<", ">from above<", ">150<", ">100<", ">20<", "first-angle"))
assert svg.count("<circle") == 2                     # the hub seen end-on from the front: ring = 2 circles
assert svg.count("<polygon") >= 9                    # every block in every view
print("ok: drawing sheet with three views and the outer sizes")
