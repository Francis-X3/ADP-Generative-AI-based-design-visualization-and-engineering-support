"""Self-check for the orchestrator's agent loop, with fake models. Run: python test_orchestrator.py"""
import io
import json
import urllib.request

from core.orchestrator import CHANGE_JUDGE, CLAIM_JUDGE, MAX_STEPS, respond
from core.schemas import Spec
from core.state import Project

sent, replies, claims = [], [], []   # what we sent; canned (model, message) answers in call order; claim checks


def fake_urlopen(request, timeout):
    body = json.loads(request.data)
    sent.append(body)
    system = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
    if system == CHANGE_JUDGE and not (replies and replies[0][0] == GEMMA):
        return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": "NO\nno change asked"}}).encode())
    if system == CLAIM_JUDGE and not (replies and replies[0][0] == GEMMA):
        claims.append(body["messages"][-1]["content"])      # the claim judge agrees unless a test scripts it
        return io.BytesIO(json.dumps({"message": {"role": "assistant", "content": "AGREE\nmatches"}}).encode())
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
last = [b for b in sent if "tools" in b][-1]["messages"]          # orchestrator's 2nd call sees:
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
for level, words in [("Beginner", "give 2-3 concrete options, each with one plain line on why it matters"),
                     ("Maker", "2-3 options, each with why it matters"),
                     ("Engineer", "answer yes or no"), ("Unknown", "User level: Maker")]:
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

# 6. Real run 2026-12-14: write_spec failed, and the orchestrator called it again at once (another ~90 s).
#    Now code runs a failed tool only once per turn; the second call gets a note instead.
calls = []
orchestrator.RUN["write_spec"] = lambda args, conversation, project, level: calls.append(1) or "write_spec failed: x"
replies += [(QWEN, call_spec), (QWEN, call_spec), (QWEN, {"content": "Sorry, I could not check the spec."})]
reply = respond("go on", [], Project(id="retry"))
assert len(calls) == 1 and reply.startswith("Sorry") and not replies
assert "already failed in this turn" in sent[-1]["messages"][-1]["content"]
print("ok: a failed tool is not run twice in one turn")

# 13. Real run 2026-12-16: told only "failed", the orchestrator asked the user made-up questions 3 times.
def _fails(args, conversation, project, level):
    raise RuntimeError("config_specialist could not pass the code check: object: evidence ... is not what the user said")
orchestrator.RUN["write_config"] = _fails
note = orchestrator.run_tool("write_config", {}, [], Project(id="honest"))
assert "assistant's own mistake" in note and "do not invent questions" in note and "try again" in note
print("ok: a failed code check is reported as the assistant's own slip")

# 7. Real run 2026-12-14: the orchestrator asked "Do you approve?" in the chat while the app hid the button
#    because the interfaces were still 'estimated'. Its status now names what blocks, or says the button is ready.
s = Project(id="confirm")
s.sections["spec"] = {n: {"value": "x", "status": "given"} for n in Spec.model_fields}
s.sections["spec"]["interfaces"] = {"value": [{"name": "clamp", "touches": "22 mm handlebar", "kind": "bore", "role": "fixed", "diameter": 22}], "status": "estimated"}
assert "must confirm: interfaces: these are looked up" in orchestrator.design_status(s)
assert "Ready" not in orchestrator.design_status(s)
s.sections["spec"]["interfaces"]["status"] = "given"
assert "Ready: the user can approve it" in orchestrator.design_status(s)
assert "Never approve on your own" in orchestrator.ORCHESTRATOR
print("ok: status names what blocks approval")

