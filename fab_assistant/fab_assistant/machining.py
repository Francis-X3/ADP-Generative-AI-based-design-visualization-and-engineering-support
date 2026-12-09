"""
Machining calculations, done by code (never by the model).

Milling:  n = 1000 * vc / (pi * D_tool)       vf = n * z * fz
Turning:  n = 1000 * vc / (pi * D_workpiece)  vf = n * f
Speeds are limited to the machine maximum. Every value carries its source.
Starting point inside each catalogue range: lower quarter (conservative).
"""

import json
import math
from pathlib import Path
from typing import Optional

LIB_FILE = Path(__file__).with_name("tools_library.json")
RANGE_POSITION = 0.25          # 0 = bottom of the catalogue range, 1 = top


def load_library(path: Path = LIB_FILE) -> dict:
    return json.loads(path.read_text())


def load_tools(path: Path = LIB_FILE) -> list[dict]:
    return load_library(path)["tools"]


def match_material(text: str, library: dict) -> Optional[str]:
    """Map free text like 'aluminium 6060' or '310 stainless' to a library group."""
    t = text.lower()
    for key, info in library["materials"].items():
        if any(m in t for m in info["matches"]):
            return key
    return None


def pick(rng: list[float]) -> float:
    lo, hi = rng
    return lo + RANGE_POSITION * (hi - lo)


def source_of(tool: dict) -> str:
    return f"tool library '{tool['id']}' ({tool['data_status']})"


def tools_for(library: dict, operation: str, material: str, process: str) -> list[dict]:
    return [t for t in library["tools"]
            if operation in t["operations"] and process in t["compatible_processes"]
            and material in t["cutting_data"]]


def limit_rpm(n: float, rpm_max: Optional[float], diameter: float,
              vc: float, notes: list[str]) -> tuple[float, float]:
    if rpm_max and n > rpm_max:
        vc_new = rpm_max * math.pi * diameter / 1000
        notes.append(f"Spindle speed limited to the machine maximum of {rpm_max:.0f} rpm; "
                     f"cutting speed reduced from {vc:.0f} to {vc_new:.0f} m/min")
        return rpm_max, vc_new
    return n, vc


def milling_parameters(tool: dict, material: str, machine: dict) -> dict:
    d = tool["cutting_data"][material]
    vc, fz = pick(d["vc_m_min"]), pick(d["fz_mm"])
    D, z = tool["diameter_mm"], tool["flutes"]
    notes: list[str] = []
    n, vc = limit_rpm(1000 * vc / (math.pi * D), machine.get("spindle_rpm_max"), D, vc, notes)
    vf = n * z * fz
    feed_max = machine.get("feed_max_mm_min")
    if feed_max and vf > feed_max:
        notes.append(f"Feed limited to the machine maximum of {feed_max} mm/min")
        vf = feed_max
    src = source_of(tool)
    return {"tool_id": tool["id"],
            "tool": f"{D} mm {z}-flute {tool['type'].replace('_', ' ')}, {tool['tool_material']}",
            "cutting_speed_m_min": {"value": round(vc), "source": src},
            "feed_per_tooth_mm": {"value": round(fz, 3), "source": src},
            "spindle_speed_rpm": {"value": round(n), "source": "calculated: n = 1000*vc/(pi*D)"},
            "feed_rate_mm_min": {"value": round(vf), "source": "calculated: vf = n*z*fz"},
            "notes": notes}


def turning_parameters(tool: dict, material: str, diameter: float, machine: dict) -> dict:
    d = tool["cutting_data"][material]
    vc, f = pick(d["vc_m_min"]), pick(d["f_mm_rev"])
    notes: list[str] = []
    n, vc = limit_rpm(1000 * vc / (math.pi * diameter), machine.get("spindle_rpm_max"),
                      diameter, vc, notes)
    src = source_of(tool)
    return {"tool_id": tool["id"], "tool": tool["description"],
            "at_diameter_mm": diameter,
            "cutting_speed_m_min": {"value": round(vc), "source": src},
            "feed_mm_rev": {"value": round(f, 3), "source": src},
            "spindle_speed_rpm": {"value": round(n), "source": "calculated: n = 1000*vc/(pi*D)"},
            "feed_rate_mm_min": {"value": round(n * f), "source": "calculated: vf = n*f"},
            "notes": notes}


def turning_passes(start_d: float, end_d: float, rough_ap_max: float,
                   finish_allowance: float = 0.5) -> dict:
    """Split the radial stock into equal roughing passes plus one finishing pass."""
    stock = (start_d - end_d) / 2
    rough_stock = max(stock - finish_allowance, 0)
    n_rough = math.ceil(rough_stock / rough_ap_max) if rough_stock > 0 else 0
    return {"radial_stock_mm": round(stock, 2),
            "roughing_passes": n_rough,
            "roughing_depth_per_pass_mm": round(rough_stock / n_rough, 2) if n_rough else 0,
            "finishing_depth_mm": round(min(finish_allowance, stock), 2),
            "source": "calculated from diameters and the insert's maximum depth of cut"}


def groove_plan(width: float, insert_width: float, spacing: Optional[float],
                length: Optional[float]) -> dict:
    plunges = math.ceil(width / insert_width)
    plan = {"plunges_per_groove": plunges,
            "method": f"{plunges} side-by-side plunges with the {insert_width:g} mm insert, "
                      "then one finishing pass across the groove bottom",
            "source": "calculated from groove width and insert width"}
    if spacing is not None and length:
        plan["max_grooves_if_starting_flush_with_end"] = int((length + spacing) // (width + spacing))
    return plan


if __name__ == "__main__":
    lib = load_library()
    mat = match_material("aluminium 6060", lib)
    for t in tools_for(lib, "pocket", mat, "milling"):
        p = milling_parameters(t, mat, {"spindle_rpm_max": 12000})
        print(p["tool"], p["spindle_speed_rpm"]["value"], "rpm",
              p["feed_rate_mm_min"]["value"], "mm/min", p["notes"])
    ss = match_material("310 stainless steel", lib)
    rough = tools_for(lib, "rough_turn", ss, "turning")[0]
    print(turning_passes(60, 50, rough["cutting_data"][ss]["ap_max_mm"]))
    p = turning_parameters(rough, ss, 60, {"spindle_rpm_max": 4000})
    print(p["spindle_speed_rpm"], p["feed_mm_rev"])
    print(groove_plan(20, 3, 20, 300))
