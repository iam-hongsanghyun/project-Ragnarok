# Plan: Flow — graphical project process and layered scenario tree

Status: **Phase 1 & Phase 2 built, on main (Experimental); modules with cases in [plan-flow-cases.md](./plan-flow-cases.md); Phase 3 (custom Python `.flow.zip` hooks) planned.**
Registered as an **Experimental** function in `backend/data/config/experimental.json` (see [plan-experimental.md](./plan-experimental.md)) until confirmed by a user or project.

## Why

Real energy-policy and research studies are more than a single solve or a flat list of independent
scenarios. A multi-stage policy study strings existing capabilities into a structured research
process:

1. Start from a base workbook and assumption table.
2. Run a reference case under an annual CO₂ cap, extract the cap's marginal price (`annual_budgets.dual`),
   and feed that common carbon-price path into downstream policy branches.
3. Branch cleanly one factor at a time (demand scale → grid expansion rule → emission policy →
   contract structure / investor WACC → financing & grid funding → tariff/settlement rules →
   sensitivities such as representative days or interest-rate shocks).
4. Solve using investor WACC, then re-evaluate solved capacities across branches under a social WACC,
   compile multi-actor ledgers, and run automated consistency checks.

These steps belong to a **project**, not to Ragnarok's core menu (`docs/structure-map.md` rule 10:
no special cases in core). Today a team has to leave Ragnarok and write ad-hoc Python runner scripts
with their own caching and provenance.

**Flow** solves this inside Ragnarok — conceptually similar to **QGIS Graphical Modeler** combined
with a **layered scenario tree**: existing Ragnarok modules (plus optional project-specific Python
hooks where core has no block) are wired into one visual, executable, shareable process.

## Core design rules

1. **Left-pane groups (directories) are user-defined, never fixed.**
   Ragnarok does not prescribe fixed stages or order. Each left-pane process group works like a
   **user-defined directory (folder)** ordered top to bottom: the user creates as many groups as
   the project needs, names them, collapses/expands them, inserts new groups in the middle,
   reorders them up/down, or removes them (removing a directory removes everything inside it).
2. **Each group holds individual step boxes and branches on the right.**
   A left-pane group acts as a logical process package (e.g., *Data prep*, *Emission policy*,
   *Financing & WACC*, *Solve*, *Evaluation*). Inside that group's horizontal band on the right,
   the user places individual step boxes — reordering sequential steps up/down **within the group**,
   copying/pasting or dragging boxes across branches, and adding/removing scenario **branches**
   cleanly one factor at a time so sibling comparison isolates one causal difference.
3. **Top-to-bottom inheritance with selective branching.**
   Settings, data edits, and results flow downward from parent to child. A leaf node defines one
   complete scenario. A group does not have to branch every parent: untouched branches pass through
   unchanged, and sensitivities attach only under the parent branches that need them.
4. **Yearly and iterative feedback loops (`Loop` group + `Feedback / Carry` box).**
   Instead of arbitrary backward spaghetti arrows across branches, feedback loops use two paired
   constructs that fit the directory model:
   - **Left pane — `Loop` group container (`↻`)**: wraps one or more child groups and declares the
     loop scope and stop rule — either a **year/period sequence** (e.g., `2027 → 2030 → 2035` or
     `2026..2035`) or a **convergence rule** (e.g., `|Δprice| < 1%`, max `N` iterations).
   - **Right pane — `Feedback / Carry` box**: sits at the end of a branch inside the loop and maps
     iteration `t` outputs to iteration `t + 1` inputs (e.g., built capacity `p_nom_opt → p_nom`,
     expanded grid `xg → lb`, cumulative utility debt & tariff carryover, or expected carbon price).
     Because it is a normal box on the right, branches can differ in their feedback rules (e.g.,
     lagged tariff pass-through `ψ = 0.6` vs. immediate cost-reflective `ψ = 1.0`) and be copied,
     pasted, or edited per branch.
   - **Per-iteration caching**: each `(branch, year/iteration)` hashes both its branch inputs and
     the carried state from `t − 1`, so editing a `2035` assumption re-runs `2035` without
     re-solving `2027` and `2030`.
5. **Group-banded tree + two explicit cross-branch links.**
   Keeping a strict group-banded tree prevents spaghetti layouts while two explicit link types
   cover real multi-stage studies:
   - **Value side-feed (dashed arrow)**: extracts a value from one branch's solved result (e.g.,
     CO₂ cap `annual_budgets.dual` + baseline price) and binds it to a parameter input on another
     branch (e.g., `carbonPriceSchedule`).
   - **Collect / Join node**: gathers results from multiple solved branches (or across all years
     of a completed loop) into one cross-scenario evaluation, comparison table, ledger, or
     automated check.
