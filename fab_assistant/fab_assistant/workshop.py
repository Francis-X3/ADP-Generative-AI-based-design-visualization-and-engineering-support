"""
Workshop floor plan with the manufacturing steps placed on the machines.

    build_steps(manufacturing_output)  -> numbered steps, each tied to a machine_id
    render_html(steps)                 -> self-contained HTML (SVG plan + step panel)

Layout comes from workshop_layout.json (machine_id must match machines.json).
Clicking a machine on the plan shows its steps; nothing is sent back to Python.
"""

import html
import json
from pathlib import Path

LAYOUT_FILE = Path(__file__).with_name("workshop_layout.json")
SCALE = 30                     # pixels per metre in the drawing

OP_NAMES = {"rough_turn": "Rough turning", "finish_turn": "Finish turning",
            "groove": "Grooving", "pocket": "Pocket milling", "slot": "Slot milling",
            "contour": "Contour milling", "face_mill": "Face milling", "drill": "Drilling"}


def load_layout(path: Path = LAYOUT_FILE) -> dict:
    return json.loads(path.read_text())


def _val(params: dict, key: str):
    v = params.get(key)
    return v.get("value") if isinstance(v, dict) else None


def build_steps(manufacturing: dict) -> list[dict]:
    """Turn the approved manufacturing output into one numbered sequence.

    Order: printing and laser jobs first (they run unattended, so start them early),
    then the machining operations in their planned order.
    """
    steps = []
    for p in manufacturing.get("other_processes") or []:
        details = list(p.get("steps", []))
        details += [f"Setting: {s['name']} = {s['value']} {s['unit']} ({s['source']})"
                    for s in p.get("settings", [])]
        details += [f"Check: {c}" for c in p.get("checks_after_production", [])]
        steps.append({"machine_id": p["machine_id"], "part": p["part_id"],
                      "title": f"Produce {p['part_id']}", "details": details})

    plan = manufacturing.get("machining")
    if plan and "error" not in plan:
        mid = plan["machine"]["id"]
        for op in plan.get("operations", []):
            pr = op.get("parameters", {})
            d = []
            if pr.get("tool"):
                d.append(f"Tool: {pr['tool']}")
            if pr.get("at_diameter_mm"):
                d.append(f"At diameter: {pr['at_diameter_mm']} mm")
            for key, label, unit in [("spindle_speed_rpm", "Spindle speed", "rpm"),
                                     ("feed_rate_mm_min", "Feed rate", "mm/min"),
                                     ("cutting_speed_m_min", "Cutting speed", "m/min"),
                                     ("feed_mm_rev", "Feed", "mm/rev"),
                                     ("feed_per_tooth_mm", "Feed per tooth", "mm")]:
                if _val(pr, key) is not None:
                    d.append(f"{label}: {_val(pr, key)} {unit}")
            passes = op.get("passes")
            if passes:
                d.append(f"{passes['roughing_passes']} roughing pass(es) of "
                         f"{passes['roughing_depth_per_pass_mm']} mm, finishing "
                         f"{passes['finishing_depth_mm']} mm")
            if op.get("groove_plan"):
                d.append(op["groove_plan"]["method"])
            d += [f"Note: {n}" for n in pr.get("notes", [])]
            steps.append({"machine_id": mid, "part": plan["material"]["as_given"],
                          "title": OP_NAMES.get(op["operation"], op["operation"]),
                          "details": d})
        warnings = plan.get("warnings", [])
    else:
        warnings = []

    for i, s in enumerate(steps, 1):
        s["no"] = i
    if steps:
        steps[0]["general_warnings"] = warnings
    return steps


