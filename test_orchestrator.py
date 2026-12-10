"""Self-check for the orchestrator's agent loop, with fake models. Run: python test_orchestrator.py"""
import io
import json
import urllib.request

from core.orchestrator import MAX_STEPS, respond
from core.schemas import Spec
from core.state import Project

sent, replies = [], []        # what we sent; canned (model, message) answers in call order


def fake_urlopen(request, timeout):
    body = json.loads(request.data)
    sent.append(body)
    expected, message = replies.pop(0)
    assert body["model"] == expected, f"expected {expected}, got {body['model']}"
    return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": "", **message}}).encode())


urllib.request.urlopen = fake_urlopen
QWEN, GEMMA = "qwen3:32b", "gemma3:12b"
call_spec = {"tool_calls": [{"function": {"name": "write_spec", "arguments": {"reason": "user described the part"}}}]}
mount = {"value": "camera mount", "status": "given", "evidence": "a mount for my GoPro"}
spec_json = json.dumps({n: (mount if n == "part_type" else {"status": "missing"}) for n in Spec.model_fields})

# 1. Orchestrator calls write_spec -> specialist -> Gemma agrees -> orchestrator asks the next question.
p = Project(id="orch-test")
replies += [(QWEN, call_spec),                                   # orchestrator decides to call the tool
            (QWEN, {"content": spec_json}),                      # spec specialist
            (GEMMA, {"content": "AGREE"}),                       # auditor
            (QWEN, {"content": "What does it attach to? Most mounts go on the frame's top plate. OK?"})]
reply = respond("I need a mount for my GoPro", [], p)
assert not replies and reply.startswith("What does it attach to")
assert p.sections["spec"]["part_type"]["value"] == "camera mount"
assert "tools" in sent[0] and "Way in: not decided" in sent[0]["messages"][0]["content"]
last = sent[-1]["messages"]                                      # orchestrator's 2nd call sees:
assert last[-1]["role"] == "tool" and "Still missing" in last[-1]["content"]   # the tool's report
assert "Still missing: connects_to" in last[0]["content"]                     # and the updated status
assert [e.action for e in p.log if e.action in ("tool_call", "tool_result", "agree")] == \
       ["tool_call", "agree", "tool_result"]

# 2. Just talk: no tool call, one model call, design untouched.
q = Project(id="talk")
replies += [(QWEN, {"content": "Hi! Which drone part would you like to make?"})]
assert respond("hello", [], q).startswith("Hi!") and q.version == 0

# 3. A failing tool comes back as text, and a model that keeps calling tools is stopped.
r = Project(id="loop")
bad = {"tool_calls": [{"function": {"name": "make_coffee", "arguments": {}}}]}
replies += [(QWEN, bad)] * (MAX_STEPS + 1)
reply = respond("go", [], r)
assert "stopped" in reply and not replies
assert "Unknown tool 'make_coffee'" in sent[-1]["messages"][-1]["content"]

print(f"ok: tool call -> spec -> next question; plain talk; unknown tool + step limit. Reply: {reply!r}")

# 4. The user's level changes how the orchestrator is told to ask (core/levels.py), not what is stored.
for level, words in [("Beginner", "PROPOSE one concrete value"), ("Maker", "2-3 common options"),
                     ("Engineer", "exact technical value"), ("Unknown", "User level: Maker")]:
    replies += [(QWEN, {"content": "ok"})]
    respond("hi", [], Project(id=f"level-{level}"), level=level)
    assert words in sent[-1]["messages"][0]["content"], level
print("ok: Beginner suggests, Maker offers options, Engineer asks exact values; unknown level -> Maker")

# 5. Audit fixes 2026-12-10: a ValueError inside a tool reaches the model as text (no app crash),
#    and a field added to the form later counts as missing in an older session.
from core import orchestrator
orchestrator.RUN["boom"] = lambda args, conversation, project, level: project.set("spec", "x", 1, by="t", why=" ")
assert orchestrator.run_tool("boom", {}, [], Project(id="v")).startswith("boom failed: every change needs a reason")
old = Project(id="old")
old.sections["spec"] = {n: {"value": "x", "status": "given"} for n in Spec.model_fields if n != "mass_limit"}
assert "Still missing: mass_limit" in orchestrator.design_status(old)
print("ok: tool ValueError becomes text; new form field counts as missing in old sessions")
