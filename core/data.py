"""Lab data that agents and code checks look up. Three CSV files in data/, editable in Excel:
  flowfactory_materials.csv  copied 1:1 from the FlowFactory sheet (the real lab data)
  machines.csv               machine sizes from manufacturer specs; confirmed=no until checked against FlowFactory
  reference.csv              density per material: reference values, NOT FlowFactory
  hardware.csv               screws, nuts, inserts, standoffs (mass): approx. values, NOT FlowFactory
  method_rules.csv           per method: min wall, hole oversize, edge distance, inside radius (rules of thumb)
Agents never invent these numbers: code looks them up and calculates.
Quick check after editing a file:  python -m core.data
"""
import csv
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

# FlowFactory category -> manufacturing method
PROCESS = {"Additive Filaments": "3D printing", "Raw Stock (Profiles)": "milling", "Machining Metals": "milling",
           "Laser Materials": "laser cutting", "Coating Powder": "powder coating"}
# Words in the user's text that name a method
PROCESS_WORDS = {"3D printing": ("print", "fdm", "3d"), "milling": ("mill", "cnc", "machin"),
                 "laser cutting": ("laser",), "powder coating": ("coat", "powder")}


# FlowFactory materials that need no density: not used for drone parts, or a finish, not a part.
NO_REFERENCE = {"Inorganics (Silicon, Ceramics, Semiconductors)",
                "Powder Paint (Standard: Red, Green, White, Blue, Black)"}


