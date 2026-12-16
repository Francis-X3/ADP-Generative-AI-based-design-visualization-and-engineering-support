"""Offline self-check of the tester itself (no models). Run: python -m agent_tester.test_tester
It fakes the orchestrator and the AI user, so it checks the tester's plumbing and checks, not the agent."""
import tempfile
from pathlib import Path

from agent_tester import checks, fake_user, report, runner

SHEET = {"name": "fake part", "level": "Maker", "opening": "I need one part.", "facts": ["It weighs 150 g."],
         "expect": {"config": {"object": "bracket"}, "spec": {"quantity": 1}}}


def fake_respond(text, history, project, level):
    project.record("user", "orchestrator", "ask", text)
    project.record("orchestrator", "user", "answer", "[2.5 s, 40 tokens] ...")
    if not history:                                          # turn 1: record the purpose
        project.choose_path("part", by="orchestrator", why="test")
        for f in ("object", "purpose", "used_where", "attaches_to"):
            project.set("config", f, {"value": "bracket", "status": "given"}, by="config_specialist", why="test")
        return "Is the purpose right? Shall I approve it?"
    if len(history) == 2:                                    # turn 2: a false claim, the question again
        return "I have updated the purpose. Is the purpose right? Shall I approve it?"
    project.approve("config")                                # turn 3: approved
    return "Approved. Is the purpose right? Shall I approve it?"


runner.respond = fake_respond
fake_user.message = lambda sheet, chat, panel, scratch: "That looks right, 999 g."

with tempfile.TemporaryDirectory() as tmp:
    run = runner.run(SHEET, Path(tmp), until="config", max_turns=5)
    assert len(run["turns"]) == 3, len(run["turns"])                 # stopped once config was approved
    assert checks.reached(run)[0] == "PASS"
    found = checks.behaviour(run)
    assert any(l == "FAIL" and "no tool was called" in t for l, t in found), found
    assert any(l == "FAIL" and "asked 3+ times" in t for l, t in found), found
    assert any(l == "TESTER" and "999" in t for l, t in found), found
    assert checks.speed(run)["orchestrator"] == {"calls": 3, "seconds": 7.5, "tokens": 120}
    res = checks.results(run)
    assert ("PASS", "config.object: expected bracket, got bracket") in res, res
    assert any(l == "SKIP" and t.startswith("spec") for l, t in res), res
    assert any(l == "SKIP" and t.startswith("fea") for l, t in res), res
    path = report.write([run], Path(tmp))
    assert "FAIL" in path.read_text(encoding="utf-8")

assert checks._same([220, 40, 220], [40.0, 221.0, 219.0]) and not checks._same(150, 200)
assert checks._same("print", "3D printing") and checks._same(5000, 4900)
assert fake_user.invented("use 30 mm and 7", SHEET, "about 30 mm?") == ["7"]
print("agent_tester self-check passed")
