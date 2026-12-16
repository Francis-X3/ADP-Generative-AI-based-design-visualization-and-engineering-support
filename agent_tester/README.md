# Agent tester

End-to-end test of the design agent with the **real models** (WS2 only). The `test_*.py` files in the
project root stay the fast offline checks. Everything lives in this folder: **delete `agent_tester/` to
remove it**. No other file imports it.

## How it works
1. An **answer sheet** (`sheets/*.json`) describes one test part: the opening message, the level, the facts
   the "user" knows, and the values expected at the end.
2. **Gemma plays the user** (`fake_user.py`). It answers only from the sheet and approves stages in its own words.
3. `runner.py` calls `orchestrator.respond()`, the same call the app makes per message. It does the one
   click the fake user can't do: picking the part in the BOM tree.
4. `checks.py` looks at the log after the run (code only, no model):
   - **Behaviour:** claims a change with no tool call, errors or crashes, approval with something still
     open, the same question 3+ times, answers cut at the token limit, code nudges.
   - **Speed:** calls, seconds and tokens per agent.
   - **Results:** final spec and method vs the sheet (5% tolerance); the CAD files exist (one solid) and
     fit the size limit.
   - **Process and FEA:** shown as SKIP until those stages are built.
5. `report.py` prints a PASS/FAIL table and writes `runs/<date_time>/report.md`, with the session files beside it.

## Run (on WS2, from the project folder)
    python -m agent_tester                          # all parts, as far as the pipeline goes
    python -m agent_tester gopro_mount --runs 3     # one part 3 times -> pass rate
    python -m agent_tester --until spec             # faster: stop at the approved spec
    python -m agent_tester.test_tester              # offline self-check of the tester (laptop)

## Limits
- **The fake user varies:** each run words things differently. Use `--runs 3` and read the pass rate.
- **It can make up facts:** code flags any number it sent that is on neither the sheet nor in the
  assistant's last reply. These show as TESTER, not as the agent's fault.
- **Slow:** several minutes per part up to CAD, on the GPU.
- **Only the sheets are tested.** A passing run doesn't prove other objects work. Turn each new real-run
  bug into a check or a sheet.
- **Approval by chat only:** the tester tests chat approval, not the approve buttons.
