"""Self-check for the configuration stage (step b), with fake models. Run: python test_configuration.py"""
import io
import json
import urllib.request

from core.agents import write_config
from core.configuration import Mission, check_mission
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
said = "I want a drone that films my farm for 40 min. It carries a GoPro of 150 g and starts from my small yard."
talk = [{"role": "user", "content": said}]


def given(value, quote, **extra):
    return {"value": value, "status": "given", "evidence": quote, **extra}


mission = {"payload": given("GoPro", "a GoPro"), "payload_mass": given(150, "150 g", unit="g"),
           "endurance": given("40 min", "for 40 min"), "takeoff_landing": given("small yard", "my small yard"),
           "hover": {"value": "yes", "status": "estimated", "evidence": "filming a farm needs holding still"}}
ranked = [{"type": "quadplane", "reason": "hovers in the yard, efficient for 40 min"},
          {"type": "hexacopter", "reason": "hovers, simpler, but 40 min is long for a multirotor"}]


def answer(fields: dict, options=(), why="") -> str:
    return json.dumps({**fields, "options": list(options), "recommended_reason": why})


# 1. No way in yet: the specialist is not even called.
assert "choose_path" in write_config(talk, Project(id="nowhere")) and not replies

# 2. The way in: wrong values refused; can't switch once the configuration has started.
p = Project(id="farm")
assert "needs path" in choose_path({"path": "plane"}, p) and p.path is None
assert "recorded: drone" in choose_path({"path": "drone", "reason": "a drone that films"}, p)
assert "Configuration: not started" in design_status(p)

# 3. Path 1, mission complete. The code check catches a fixed wing (can't hover) and an unknown type;
#    the fix passes, Gemma agrees, options + the recommended pick are written.
bad = [{"type": "fixed wing", "reason": "long range"}, {"type": "blimp", "reason": "floats"}]
replies += [(QWEN, answer(mission, bad, "range")), (QWEN, answer(mission, ranked, "hover + 40 min")),
            (GEMMA, "AGREE")]
report = write_config(talk, p)
assert not replies and "recommended quadplane" in report, report
assert p.sections["config"]["chosen"] == "quadplane" and len(p.sections["config"]["options"]) == 2
assert "options ready" in design_status(p) and "BOM tree: waits for the configuration" in design_status(p)
assert "already started" in choose_path({"path": "part"}, p) and p.path == "drone"
rejects = [e.detail for e in p.log if e.action == "reject"]
assert "'fixed wing' can't hover" in rejects[0] and "'blimp' is not in the configurations list" in rejects[0]

# 4. The user's own pick survives a rebuild; then the user approves.
p.set("config", "chosen", "hexacopter", by="user", why="picked in the configuration options")
replies += [(QWEN, answer(mission, ranked, "hover + 40 min")), (GEMMA, "AGREE")]
write_config(talk + [{"role": "user", "content": "ok"}], p)
assert p.sections["config"]["chosen"] == "hexacopter"
p.approve("config")
assert "Configuration: approved (hexacopter)" in design_status(p)

# 5. Options while a mission fact is still missing are refused by code.
half = Mission.model_validate_json(answer({**mission, "endurance": {"status": "missing"}}, ranked, "x"))
assert any("leave them empty while endurance" in e for e in check_mission(half, said))

# 6. Path 2: the user's drone is recorded, not designed; code approves it once nothing is missing.
q = Project(id="gopro")
choose_path({"path": "part"}, q)
mine = "I need a GoPro mount for my 5 inch quad"
own = {"drone_type": {"value": "quadcopter", "status": "estimated", "evidence": "'5 inch quad' is a quadcopter"},
       "drone_size": given("5 inch", "5 inch"), "part": given("GoPro mount", "GoPro mount")}
replies += [(QWEN, json.dumps(own)), (GEMMA, "AGREE")]
report = write_config([{"role": "user", "content": mine}], q)
assert q.status["config"] == "approved" and "call write_tree" in report, report
assert "Configuration: approved (quadcopter)" in design_status(q)

print("ok: way in, path 1 options checked by code (hover, known types), user pick kept, path 2 recorded")
