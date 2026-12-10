# Pipeline changes: 10 December 2026

What changed in the design of the pipeline today, why, and what it does to the workflow.
"Decided by" says whose call it was: **you** (your answer or request) or **proposed** (my
recommendation, which you accepted). Earlier history: [ITERATIONS_2026-12-05_06.md](ITERATIONS_2026-12-05_06.md).

## Before and after

**Before (built and running, v1):**
```
chat ─► Spec (one part) ─► BOM (3 method cards: mass, cost, strength, time) ─► done
```

**After (decided, being built step by step):**
```
chat ─► 1 Configuration ─► 2 BOM tree ─► 3 pick ONE part ─► 4 Spec of that part
     ─► 5 Process ─► 6 CAD ─► 7 FEA (+ fix loop) ─► 8 Times          (order A)
     ─► … 6 CAD ─► 7 FEA ─► 5 Process ─► 8 Times                     (order B, for the comparison)
```

---

## The major changes

### 1. The user levels now ask differently (built today)
- **What:** Beginner gets every value **proposed** with a plain reason and only says yes or changes it. Maker
  is asked field by field with a suggestion and 2–3 options. Engineer is asked for exact technical values. The
  rules live in one place: `core/levels.py`.
- **Why:** you found "no major difference between the three modes". Before, the levels only changed the
  tone of the answers, not *what* was asked. A beginner knows nothing, so open questions don't work for them.
- **Decided by:** you (the "suggest → ask → specify" option).
- **Effect:** the same spec is stored at every level; only the questions differ. The level can be changed mid-chat.

### 2. Cost removed completely (done today)
- **What:** no prices in the app, the comparison or the data files.
- **Why:** the prices were approximate retail values, marked "not verified", and hard to defend in a lab
  presentation. Removing them means less unchecked data.
- **Decided by:** you.
- **Effect:** BOM cards show mass and fit only; `data/reference.csv` holds densities only.

### 3. New first stage: the configuration specialist
- **What:** before any part, the assistant asks about the mission (what it carries, flight time or range,
  where it takes off and lands, whether it must hover) and proposes 2–3 drone **configurations** (multirotor
  types, quadplane, tiltrotor, tailsitter, fixed wing + launch method) with pros and cons. You pick one.
- **Why:** your BOM image starts at the finished product (Level 0), and you said Level 0 must not be fixed
  to one object: it can be a 4-rotor VTOL, a quadplane, a transition design, and so on. The choice depends
  on the mission, so someone has to ask about the mission first.
- **Decided by:** you (Level 0 = configuration; a new specialist first). The options come from a data file
  built from research (`data/configurations.csv`, marked "not verified"; you can edit it), proposed and accepted.
- **Effect:** one more approval at the start (about 1–2 minutes). Everything after it knows which drone
  type the part belongs to.

### 4. The BOM becomes a tree, like your bicycle image
- **What:** L0 configuration → L1 components → L2 subcomponents. Each box shows **name + count, make or
  buy, material class**. It's drawn as a tree diagram, with a table view to switch to.
- **Why:** your image. A BOM is a structure of what the product is made of, not a comparison of
  manufacturing methods.
- **Decided by:** you (the format, the box contents, specialist + code checks, tree diagram).
- **Effect:** the old method cards and the "Use method" button disappear. Code checks the tree: bought
  screws come from the catalog, counts are whole numbers, at most 3 levels, every box has a parent.

### 5. Manufacturing methods leave the BOM, and get their own process specialist
- **What:** a new specialist finds all FlowFactory processes that can make the part, single or as chains
  (e.g. saw → mill → powder coat), with exact material, machine and stock.
- **Why:** you asked for "all possible methods, different or mixed", in their own specialist. Methods are
  a separate question from *what* the product consists of.
- **Decided by:** you. **Material split** (proposed and accepted): the BOM gives the material *class*
  (plastic, aluminium, carbon sheet), and the process specialist picks the exact material. That way the two
  stages can't contradict each other.
- **Effect:** one more stage after the spec. The BOM no longer has strength or time ratings.