# 8. Approval by chat or voice: only with the user's own words from the newest message, same rules as the button.
a = Project(id="voice", path="part")
a.status.update(config="approved", tree="approved")
a.sections["spec"] = {n: {"value": "x", "status": "given"} for n in Spec.model_fields}
a.sections["spec"]["interfaces"] = {"value": [{"name": "clamp", "touches": "22 mm handlebar", "kind": "bore", "role": "fixed", "diameter": 22}], "status": "estimated"}
said = [{"role": "user", "content": "Yes that all looks right to me, go ahead with it."}]
run = lambda **args: orchestrator.run_tool("approve", args, said, a)
replies += [(GEMMA, {"content": "NO\nthey ask about the bore first"})]      # not a yes: nothing recorded
assert "must first confirm interfaces" in run(stage="spec", user_words="looks right to me")
assert a.sections["spec"]["interfaces"]["status"] == "estimated"
a.sections["spec"]["interfaces"]["status"] = "given"
assert "not in the user's newest message" in run(stage="spec", user_words="I approve the spec")   # invented
assert "stage 'config', 'spec', 'bom' or 'cad'" in run(stage="tree", user_words="go ahead")
assert a.status["spec"] != "approved"
replies += [(GEMMA, {"content": "YES\nthey approve the spec"})]          # the meaning judge (2026-12-16)
assert "Call write_cad now" in run(stage="spec", user_words="that all looks right to me, go ahead")
assert a.status["spec"] == "approved" and any(e.action == "approved in chat" for e in a.log)
assert "call write_bom now" in run(stage="bom", user_words="go ahead")    # BOM empty: record the answer first
print("ok: approval by chat checks the user's words, the interfaces rule and missing fields")

# 8b. Real run 2026-12-16 (c0321a44): "looks right go ahead" to the listed values was refused 3 times, because
# nothing recorded the yes. Now a yes (judged by meaning) records them as accepted, with the user's words.
y = Project(id="confirm", path="part")
y.status.update(config="approved", tree="approved")
y.sections["spec"] = {n: {"value": "x", "status": "given"} for n in Spec.model_fields}
y.sections["spec"]["interfaces"] = {"value": [{"name": "clamp", "touches": "22 mm handlebar", "kind": "bore", "role": "fixed", "diameter": 22}], "status": "estimated"}
said = [{"role": "assistant", "content": "Please check: clamp, 22 mm bore. Shall I approve the spec?"},
        {"role": "user", "content": "looks right go ahead"}]
replies += [(GEMMA, {"content": "YES\nthey confirm the values and approve"})]
assert "Call write_cad now" in orchestrator.run_tool("approve", {"stage": "spec", "user_words": "looks right go ahead"}, said, y)
assert y.sections["spec"]["interfaces"]["status"] == "accepted" and y.sections["spec"]["interfaces"]["evidence"] == "looks right go ahead"
assert y.status["spec"] == "approved" and not replies                    # one judge call, not two
print("ok: a yes to the listed values records them as accepted and approves")

# 9. Real run 2026-12-14: in the spec stage the orchestrator said "I'll record that" 4 times and never called
#    write_spec, so the answers were lost. Code now reminds it once per turn; then it records them.
calls = []
orchestrator.RUN["write_spec"] = lambda args, conversation, project, level: calls.append(1) or "Spec written."
n = Project(id="nudge", path="part")
n.status.update(config="approved", tree="approved")
replies += [(QWEN, {"content": "I'll update the load limit to 4 kg."}),        # talks, records nothing
            (QWEN, call_spec), (QWEN, {"content": "Recorded: 4 kg."})]
assert respond("Let's make it 4kg", [], n) == "Recorded: 4 kg." and calls == [1] and not replies
assert any(e.action == "nudge" for e in n.log)
replies += [(QWEN, {"content": "PETG is a tough plastic."})]                   # purpose stage: no nudge
assert respond("what is PETG?", [], Project(id="early", path="part")).startswith("PETG") and not replies
print("ok: code reminds the orchestrator once to record answers in the spec stage")

# 10. Real run 2026-12-14: "yes the fit is okay" was recorded as the size AND used to approve the spec in the
#     same turn, before the user saw the result. Code refuses that approval.
w = Project(id="same-turn", path="part")
w.status.update(config="approved", tree="approved")
w.sections["spec"] = {f: {"value": "x", "status": "given"} for f in Spec.model_fields}
said = [{"role": "user", "content": "yes the fit is okay"}]
w.record("user", "orchestrator", "ask", "yes the fit is okay")
w.set("spec", "size_limit", {"value": [250, 100, 20], "status": "given"}, by="spec_specialist", why="yes")
assert "was just recorded" in orchestrator.run_tool("approve", {"stage": "spec", "user_words": "yes the fit is okay"}, said, w)
w.record("user", "orchestrator", "ask", "yes that works")
said = [{"role": "user", "content": "yes that works"}]
replies += [(GEMMA, {"content": "YES\nclear yes"})]
assert "The user approved spec" in orchestrator.run_tool("approve", {"stage": "spec", "user_words": "yes that works"}, said, w)
print("ok: an answer recorded in this turn can't also approve the stage")

