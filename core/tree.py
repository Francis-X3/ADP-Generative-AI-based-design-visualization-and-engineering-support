"""The BOM tree (decided 2026-12-10): L0 the configuration -> L1 components -> L2 subcomponents.

Each box: name + count, make or buy, and a material CLASS (the exact material is the process
specialist's job later). The specialist builds the tree; code checks the hard rules below; Gemma audits.
Path 1: the whole drone. Path 2: only the user's part and its pieces; the drone's other components are
shown greyed, straight from data/configurations.csv (no model call needed for them).
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core import data

# Classes only: PLA vs PETG, or EN AW-2007 vs another alloy, is decided per process later.
MATERIAL_CLASSES = ("plastic", "aluminium", "steel", "composite")


class _Form(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class Node(_Form):
    id: str = Field(description="short unique id, e.g. 'arm', 'arm_insert'")
    name: str = Field(description="what it is; bought parts with their size class, e.g. '2207 motor', "
                                  "'4S 1500 mAh LiPo', 'M3 x 8 screw'")
    count: int = Field(ge=1, description="how many in the whole drone")
    level: Literal[1, 2] = Field(description="1 = component of the drone, 2 = piece of a level-1 component")
    parent: str = Field(description="level 2: the id of its level-1 box; level 1: empty")
    make_buy: Literal["make", "buy"] = Field(description="'make' = made in the lab, 'buy' = bought ready")
    material_class: str = Field(description=f"make: one of {', '.join(MATERIAL_CLASSES)}; buy: empty")
    kind: str = Field(description="buy: one kind from the bought-parts list; make: empty")


class Tree(_Form):
    nodes: list[Node] = Field(description="every box below the configuration, level 1 and level 2")
    reason: str = Field(description="one line: what the tree is based on, or what changed and why")


FORM = Tree.model_json_schema(mode="serialization")


def parse(text: str) -> tuple[Tree | None, list[str]]:
    try:
        return Tree.model_validate_json(text), []
    except ValidationError as error:
        return None, [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()]


def kinds() -> str:
    return ", ".join(sorted(data.bought_kinds()))


def check(tree: Tree, path: str) -> list[str]:
    """Hard rules, checked by code. path 'part' = only the user's part and its pieces."""
    errors, ids = [], [n.id for n in tree.nodes]
    level1 = {n.id for n in tree.nodes if n.level == 1}
    if dupes := {i for i in ids if ids.count(i) > 1}:
        errors.append(f"ids must be unique, repeated: {', '.join(sorted(dupes))}")
    for n in tree.nodes:
        if n.level == 1 and n.parent:
            errors.append(f"{n.id}: a level-1 box has no parent (leave it empty)")
        if n.level == 2 and n.parent not in level1:
            errors.append(f"{n.id}: parent {n.parent!r} is not a level-1 box")
        if n.make_buy == "make" and n.material_class not in MATERIAL_CLASSES:
            errors.append(f"{n.id}: a 'make' box needs material_class, one of {', '.join(MATERIAL_CLASSES)}")
        if n.make_buy == "buy" and n.kind not in data.bought_kinds():
            errors.append(f"{n.id}: kind {n.kind!r} is not in the bought-parts list: {kinds()}")
    if not any(n.make_buy == "make" for n in tree.nodes):
        errors.append("at least one box must be 'make': that is what the lab builds")
    if path == "part" and (len(level1) != 1 or next(n for n in tree.nodes if n.id in level1).make_buy != "make"):
        errors.append("this user makes ONE part: give exactly one level-1 box (the part, 'make') and its "
                      "level-2 pieces")
    return errors


def neighbours(nodes: list[dict], node_id: str) -> dict:
    """What surrounds a box: for the hand-over to the spec (holds, connects to)."""
    me = next(n for n in nodes if n["id"] == node_id)
    return {"part": me,
            "children": [n for n in nodes if n["parent"] == node_id],
            "parent": next((n for n in nodes if n["id"] == me["parent"]), None),
            "siblings": [n for n in nodes if n["parent"] == me["parent"] and n["id"] != node_id]}