6. **Solve can sit in any group.**
   Branches **above** a Solve group change physical inputs (demand, grid, carbon, investor WACC)
   and produce distinct optimisations. Branches **below** a Solve group (e.g., tariff pass-through,
   refunds, social-WACC re-annuitisation) inherit the parent's solved physical result and run only
   post-processing — zero duplicate solves.
7. **One Flow shares the whole project or its reusable methodology.**
   Sharing a project or exporting a Flow transfers every input, edit, group, loop, branch, setting,
   and wiring in one artefact.

## Screen layout and interaction rules

The Flow screen is one grid with a row for each group: its cell of the rail at the left and its band at the right, so both have one height:

| Pane | Owns | Allowed actions | Disallowed |
|------|------|-----------------|------------|
| **Left: Process groups (directories)** | Vertical stack of **groups** and **`↻ Loop` containers** (each a logical phase holding one or more steps) | • Edit group / loop name<br>• Collapse / expand groups<br>• **New** makes a group below this one (existing edges pass through)<br>• Year list or convergence stop rule of a **`↻ Loop`**<br>• Reorder groups up / down (or nest inside a `Loop` group)<br>• **Remove group** (deletes the entire group and every box/branch inside it, with confirmation) | Editing per-branch numeric values |
| **Right: Individual boxes & branches** | **Individual step boxes, `Feedback / Carry` boxes, and scenario branches** inside each group's horizontal band | • Edit box / branch name<br>• **+** on a band or a box: one search for everything that can be added (boxes, functions of the menus, groups and loops)<br>• **Delete box / branch**<br>• **Copy & paste** a box (or subtree) from one scenario branch into one or more other scenario branches<br>• **Drag & drop / move** a box to another position within its group or attach it onto another scenario branch<br>• **Reorder individual boxes up / down inside their group** and arrange sibling branches left / right<br>• **Click representative values / box** to edit actual numbers, settings, or `Feedback / Carry` variable mappings inline or in a drawer<br>• Switch year/iteration tabs (`2027 \| 2030 \| 2035`) on solved boxes inside a loop<br>• Wire dashed side-feed references; inspect run/cache status and outputs | **Adding or removing groups or loops** (groups and loops are managed only in the left pane) |

Key visual details on each right-pane box:
- **Representative value delta**: shows what changed relative to the parent (e.g., `WACC: 8.0% → 5.0%`,
  `CO₂ cap: 100 / 80 / 50 Mt`, `Carbon: cap_ref.dual + 10`), plus headline KPIs once solved.
- **Direct editing**: clicking a box or its displayed value opens the real numeric inputs/settings
  for that block so the user edits live values without hunting across separate menus.
- **Incremental status**: each box displays its execution state (`cached`, `stale / needs re-run`,
  `queued`, `running`, `done`, `error`). Editing a box marks only its downstream subtree stale.

## Import and Export (File and Flow)

A Flow must be importable and exportable as a first-class artefact from **both**:
- **`File` menu / toolbar** (`File → Files`: Import Flow / Export Flow alongside project/workbook actions), and
- **The `Flow` screen toolbar** (Import Flow / Export Flow buttons directly in the Flow header).

Two export modes:
1. **Flow template (`.flow.json`, or `.flow.zip` when custom Python hooks are attached)**:
   Exports the full process definition — layers, branch tree, parameter overrides, side-feed
   bindings, post-processing specs, and any attached Python hook files — **without** the base
   workbook data or stored run caches. Importing it into another project lets the user bind their
   own model/data at the root layer and execute the exact same methodology.
2. **Self-contained Flow package (`.flow.zip` with data, or full `project.db`)**:
   Exports the Flow together with its base model, input tables, and (optionally) run results so
   another person can open and reproduce every number from a single file.

**Trust boundary (mirrors [plugin.md](./plugin.md))**:
- A Flow that uses only built-in Ragnarok modules runs immediately on import.
- An imported Flow that bundles custom Python hook code displays its files and requires explicit
  user approval ("Allow this Flow's custom code to run") before executing any custom Python.

## Block catalogue

A layer chooses one block type from Ragnarok's existing surface or a project-local Python hook:

### Built-in Ragnarok blocks (no code required)
- **Data / Model**: base workbook, master-model derive, starter pack, or external parameter table.
- **Transform / Edit**: Forge bulk adjustments, carrier/component overrides (e.g., `discount_rate`),
  time axis / representative-day clustering, siting/demand transforms.
- **Policy & Settings**: annual/period budgets (`RAGNAROK_AnnualBudgets`, `global_constraints`),
  carbon price / schedule (`RAGNAROK_CarbonSchedules`), custom DSL constraints, control switches,
  run settings.
- **Solve**: PyPSA optimisation submitted through Ragnarok's existing Run Queue and parallel workers
  (reusing stored run results whenever input hash + upstream hash match).
