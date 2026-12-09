"""Lab data that agents and code checks look up. Three CSV files in data/, editable in Excel:
  flowfactory_materials.csv  copied 1:1 from the FlowFactory sheet (the real lab data)
  machines.csv               machine sizes from manufacturer specs; confirmed=no until checked against FlowFactory
  reference.csv              density and price per material: reference values, NOT FlowFactory
  hardware.csv               screws, nuts, inserts, standoffs: approx. values, NOT FlowFactory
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


# FlowFactory materials that need no density/price: not used for drone parts, or a finish, not a part.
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
    return [{**row, "density_g_cm3": float(row["density_g_cm3"]), "price_eur_kg": float(row["price_eur_kg"])}
            for row in _read("reference.csv")]


@lru_cache(maxsize=1)
def hardware() -> dict[str, dict]:
    """Screws, nuts, inserts, standoffs the BOM may use, by id (e.g. 'screw_m3x8')."""
    return {row["id"]: {**row, "mass_g": float(row["mass_g"]), "price_eur": float(row["price_eur"])}
            for row in _read("hardware.csv")}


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
    """Density and price for the first reference material named in the text."""
    return next((r for r in reference() if _words(text, r["material"])), None)


def mass_and_cost(volume_cm3: float, text: str) -> dict | None:
    """Mass (g) and material cost (EUR) of a part, from its volume and the reference table."""
    ref = material_data(text)
    if not ref:
        return None
    grams = volume_cm3 * ref["density_g_cm3"]
    return {"material": ref["material"], "grams": round(grams, 1),
            "cost_eur": round(grams / 1000 * ref["price_eur_kg"], 2), "source": ref["source"]}


def profiles() -> list[tuple[float, float]]:
    """Aluminium profile cross-sections in stock (mm), e.g. (10, 25), from the FlowFactory sizes."""
    found = [re.match(r"(\d+) x (\d+) mm profile", r["size"]) for r in materials()]
    return sorted((float(m[1]), float(m[2])) for m in found if m)


def validate() -> list[str]:
    """Problems in the CSV files, as sentences. Run after every edit."""
    problems = [f"reference.csv: {r['material']} needs a density and price above 0"
                for r in reference() if r["density_g_cm3"] <= 0 or r["price_eur_kg"] <= 0]
    problems += [f"hardware.csv: {h['id']} needs a mass and price above 0"
                 for h in hardware().values() if h["mass_g"] <= 0 or h["price_eur"] <= 0]
    for row in materials():
        problems += [f"machines.csv: FlowFactory names {m!r}, but it is not listed"
                     for m in row["machines"] if m not in machines()]
        if row["material"] not in NO_REFERENCE and not material_data(row["material"]) \
                and not any(material_data(n) for n in names(row["material"])):
            problems.append(f"reference.csv: no density/price for FlowFactory material {row['material']!r}")
    return problems


if __name__ == "__main__":
    print("\n".join(validate()) or f"ok: {len(materials())} FlowFactory rows, {len(machines())} machines, "
                                    f"{len(reference())} reference materials, {len(profiles())} profiles")
