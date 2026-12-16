"""The purpose stage (Level 0 of the BOM tree). Generalised 2026-12-13: any part or object, not only drones.

The specialist records what the user wants to make, what it is for, where it is used and what it attaches
to. Nothing is picked from a list: the object is whatever the user describes. Code checks the form with
schemas.check_fields (every field filled or marked missing, 'given' values quoted); the auditor checks that
nothing was guessed.
"""
from pydantic import BaseModel, ConfigDict, Field

from core.schemas import Text


class Purpose(BaseModel):
    # Every key required in the form Ollama gets (optional keys get skipped, see core/schemas.py).
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    object: Text = Field(description="what the user wants to make, in their own words")
    purpose: Text = Field(description="what it must do or hold")
    used_where: Text = Field(description="the environment it is used in: indoors, outdoors, rain, heat, dust, water "
                                         "(not where it sits on the object: that is attaches_to)")
    attaches_to: Text = Field(description="what it mounts on or connects to, or 'nothing' if it stands alone")


FORM = Purpose.model_json_schema(mode="serialization")


def name(config: dict) -> str:
    """The object's name for the tree root and status lines; old drone sessions fall back to their drone."""
    for key in ("object", "drone_type"):
        if value := (config.get(key) or {}).get("value"):
            return value
    return config.get("chosen") or "the object"