### 6. One part goes through the design steps, picked from the tree
- **What:** you click one "make" part in the tree. Only that part goes through spec, process, CAD and FEA.
- **Why:** designing every part of a whole drone multiplies the run time by the number of parts (10+ parts ×
  minutes each), and FEA would have to handle assemblies. Keeping one part downstream keeps the original
  single-part scope where the heavy work happens.
- **Decided by:** you ("config tree, then one part").
- **Effect:** run time after the pick stays the same as before.

### 7. The spec moves after the BOM and becomes the spec of the picked part
- **What:** the order changes from spec → BOM to configuration → BOM → pick → spec.
- **Why:** a consequence of 3, 4 and 6. A part's spec can only be written once it's known which part it is,
  and the tree already knows a lot about it (what it holds, what it connects to, how many).
- **Decided by:** proposed (it follows from your decisions); confirmed with path 2 (change 12), where both
  paths put the spec after the tree.
- **Effect:** several spec fields get **prefilled from the tree**, so fewer questions. Old sessions don't fit
  the new structure; start fresh ones.

### 8. Time and mass are calculated after CAD, not guessed before it
- **What:** manufacturing time and mass come from the real 3D model (print time, milling, cut length).
- **Why:** you asked "how do you select a time of manufacturing if you do not have the CAD model yet?".
  You can't, honestly. The old BOM guessed a volume and labelled time low/medium/high by judgement.
- **Decided by:** you (the question), accepted as stage 8.
- **Effect:** the BOM has no numbers that depend on a model it doesn't have.

### 9. New spec fields, so CAD and FEA get real inputs
- **What:**
  - **mounting:** bolt size, count and pattern, looked up from `data/mounting_patterns.csv` when the motor or
    item is known; you always confirm it.
  - **load_case** becomes a menu (crash, thrust, vibration, heat, handling) plus factors.
  - **key dimensions:** the values the design must hit exactly.
- **Why:** gaps I found for the 3D stage. The CAD model can't fit the drone without hole positions, and FEA
  can't compute "crashes" in words; it needs a force.
- **Decided by:** proposed; you chose each option and added "if the motor is known, look up its holes,
  but always ask the user to check".
- **Effect:** the questions depend on the level. A Beginner gets these suggested; an Engineer types forces
  in N and the safety factor.

### 10. Large parts may be split into segments
- **What:** if the part is bigger than every machine bed for a process, the specialist proposes where to
  cut it and how to join it (bolted overlap, dovetail + glue, slot-and-tab). Code checks that every segment
  fits, and you confirm.
- **Why:** you asked for big parts to stay possible on the lab's machines.
- **Decided by:** you.
- **Effect:** more parts become possible to make; you confirm every split.

### 11. Two pipeline orders, compared on test parts
- **What:** order A (process before CAD) and order B (CAD before process) both get built. Both run on fixed
  test parts and get scored side by side: FEA pass on first try, fix rounds, mass vs limit, fit, time,
  your rating. Each run is repeated 3 times to measure precision.
- **Why:** you wanted to test both for accuracy and precision instead of guessing which is better.
- **Decided by:** you.
- **Effect:** about 18 full runs per comparison, so it runs in the background, not while you watch.

### 12. Two ways in: "Design a drone" and "Make one part"
- **What:** a second entry for people who only need one part for a drone they already have:
  ```
  Path 1  Design a drone:  mission ─► configuration ─► full BOM tree ─► pick a part ─► spec ─► …
  Path 2  Make one part:   "which drone, which part?" ─► configuration recorded (no choosing)
                           ─► short tree (only this part's branch) ─► part already picked ─► spec ─► …
  ```
  From the spec onwards, both paths are identical (process, CAD, FEA, times).
- **Why:** you asked how the pipeline changes when building only one part. Without path 2, someone who just
  wants a GoPro mount would answer mission questions and approve a whole-drone tree first. The drone is
  still recorded (one question), because later stages need it: a quad arm and a quadplane boom get
  different loads, mounting patterns and sizes.