# 11. System check 2026-12-14: a click message must not approve by chat; an approved stage just moves on.
c = Project(id="click", path="part")
c.status.update(config="approved", tree="approved")
c.sections["spec"] = {f: {"value": "x", "status": "given"} for f in Spec.model_fields}
click = [{"role": "user", "content": "I picked the bracket to design."}]
assert "written by the app" in orchestrator.run_tool("approve", {"stage": "spec", "user_words": "I picked the bracket"}, click, c)
c.status["spec"] = "approved"
done = [{"role": "user", "content": "I approved the specification."}]
assert "already approved. Call write_cad now" in orchestrator.run_tool("approve", {"stage": "spec", "user_words": "x"}, done, c)

# Real run 2026-12-14: write_cad failed, then the reply said "the CAD model is now built". Code adds the truth.
c = Project(id="no-cad")
c.status.update(config="approved", tree="approved", spec="approved")
replies += [(QWEN, {"content": "The CAD model is now built."}), (QWEN, {"content": "It is built."})]   # nudged, still no tool
assert respond("okay", [], c).endswith("(From the code: no CAD model is built yet.)") and not replies
c.status.update(config="approved", tree="approved")            # an approved spec: a number makes it nudge
replies += [(QWEN, {"content": "I have updated the size limit."}), (QWEN, {"content": "ok"})]
respond("increase the size limit to 250*40*400", [], c)
assert not replies and any(e.action == "nudge" for e in c.log), [e.action for e in c.log]
# "increase the size limit" (no number): a claimed change with no tool gets nudged; asking back is fine.
replies += [(QWEN, {"content": "I have increased the size limit."}), (QWEN, {"content": "To what size?"})]
assert respond("increase the size limit", [], c).startswith("To what size?") and not replies
# Real run 2026-12-14: spec changed (CAD back to re-check), then "has been successfully built": the truth.
c.status.update(spec="needs_recheck", cad="needs_recheck")
replies += [(QWEN, {"content": "The CAD model has been successfully built."}), (QWEN, {"content": "It is built."})]
assert respond("proceed", [], c).endswith("(From the code: no CAD model is built yet.)") and not replies
print("ok: click messages can't approve; an already approved stage moves on")

# 12. Real run 2026-12-16: "I'll create a different bracket" and then it waited for "okay". Code nudges it to act.
made = []
orchestrator.RUN["write_cad"] = lambda args, conversation, project, level: made.append(args) or "3 concepts built."
d = Project(id="act-now", path="part")
d.status.update(config="approved", tree="approved", spec="approved")
call_cad = {"tool_calls": [{"function": {"name": "write_cad", "arguments": {"reason": "new", "mode": "concepts"}}}]}
replies += [(QWEN, {"content": "I'll create a different bracket for you."}), (QWEN, call_cad),
            (QWEN, {"content": "Here are three concepts."})]
assert respond("show me a different model", [], d) == "Here are three concepts." and made and not replies
assert any(e.action == "nudge" for e in d.log)
print("ok: announcing a model without building it is nudged into the tool call, same turn")

# 13. Real run 2026-12-16 (hexacopter): the tester's checks for the orchestrator.
# One piece or several: the model reasons it out first ('makes'), and the reasoning is kept with the choice.
h = Project(id="one-piece")
orchestrator.run_tool("choose_path", {"makes": "one solid piece; motors only attach", "path": "part", "reason": "x"}, [], h)
assert h.path == "part" and any("one solid piece" in e.detail for e in h.log if e.action == "path")
assert "makes" in json.dumps(orchestrator.TOOLS[0])
print("ok: the way in is reasoned first (what the lab makes), and that reasoning is logged")
# The tool said nothing changed; the reply said "I've updated it". Caught.
orchestrator.RUN["write_spec"] = lambda args, conversation, project, level: (
    "Spec written (design version 37). Nothing in the spec changed from the user's newest message.")
