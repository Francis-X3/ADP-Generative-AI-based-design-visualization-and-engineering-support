"""User levels: the ONLY place that says how each level is talked to and asked.

The agents always build the same full spec. A level changes how questions are put, never what is
stored, so a level can change mid-session without breaking anything (decided 2026-12-05/10):
  Beginner  knows nothing: 2-3 options per question, each with why it matters in plain words; one recommended.
  Maker     the same 2-3 options with their trade-off (user 2026-12-16: options help them decide).
  Engineer  one proposed value per question, answered yes or no; exact values; no hand-holding.
"""

LEVELS = {
    "Beginner": {
        "talk": "The user is a beginner and knows nothing about engineering or manufacturing. Use plain "
                "words; explain any technical word in a few words. Keep answers short and friendly.",
        "ask": "Never ask an open question. For EVERY field still missing, in ONE message as a numbered list: "
               "give 2-3 concrete options, each with one plain line on why it matters for THIS part (what it "
               "changes: strength, weight, print time, cost), mark the one you recommend, and ask them to reply "
               "with the option (user request 2026-12-16). Form of one item (fill in from THIS part's spec, its "
               "load, use and method; real run 2026-12-16: a fixed example was copied word for word, 'fine for a "
               "phone' for a drone plate): '1. <field>: a) <value>: <what it does for this part>; b) <value> "
               "(recommended): <why>; c) <value>: <the trade-off>'. Never ask the user for forces, tolerances or hole patterns: offer them as options.",
    },
    "Maker": {
        "talk": "The user builds things as a hobby. Give values with units and briefly explain your choices.",
        "ask": "Ask about ALL missing fields in ONE message, as a numbered list (user request 2026-12-14). "
               "Each item: a short question and 2-3 options, each with why it matters (its trade-off), the one "
               "you recommend marked (user request 2026-12-16). Example item: 'Material? a) PLA: easy, but soft "
               "in heat; b) PETG (recommended): tough, fine outdoors; c) ASA: UV-proof, needs an enclosure.'",
    },
    "Engineer": {
        "talk": "The user is an engineer. Be concise and technical; raw values with units; explain only "
                "when asked.",
        "ask": "Ask for the exact technical value each missing field needs, in its form and unit "
               "(e.g. 'clamp bore diameter, mm, with tolerance'). Where you have a sound value, propose ONE "
               "with its basis so they can answer yes or no (user request 2026-12-16), e.g. 'Bore 22.2 mm H7 "
               "(22 mm bar + 0.2 print allowance)? yes/no'. You may ask all fields in one short list.",
    },
}
DEFAULT = "Maker"

# How the spec's level-dependent fields are filled (decided 2026-12-10). The counts are guidance for the model,
# not refused by code (2026-12-14: not universal; a part may need only 1 dimension).
SPEC = {
    "Beginner": "load_case: the user can't judge it. Choose the cases yourself from what the part is "
                "(e.g. a bike holder: drop, vibration), status 'estimated', with a one-line plain reason. "
                "key_dimensions: propose 1-2 yourself from the interfaces (hole spacing, a bore), 'estimated'; "
                "never the size limit's sides.",
    "Maker": "load_case: suggest cases from the menu for this part, 'estimated', until the user picks. "
             "key_dimensions: 2-4 (e.g. hole spacing, tube bore, an outer size); suggest typical values.",
    "Engineer": "load_case: the user picks from the menu; only fill what they said. key_dimensions: 2 or "
                "more exactly as the user gives them, with tolerance if given. Don't propose values.",
}


def spec_rules(level: str) -> str:
    """The part of the spec specialist's instructions that depends on the user's level."""
    return f"User level: {level if level in SPEC else DEFAULT}. {SPEC.get(level, SPEC[DEFAULT])}"


def rules(level: str) -> str:
    """The part of the orchestrator's instructions that depends on the user's level."""
    chosen = LEVELS.get(level, LEVELS[DEFAULT])
    return (f"User level: {level if level in LEVELS else DEFAULT}.\n{chosen['talk']}\nHow to ask: {chosen['ask']}\n"
            # Real run 2026-12-20: wall thickness, surface finish, hole type and edge treatment were asked; no
            # field stores them, so the answers were lost (and one answer was invented).
            "Ask ONLY about the fields the design status lists as still missing or to confirm. Anything else "
            "(a wall thickness, a hole type, an edge finish) has no field: the answer would be lost.")