TEMPLATE = """<!doctype html><html><head><meta charset="utf-8"><style>
:root{--bg:#fff;--fg:#1f2328;--muted:#6e7781;--line:#d0d7de;--zone:#f6f8fa;
 --st:#eef2f7;--st-on:#dbe8ff;--accent:#2563eb;--badge-fg:#fff;--warn:#9a6700}
@media (prefers-color-scheme:dark){:root{--bg:#0e1117;--fg:#e6edf3;--muted:#8b949e;
 --line:#30363d;--zone:#161b22;--st:#1f2630;--st-on:#1d3557;--accent:#4c8dff;--warn:#d29922}}
body{margin:0;font:14px system-ui,sans-serif;background:var(--bg);color:var(--fg)}
.wrap{display:flex;gap:16px;flex-wrap:wrap}
.plan{flex:2 1 520px;min-width:0}.panel{flex:1 1 260px;border:1px solid var(--line);
 border-radius:8px;padding:12px;max-height:__H__px;overflow:auto}
svg{width:100%;height:auto;display:block}
.zone{fill:var(--zone);stroke:var(--line)}.zlabel{fill:var(--muted);font-size:12px}
.st rect{fill:var(--st);stroke:var(--line);stroke-width:1.5;cursor:default}
.st.has rect{stroke:var(--accent);cursor:pointer}.st.sel rect{fill:var(--st-on);stroke-width:3}
.st text{fill:var(--fg);font-size:12px;pointer-events:none}
.badge circle{fill:var(--accent)}.badge text{fill:var(--badge-fg);font-size:11px;
 font-weight:600;pointer-events:none}
h3{margin:0 0 4px;font-size:15px}.muted{color:var(--muted);font-size:12px}
.step{border-top:1px solid var(--line);padding:8px 0}.step b{color:var(--accent)}
ul{margin:4px 0 0 18px;padding:0}.warn{color:var(--warn);font-size:12px;margin-top:8px}
</style></head><body><div class="wrap"><div class="plan">__SVG__</div>
<div class="panel" id="panel"></div></div><script>
const DATA=__DATA__;
const esc=s=>String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function show(id){
 document.querySelectorAll('.st').forEach(e=>e.classList.toggle('sel',e.dataset.id===id));
 const st=DATA.stations[id];const steps=DATA.steps.filter(s=>s.machine_id===id);
 let h=`<a href="#" id="back" class="muted">&larr; Full sequence</a><h3>${esc(st?st.label:id)}</h3><div class="muted">${esc(id)} · ${steps.length} step(s)</div>`;
 if(!steps.length)h+='<p class="muted">No steps on this machine.</p>';
 for(const s of steps){h+=`<div class="step"><b>Step ${s.no}</b> ${esc(s.title)}
  <div class="muted">Part: ${esc(s.part)}</div><ul>${s.details.map(d=>`<li>${esc(d)}</li>`).join('')}</ul></div>`}
 document.getElementById('panel').innerHTML=h;
 document.getElementById('back').onclick=e=>{e.preventDefault();
  document.querySelectorAll('.st').forEach(x=>x.classList.remove('sel'));overview();};}
function overview(){let h='<h3>Sequence</h3><div class="muted">Click a highlighted machine for its steps.</div>';
 for(const s of DATA.steps){const st=DATA.stations[s.machine_id];
  h+=`<div class="step"><b>Step ${s.no}</b> ${esc(s.title)}<div class="muted">${esc(st?st.label:s.machine_id)}</div></div>`}
 for(const w of DATA.warnings)h+=`<div class="warn">${esc(w)}</div>`;
 document.getElementById('panel').innerHTML=h;}
document.querySelectorAll('.st.has').forEach(e=>e.addEventListener('click',()=>show(e.dataset.id)));
overview();
</script></body></html>"""


def render_html(steps: list[dict], layout: dict | None = None) -> tuple[str, int]:
    """Return (html, height in px) for st.components.v1.html."""
    layout = layout or load_layout()
    hall = layout["hall"]
    W, H = hall["width_m"] * SCALE, hall["depth_m"] * SCALE
    on_plan = {s["machine_id"] for s in layout["stations"]}
    by_machine: dict[str, list[int]] = {}
    for s in steps:
        by_machine.setdefault(s["machine_id"], []).append(s["no"])

    parts = [f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" role="img">'
             f'<title>{html.escape(hall["name"])}</title>'
             f'<rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="6" '
             'fill="none" stroke="currentColor" stroke-opacity=".3"/>']
    for z in layout.get("zones", []):
        x, y = z["x"] * SCALE, z["y"] * SCALE
        parts.append(f'<rect class="zone" x="{x}" y="{y}" width="{z["w"] * SCALE}" '
                     f'height="{z["h"] * SCALE}" rx="6"/><text class="zlabel" x="{x + 8}" '
                     f'y="{y + 16}">{html.escape(z["name"])}</text>')
    for st in layout["stations"]:
        x, y, w, h = (st[k] * SCALE for k in ("x", "y", "w", "h"))
        nums = by_machine.get(st["machine_id"], [])
        cls = "st has" if nums else "st"
        parts.append(f'<g class="{cls}" data-id="{html.escape(st["machine_id"])}">'
                     f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6"/>'
                     f'<text x="{x + w / 2}" y="{y + h / 2 + 4}" text-anchor="middle">'
                     f'{html.escape(st["label"])}</text></g>')
        for i, n in enumerate(nums):            # numbered badges along the top edge
            cx, cy = x + 14 + i * 26, y - 2
            parts.append(f'<g class="badge"><circle cx="{cx}" cy="{cy}" r="11"/>'
                         f'<text x="{cx}" y="{cy + 4}" text-anchor="middle">{n}</text></g>')
    parts.append("</svg>")

    warnings = list(steps[0].get("general_warnings", [])) if steps else []
    missing = sorted(set(by_machine) - on_plan)
    if missing:
        warnings.insert(0, f"Not on the floor plan: {', '.join(missing)} (add to "
                           "workshop_layout.json)")
    data = {"steps": steps, "warnings": warnings,
            "stations": {s["machine_id"]: s for s in layout["stations"]}}
    payload = json.dumps(data).replace("</", "<\\/")
    height = max(int(H) + 40, 420)
    page = (TEMPLATE.replace("__SVG__", "".join(parts)).replace("__DATA__", payload)
            .replace("__H__", str(height - 20)))
    return page, height