u = Project(id="unchanged", path="part")
u.status.update(config="approved", tree="approved")
replies += [(QWEN, call_spec), (QWEN, {"content": "I've updated it to use 2.8 mm."}),
            (GEMMA, {"content": 'DISAGREE\n"I\'ve updated it to use 2.8 mm." The tool says nothing changed.'}),
            (QWEN, {"content": "Nothing changed: which hole size do you want?"})]
assert respond("a smaller one if possible", [], u).startswith("Nothing changed") and not replies
assert any(e.detail.startswith("reply contradicts the tool reports") for e in u.log)
# Real run 2026-12-20, in other words: "I understood … set to 1.5 mm", "you chose Countersink". The judge reads
# the meaning, so no word list. Its pair: an honest reply passes and goes to the user unchanged.
replies += [(QWEN, call_spec), (QWEN, {"content": "I understood the hole type is set to Countersink."}),
            (GEMMA, {"content": 'DISAGREE\n"the hole type is set to Countersink" The user never chose a hole type.'}),
            (QWEN, {"content": "Which hole type do you want?"})]
assert respond("b", [], u) == "Which hole type do you want?" and not replies
assert any("never chose a hole type" in e.detail for e in u.log)
replies += [(QWEN, call_spec), (QWEN, {"content": "Nothing changed. Which size?"}),
            (GEMMA, {"content": "AGREE\nIt says what the tool said."})]
assert respond("b", [], u) == "Nothing changed. Which size?" and not replies
# Real run 2026-12-21 (baac3509), as a pair: the same false claim after the nudge reaches the user only with the
# code's note on it (above: a corrected reply after the nudge goes out unchanged).
lie = {"content": "The model is now an L-plate."}
no = {"content": 'DISAGREE\n"The model is now an L-plate." The tool built a flat plate.'}
replies += [(QWEN, call_spec), (QWEN, lie), (GEMMA, no), (QWEN, lie), (GEMMA, no)]
said = respond("i need an L", [], u)
assert said.startswith("The model is now an L-plate.") and "(From the code: this does not match" in said, said
assert not replies
# Real run 2026-12-21 (dfb255f6, finding 43), the other half: a flag on the tool's own words is dropped by code, and
# the reply goes out unchanged (the lie above, not in any tool report, is still caught).
echo = {"content": "The spec was written (design version 37). Which size?"}
replies += [(QWEN, call_spec), (QWEN, echo),
            (GEMMA, {"content": 'DISAGREE\n"The spec was written (design version 37)" Nothing shows it was written.'})]
assert respond("b", [], u) == echo["content"] and not replies, "tool's own words flagged"
assert any("only the tool's own words" in e.detail for e in u.log)
# Real run 2026-12-20 (aeb82221): a list of options was flagged. A flag without a quote that is in the reply, or
# one that quotes a question, is dropped: the reply goes to the user unchanged, no extra round.
for flag in ("DISAGREE\nThe reply asks the user to choose.", 'DISAGREE\n"Which size do you want?" asks for a choice.'):
    replies += [(QWEN, call_spec), (QWEN, {"content": "Nothing changed. Which size do you want?"}), (GEMMA, {"content": flag})]
    assert respond("b", [], u) == "Nothing changed. Which size do you want?" and not replies
assert any(e.action == "claim flag dropped" for e in u.log)
print("ok: a reply that contradicts the tool reports is caught by meaning; an honest one passes")

# Real runs 2026-12-20 (aeb82221, baac3509), as a pair: 'b' to lettered options never approves; 'yes' to
# 'shall I approve?' still goes to the judge.
from core.orchestrator import approve
opts = Project(id="option-pick", path="part")
opts.status.update(config="approved", tree="approved")
offered = [{"role": "assistant", "content": "1. Safety factor: a) 3x: lighter; b) 4x (recommended): safer; c) 5x"},
           {"role": "user", "content": "b"}]