- **Decided by:** you.
- **Effect:** path 2 adds about one specialist call (the short tree) before the spec, roughly a minute
  more than v1. The orchestrator guesses the path from the first message ("a mount for my GoPro on my
  5-inch quad" → path 2), and a choice at the top of the session lets you correct it.

---

## Bugs fixed in today's audit (why they mattered)

| Bug | What went wrong | Why it mattered |
|---|---|---|
| Speech after Approve | The internal "I approved…" message counted as voice, so Piper read the reply aloud | Wasted seconds, and audio you didn't ask for |
| Crash on an empty reason | A model leaving a reason empty raised an error the app didn't catch | The page crashed instead of the assistant explaining |
| Approval with a missing field | Fields added after a session started didn't count as missing | You could approve an incomplete spec; this gets worse with every new field |
| Empty answer | The orchestrator sometimes returned nothing | A blank chat bubble |
| Dead code + cost | `Project.history` (used only in a test) and all the price code | Less code to read, test and keep correct |

**Known and not fixed yet:** two people in the same saved session overwrite each other (the last save wins).
Use your own session each until there's a lock.

## Build order

1. ✅ Levels (piece 1)
2. ✅ Cleanup + cost removal
3. ✅ (a) New sections and dependency chain in the design file, plus the session's path (1 or 2)
4. ✅ (b) Configuration specialist + `data/configurations.csv` (path 1: choose; path 2: record)
5. ✅ (c) BOM tree (path 1: full, path 2: one branch), diagram, part pick
6. ✅ (d) Spec after the pick + the new fields
7. (e) Process specialist + segments
8. (f) CAD, FEA, times
9. (g) Order B + the comparison

## Step (c) as built (2026-12-10)

- **Sections and order:** config -> tree -> spec -> bom. "bom" is still v1's method comparison
  (shown as "Methods (v1)") until the process specialist replaces it in step (e).
- **Bought parts:** generic kind + size class, checked against `data/components.csv` and the
  hardware catalog's kinds. No brands, no prices.
- **Make parts:** a material class only (plastic, aluminium, steel, composite). The exact material is
  the process specialist's job.
- **Code checks:** unique ids; a level-2 box sits under a level-1 box; a known kind for every buy box;
  a material class for every make box; at least one make box; path 2 = exactly one level-1 make box.
- **Path 2:** only the user's part and its pieces. The rest of the drone comes from
  `configurations.csv` and is shown greyed. Code picks the part and approves the tree.
- **Pick:** "Design this part" sets the pick and approves the tree. The spec specialist gets the part,
  its count, its pieces, what it sits on and what is next to it, all as 'estimated' values the user
  confirms. Gemma's spec checklist asks whether those values fit the part.
- **Changes by chat:** "make it 6 arms" -> write_tree again. If the picked part disappears, code
  clears the pick.
- **Orchestrator:** MAX_STEPS 3 -> 4, because path 2's first message needs way in, configuration,
  tree and spec.

## Step (d) as built (2026-12-10)

- **Spec form: 11 fields.** New: `mounting` (hole pattern + screw) and `key_dimensions` (a list of
  name, value in mm, tolerance). `load_case` is now a list taken from the menu in `data/load_cases.csv`.
- **Mounting:** looked up in `data/mounting_patterns.csv` (motors, stacks, cameras, tubes, servos).
  It stays 'estimated' until the user confirms it; until then the spec can't be approved.
- **Load cases by level:**
  - Beginner: the specialist chooses the cases and gives a plain reason.
  - Maker: the specialist suggests cases from the menu.
  - Engineer: picks the cases themself.
- **Design load:** computed by code as carried mass x 9.81 x the worst case's factor (e.g. crash = 10),
  in N. It feeds the FEA in step (f). All factors are rules of thumb, not verified, and editable in the CSV.
- **Key dimensions by level** (counts checked by code): Beginner 1-2 (proposed), Maker 2-4, Engineer 2+
  with tolerances.
- **Level reaches the spec specialist:** every tool now gets the user's level (`core/levels.py`:
  `KEY_DIMS`, `SPEC`, `spec_rules`).
