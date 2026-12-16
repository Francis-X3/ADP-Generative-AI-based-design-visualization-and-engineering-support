"""Self-check for the purpose stage (generalised 2026-12-13), with fake models. Run: python test_configuration.py"""
import io
import json
import urllib.request

from core.agents import write_config
from core.orchestrator import choose_path, design_status
from core.state import Project

replies = []          # canned answers, in the order the models are called


def fake_urlopen(request, timeout):
    model = json.loads(request.data)["model"]
    expected, content = replies.pop(0)
    assert model == expected, f"expected a call to {expected}, got {model}"
    return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": content}}).encode())


urllib.request.urlopen = fake_urlopen
QWEN, GEMMA = "qwen3:32b", "gemma3:12b"
said = "I want a phone holder for my bike handlebar. I ride in the rain."
talk = [{"role": "user", "content": said}]


def given(value, quote):
    return {"value": value, "status": "given", "evidence": quote}


purpose = {"object": given("phone holder", "a phone holder"), "purpose": given("holds my phone", "phone holder"),
           "used_where": given("outdoors, in the rain", "I ride in the rain"),
           "attaches_to": given("bike handlebar", "my bike handlebar")}

# 1. No way in yet: the specialist is not even called.
assert "choose_path" in write_config(talk, Project(id="nowhere")) and not replies

# 2. A whole object: a 'given' value that the user never said is refused by code; the fix passes,
#    Gemma agrees, and the user (not code) approves.
p = Project(id="bike")
assert "needs path" in choose_path({"path": "drone"}, p) and p.path is None
assert "recorded: assembly" in choose_path({"path": "assembly", "reason": "a clamp and a cradle"}, p)
invented = {**purpose, "used_where": given("indoors", "only indoors")}
replies += [(QWEN, json.dumps(invented)), (QWEN, json.dumps(purpose)), (GEMMA, "AGREE")]
report = write_config(talk, p)
assert not replies and "approve it" in report and p.status["config"] == "draft", report
assert "is not what the user said" in next(e.detail for e in p.log if e.action == "reject")
assert "Purpose: complete" in design_status(p)
p.approve("config")
assert "Purpose: approved (phone holder)" in design_status(p)

# 3. Something still missing: nothing is approved and the report says what to ask.
q = Project(id="half")
choose_path({"path": "part"}, q)
replies += [(QWEN, json.dumps({**purpose, "attaches_to": {"status": "missing"}})), (GEMMA, "AGREE")]
report = write_config(talk, q)
assert q.status["config"] == "draft" and "attaches_to" in report, report

# 4. One part: complete, so code approves it and writes a one-box tree (no tree model call), spec next.
replies += [(QWEN, json.dumps(purpose)), (GEMMA, "AGREE")]
report = write_config(talk + [{"role": "user", "content": "it clamps on the handlebar"}], q)
assert q.status["config"] == "approved" and "call write_spec" in report and not replies, report
assert q.status["tree"] == "approved" and q.sections["tree"]["picked"] == "part"
assert "BOM tree: none" in design_status(q) and "Spec: not started" in design_status(q)

# 5. A session saved before 2026-12-13 with the old path name still opens.
assert Project.model_validate({"id": "old", "path": "drone"}).path == "assembly"

print("ok: way in needed, invented quotes refused by code, user approves an assembly, one part skips the tree")

# Real run 2026-12-16: used_where = "under a drone" (a position). Judged by the auditor's checklist (reasoning,
# not a word list that breaks on the next product): the item must be there.
from core.agents import PURPOSE_CHECKLIST
assert any("used_where is the environment" in item for item in PURPOSE_CHECKLIST)
print("ok: the auditor checks that used_where is the environment")