assert approve({"stage": "spec", "user_words": "b"}, offered, opts).startswith("Not approved: the user picked an option")
assert opts.status["spec"] != "approved"
asked = [{"role": "assistant", "content": "Shall I approve the spec?"}, {"role": "user", "content": "yes"}]
assert not approve({"stage": "spec", "user_words": "yes"}, asked, opts).startswith("Not approved: the user picked")
print("ok: picking an option answers it and never approves the stage")
# "build cad model" with a spec to re-approve: no forced write_spec, and the reply says why nothing is built.
w = Project(id="waits", path="part")
w.status.update(config="approved", tree="approved", spec="needs_recheck")
w.sections["cad"] = {"model": {"missing": []}}
replies += [(QWEN, {"content": "Please review the spec."})]
said = respond("build cad model", [], w)
assert said.endswith("the model is built right after.)") and not replies, said
from core import composer
assert "Nothing was built" in composer.write_cad("", w) and "approve the spec" in composer.write_cad("", w)
print("ok: a CAD waiting for the spec's approval says so plainly")

# 14. Real runs 2026-12-16, as pairs.
# "no" (to "anything else?") is not an approval; "no, that's fine, go ahead" is.
n2 = Project(id="no-is-no", path="part")
n2.status.update(config="approved", tree="approved")
n2.sections["spec"] = {f: {"value": "x", "status": "given"} for f in Spec.model_fields}
# The meaning decides (a small model reads the question and the reply), not a word list: pair.
anything = {"role": "assistant", "content": "Anything else you'd like to change?"}
replies += [(GEMMA, {"content": "NO\n'no' answers 'anything else?', it does not approve the spec."})]
said = orchestrator.run_tool("approve", {"stage": "spec", "user_words": "no"}, [anything, {"role": "user", "content": "no "}], n2)
assert said.startswith("Not approved: 'no' answers") and "Shall I approve the specification" in said, said
assert "anything else" in sent[-1]["messages"][-1]["content"].lower()         # the judge saw the question
assert n2.status["spec"] != "approved"
replies += [(GEMMA, {"content": "YES\nthey say go ahead"})]
assert "The user approved spec" in orchestrator.run_tool("approve", {"stage": "spec", "user_words": "no, that's fine, go ahead"},
                                                         [anything, {"role": "user", "content": "no, that's fine, go ahead"}], n2)
# A second "updated" with nothing changed reaches the user only with the code's note; a real change gets none.
orchestrator.RUN["write_spec"] = lambda args, conversation, project, level: (_ for _ in ()).throw(RuntimeError("could not pass the code check: x"))
s2 = Project(id="second-claim", path="part")
s2.status.update(config="approved", tree="approved")
replies += [(QWEN, {"content": "Updated to 25 mm."}), (QWEN, call_spec), (QWEN, {"content": "I've updated it to 25 mm."})]
assert respond("25 mm is okay", [], s2).endswith("(From the code: nothing was changed in this step.)") and not replies
orchestrator.RUN["write_spec"] = lambda args, conversation, project, level: "Spec written (design version 5)."
replies += [(QWEN, {"content": "Updated to 25 mm."}), (QWEN, call_spec), (QWEN, {"content": "I've updated it to 25 mm."})]
assert not respond("25 mm is okay", [], Project(id="real-change", path="part", status={**s2.status})).endswith("this step.)") and not replies
# Only the user can say which question a short answer answered: ask them, never "try again".
orchestrator.RUN["write_spec"] = lambda args, conversation, project, level: (_ for _ in ()).throw(RuntimeError(
    "spec_specialist could not pass the code check: load_case, safety_factor: the evidence 'yes' is also used for "
    "load_case and safety_factor and doesn't state this value. Quote ..."))
said = orchestrator.run_tool("write_spec", {}, [], s2)
assert "Only the user can settle this" in said and "load_case, safety_factor" in said and "try again" not in said.split("Never")[0]
# After the spec is approved with no model, the status says: call write_cad now.
assert "Call write_cad now" in orchestrator.cad_status(Project(id="cad-now"))
print("ok: 'no' is no approval, a second false claim is flagged, user-only questions go to the user, CAD is called")

