"""How to make it (2026-12-20, user: like the team's manufacturing stage, without its weak spots).

Code, not a model. For the chosen method it reads the approved CAD model and the lab data and returns the
process plan: which machines, in which order (prepare -> make -> finish, data/machines.csv 'stage'), and the
operations each one does, taken from the part's own geometry (holes by size and direction, plates, print
direction). Every step says where it comes from. Tools come from the lab's tooling sheet (2026-12-21); cutting
values (speed, feed) are not in it, so they stay open (user 2026-12-20: no invented numbers).

Agentic limit: the plan is only as complete as the blocks are. Pockets, threads or tolerances the CAD
doesn't model are not planned.
"""
from collections import Counter

from core import approach, blocks, bom as bom_rules, cad, checks, data, measure

SHEET = "lab tooling sheet p. 44"
NOZZLE_MM = 0.4             # the printing rules in method_rules.csv are for a 0.4 mm nozzle (its source column)
NO_CUTTING = "cutting values (spindle speed, feed): not in the lab tooling sheet, ask the lab"
STAGES = ("prepare", "make", "clean", "finish", "check")


def plan(spec: dict, bom: dict, part: dict) -> dict:
    """{'method', 'material', 'quantity', 'chain': [machine names in order], 'steps', 'why', 'open'}.
    Each step: {'stage', 'machine', 'operation', 'tool', 'source'}."""
    record, made = cad.inputs(spec, bom)               # features sized for the chosen method, as the CAD does
    method, material = record["process"], record["material"] or ""
    p = blocks.Part.model_validate(part)
    shape = measure.shape(p, made, method)
    how, shape = approach.best(shape, method, material)
    _, facts = checks.check(shape, method, material)
    row = _row(material, method)
    qty = int((spec.get("quantity") or {}).get("value") or 1)       # real run 2026-12-21: 6 asked, plan for 1
    steps = _prepare(method, material, shape, row, qty) + _make(method, shape, how, facts, made, p, row) \
        + _clean(method, shape) + _finish(spec) + _measure(spec, shape)
    open_ = list(dict.fromkeys(s.pop("open") for s in steps if s.get("open")))   # one line per open question
    chain = list(dict.fromkeys(s["machine"] for s in steps))
    notes = [f"{row['material']}: {row['notes']}"] if row.get("notes") else []
    if facts.get("split"):
        notes.append(facts["split"])
    return {"method": method, "material": material, "quantity": qty, "chain": chain, "steps": steps,
            "why": how["why"] + notes, "open": open_ + ([NO_CUTTING] if method == "milling" else [])}


def _row(material: str, method: str) -> dict:
    """The lab's material row for this method: its machines and notes. By the lab name first ('EN AW-2007' is
    in 'Aluminium Alloy EN AW-2007 (...)'), then by the user's words."""
    rows = [r for r in data.materials() if r["process"] == method]
    return next((r for r in rows if material and material.lower() in r["material"].lower()), None) or \
        next((r for r in data.find(material) if r["process"] == method), {})


def _machines(row: dict, stage: str) -> list[str]:
    """The machines of one stage that the lab uses for this material (flowfactory_materials.csv 'equipment')."""
    lab = data.machines()
    return [m for m in row.get("machines", []) if lab.get(m, {}).get("stage") == stage]


def _prepare(method: str, material: str, shape, row: dict, qty: int = 1) -> list[dict]:
    saws = _machines(row, "prepare")
    if method != "milling" or not saws:
        return []
    stock = bom_rules.stock_profile(list(shape.size_mm)) if checks._stock(material) else None
    what = (f"saw {qty} x {stock[2]:g} mm off the {stock[0]:g} x {stock[1]:g} mm profile" if stock
            else f"saw {qty} block{'s' if qty > 1 else ''} a little larger than the part from the stock")
    return [{"stage": "prepare", "machine": " or ".join(saws), "operation": what, "tool": "band saw blade",
             "source": "lab stock sizes (flowfactory_materials.csv)" if stock else "lab machines"}]


