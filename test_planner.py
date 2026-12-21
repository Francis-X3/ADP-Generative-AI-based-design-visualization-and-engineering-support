"""Self-check for the extra plan steps (core/planner.py), with a fake model. Run: python test_planner.py"""
import io
import json
import urllib.request

from core import planner
from core.state import Project

replies = []                    # what the fake planner answers, in order; the reviewer (Gemma) always agrees


def fake_urlopen(request, timeout):
    body = json.loads(request.data)
    content = "AGREE" if body["model"].startswith("gemma") else json.dumps(replies.pop(0))
    return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": content}}).encode())


urllib.request.urlopen = fake_urlopen
plan = {"method": "milling", "material": "EN AW-2007", "quantity": 6, "steps": [
    {"stage": "make", "machine": "DMG MORI CMX 600 V", "operation": "drill 2 x Ø3.3 mm along z", "tool": "-", "source": "CAD"},
    {"stage": "finish", "machine": "HeatEvent Ovens", "operation": "cure the coating", "tool": "-", "source": "lab"}]}
spec = {"finish": {"value": "powder coated black", "status": "given",
                   "evidence": "Powder coated black, all edges deburred, threaded holes stay free of coating."}}
step = lambda after, op, machine, words="": {"after": after, "operation": op, "machine": machine, "user_words": words}

# Real run 2026-12-21 (baac3509), as a pair: the user's words become steps with their quote as the source, and
# common practice is marked as such. An invented quote, an unknown machine and a new number are sent back.
replies += [{"steps": [step(1, "deburr all edges", "by hand", "all edges deburred"),
                       step(1, "mask the threaded holes", "by Hand", "mask every hole"),            # not their words
                       step(1, "clean at 60 °C", "Parts Washer 3000")]},                         # number + machine
            {"steps": [step(1, "deburr all edges", "by hand", "all edges deburred"),
                       step(1, "mask the threaded holes", "by hand", "threaded holes stay free of coating"),
                       step(1, "clean and degrease before coating", "by hand")]}]
extras = planner.extra_steps(plan, spec, Project(id="planner"))
assert not replies and [e["source"] for e in extras] == ["your words: 'all edges deburred'",
                                                         "your words: 'threaded holes stay free of coating'",
                                                         planner.PRACTICE], extras
merged = planner.merge(plan, extras)
assert [s["operation"] for s in merged["steps"]] == ["drill 2 x Ø3.3 mm along z", "deburr all edges",
                                                     "mask the threaded holes", "clean and degrease before coating",
                                                     "cure the coating"]
assert "by hand" not in merged["chain"]
print("ok: steps from the user's words carry their quote; common practice is marked; inventions are sent back")

# Nothing missing: the plan stays as it was.
replies += [{"steps": []}]
assert planner.merge(plan, planner.extra_steps(plan, spec, Project(id="planner-none")))["steps"] == plan["steps"]
print("ok: no missing step, no change")
