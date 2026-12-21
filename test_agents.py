"""Self-check for the spec specialist and the audit loop, with fake models.
Run: python test_agents.py"""
import io
import json
import urllib.request

from core.agents import write_spec
from core.schemas import Spec
from core.state import Project

replies = []          # canned answers, in the order the models are called
sent = []             # what was sent to the models


def fake_urlopen(request, timeout):
    sent.append(json.loads(request.data))
    model = sent[-1]["model"]
    expected, content = replies.pop(0)
    assert model == expected, f"expected a call to {expected}, got {model}"
    return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": content}}).encode())


urllib.request.urlopen = fake_urlopen
QWEN, GEMMA = "qwen3:32b", "gemma3:12b"


def spec(**fields) -> str:
    """A spec answer as Qwen would send it: every field missing unless given here."""
    return json.dumps({n: fields.get(n, {"status": "missing"}) for n in Spec.model_fields})


mount = {"value": "camera mount", "status": "given", "evidence": "a mount for my GoPro"}
petg = {"value": "3D print, PETG", "status": "given", "evidence": "Print it in PETG"}
gopro = {"value": 120, "unit": "g", "status": "estimated", "evidence": "a GoPro weighs about 120 g"}

# 1. First spec: code rejects an invented quote, Gemma disagrees once, then agrees.
p = Project(id="agents-test")
p.status.update(config="approved", tree="approved")   # the stages before the spec are done
talk = [{"role": "user", "content": "I need a mount for my GoPro. Print it in PETG please."}]
replies += [
    (QWEN, spec(part_type={**mount, "evidence": "user wants a GoPro cage"}, made_with=petg)),  # invented quote
    (QWEN, spec(part_type=mount, made_with=petg)),                                            # code check passes
    (GEMMA, "DISAGREE\nThe GoPro's mass can be estimated, it should not be missing."),
    (QWEN, spec(part_type=mount, made_with=petg, carried_mass=gopro)),
    (GEMMA, "AGREE\nAll values match the conversation."),
]
report = write_spec(talk, p)
assert not replies, "not every expected model call happened"
assert [e.action for e in p.log if e.action in ("reject", "disagree", "agree")] == ["reject", "disagree", "agree"]
assert p.sections["spec"]["carried_mass"]["value"] == 120
assert "connects_to" in report and "quantity" in report and "disagrees" not in report
first_version = p.version

# 2. An incomplete spec can't be approved.
try:
    p.approve("spec")
    raise AssertionError("spec with missing fields was approved")
except ValueError as error:
    assert "load_case" in str(error)

# 3. A complete spec is approved; then the user changes one detail:
#    only that field becomes a new version, and the spec needs re-approval.
said = camera = ("I need a camera mount for my GoPro Hero 11 on my 5 inch quad frame. It must survive crashes. "
        "Print 2 in PETG, at most 40 x 40 x 30 mm. It weighs 154 g. Keep it under 30 g. "
        "It uses the GoPro 3-prong mount.")
full = {"part_type": {"value": "camera mount", "status": "given", "evidence": "camera mount"},
        "connects_to": {"value": "5 inch quad frame", "status": "given", "evidence": "my 5 inch quad frame"},
        "holds": {"value": "GoPro Hero 11", "status": "given", "evidence": "my GoPro Hero 11"},
        "load_case": {"value": ["crash"], "status": "given", "evidence": "It must survive crashes"},
        "interfaces": {"value": [{"name": "frame side", "touches": "5 inch quad frame", "kind": "screw holes", "role": "fixed", "count": 2, "diameter": 3.2, "spacing": 20, "screw": "M3"}, {"name": "camera side", "touches": "GoPro", "kind": "screw holes", "role": "load", "count": 1, "diameter": 5.2, "spacing": None, "screw": "M5"}], "status": "given", "evidence": "GoPro 3-prong mount"},
        "key_dimensions": {"value": [{"name": "prong gap", "value": 3.2, "unit": "mm", "tolerance": ""},
                                     {"name": "bolt hole", "value": 5.2, "unit": "mm", "tolerance": ""}],
                           "status": "estimated", "evidence": "GoPro mount standard"},
        "made_with": {"value": "3D print, PETG", "status": "given", "evidence": "in PETG"},
        "carried_mass": {"value": 154, "unit": "g", "status": "given", "evidence": "It weighs 154 g"},
        "mass_limit": {"value": 30, "unit": "g", "status": "given", "evidence": "Keep it under 30 g"},
        "size_limit": {"value": [40, 40, 30], "unit": "mm", "status": "given", "evidence": "at most 40 x 40 x 30 mm"},
        "quantity": {"value": 2, "status": "given", "evidence": "Print 2"}}