def _read(name: str) -> list[dict]:
    with open(DATA / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _number(text: str) -> float | None:
    return float(text) if text.strip() else None


def _words(text: str, word: str) -> bool:
    """Is `word` in `text` as a whole word (case ignored)?"""
    return re.search(rf"(?<![\w-]){re.escape(word.lower())}(?![\w-])", text.lower()) is not None


def names(material: str) -> list[str]:
    """'PETG / ASA / ABS/ TPU' -> PETG, ASA, ABS, TPU.  'Aluminium Alloy EN AW-2007 (...)' -> also 'Aluminium'."""
    parts = [p.strip() for p in re.split(r"[/,()]", material) if p.strip() not in ("", "e.g.")]
    return parts + [p.split()[0] for p in parts if " " in p]


@lru_cache(maxsize=1)
def materials() -> list[dict]:
    """FlowFactory rows, each with its method and the machines that can process it."""
    return [{**row, "process": PROCESS[row["category"]],
             "machines": [m.strip() for m in row["equipment"].split(",")]}
            for row in _read("flowfactory_materials.csv")]


@lru_cache(maxsize=1)
def machines() -> dict[str, dict]:
    return {row["machine"]: {**row, **{k: _number(row[k]) for k in ("x_mm", "y_mm", "z_mm")}}
            for row in _read("machines.csv")}


@lru_cache(maxsize=1)
def reference() -> list[dict]:
    return [{**row, **{k: _number(row[k]) for k in ("density_g_cm3", "E_mpa", "strength_mpa", "across_layers")}}
            for row in _read("reference.csv")]


def properties(material: str, process: str) -> dict | None:
    """Stiffness and strength for CAD/FEA (2026-12-14, user: typical values, the user confirms them).
    3D printing: the strength across the layers counts, because the print direction isn't known before CAD."""
    ref = material_data(material)
    if not ref or ref["strength_mpa"] is None:
        return None
    printed = process == "3D printing" and ref["across_layers"]
    strength = round(ref["strength_mpa"] * (ref["across_layers"] if printed else 1), 1)
    note = f", x {ref['across_layers']:g} across the print layers" if printed else ""
    return {"material": ref["material"], "E_mpa": ref["E_mpa"], "strength_mpa": strength,
            "evidence": f"{ref['strength_mpa']:g} MPa{note}; {ref['source']}"}


@lru_cache(maxsize=1)
def method_rules() -> dict[str, dict]:
    """Per method: minimum wall, hole oversize, hole edge distance (x hole diameter), inside corner radius."""
    return {r["process"]: {**r, **{k: float(v) for k, v in r.items() if k not in ("process", "source")}}
            for r in _read("method_rules.csv")}


ANY = "any method"
DEFAULT_MATERIAL = {"3D printing": "PETG", "milling": "Aluminium", "laser cutting": "Structural Steel"}
METAL_WORDS = {"Aluminium": ("aluminium", "aluminum", "alu", "metal"), "Structural Steel": ("steel",)}     # CAD before the method is chosen (2026-12-16, user: spec -> CAD -> manufacturing)


def rules(process: str) -> dict:
    """The method's rules, or for ANY the design rules every method can make: the strictest wall, hole edge
    distance and safety margin; holes nominal and corners sharp (the chosen method adds its own later)."""
    if process != ANY:
        return method_rules()[process]
    every = method_rules().values()
    return {"process": ANY, "min_wall_mm": max(r["min_wall_mm"] for r in every), "hole_extra_mm": 0.0,
            "edge_factor": max(r["edge_factor"] for r in every), "min_inside_radius_mm": 0.0,
            "margin": max(r["margin"] for r in every),
            "source": "strictest of all methods (data/method_rules.csv), so any method can make it"}


@lru_cache(maxsize=1)
def choice_words() -> re.Pattern:
    """Words that name a method or material, from the lab's own files (methods, FlowFactory and reference
    materials, the tree's material classes): the auditor may not overrule the user's pick (2026-12-16)."""
    from core.tree import MATERIAL_CLASSES
    words = {w for p, ws in PROCESS_WORDS.items() for w in (*ws, p.split()[0])} | set(MATERIAL_CLASSES)
    for r in [*materials(), *reference()]:
        words |= {w.lower() for w in re.findall(r"[A-Za-z]{3,}", r["material"].split(" (")[0])}
    words -= {"and", "the", "for", "with", "standard", "alloy"}
    return re.compile(r"\b(" + "|".join(sorted(map(re.escape, words), key=len, reverse=True)) + r")\w*", re.I)


def design_material(made_with: str) -> tuple[str, str, str, bool]:
    """(material, its method, why, named) for the CAD before the manufacturing page. named: the user chose this
    method or material, so the CAD uses that method's rules (user 2026-12-16: "use my method"). Otherwise PETG as
    printed, the weakest common choice, and the CAD keeps to rules every method can make."""
    text = made_with or ""
    methods = [p for p, words in PROCESS_WORDS.items() if p != "powder coating" and any(w in text.lower() for w in words)]
    ref = material_data(text) or next((material_data(m) for m, words in METAL_WORDS.items()
                                       if any(_words(text, w) for w in words)), None)
    if ref and ref["strength_mpa"] is not None:
        rows = find(text)
        process = rows[0]["process"] if rows else methods[0] if methods else \
            ("3D printing" if ref["across_layers"] else "milling")
        return ref["material"], process, f"the material from your words ({text})", True
    if len(methods) == 1:
        material = DEFAULT_MATERIAL[methods[0]]
        return material, methods[0], f"{methods[0]} from your words ({text}); no material named, so {material}", True
    return "PETG", "3D printing", "no method or material named yet: sized for printed PETG, the weakest common choice", False


@lru_cache(maxsize=1)
def hardware() -> dict[str, dict]:
    """Screws, nuts, inserts, standoffs the BOM may use, by id (e.g. 'screw_m3x8')."""
    return {row["id"]: {**row, "mass_g": float(row["mass_g"])} for row in _read("hardware.csv")}


@lru_cache(maxsize=1)
def mounting_patterns() -> list[dict]:
    """Common hole patterns per kind and size class. Looked up by the spec specialist; the user confirms."""
    return _read("mounting_patterns.csv")


@lru_cache(maxsize=1)
def load_cases() -> dict[str, dict]:
    """The load-case menu: case -> load factor (times the carried weight). Rules of thumb, not verified."""
    return {r["case"]: {**r, "factor": float(r["factor"])} for r in _read("load_cases.csv")}


@lru_cache(maxsize=1)
def bought_kinds() -> set[str]:
    """Every kind a 'buy' box in the BOM tree may have: electronics etc. plus the hardware catalog's kinds."""
    return {r["kind"] for r in _read("components.csv")} | {h["kind"] for h in hardware().values()}


def find(text: str) -> list[dict]:
    """FlowFactory rows a user's 'made_with' text refers to, e.g. '3D print, PETG' -> the filament row.
    If the text also names a method, only rows of that method are kept."""
    rows, seen = [], set()
    for r in materials():                          # one row per material (profile sizes: see profiles())
        if (r["process"], r["material"]) not in seen and any(_words(text, n) for n in names(r["material"])):
            seen.add((r["process"], r["material"]))
            rows.append(r)
    wanted = {p for p, words in PROCESS_WORDS.items() if any(w in text.lower() for w in words)}
    if not wanted:
        return rows
    return [r for r in rows if r["process"] in wanted] or rows


def options() -> str:
    """What the lab can make, in one line per method, e.g. for telling the user their choices."""
    by_process: dict[str, list[str]] = {}
    for r in materials():
        short = r["material"].split(" (")[0]
        if r["process"] != "powder coating" and short not in by_process.setdefault(r["process"], []):
            by_process[r["process"]].append(short)
    return "; ".join(f"{p}: {', '.join(m)}" for p, m in by_process.items())


def fits(size_mm: list[float], machine: str) -> bool | None:
    """Does a part of this size fit the machine in some orientation? None = machine size unknown."""
    m = machines().get(machine)
    if not m or None in (m["x_mm"], m["y_mm"], m["z_mm"]):
        return None
    return all(p <= w for p, w in zip(sorted(size_mm), sorted([m["x_mm"], m["y_mm"], m["z_mm"]])))


def material_data(text: str) -> dict | None:
    """Density for the first reference material named in the text."""
    return next((r for r in reference() if _words(text, r["material"])), None)


def mass(volume_cm3: float, text: str) -> float | None:
    """Mass (g) of a part from its volume and the reference density; None if the material is unknown."""
    ref = material_data(text)
    return round(volume_cm3 * ref["density_g_cm3"], 1) if ref else None


def profiles() -> list[tuple[float, float]]:
    """Aluminium profile cross-sections in stock (mm), e.g. (10, 25), from the FlowFactory sizes."""
    found = [re.match(r"(\d+) x (\d+) mm profile", r["size"]) for r in materials()]
    return sorted((float(m[1]), float(m[2])) for m in found if m)


def validate() -> list[str]:
    """Problems in the CSV files, as sentences. Run after every edit."""
    problems = [f"reference.csv: {r['material']} needs a density above 0"
                for r in reference() if r["density_g_cm3"] <= 0]
    problems += [f"reference.csv: {r['material']} needs E and strength above 0"
                 for r in reference() if not (r["E_mpa"] or 0) > 0 or not (r["strength_mpa"] or 0) > 0]
    problems += [f"hardware.csv: {h['id']} needs a mass above 0" for h in hardware().values() if h["mass_g"] <= 0]
    for row in materials():
        problems += [f"machines.csv: FlowFactory names {m!r}, but it is not listed"
                     for m in row["machines"] if m not in machines()]
        if row["material"] not in NO_REFERENCE and not material_data(row["material"]) \
                and not any(material_data(n) for n in names(row["material"])):
            problems.append(f"reference.csv: no density for FlowFactory material {row['material']!r}")
    return problems


if __name__ == "__main__":
    print("\n".join(validate()) or f"ok: {len(materials())} FlowFactory rows, {len(machines())} machines, "
                                    f"{len(reference())} reference materials, {len(profiles())} profiles")
