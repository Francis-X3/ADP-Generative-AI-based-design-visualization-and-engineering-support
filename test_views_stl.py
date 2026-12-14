"""Self-check: the app's STL reader (no plotly needed). Run: python test_views_stl.py"""
import struct
import tempfile
from pathlib import Path

from views import read_stl

# Two triangles sharing an edge (a square), written as CadQuery writes binary STL.
tris = [((0, 0, 0), (1, 0, 0), (1, 1, 0)), ((0, 0, 0), (1, 1, 0), (0, 1, 0))]
raw = b"\0" * 80 + struct.pack("<I", 2) + b"".join(
    struct.pack("<3f", 0, 0, 1) + b"".join(struct.pack("<3f", *c) for c in t) + b"\0\0" for t in tris)
path = Path(tempfile.mkdtemp()) / "square.stl"
path.write_bytes(raw)
points, faces = read_stl(path)
assert len(points) == 4 and faces.shape == (2, 3)                  # shared corners are counted once
assert [tuple(points[i]) for i in faces[0]] == [(0, 0, 0), (1, 0, 0), (1, 1, 0)]
print("ok: the STL reader gives corners and triangles for the 3D view")