r = Project(id="complete")
r.status.update(config="approved", tree="approved")   # the stages before the spec are done
talk = [{"role": "user", "content": said}]
replies += [(QWEN, spec(**full)), (GEMMA, "AGREE")]
assert "missing" not in write_spec(talk, r, level="Engineer")
assert r.sections["spec"]["design_load"]["value"] == 15.1                  # code: 154 g x 9.81 x 10 (crash)
assert "User level: Engineer" in sent[-2]["messages"][0]["content"]       # level rules reach the specialist
assert "stack 30.5x30.5: 30.5 x 30.5 mm, M3" in sent[-2]["messages"][-1]["content"]   # the patterns list
r.approve("spec")
complete_version = r.version
talk += [{"role": "assistant", "content": "Anything else?"},
         {"role": "user", "content": "actually print 4 in PETG"}]
replies += [(QWEN, spec(**{**full, "quantity": {"value": 4, "status": "given", "evidence": "print 4"}})),
            (GEMMA, "AGREE")]
write_spec(talk, r)
assert r.version == complete_version + 1, "only the one changed field should be a new version"
assert r.status["spec"] == "needs_recheck"

# 4. A specialist that never passes the code check: refused, and nothing is written.
q = Project(id="refused")
replies += [(QWEN, spec(quantity={"value": 0, "status": "given", "evidence": "zero"}))] * 4
try:
    write_spec(talk, q)
    raise AssertionError("invalid spec was accepted")
except RuntimeError as error:
    assert "code check" in str(error)
assert q.sections["spec"] == {} and q.version == 0

print(f"ok: reject -> disagree -> agree, update = 1 new version, invalid spec refused. Report: {report}")

# Real run 2026-12-14: an answer cut off at the length limit was sent back 4 times and repeated itself each time.
# Now the retry starts fresh with a length rule and does not include the broken answer.
from core import audit
real_ask = audit.ask                         # restored below for the later write_spec tests
prompts, answers = [], ['{"part_type": {"evidence": "the the the the', '{"ok": 1}']
audit.ask = lambda agent, prompt, project, **k: prompts.append(prompt) or answers.pop(0)
check = lambda a: [] if a.endswith("}") else [": Invalid JSON: EOF while parsing a string at line 38"]
assert audit._make("spec_specialist", "TASK", Project(id="cut"), "", [], None, check, "orchestrator") == '{"ok": 1}'
assert audit.CUT_OFF in prompts[1] and "the the the" not in prompts[1]
print("ok: a cut-off answer is retried fresh, without the repeating text")

# Real run 2026-12-16: the same answer came back 4 times (~25 s a turn). 7. The same answer again stops at once,
# with the real error logged; 8. a different answer keeps its retries.
same = Project(id="same")
answers, prompts = ['{"a": 1}'] * 4, []
bad = lambda a: ["object: evidence is not what the user said"]
try:
    audit._make("config_specialist", "TASK", same, "", [], None, bad, "orchestrator")
    raise AssertionError("an unchanged answer must stop the retries")
except RuntimeError as error:
    assert "an answer it had sent before" in str(error) and "not what the user said" in str(error)
assert len(prompts) == 2 and any(e.action == "stopped" for e in same.log)          # 1 try + 1 retry, not 4
answers, prompts = ['{"a": 1}', '{"a": 2}', '{"a": 3}', '{"ok": 1}'], []
assert audit._make("config_specialist", "TASK", Project(id="diff"), "", [], None,
                   lambda a: [] if "ok" in a else ["wrong"], "orchestrator") == '{"ok": 1}' and len(prompts) == 4
print("ok: an unchanged retry stops at once, a changed one keeps trying")

# Real run 2026-12-14: the app's "I picked the wood board ... to design." was used as the user's words for the screws.
from core.agents import _from_chat
said, _ = _from_chat([{"role": "user", "content": "a shelf for books"},
                      {"role": "user", "content": "I picked the wood board 600 x 200 x 18 mm to design."}],
                     "spec", Project(id="click"))
assert "I picked" not in said and "a shelf for books" in said
print("ok: messages the app writes for a click are not the user's words")
_, task = _from_chat([{"role": "user", "content": "I picked the PETG bracket to design."}], "spec", Project(id="click2"))
assert "I picked" not in task and "NEWEST message: (no new words: the user clicked" in task
print("ok: click lines never reach a specialist as the user's words, not even as the newest message")