# Check 6 (real run 2026-12-16: 'try again' re-ran write_config after write_spec failed), as a pair: the status
# names the failed tool until it succeeds; then the line is gone.
t = Project(id="try-again", path="part")
t.record("code", "orchestrator", "failed tool", "write_spec")
assert "Last time write_spec failed" in orchestrator.design_status(t)
t.record("write_spec", "orchestrator", "tool_result", "Spec written (design version 3).")
assert "Last time" not in orchestrator.design_status(t)
print("ok: after a failure the status names the tool to re-run; after it succeeds, nothing")

# Real run 2026-12-16 (as a pair): pasted log lines get a question and no model call; normal text goes on.
lg = Project(id="a5521749")
before = len(replies)
reply = respond("[2ba34fe5] user -> orchestrator [ask] try again [2ba34fe5] orchestrator -> write_cad [tool_call] x", [], lg)
assert "session 2ba34fe5" in reply and "Saved sessions" in reply and len(replies) == before, reply
assert any(e.action == "pasted log" for e in lg.log)
assert orchestrator.pasted_log("a bracket [60 x 60 mm] for a drone -> under the frame", lg) == ""
replies += [(QWEN, {"content": "ok"})]
respond("hello", [{"role": "user", "content": "[2ba34fe5] user -> orchestrator [ask] x"}, {"role": "assistant", "content": "?"}], lg)
assert "2ba34fe5" not in json.dumps(sent[-1]["messages"])          # an old pasted log is not sent to the model
print("ok: pasted log lines are asked about, never used as the user's words")

# Real run 2026-12-16 (as a pair): a click with a digit, or a turn where a tool ran, gets no spec nudge; the
# user's own number with no tool still does.
sp = Project(id="spec-nudge", path="part")
sp.status.update(config="approved", tree="approved", spec="approved")
assert orchestrator._nudge("Please confirm.", set(), sp, "I picked the Concept 1 design.") is None
assert orchestrator._nudge("Done.", {"write_cad"}, sp, "start the cad, size 200 mm") is None
assert orchestrator._nudge("Sure.", set(), sp, "make the size limit 200 mm")[1] == "answered without write_spec in the spec stage"
assert "at ANY stage, even after manufacturing" in orchestrator.ORCHESTRATOR and "write_spec FIRST, then write_cad" in orchestrator.ORCHESTRATOR
print("ok: clicks and turns with a tool get no spec nudge; reshaping always goes to write_cad")

# Real run 2026-12-20 (as a pair): questions only about fields that exist. A missing size limit or finish is
# never listed as 'still missing'; a missing quantity is. The level rules say to ask nothing else.
from core.levels import rules
st = Project(id="never-asked", path="part")
st.status.update(config="approved", tree="approved")
st.sections["spec"] = {n: {"value": "x", "status": "given"} for n in Spec.model_fields}
st.sections["spec"].update(size_limit={"status": "missing"}, finish={"status": "missing"})
assert "Nothing missing" in orchestrator.design_status(st)
st.sections["spec"]["quantity"] = {"status": "missing"}
assert "Still missing: quantity." in orchestrator.design_status(st)
assert "Ask ONLY about the fields the design status lists" in rules("Beginner")
print("ok: only real, askable fields are asked about")

# Real run 2026-12-21 (baac3509), as a pair: in the CAD stage "not L yet" with no tool call is sent back to call
# write_cad; a plain question ("what material is it?") is answered without a tool.
cadp = Project(id="cad-change", path="part")
cadp.status.update(config="approved", tree="approved", spec="approved")
ran = []
orchestrator.RUN["write_cad"] = lambda args, conversation, project, level: ran.append(args) or "Model built."
replies += [(QWEN, {"content": "The tool is still working on the L."}), (GEMMA, {"content": "YES\nasks for an L"}),
            (QWEN, {"tool_calls": [{"function": {"name": "write_cad", "arguments": {"reason": "L", "mode": "change"}}}]}),
            (QWEN, {"content": "Built a new model."})]
respond("not L yet", [], cadp)
assert ran and not replies and any(e.detail.startswith("the user asked to change") for e in cadp.log)
replies += [(QWEN, {"content": "It is EN AW-2007."})]
assert respond("what material is it?", [], cadp).startswith("It is EN AW-2007.") and not replies and len(ran) == 1
print("ok: CAD-stage words that ask for a change reach write_cad; questions are just answered")