def _make(method, shape, how, facts, made, part, row) -> list[dict]:
    machine = facts.get("machine") or " or ".join(_machines(row, "make")) or f"a {method} machine"
    step = lambda what, tool, source, ask="": {"stage": "make", "machine": machine, "operation": what, "tool": tool,
                                               "source": source} | ({"open": ask} if ask else {})
    size = " x ".join(f"{s:g}" for s in shape.size_mm)
    holes = _holes(made, part)
    if method == "milling":
        end = data.tool("End Mills")
        out = [step(f"mill the outline to {size} mm", f"{end['name']}, {end['spec'].lower()}" if end else "end mill",
                    f"CAD model; {SHEET}")]
        out += [step(f"drill {n} x Ø{d:g} mm along {axis}" + (f" (tap drill for {t})" if t else ""), *_drill(d),
                     ask=_drill(d, ask=True)) for (d, axis, t), n in holes.items()]
        out += _taps(holes, step)
        if burr := data.tool("Deburring Tools"):
            out.append(step("deburr the edges", burr["name"], f"{SHEET}: {burr['use']}"))
        # Real run 2026-12-21: '1 clamping' for a part milled out of a bar; the side the vise held must be faced
        # in a second clamping (a fact of milling from stock, not of one product).
        dirs, from_bar = max(len(shape.hole_dirs), 1), bool(facts.get("stock"))
        setups = dirs + from_bar
        jaws = [t["name"] for t in (data.tool("Serrated Clamping Jaws"), data.tool("Flat Clamping Jaws")) if t]
        out.append(step(f"{setups} clamping{'s' if setups > 1 else ''}: one per hole direction (a 3-axis machine "
                        "reaches one direction per clamping)" + (", plus one to face the side the vise held on the "
                        "bar" if from_bar else ""),
                        # The sheet: serrated jaws grip raw stock, flat jaws hold finished faces without marking them.
                        (f"{jaws[0]} on the raw stock" + (f", then {jaws[1]} on finished faces" if setups > 1 and
                                                         len(jaws) > 1 else "")) if jaws else "vise",
                        f"CAD model (hole directions); {SHEET}"))
        return out
    if method == "laser cutting":
        out = [step(s, "-", "CAD model") for s in how["steps"]]
        if holes:
            out.append(step(f"cut the holes in the same pass ({', '.join(f'{n} x Ø{d:g} mm' for (d, _, _), n in holes.items())})",
                            "-", "CAD model"))
        return out + _taps(holes, step)
    if method == "3D printing":
        nozzle, ask = _nozzle(row)
        return [step(s, nozzle, "CAD model and method rules") for s in how["steps"]] + \
            [step(f"print the part ({size} mm)", nozzle, f"lab machines; {SHEET.replace('44', '43')}", ask)] \
            + _taps(holes, step)
    return [step(s, "-", "CAD model") for s in how["steps"]]


def _holes(made: list[dict], part) -> Counter:
    """{(diameter, axis, thread or ''): count} for every screw hole and bore, from the CAD's features and placements.
    By axis, not face: a through hole is drilled from either side."""
    face = {pl.interface: pl.face[1] for pl in part.places}
    out = Counter()
    for f in made:
        if f.get("holes") and f.get("hole_d"):
            out[(f["hole_d"], face.get(f["name"], "?"), f.get("thread", ""))] += len(f["holes"])
        if f.get("bore_d"):
            out[(f["bore_d"], face.get(f["name"], "?"), "")] += 1
    return out


def _drill(d: float, ask: bool = False):
    """(tool, source) for one hole size from the lab's drills and end mills; with ask=True the open question, or ''.
    Over the largest drill the end mill circles it out; under the smallest drill but over the smallest end mill it
    is milled the same way (e.g. M3's Ø2.5 tap drill: the sheet's drills start at Ø2.8)."""
    drills, end = data.tool("Twist Drills"), data.tool("End Mills")
    lo, hi = (min(drills["sizes"]), max(drills["sizes"])) if drills and drills["sizes"] else (None, None)
    smallest = min(end["sizes"]) if end and end["sizes"] else None
    if lo is not None and lo <= d <= hi:
        return "" if ask else (f"twist drill Ø{d:g} mm", f"CAD model; {SHEET} (drills Ø{lo:g} to Ø{hi:g})")
    if smallest is not None and d >= smallest:
        why = f"over the largest drill Ø{hi:g}" if hi is not None and d > hi else f"under the smallest drill Ø{lo:g}"
        if ask:
            return "" if hi is not None and d > hi else (f"Ø{d:g} mm hole: no drill that small in the lab sheet "
                                                         f"(smallest Ø{lo:g}): milled round with the Ø{smallest:g} "
                                                         f"end mill, or ask the lab for a Ø{d:g} drill")
        return f"end mill Ø{smallest:g}, milled round ({why})", f"CAD model; {SHEET}"
    return (f"Ø{d:g} mm hole: no drill or end mill that small in the lab sheet" if ask else
            ("no lab tool this small", f"CAD model; {SHEET}"))