# Real run 2026-12-14: a changed approved spec must tell the orchestrator what the user approves next.
from core.agents import _report
r = Project(id="recheck")
r.status.update(spec="needs_recheck", cad="needs_recheck")   # 2026-12-16: CAD comes next
assert "approve it again, then cad" in _report("spec", Spec.model_construct(), 0, [], [], r)
print("ok: a changed approved spec says what to approve again")

# Real run 2026-12-16: the CAD asked for the screws; answering them undid the spec approval and nothing was built.
# Answers to the CAD's own questions keep the approval; any other change still needs it again.
audit.ask = real_ask
replies.clear()                              # leftovers: the early stop above used fewer answers
k = Project(id="cad-answers")
k.status.update(config="approved", tree="approved")
talk = [{"role": "user", "content": camera}]
replies += [(QWEN, spec(**full)), (GEMMA, "AGREE")]
write_spec(talk, k)
k.approve("spec")
k.sections["cad"] = {"model": {"missing": ["frame side: the screw size or hole diameter"]}}
talk += [{"role": "assistant", "content": "What hole size for the frame screws?"}, {"role": "user", "content": "use 2.8 mm holes"}]
three = dict(full["interfaces"], value=[dict(full["interfaces"]["value"][0], diameter=2.8), full["interfaces"]["value"][1]],
             evidence="use 2.8 mm holes")
replies += [(QWEN, spec(**{**full, "interfaces": three})), (GEMMA, "AGREE")]
report = write_spec(talk, k)
assert k.status["spec"] == "approved" and "Call write_cad now" in report, report
assert any(e.action == "kept approved" for e in k.log)
print("ok: answers to the CAD's questions keep the spec approved")

# Real run 2026-12-16: "Made by 3D printing", yet Gemma wanted composite and aluminium. Code drops that objection.
from core.audit import overrules_user
said_print = "It is made by 3D printing."
assert overrules_user("DISAGREE The rotor arm material class should be composite, not plastic.", said_print)
assert not overrules_user("DISAGREE The tree is missing the monocoque body itself.", said_print)
assert not overrules_user("DISAGREE PETG is too weak here.", "print it in PETG")
assert not overrules_user("DISAGREE should be aluminium", "a mount for my GoPro")      # the user chose nothing
print("ok: an objection that only overrules the user's method or material is dropped")

# Real runs 2026-12-16 (checks 3 and 5), as pairs: A/B/A/B swapping and an empty answer stop at once; answers
# that keep changing still get every retry.
from core import audit
real_ask = audit.ask
bad = lambda a: ["x: still wrong"]
for name, given, calls in (("swap", ['{"a": 1}', '{"b": 2}', '{"a": 1}', '{"b": 2}'], 3),
                           ("empty", ["", "{}"], 1)):
    answers, asked = list(given), []
    audit.ask = lambda *a, **k: asked.append(1) or answers.pop(0)
    try:
        audit._make("spec_specialist", "TASK", Project(id=name), "", [], None, bad, "orchestrator")
        raise AssertionError("should stop")
    except RuntimeError as error:
        assert len(asked) == calls and ("sent before" in str(error) or "was empty" in str(error)), (name, asked, error)
answers, asked = ['{"a": 1}', '{"a": 2}', '{"a": 3}', '{"a": 4}'], []
audit.ask = lambda *a, **k: asked.append(1) or answers.pop(0)
try:
    audit._make("spec_specialist", "TASK", Project(id="changing"), "", [], None, bad, "orchestrator")
except RuntimeError:
    pass
assert len(asked) == 4                                       # 1 + 3 retries: a changing answer may still get there
audit.ask = real_ask
print("ok: repeated, swapping or empty answers stop at once; changing answers keep their retries")

# Real run 2026-12-16 (as a pair): 'non' inside 'nonsensical' is not a material; 'aluminium', 'printed' are.
from core.audit import overrules_user
u = "Made by 3D printing in PETG. increase the minimum size to 2000x400x4000"
assert not overrules_user("DISAGREE 1. The size_limit values are nonsensical. The user asked for a minimum size.", u)
assert overrules_user("DISAGREE The arm should be aluminium, not printed.", u)
print("ok: the lab-words filter matches whole words only")

# Real run 2026-12-16: the auditor treated the assistant's words as the user's request. The rule is in its prompt
# (a reasoning rule; only a WS2 run shows whether Gemma follows it).
from core.audit import AUDITOR
assert "Only the user's own messages state facts" in AUDITOR and "rightly 'missing'" in AUDITOR
print("ok: the auditor is told the assistant's words are not facts")
