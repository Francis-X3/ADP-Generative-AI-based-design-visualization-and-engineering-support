"""Lab data that agents and code checks look up. CSV files in data/, editable in Excel:
  flowfactory_materials.csv  copied 1:1 from the FlowFactory sheet (the real lab data)
  FlowFactory_...csv         the lab's three FlowFactory sheets as exported; the tooling sheet is read as-is
  machines.csv               machine sizes, precision and limits from the FlowFactory machines sheet (2026-12-21)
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
    return {row["machine"]: {**row, **{k: _number(row[k]) for k in ("x_mm", "y_mm", "z_mm", "precision_mm")},
                             "not_for": [w.strip() for w in row["not_for"].split(";") if w.strip()],
                             "after": [w.strip() for w in row["after"].split(";") if w.strip()]}
            for row in _read("machines.csv")}


TOOLING = "FlowFactory_Materials_Machines_Tooling_Dataset.xlsx - Tooling & Tool Bits.csv"   # the lab's own sheet


@lru_cache(maxsize=1)
def tools() -> list[dict]:
    """The lab's tools, read as-is from its tooling sheet (2026-12-21). 'sizes' are the numbers of the
    'Specification / Range' column: a range (drills Ø2.8 to Ø12: [2.8, 12]), a list (nozzles) or one smallest
    size (end mills: [2]). No cutting values: the sheet has none, so none are made up."""
    return [{"name": r["Tool / Bit / Fixture"].strip(), "kind": r["Type / Sub-Category"].strip(),
             "spec": r["Specification / Range"].strip(), "machines": r["Compatible Machine"].strip(),
             "use": r["Primary Application / Function"].strip(),
             "sizes": [float(n) for n in re.findall(r"\d+(?:\.\d+)?", r["Specification / Range"])]}
            for r in _read(TOOLING)]


def tool(name: str) -> dict | None:
    """One tool by the start of its sheet name, e.g. tool('Twist Drills')."""
    return next((t for t in tools() if t["name"].lower().startswith(name.lower())), None)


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
    return {r["process"]: {**r, **{k: float(v) for k, v in r.items() if k not in ("process", "source", "default_material")}}
            for r in _read("method_rules.csv")}


ANY = "any method"


@lru_cache(maxsize=1)
def word_lists() -> dict[str, dict[str, tuple[str, ...]]]:
    """{kind: {name: words}} from data/words.csv: which words in the user's text name a method, a finish or a
    material (2026-12-16: moved from code, so a new method or material is a new row, not a code change)."""
    out: dict[str, dict] = {}
    for r in _read("words.csv"):
        out.setdefault(r["kind"], {})[r["name"]] = tuple(r["words"].lower().split())
    return out


def said(text: str, words: tuple[str, ...]) -> bool:
    """Does the text use one of these words, whole or with a plain ending ('printed', 'milling', 'machined')?
    Never inside another word: 'mill' is not in 'millimetre' (it was, as a plain substring, before 2026-12-16)."""
    return any(re.search(rf"\b{re.escape(w)}(?:e|es|s|ed|ing|er|ers)?\b", text, re.I) for w in words)


@lru_cache(maxsize=None)
def setting(name: str) -> float:
    """A judgement value from data/settings.csv (e.g. the gap code closes itself, concepts per round)."""
    return float(next(r["value"] for r in _read("settings.csv") if r["name"] == name))


def rules(process: str) -> dict:
    """The method's rules, or for ANY the design rules every method can make: the strictest wall, hole edge
    distance and safety margin; holes nominal and corners sharp (the chosen method adds its own later)."""
    if process != ANY:
        return method_rules()[process]
    every = method_rules().values()
    return {"process": ANY, "min_wall_mm": max(r["min_wall_mm"] for r in every), "hole_extra_mm": 0.0,
            "edge_factor": max(r["edge_factor"] for r in every), "min_inside_radius_mm": 0.0,
            "margin": max(r["margin"] for r in every), "max_sag_ratio": min(r["max_sag_ratio"] for r in every),
            "source": "strictest of all methods (data/method_rules.csv), so any method can make it"}


@lru_cache(maxsize=1)
def choice_words() -> re.Pattern:
    """Words that name a method or material, from the lab's own files (methods, FlowFactory and reference
    materials, the tree's material classes): the auditor may not overrule the user's pick (2026-12-16)."""
    from core.tree import MATERIAL_CLASSES
    lists = word_lists()
    words = {w for kind in ("method", "material") for p, ws in lists.get(kind, {}).items()
             for w in (*ws, p.split()[0].lower())} | set(MATERIAL_CLASSES)
    for r in [*materials(), *reference()]:
        words |= {w.lower() for w in re.findall(r"[A-Za-z]{3,}", r["material"].split(" (")[0])}
    words -= {"and", "the", "for", "with", "standard", "alloy"}
    # Whole words with plain endings only (real run 2026-12-16: 'non' matched 'nonsensical' and a correct
    # objection about the size limit was dropped).
    return re.compile(r"\b(" + "|".join(sorted(map(re.escape, words), key=len, reverse=True))
                      + r")(?:s|es|ed|ing|er|ers)?\b", re.I)


def design_material(made_with: str) -> tuple[str, str, str, bool]:
    """(material, its method, why, named) for the CAD before the manufacturing page. named: the user chose this
    method or material, so the CAD uses that method's rules (user 2026-12-16: "use my method"). Otherwise PETG as
    printed, the weakest common choice, and the CAD keeps to rules every method can make."""
    text = made_with or ""
    methods = [p for p, words in word_lists().get("method", {}).items() if said(text, words)]
    ref = material_data(text) or next((material_data(m) for m, words in word_lists().get("material", {}).items()
                                       if said(text, words)), None)
    rows = find(text)
    # Review 2026-12-16: "PLA or milled aluminium" gave milled PLA. Material and method come from the same
    # lab row; the user's own material word wins when it belongs to that row (e.g. ASA of 'PETG / ASA / ...').
    if rows and not (ref and _words(rows[0]["material"], ref["material"])):
        ref = material_data(rows[0]["material"]) or ref
    # Real run 2026-12-21 (baac3509): "aluminium" was sized at the generic 80 MPa; the lab mills only EN AW-2007
    # (220 MPa). A family name (reference.csv 'family') is the alloy the lab stocks for it.
    if ref and ref.get("family") and rows:
        exact = [x for x in reference() if not x.get("family")]    # 'Aluminium Alloy EN AW-2007' names both rows
        alloys = {x["material"]: x for r in rows if r["process"] == rows[0]["process"]
                  for x in exact if _words(r["material"], x["material"])}
        if len(alloys) == 1:
            ref = next(iter(alloys.values()))
        elif alloys:                              # several in stock: the user decides, the safe low values meanwhile
            process = rows[0]["process"]
            return (ref["material"], process, f"the lab stocks several {ref['material']} alloys for {process} "
                    f"({', '.join(sorted(alloys))}): sized for the weakest until the user says which", True)
    if ref and ref["strength_mpa"] is not None:
        process = rows[0]["process"] if rows else methods[0] if methods else \
            ("3D printing" if ref["across_layers"] else "milling")
        return ref["material"], process, f"the material from your words ({text})", True
    if len(methods) == 1:
        material = method_rules()[methods[0]]["default_material"]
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
    lists = word_lists()
    wanted = {p for kind in ("method", "finish") for p, words in lists.get(kind, {}).items() if said(text, words)}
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
    for name in ("End Mills", "Twist Drills", "Thread Taps"):        # the checks and the how-to read their sizes
        if not (t := tool(name)) or not t["sizes"]:
            problems.append(f"{TOOLING}: no sizes for {name!r}")
    if (end := tool("End Mills")) and end["sizes"] and \
            (r := method_rules().get("milling", {}).get("min_inside_radius_mm")) and r < min(end["sizes"]) / 2:
        problems.append(f"method_rules.csv: milling inside radius {r:g} mm is under the smallest end mill's radius")
    return problems


if __name__ == "__main__":
    print("\n".join(validate()) or f"ok: {len(materials())} FlowFactory rows, {len(machines())} machines, "
                                    f"{len(reference())} reference materials, {len(profiles())} profiles")
