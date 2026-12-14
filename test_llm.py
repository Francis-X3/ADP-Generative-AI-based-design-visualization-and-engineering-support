"""Self-check for core/llm.py without any model: a fake Ollama records what we send
and answers with a canned reply. Run: python test_llm.py"""
import io
import json
import urllib.error
import urllib.request

from core.llm import ask, chat, tool
from core.schemas import Spec, parse
from core.state import Project

sent, replies = [], []


def fake_urlopen(request, timeout):
    sent.append(json.loads(request.data))
    reply = replies.pop(0)
    if isinstance(reply, Exception):
        raise reply
    return io.BytesIO(json.dumps(reply if "message" in reply else {"message": reply}).encode())


urllib.request.urlopen = fake_urlopen
p = Project(id="llm-test")

# 1. Form: the schema goes to Ollama as "format", and the answer fits our Spec.
spec_json = json.dumps({name: {"status": "missing"} for name in Spec.model_fields})
replies.append({"role": "assistant", "content": spec_json})
answer = ask("spec_specialist", "fill the spec", p, schema=Spec.model_json_schema())
assert sent[-1]["format"]["title"] == "Spec" and sent[-1]["think"] is False
assert sent[-1]["options"]["num_predict"] == 1500          # its own cap: a full spec is ~600-730 tokens
assert parse(answer)[0] is not None

# 2. Tools: the model asks for a call; we get it back and it is logged.
write_spec = tool("write_spec", "Hand the chat to the spec specialist", reason="why now")
replies.append({"role": "assistant", "content": "",
                "tool_calls": [{"function": {"name": "write_spec", "arguments": {"reason": "user gave enough"}}}]})
message = chat("orchestrator", "it's for my GoPro", p, tools=[write_spec])
assert sent[-1]["tools"][0]["function"]["parameters"]["required"] == ["reason"]
assert message["tool_calls"][0]["function"]["name"] == "write_spec"
assert p.log[-1].action == "tool_call" and "write_spec" in p.log[-1].detail

# 3. History: image paths and audio from chat.json are not sent; tool turns are kept.
# prompt=None continues after a tool result without a new user turn.
history = [{"role": "user", "content": "hi", "images": ["sessions/x/a.png"], "audio": "a.wav"},
           message, {"role": "tool", "tool_name": "write_spec", "content": "spec written"}]
replies.append({"role": "assistant", "content": "Done, have a look on the left."})
assert ask("orchestrator", None, p, history=history) == "Done, have a look on the left."
msgs = sent[-1]["messages"]
assert "images" not in msgs[0] and "audio" not in msgs[0]
assert msgs[1]["tool_calls"] and msgs[2]["tool_name"] == "write_spec" and len(msgs) == 3

# 4. Ollama's own error reason reaches the user.
replies.append(urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b'{"error":"model not found"}')))
try:
    ask("auditor", "x", p)
    raise AssertionError("no error raised")
except RuntimeError as error:
    assert "model not found" in str(error)

# 5. An answer cut at the token limit is logged as 'cut', so a slow or looping model shows in the call log.
replies.append({"message": {"role": "assistant", "content": '{"object": {"val'}, "done_reason": "length"})
ask("bom_specialist", "compare", p)
assert sent[-1]["options"]["num_predict"] == 4096 and p.log[-2].action == "cut"     # its own cap, no thinking

from core.llm import AGENTS
assert AGENTS["spec_specialist"]["max_tokens"] == 1500 and AGENTS["config_specialist"]["max_tokens"] == 800
print(f"ok: form, tool call, history, errors, token cap; {len(p.log)} log entries")
