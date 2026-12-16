"""Run the agent tester on WS2 (needs our own Ollama on port 11500), from the project folder:

    python -m agent_tester                         # all parts, once, as far as the pipeline goes
    python -m agent_tester gopro_mount --runs 3    # one part, 3 times -> a pass rate
    python -m agent_tester --until spec            # stop after the spec is approved (faster)
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

from agent_tester import report, runner

HERE = Path(__file__).parent


def main() -> None:
    sheets = sorted(p.stem for p in (HERE / "sheets").glob("*.json"))
    ask = argparse.ArgumentParser(prog="python -m agent_tester", description="Test the design agent end to end.")
    ask.add_argument("parts", nargs="*", default=sheets, help=f"answer sheets to run (default all: {sheets})")
    ask.add_argument("--runs", type=int, default=1, help="runs per part; the AI user varies, so >1 gives a pass rate")
    ask.add_argument("--until", default="fea", choices=runner.ORDER,
                     help="last stage to approve; stages not built yet are skipped (default: as far as possible)")
    ask.add_argument("--max-turns", type=int, default=25, help="user messages before a run counts as stuck")
    args = ask.parse_args()

    folder = HERE / "runs" / f"{datetime.now():%Y-%m-%d_%H%M}"
    folder.mkdir(parents=True, exist_ok=True)
    runs = []
    for part in args.parts:
        sheet = json.loads((HERE / "sheets" / f"{part}.json").read_text(encoding="utf-8"))
        for n in range(args.runs):
            print(f"\n=== {sheet['name']}, run {n + 1}/{args.runs} ===", flush=True)
            runs.append(runner.run(sheet, folder, args.until, args.max_turns))
    report.write(runs, folder)


if __name__ == "__main__":
    main()
