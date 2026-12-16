"""Turns finished runs into a short terminal table and one markdown report (paste it back for diagnosis)."""
from pathlib import Path

from agent_tester import checks


def grade(run: dict) -> dict:
    """All findings of one run, and whether it passed (no FAIL anywhere)."""
    found = [checks.reached(run)] + checks.behaviour(run) + checks.results(run)
    return {"found": found, "passed": not any(level == "FAIL" for level, _ in found), "speed": checks.speed(run)}


def _run_md(n: int, run: dict, g: dict) -> list[str]:
    seconds = sum(t["seconds"] for t in run["turns"])
    lines = [f"### Run {n}: {'PASS' if g['passed'] else 'FAIL'} ({len(run['turns'])} turns, {seconds:.0f} s)",
             f"Session files: `{run['project'].id}`", "", "| | Finding |", "|---|---|"]
    lines += [f"| {level} | {text.replace('|', '/')} |" for level, text in g["found"]]
    lines += ["", "| Agent | Calls | Seconds | Tokens |", "|---|---|---|---|"]
    lines += [f"| {a} | {s['calls']} | {s['seconds']:.0f} | {s['tokens']} |" for a, s in g["speed"].items()]
    lines += ["", "<details><summary>Conversation</summary>", ""]
    for i, t in enumerate(run["turns"], 1):
        lines += [f"**{i}. user** ({t['stage']}, {t['seconds']} s): {t['user']}", "",
                  f"**assistant**: {t['reply']}", ""]
    return lines + ["</details>", ""]


def write(runs: list[dict], folder: Path) -> Path:
    """Prints a table per part and writes report.md. Returns its path."""
    lines, by_part = ["# Agent test report", ""], {}
    for run in runs:
        by_part.setdefault(run["sheet"]["name"], []).append(run)
    print("\nPART                RESULT   TURNS  SECONDS")
    for part, group in by_part.items():
        grades = [grade(r) for r in group]
        passed = sum(g["passed"] for g in grades)
        turns = sum(len(r["turns"]) for r in group) / len(group)
        seconds = sum(t["seconds"] for r in group for t in r["turns"]) / len(group)
        print(f"{part:<20}{passed}/{len(group)} pass {turns:>5.0f}  {seconds:>7.0f}")
        for g in grades:                                   # the reasons, so nobody has to open the file first
            for level, text in g["found"]:
                if level in ("FAIL", "TESTER"):
                    print(f"    {level}: {text[:150]}")
        lines += [f"## {part}: {passed}/{len(group)} runs passed", ""]
        for n, (run, g) in enumerate(zip(group, grades), 1):
            lines += _run_md(n, run, g)
    path = folder / "report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"\nReport: {path}")
    return path