- **Extract**: pulls structured scalars or series from a solved node (e.g., `annual_budgets.dual`,
  KPIs, `p_nom_opt`) to expose as named variables for dashed side-feed arrows.
- **Feedback / Carry**: maps outputs from iteration `t` inside a `Loop` group to inputs of
  iteration `t + 1` (built capacity, grid-expansion lower bounds, cumulative debt/tariffs, lagged
  price expectations, or convergence metric).
- **Compare / Report**: cross-branch KPI table, scenario diff, or reporting perspectives over a
  Collect node (including multi-year series aggregated out of a completed `Loop` group).

### Optional custom Python blocks (for project-specific math)
For research-specific rules that do not belong in Ragnarok core (such as tiered endogenous grid
expansion or custom social-WACC re-annuitisation):
- **Solve hook (`extra_functionality`)**: adds custom linopy variables, constraints, and objective
  terms right before `n.optimize(...)`.
- **Custom extract / transform**: derives structured parameters from upstream runs or tables.
- **Multi-run evaluate**: reads a set of solved runs together (e.g., re-annuitise `p_nom_opt` at
  social WACC, compute multi-actor ledgers, write summary tables).
- **Automated check**: runs project assertions across solved branches (e.g., optimality, zero
  unserved energy, monotonicity of grid expansion, baseline parity).

## Worked example (multi-stage policy study as a user-defined Flow)

```text
Left (user-defined directories & loops)    Right (aligned boxes & branches inside each group)
---------------------------------------    --------------------------------------------------
[1] Base model                             [Base workbook · 2030/2035/2040]
[2] Demand assumptions                     [Reference demand]   [High demand]
[3] Grid access rule                                            [Fixed limit]   [Endogenous expansion]
[4] Emission policy                                             [No cap]     [CO2 cap] --(dual)--> [Common carbon]
┌─ ↻ [Loop: Yearly 2030 → 2035 → 2040] ─┐
│ [5] Financing / WACC                  │                                                            [High WACC 8%]  [Low WACC 5%]
│ [6] Solve (year t)                    │  ===================== PyPSA Solve(t) (cached per branch & year) =====================
│ [7] Tariff & ledger (year t)          │                                                                            [Pass-through] [Lagged]
│ [8] Feedback / Carry (t → t+1)        │  [Carry: p_nom_opt → p_nom · grid bounds · debt/tariff(ψ) → year t+1]
└───────────────────────────────────────┘
[9] Collect & evaluate (all years)         [Social-WACC re-annuitisation · Actor ledgers · Comparison table · Checks]
```

## Placement, storage, and Experimental gating

- **Module map (`docs/module-map.md`)**: `run/flow` across `backend/run/flow/`,
  `frontend/Ragnarok_default/src/run/flow/`, `backend/mcp/tools/run/flow.py`, and
  `backend/tests/run/`. Appears in the top bar under **`Run → Flow`**.
