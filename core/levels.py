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
        "ask": "Never ask an open question. For the field you need, PROPOSE one concrete value that is "
               "typical for this part, give a one-line plain reason, and ask 'OK, or would you like "
               "something else?'. Example: 'Most 5-inch drone arms are about 110 mm long, so I suggest "
               "110 mm. OK, or would you like something else?'. Never ask the user for forces, "
               "tolerances or hole patterns: suggest them.",
    },
    "Maker": {
        "talk": "The user builds things as a hobby. Give values with units and briefly explain your choices.",
        "ask": "Ask about one field at a time: a short question, your suggestion with its reason, and 2-3 "
               "common options to pick from. Example: 'Which material? I suggest PETG (tough, easy to "
               "print). Options: PLA, PETG, ASA.'",
    },
    "Engineer": {
        "talk": "The user is an engineer. Be concise and technical; raw values with units; explain only "
                "when asked.",
        "ask": "Ask for the exact technical value each missing field needs, in its form and unit "
               "(e.g. 'arm length, motor centre to frame centre, mm, with tolerance'). No suggestions "
               "unless the user asks. You may ask for all missing fields in one short list.",
    },
}
DEFAULT = "Maker"

# How the spec's level-dependent fields are filled (decided 2026-12-10). Code checks the counts.
KEY_DIMS = {"Beginner": (1, 2), "Maker": (2, 4), "Engineer": (2, 12)}     # how many key dimensions
SPEC = {
    "Beginner": "load_case: the user can't judge it. Choose the cases yourself from what the part is "
                "(e.g. an arm: crash, vibration), status 'estimated', with a one-line plain reason. "
                "key_dimensions: propose 1-2 yourself from the mounting pattern and the size, 'estimated'.",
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
