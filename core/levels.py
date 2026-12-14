"""User levels: the ONLY place that says how each level is talked to and asked.

The agents always build the same full spec. A level changes how questions are put, never what is
stored, so a level can change mid-session without breaking anything (decided 2026-12-05/10):
  Beginner  knows nothing: the assistant proposes every value with a plain reason; the user says yes or no.
  Maker     is asked field by field, with a suggestion and a few options to pick from.
  Engineer  gives exact technical values; no hand-holding.
"""

LEVELS = {
    "Beginner": {
        "talk": "The user is a beginner and knows nothing about engineering or manufacturing. Use plain "
                "words; explain any technical word in a few words. Keep answers short and friendly.",
        "ask": "Never ask an open question. For EVERY field still missing, in ONE message as a numbered list, "
               "PROPOSE one concrete value that is typical for this part with a one-line plain reason, then ask "
               "once 'OK, or would you like something else?' (user request 2026-12-14). Example for one item: 'Most phone holders have walls about 3 mm thick, so I suggest "
               "3 mm. OK, or would you like something else?'. Never ask the user for forces, "
               "tolerances or hole patterns: suggest them.",
    },
    "Maker": {
        "talk": "The user builds things as a hobby. Give values with units and briefly explain your choices.",
        "ask": "Ask about ALL missing fields in ONE message, as a numbered list (user request 2026-12-14). "
               "Each item: a short question, your suggestion with its reason, and 2-3 common options. Example "
               "item: 'Which material? I suggest PETG (tough, easy to "
               "print). Options: PLA, PETG, ASA.'",
    },
    "Engineer": {
        "talk": "The user is an engineer. Be concise and technical; raw values with units; explain only "
                "when asked.",
        "ask": "Ask for the exact technical value each missing field needs, in its form and unit "
               "(e.g. 'clamp bore diameter, mm, with tolerance'). No suggestions "
               "unless the user asks. You may ask for all missing fields in one short list.",
    },
}
DEFAULT = "Maker"

# How the spec's level-dependent fields are filled (decided 2026-12-10). The counts are guidance for the model,
# not refused by code (2026-12-14: not universal; a part may need only 1 dimension).
SPEC = {
    "Beginner": "load_case: the user can't judge it. Choose the cases yourself from what the part is "
                "(e.g. a bike holder: drop, vibration), status 'estimated', with a one-line plain reason. "
                "key_dimensions: propose 1-2 yourself from the interfaces and the size, 'estimated'.",
    "Maker": "load_case: suggest cases from the menu for this part, 'estimated', until the user picks. "
             "key_dimensions: 2-4 (e.g. hole spacing, tube bore, wall thickness); suggest typical values.",
    "Engineer": "load_case: the user picks from the menu; only fill what they said. key_dimensions: 2 or "
                "more exactly as the user gives them, with tolerance if given. Don't propose values.",
}


def spec_rules(level: str) -> str:
    """The part of the spec specialist's instructions that depends on the user's level."""
    return f"User level: {level if level in SPEC else DEFAULT}. {SPEC.get(level, SPEC[DEFAULT])}"


def rules(level: str) -> str:
    """The part of the orchestrator's instructions that depends on the user's level."""
    chosen = LEVELS.get(level, LEVELS[DEFAULT])
    return f"User level: {level if level in LEVELS else DEFAULT}.\n{chosen['talk']}\nHow to ask: {chosen['ask']}"
