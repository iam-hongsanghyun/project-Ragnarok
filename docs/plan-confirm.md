# Plan: confirm the project before a run

Status: **planned, not started** (agreed with the user 2026-12-25). Nothing here is built.

## Why

The project DB holds inputs. The model the solver receives is built after Run is pressed
(`backend/run/engine/network`, `build_network`), so there is a layer of calculation between what
the user sees and what is solved, and the user never sees it. Two faults of 2026-12-25 were of this
kind: the screen's copy of the model overwrote stored values on opening, and unlimited values
(`inf`) became blank on the way through the screen.

The aim: what is solved is exactly what the user saw and confirmed.

## Where calculation happens today

| When | What |
|------|------|
| On editing, stored in the DB (makes a log point) | Forge adjustments, plants and composites, applied forecasts, every "apply" of a function |
| At run time, not stored | annual cost from the discount rate, the run window and snapshot weightings, time-unit conversion, piecewise curves, placeholder bounds, load shedding, scenario overrides, the pathway, and the steps each part adds (carbon price, annual budgets, policy constraints) |

The calculation is spread over many places. That stays as it is; this plan does not move it.

## Two stages

### Stage 1: choose (no calculation, immediate)

- Per part, choose the branch and point of the log. A point's values are already calculated and
  stored, so they are taken as they are.
- Choose the run settings: window, way of solving, scenarios, chain or single run.
- Show the input check: missing values, broken references, values that only changed form.
- Output: the list of what is **not yet calculated** for this model. That list is the work of stage 2.

### Stage 2: calculate and confirm

- Calculate only what stage 1 left: the run-time steps of the table above, up to the point just
  before solving. This stop already exists (`backend/run/engine/prepare.py`, `build_problem`; the
  LP export uses it).
- Show what the calculation did: components added, values changed (before and after), the notes
  of the build.
- The user confirms. The confirmed model is fixed; Run only solves it.

## What this gives

- The spread of the calculation does not matter: stage 1 takes what exists wherever it was
  calculated, stage 2 runs the run-time steps once, earlier. The existing code is reused.
- Stage 1 is usable on its own; stage 2 is added later without changing it.
- The "not yet calculated" list is a statement of what the run calculates. A calculation moved to
  editing time leaves the list and is taken in stage 1.

## To solve

1. **Who knows what is not yet calculated.** No such list exists; the run steps just run in order.
   Each step must say what it does and whether it has work for this model. The steps are already
   named in the registry table (`backend/app/hook_registry/table.py`); that is the place to add it.
2. **Steps that need an earlier result.** Later stages of a chain (LT, MT, ST) and rolling windows
   are built from the solution before them. They cannot be calculated in stage 2: show them as
   "calculated during the run" and build only the first.
3. **An input changed after confirming.** The confirmation is void. Judge it by whether the chosen
   log points are still the current ones.
4. **Time on a large model.** Building without solving still takes time on a large model: show
   progress.

## Open decisions (the user's)

1. May a run start without confirming, or is confirming required? The same rule must hold for MCP
   and for a batch of scenarios.
2. Where the confirmed model is kept (in the project file or beside the run), and whether it is a
   full copy or only the log points (a large project makes a large copy each time).
3. What blocks and what only warns. This is a setting, not a fixed choice.

## Steps

Each step has its calculation, its MCP tools and its screen.

1. Stage 1: the choosing screen, the input check, MCP tools (read the check, choose, confirm).
2. The "not yet calculated" list: run steps state their work.
3. Stage 2: build up to the solve, show before and after, confirm.
4. Run takes only what was confirmed; the run record names the confirmation and the log points.
