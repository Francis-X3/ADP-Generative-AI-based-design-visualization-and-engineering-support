# ADP Generative AI based design visualization and engineering support

A design assistant for the PTW lab. You describe a part in plain words. The app turns that into a checked
spec, a 3D model and a plan for making it with the lab's own machines, materials and tools. It runs
locally on WS2, so no design data leaves the lab.

## What it does, step by step

| Step | What happens | Who does it |
|---|---|---|
| 1. Purpose | What the part is, what it holds, where it is used | AI asks, you approve |
| 2. Spec | Loads, interfaces (screws, which way they face), limits, material, finish, quantity | AI fills the form, code checks it, you approve |
| 3. CAD concepts | Three different designs made of simple blocks. Code checks fit, strength, mass and the lab's tools | AI composes, code checks, you pick one |
| 4. Methods | Milling, laser cutting and 3D printing compared: machine fit, stock, mass, tolerance | AI rates, code calculates |
| 5. How to make it | Machines in order (saw → mill → wash → coat → measure), each step with its tool and source | Code plans, AI adds steps you asked for |

You approve every stage. Nothing moves on without you.

## How the agents work, and their limits

- **One orchestrator** talks to you and calls the specialists, each for one job (spec, CAD, methods, how to make it).
  Models: `qwen3:32b` for writing, `gemma3:12b` as the reviewer, `qwen3-vl:8b` for photos and sketches.
- **The AI never makes up numbers.** Hole sizes, tap drills, strength, mass, stock, machine fit and tools come
  from code and from the files in `data/`.
- **Code checks every answer.** Slips are fixed by code or sent back to the AI with what to change. A second
  model (the reviewer) checks the rest. It also checks that the chat says only what the tools really did.
- **Limits:**
  - The AI can still misread you. That is why you approve every step, and why sentences it could not store are
    shown to you.
  - The CAD is made of boxes, cylinders and wedges. Pockets, fillets and threads are not modelled. Holes and
    threads are made by code from the spec.
  - Speeds and feeds are not given: the lab's tooling sheet has none. Material values are typical book values.
  - It is slow: one CAD round takes a few minutes on WS2.

## How to run it (on WS2)

The Python packages, the AI models (around 40 GB) and the voice are set up by a script, so they are not in git.

**The first time**, run this on WS2:

```bash
git clone https://git.ptw.maschinenbau.tu-darmstadt.de/E.Cicek/adp_multimodalai_2627.git ptw-design-agent
cd ptw-design-agent
bash deploy/setup_ws2.sh
```

The script prepares everything and checks that every AI agent answers. To install only the packages again:

```bash
pip install -r requirements.txt
```

**Every time after that:**

1. Start the app on WS2: `bash deploy/start_app.sh`
2. On your laptop, open a second window and connect with your own PTW username (for example `Y.Akinci`):
   `ssh -N -L 8502:127.0.0.1:8502 <your-username>@cip-workstation02.ptw.maschinenbau.tu-darmstadt.de`
   It will look like it is stuck. That is fine, just leave it open. (If you started the app on another port,
   e.g. `bash deploy/start_app.sh 8503`, use `8503:127.0.0.1:8503` and open http://localhost:8503.)
3. Open http://localhost:8502 in your browser.

**When you are finished**, please free the graphics card for the others on WS2:

```bash
pkill -u $USER -f streamlit; pkill -u $USER -f 'ollama serve'
```

**Changed some code?** Restart the app (Ctrl+C, then start it again). It only reads the code when it starts.

## The lab data (`data/`)

Plain CSV files: edit them in Excel, then run `python -m core.data` to check them.

| File | What is in it | Source |
|---|---|---|
| `FlowFactory_...csv` (3 files) | The lab's machines, materials and tools, as exported | FlowFactory sheet (real lab data) |
| `flowfactory_materials.csv` | Materials and stock per method | FlowFactory sheet |
| `machines.csv` | Machine sizes, precision, what each can't work | FlowFactory machines sheet |
| `reference.csv` | Density, stiffness and strength per material | Typical book values, not lab-tested |
| `method_rules.csv` | Minimum wall, hole oversize, corner radius per method | Rules of thumb |
| `hardware.csv` | Screws, nuts and inserts (mass) | Approximate values |
| `settings.csv`, `words.csv` | Thresholds and the words for methods and finishes | Set by the team |

## Tests

Every check has a test that must pass and one that must fail. No AI or GPU needed:

```bash
for t in test_*.py; do python "$t" > /dev/null && echo "ok $t" || echo "FAIL $t"; done
```

## What it can't do (yet)

| Limit | Why | What you can do |
|---|---|---|
| Only one person can run it on WS2 at a time | The ports are fixed | One person runs it and the others connect to it |
| Everyone who installs it downloads about 40 GB | The models go into your own home folder | Share one model folder, if the lab allows it |
| It needs Linux and a big NVIDIA graphics card | The main model alone needs about 20 GB of graphics memory | Use your laptop only to view the app |
| No speeds and feeds, no M3 tap drill (Ø2.5) in the tool list | Not in the lab's tooling sheet | Ask the lab; the plan lists these as open questions |
| Material values are typical, not measured | `reference.csv` uses book values | Replace them with the lab's values when known |
| No workshop layout yet | `workshop_layout.json` is still a placeholder | Add the real layout when it exists |
| The AI can get things wrong | Code checks and a second AI review every result, but not perfectly | That is why you approve every step |
