"""The BOM tree (decided 2026-12-10): L0 the object -> L1 components -> L2 subcomponents.

Each box: name + count, make or buy, and a material CLASS (the exact material is the process
specialist's job later). The specialist builds the tree; code checks the hard rules below; Gemma audits.
Assembly: the whole object. One part: no tree; code writes a single box (core/agents.py).
"""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core import data

# Classes only: PLA vs PETG, or EN AW-2007 vs another alloy, is decided per process later.
MATERIAL_CLASSES = ("plastic", "aluminium", "steel", "composite")   # the lab (FlowFactory) can't make wood: it is bought
# A box that IS wood: its material, or a name starting with it. "bracket for the wood board" is not (real case).
WOOD = re.compile(r"\s*(wood|wooden|plywood|mdf|timber)\b", re.I)


class _Form(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class Node(_Form):
    id: str = Field(description="short unique id, e.g. 'bracket', 'bracket_insert'")
    name: str = Field(max_length=80, description="what it is; bought parts with their size class, e.g. '2207 motor', "
                                  "'4S 1500 mAh LiPo', 'M3 x 8 screw'")
    count: int = Field(ge=1, description="how many in the whole object")
    level: Literal[1, 2] = Field(description="1 = component of the object, 2 = piece of a level-1 component")
    parent: str = Field(description="level 2: the id of its level-1 box; level 1: empty")
    make_buy: Literal["make", "buy"] = Field(description="'make' = made in the lab, 'buy' = bought ready")
    material_class: str = Field(description=f"make: one of {', '.join(MATERIAL_CLASSES)}; buy: empty")
    kind: str = Field(description="buy: one kind from the bought-parts list; make: empty")


class Tree(_Form):
    nodes: list[Node] = Field(description="every box below the configuration, level 1 and level 2")
    reason: str = Field(max_length=500, description="what the tree is based on, or what changed and why, and how the "
                                    "fastener counts add up (e.g. '2 brackets x 2 wall screws = 4'). Always the "
                                    "counts, never only what you fixed")


FORM = Tree.model_json_schema(mode="serialization")


def kinds() -> str:
    return ", ".join(sorted(data.bought_kinds()))


def repair(tree: Tree) -> tuple[Tree, list[str]]:
    """Code fixes parent slips itself (logs 2026-12-16: about 30 rejections, the main cause of a 2.5 min tree):
    a level-1 box under a level-1 box is level 2; a level-1 box with any other parent loses it; a level-2 box
    under a level-2 box moves up to that box's level-1 parent (a motor under the motor mount under the arm)."""
    nodes, notes = [n.model_copy() for n in tree.nodes], []
    by_id = {n.id: n for n in nodes}
    for n in nodes:
        if n.level == 1 and n.parent:
            if by_id.get(n.parent) and by_id[n.parent].level == 1:
                n.level = 2
                notes.append(f"{n.id}: under {n.parent}, so level 2")
            else:
                n.parent = ""
                notes.append(f"{n.id}: level 1, parent cleared")
    for n in nodes:
        up = by_id.get(n.parent)
        if n.level == 2 and up and up.level == 2 and by_id.get(up.parent) and by_id[up.parent].level == 1:
            notes.append(f"{n.id}: parent {n.parent} is level 2, moved to {up.parent}")
            n.parent = up.parent
    return tree.model_copy(update={"nodes": nodes}), notes


def check(tree: Tree, root: str = "") -> list[str]:
    """Hard rules, checked by code. Assemblies only: one part gets a single box written by code."""
    errors, ids = [], [n.id for n in tree.nodes]
    level1 = {n.id for n in tree.nodes if n.level == 1}
    if dupes := {i for i in ids if ids.count(i) > 1}:
        errors.append(f"ids must be unique, repeated: {', '.join(sorted(dupes))}")
    for n in tree.nodes:
        if n.level == 1 and n.parent:
            errors.append(f"{n.id}: a level-1 box has no parent (leave it empty)")
        if n.level == 2 and n.parent not in level1:
            errors.append(f"{n.id}: parent {n.parent!r} is not a level-1 box")
        if root and n.name.strip().lower() == root.strip().lower():
            # Real run 2026-12-14, twice: "wall shelf" as a level-1 box under the root "wall shelf".
            errors.append(f"{n.id}: {n.name!r} is the whole object, already level 0: remove this box and list "
                          "only its components")
            continue
        if n.make_buy == "make" and (WOOD.match(n.material_class) or WOOD.match(n.name)):
            errors.append(f"{n.id}: wood can't be made in the lab: make it 'buy', kind 'wood board', size in the name")
        elif n.make_buy == "make" and n.material_class not in MATERIAL_CLASSES:
            errors.append(f"{n.id}: a 'make' box needs material_class, one of {', '.join(MATERIAL_CLASSES)}")
        if n.make_buy == "buy" and n.kind not in data.bought_kinds():
            errors.append(f"{n.id}: kind {n.kind!r} is not in the bought-parts list: {kinds()}")
    if not any(n.make_buy == "make" for n in tree.nodes):
        errors.append("at least one box must be 'make': that is what the lab builds")
    return errors


def neighbours(nodes: list[dict], node_id: str) -> dict:
    """What surrounds a box: for the hand-over to the spec (holds, connects to)."""
    me = next(n for n in nodes if n["id"] == node_id)
    return {"part": me,
            "children": [n for n in nodes if n["parent"] == node_id],
            "parent": next((n for n in nodes if n["id"] == me["parent"]), None),
            "siblings": [n for n in nodes if n["parent"] == me["parent"] and n["id"] != node_id]}