- **Experimental status**: added to `backend/data/config/experimental.json` from day one
  (`function: "run/flow"`, `items: ["flow"]`, `sheets: ["RAGNAROK_Flow"]`, plus its MCP tools).
  - Hidden in menus and refused by MCP when `showExperimental` is off.
  - Saved projects that already carry a Flow still open, with the Experimental banner. A solve that uses an experimental option is refused.
  - How a Flow runs: a loop goes through all its boxes pass by pass; a carry box hands the result of a pass to the next one. A solve is queued, so
    one Run goes as far as the results reach and names the boxes that wait (`waiting`); Run again goes on from there. A solve takes the project
    Settings for what no box states and is checked as any other run before the first one is queued. The function checks are in
    `backend/tests/run/test_flow_function_checks.py`.
  - Modules with cases: a module chosen with the + of a band or a box becomes a group with `module` and `cases`, and its boxes (kind `case`) are the cases. They are
    edited on the real pages of the module in a popup. What a case stores and how it runs: [plan-flow-cases.md](./plan-flow-cases.md).
  - Stop rule of a convergence loop: `metric`, `tolerance` and `maxIterations` of the loop are the user's and required. After each pass
    `|m_t - m_(t-1)| / max(|m_t|, |m_(t-1)|)` of every solve box in the loop is compared with the tolerance; the pass in which all are within it is the
    last one. `loops` of the plan, of the run and of an evaluate box says how it ended; "not converged" when the highest number of passes came first.
    With `measure` = `value` the metric is a change itself: the loop ends when it is within the tolerance, from the second pass on. `nodeIds` names the solve
    boxes that decide (blank = all). `metric` may be a path in the result, such as `procurement.market.change`.
  - Two models in one loop: a carry box hands on to the solve box `toNodeId` (blank = the one above it). A rule with `to` = `options.<name>` sets a run option of the
    next pass, and `from` = `run` gives it the name of the stored run; an extract box reads that name with `source` = `run`, and an arrow can end in `options.<name>`.
    Series stay in the stored runs: what takes a name reads what it needs there. The price loop of Procurement is built from this ([plan](./plan-procurement.md#66-step-6-as-built)).
  - Yearly loop: the pass of a year solves the model of that year (`backend/run/flow/year.py`). A unit outside `build_year <= year < build_year +
    lifetime` is switched off; the run covers the snapshots of the year where the model has several years, else its snapshots stand for the year and pay
    the carbon price that the schedule has for it; an override with a `year` holds in that pass alone. `loops[].notes` says what each year changed.
  - Marked with the `Experimental` badge and inline notice when `showExperimental` is on.
- **Project storage (`docs/project-file.md`)**: stored inside `project.db` (flow definition + node
  run-cache references in `_app_state` under `ragnarok:flow:definition`) so opening the project
  restores the exact Flow and its cached run pointers.
- **Universal assumptions binding (`RAGNAROK_Assumptions`)**:
  - `RAGNAROK_Assumptions` (`config_<i>`, static columns: `key`, `value`, `unit`, `category`,
    `source`, `notes`) holds shared project
    assumptions inside the same `project.db`.
  - Flow nodes (`edit`, `policy`, `solve`, `evaluate`) can reference assumptions via:
    - `assumptionKey` on an `edit` adjustment row (or top-level convenience field on `policy`/`evaluate`),
    - `assumptionBindings` (`{targetParam: assumptionKey}`) on a node's `params`, or
    - `${assumption:<key>}` / `@assumption:<key>` syntax inside parameter values and DSL text.
  - Resolved assumption values for the keys referenced by a node/branch are folded into
    `effective["inputHash"]`, so changing a single assumption immediately invalidates downstream
    cache status and refreshes outputs on the next Flow run. Flows without `RAGNAROK_Assumptions`
    remain backward compatible (the `"assumptions"` field is omitted from `effective`).
  - `GET /api/flow` returns `assumptions` and `assumptionsSummary` (count and categories); the UI edits
    rows via `FlowAssumptionsPanel.tsx` backed by `GET`/`PATCH /api/session/sheet/RAGNAROK_Assumptions`
    and binds keys directly in `FlowNodeInspector.tsx`.
- **MCP parity**: agents can inspect, author, branch, run, import, and export Flows through MCP
  tools (gated by `showExperimental` like every experimental tool).

## Open decisions (to settle before Phase 1)

1. **Group deletion when downstream branches exist**: removing a middle group deletes every box and
   branch inside that group. Confirm whether downstream children re-attach to the deleted group's
   parent (keeping downstream edits) or whether deleting a branching group prunes its divergent
   sub-branches too.
2. **Flow storage format inside `project.db`**: dedicated `_flow` / `RAGNAROK_Flow` sheet (travels
   in workbook export too) vs. `_app_state` JSON key (lighter, stays in `project.db` / `RAGNAROK_AppState`).
3. **Cache key strictness** (settled): a solve is stale when the content of the model or a Setting it is solved with has changed. A setting
   that a box states is that of the box, and an assumption counts only where a box uses it.

## Implementation steps

Each phase delivers working backend calculation, MCP tools, screen, and tests:

1. **Phase 1 — Flow engine, loops, schema, and Import/Export**:
   - Flow JSON schema (process groups, `Loop` containers with year-sequence or convergence stop
     rules, individual step/branch/`Feedback` nodes within each group, parent links, dashed
     side-feed bindings, Collect nodes).
   - Execution engine: topological + per-iteration loop scheduling, `(branch, iteration)`
     input-hash caching onto History runs, `Extract` (including `annual_budgets.dual` →
     `carbonPriceSchedule`), `Feedback / Carry` state hand-off, reuse of Run Queue concurrency.
   - Import / Export endpoints and UI entry points in **both** `File` and `Flow` (`.flow.json`).
   - Register `run/flow` in `backend/data/config/experimental.json` + MCP tools.
2. **Phase 2 — Visual Flow editor**:
   - Process-group rail (rename, collapse/expand, add group or `↻ Loop` group,
     insert in middle, reorder/nest, remove with confirmation).
   - Group-banded scenario tree (rename, add/clone/delete branches, **copy & paste**
     boxes into one or more target branches, **drag & drop / move** boxes to another position or
     scenario branch, reorder individual boxes up/down inside their group, `Feedback / Carry`
     mapping editor, year/iteration switcher on solved boxes, representative value deltas,
     click-to-edit inline/drawer, dashed side-feed links, live execution status).
3. **Phase 3 — Custom Python hooks & `.flow.zip` packaging**:
   - Support `extra_functionality`, multi-run `evaluate`, and `check` Python blocks inside
     `.flow.zip` with explicit trust confirmation on import.
   - Worked reference Flow reproducing a multi-stage cap → common carbon price → WACC branching →
     social-WACC evaluation pipeline end to end.