def _taps(holes: Counter, step) -> list[dict]:
    """A threaded hole is tapped after it is made (real run 2026-12-21: threaded M4 got no tapping step), with the
    lab's taps when the thread is in their range."""
    taps = data.tool("Thread Taps")
    lo, hi = (min(taps["sizes"]), max(taps["sizes"])) if taps and taps["sizes"] else (None, None)
    out = []
    for (_, axis, t), n in holes.items():
        if not t:
            continue
        size = float(t.strip("Mm").split("x")[0])
        ok = lo is not None and lo <= size <= hi
        out.append(step(f"tap {n} x {t} along {axis}", f"{taps['name']}, {t}" if ok else f"no lab tap for {t}",
                        f"CAD model (threaded holes, ISO 261); {SHEET}",
                        "" if ok else f"{t} thread: the lab's taps are M{lo:g} to M{hi:g}" if lo is not None
                        else f"{t} thread: no taps in the lab sheet"))
    return out


def _nozzle(row: dict) -> tuple[str, str]:
    """(nozzle, open question) from the lab's nozzle list. Abrasive filaments need a hardened nozzle (the lab's
    material notes say so); the question stays open if the sheet lists no hardened nozzle."""
    noz, want = data.tool("3D Printer Nozzles"), NOZZLE_MM
    hard = bool(noz) and "hardened" in noz["name"].lower()
    if not noz:
        return f"{want:g} mm nozzle", "nozzle: none in the lab tooling sheet"
    ask = "" if want in noz["sizes"] else f"{want:g} mm nozzle: the lab sheet lists {noz['spec']}"
    if "hardened" in row.get("notes", "").lower() and not hard:
        ask = f"{row['material']} needs a hardened nozzle; the lab sheet lists none"
    return f"{want:g} mm nozzle ({noz['name']})", ask


def _clean(method: str, shape) -> list[dict]:
    """Stations that follow this method in the lab (machines.csv 'after'), e.g. washing off chips and coolant."""
    return [{"stage": "clean", "machine": n, "operation": m["does"], "tool": "-",
             "source": f"lab machines ({m['source'].split(' (')[0]})"} | (
                {} if data.fits(list(shape.size_mm), n) is not False else
                {"open": f"the part is bigger than the {n} basket: clean it by hand"})
            for n, m in data.machines().items() if method in m["after"]]


def _measure(spec: dict, shape) -> list[dict]:
    """Toleranced sizes are measured on the lab's measuring machine (stage 'check'), when the part fits it."""
    dims = [d for d in (spec.get("key_dimensions") or {}).get("value") or [] if (d.get("tolerance") or "").strip()]
    if not dims:
        return []
    names = ", ".join(f"{d['name']} {d['value']:g} mm {d['tolerance']}" for d in dims)
    return [{"stage": "check", "machine": n, "operation": f"{m['does']}: {names}", "tool": "-",
             "source": "spec tolerances; lab machines"} | (
                {} if data.fits(list(shape.size_mm), n) is not False else
                {"open": f"the part is bigger than the {n}: measure the toleranced sizes by hand"})
            for n, m in data.machines().items() if m["stage"] == "check"]


def _finish(spec: dict) -> list[dict]:
    """Finishing steps only when the spec's finish (or its method words) names one (data/words.csv 'finish')."""
    text = " ".join(str((spec.get(f) or {}).get("value") or "") for f in ("finish", "made_with"))
    out = []
    for finish, words in data.word_lists().get("finish", {}).items():
        if not data.said(text, words):
            continue
        rows = [r for r in data.materials() if r["process"] == finish]
        by_job: dict[str, list[str]] = {}
        for m in (rows[0]["machines"] if rows else []):
            if data.machines().get(m, {}).get("stage") == "finish":
                by_job.setdefault(data.machines()[m]["does"], []).append(m)
        out += [{"stage": "finish", "machine": " + ".join(ms), "operation": job, "tool": "-",
                 "source": f"lab machines; {rows[0]['notes']}" if rows and rows[0].get("notes") else "lab machines"}
                for job, ms in by_job.items()]
    return out
