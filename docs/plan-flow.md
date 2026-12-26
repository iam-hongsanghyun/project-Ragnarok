# Plan: Flow — graphical project process and layered scenario tree

Status: **planned, not started** (agreed with the user 2026-12-26). Nothing here is built.
Will ship as an **Experimental** function (`backend/data/config/experimental.json`, see [plan-experimental.md](./plan-experimental.md)) until confirmed by a user or project.

## Why

Real energy-policy and research studies are more than a single solve or a flat list of independent
scenarios. A project like `monetary` (Track B) strings existing capabilities into a multi-stage
research process:

1. Start from a base workbook and assumption table.
2. Run a reference case under an annual CO₂ cap, extract the cap's marginal price (`annual_budgets.dual`),
   and feed that common carbon-price path into downstream policy branches.
3. Branch cleanly one factor at a time (demand scale → grid expansion rule → emission policy →
   contract structure / investor WACC → financing & grid funding → tariff/settlement rules →
   sensitivities such as representative days or interest-rate shocks).
4. Solve using investor WACC, then re-evaluate solved capacities across branches under a social WACC,
   compile multi-actor ledgers, and run automated consistency checks.

These steps belong to a **project**, not to Ragnarok's core menu (`docs/structure-map.md` rule 10:
no special cases in core). Today a team has to leave Ragnarok and write ad-hoc Python runners
(`run.py`, `kspecs.py`, `kcore.py`, `analyze.py`, `ledger.py`) with their own caching and provenance.

**Flow** solves this inside Ragnarok — conceptually similar to **QGIS Graphical Modeler** combined
with a **layered scenario tree**: existing Ragnarok modules (plus optional project-specific Python
hooks where core has no block) are wired into one visual, executable, shareable process.

## Core design rules

1. **Left-pane groups (stages) are user-defined, never fixed.**
   Ragnarok does not prescribe fixed stages or order. The user creates as many process groups
   (packages/phases) as the project needs, names each group, inserts new groups in the middle,
   reorders groups up/down, or removes them.
2. **Each group holds individual step boxes and branches on the right.**
   A left-pane group acts as a logical process package (e.g., *Data prep*, *Emission policy*,
   *Financing & WACC*, *Solve*, *Evaluation*). Inside that group's horizontal band on the right,
   the user places individual step boxes — reordering sequential steps up/down **within the group**
   and adding/removing scenario **branches** cleanly one factor at a time so sibling comparison
   isolates one causal difference.
3. **Top-to-bottom inheritance with selective branching.**
   Settings, data edits, and results flow downward from parent to child. A leaf node defines one
   complete scenario. A group does not have to branch every parent: untouched branches pass through
   unchanged, and sensitivities attach only under the parent branches that need them.
4. **Layered tree + two explicit non-tree links.**
   Keeping a strict group-banded tree prevents spaghetti layouts while two explicit link types
   cover real multi-stage studies:
   - **Value side-feed (dashed arrow)**: extracts a value from one branch's solved result (e.g.,
     CO₂ cap `annual_budgets.dual` + baseline price) and binds it to a parameter input on another
     branch (e.g., `carbonPriceSchedule`).
   - **Collect / Join node**: gathers results from multiple solved branches into one cross-scenario
     evaluation, comparison table, ledger, or automated check.
5. **Solve can sit in any group.**
   Branches **above** a Solve group change physical inputs (demand, grid, carbon, investor WACC)
   and produce distinct optimisations. Branches **below** a Solve group (e.g., tariff pass-through,
   refunds, social-WACC re-annuitisation) inherit the parent's solved physical result and run only
   post-processing — zero duplicate solves.
6. **One Flow shares the whole project or its reusable methodology.**
   Sharing a project or exporting a Flow transfers every input, edit, group, branch, setting, and
   wiring in one artefact.

## Screen layout and interaction rules

The Flow screen is split horizontally into two synchronised panes (`ResizablePanels`):

| Pane | Owns | Allowed actions | Disallowed |
|------|------|-----------------|------------|
| **Left: Process groups (packages)** | Vertical stack of **groups** (each a logical phase holding one or more steps) | • Edit group name<br>• Add group at bottom<br>• **Insert group in the middle** (existing edges pass through)<br>• Reorder groups up / down<br>• **Remove group** (deletes the entire group and every box/branch inside it, with confirmation) | Editing per-branch numeric values |
| **Right: Individual boxes & branches** | **Individual step boxes and scenario branches** inside each group's horizontal band | • Edit box / branch name<br>• **Add branch** inside an existing group, clone branch, **delete box / branch**<br>• **Copy & paste** a box (or subtree) from one scenario branch into one or more other scenario branches<br>• **Drag & drop / move** a box to another position within its group or attach it onto another scenario branch<br>• **Reorder individual boxes up / down inside their group** and arrange sibling branches left / right<br>• **Click representative values / box** to edit actual numbers and settings inline or in a drawer (using the underlying Ragnarok module's controls)<br>• Wire dashed side-feed references; inspect run/cache status and outputs | **Adding or removing groups** (groups are managed only in the left pane) |

Key visual details on each right-pane box:
- **Representative value delta**: shows what changed relative to the parent (e.g., `WACC: 6.52% → 5.50%`,
  `CO₂ cap: 172 / 146 / 78 Mt`, `Carbon: K0_cap.dual + 10,000`), plus headline KPIs once solved.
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
- **Compare / Report**: cross-branch KPI table, scenario diff, or reporting perspectives over a
  Collect node.

### Optional custom Python blocks (for project-specific math)
For research-specific rules that do not belong in Ragnarok core (such as `monetary`'s tiered
endogenous grid expansion or social-WACC re-annuitisation):
- **Solve hook (`extra_functionality`)**: adds custom linopy variables, constraints, and objective
  terms right before `n.optimize(...)`.
- **Custom extract / transform**: derives structured parameters from upstream runs or tables.
- **Multi-run evaluate**: reads a set of solved runs together (e.g., re-annuitise `p_nom_opt` at
  social WACC, compute KEPCO/government/consumer ledgers, write summary tables).
- **Automated check**: runs project assertions across solved branches (e.g., optimality, zero
  unserved energy, monotonicity of grid expansion, baseline parity).

## Worked example (Track B as a user-defined Flow)

```text
Left (user-defined layers)     Right (aligned boxes, one factor per layer)
--------------------------     -------------------------------------------
[1] Base model                 [Korea 17-region · 2027/2030/2035 · 13 rep days]
[2] Large new demand           [Reference: +0 GW]   [New demand: 75% realised]
[3] Grid access rule                                [Fixed limit]   [Endogenous tiers]
[4] Emission policy                                 [None (S1)]  [CO2 cap] --(dual)--> [Common carbon price]
[5] Contract structure                                                                 [RPS 6.52%]   [Long-term 5.50%]
[6] Finance / grid funding                                      [K0] [K1] [K2]         [K3] [K4] [K5: 4.5%] [K6]
[7] Solve                      ======================= PyPSA Batch Solve (cached) =======================
[8] Tariff & ledger                                                                                         [K6] [K7]
[9] Collect & evaluate         [Social-WACC re-annuitisation · Actor ledgers · Comparison table · Checks]
```

## Placement, storage, and Experimental gating

- **Module map (`docs/module-map.md`)**: `run/flow` across `backend/run/flow/`,
  `frontend/Ragnarok_default/src/run/flow/`, `backend/mcp/tools/run/flow.py`, and
  `backend/tests/run/`. Appears in the top bar under **`Run → Flow`**.
- **Experimental status**: added to `backend/data/config/experimental.json` from day one
  (`function: "run/flow"`, `items: ["flow"]`, `sheets: ["RAGNAROK_Flow"]`, plus its MCP tools).
  - Hidden in menus and refused by MCP when `showExperimental` is off.
  - Saved projects that already carry a Flow still open and run with the Experimental banner.
  - Marked with the `Experimental` badge and inline notice when `showExperimental` is on.
- **Project storage (`docs/project-file.md`)**: stored inside `project.db` (flow definition + node
  run-cache references) so opening the project restores the exact Flow and its cached run pointers.
- **MCP parity**: agents can inspect, author, branch, run, import, and export Flows through MCP
  tools (gated by `showExperimental` like every experimental tool).

## Open decisions (to settle before Phase 1)

1. **Group deletion when downstream branches exist**: removing a middle group deletes every box and
   branch inside that group. Confirm whether downstream children re-attach to the deleted group's
   parent (keeping downstream edits) or whether deleting a branching group prunes its divergent
   sub-branches too.
2. **Flow storage format inside `project.db`**: dedicated `_flow` / `RAGNAROK_Flow` sheet (travels
   in workbook export too) vs. `_app_state` JSON key (lighter, stays in `project.db` / `RAGNAROK_AppState`).
3. **Cache key strictness**: whether changing a global Setting (e.g., solver acceptance) marks all
   Solve nodes stale automatically or only when the user clicks "Re-run stale".

## Implementation steps

Each phase delivers working backend calculation, MCP tools, screen, and tests:

1. **Phase 1 — Flow engine, schema, and Import/Export**:
   - Flow JSON schema (process groups, individual step/branch nodes within each group, parent links,
     dashed side-feed bindings, Collect nodes).
   - Execution engine: topological scheduling, input-hash caching onto History runs, `Extract`
     (including `annual_budgets.dual` → `carbonPriceSchedule`), reuse of Run Queue concurrency.
   - Import / Export endpoints and UI entry points in **both** `File` and `Flow` (`.flow.json`).
   - Register `run/flow` in `backend/data/config/experimental.json` + MCP tools.
2. **Phase 2 — Visual Flow editor**:
   - Left-pane process-group rail (rename, add, insert in middle, reorder, remove with confirmation).
   - Right-pane group-banded scenario tree (rename, add/clone/delete branches, **copy & paste**
     boxes into one or more target branches, **drag & drop / move** boxes to another position or
     scenario branch, reorder individual boxes up/down inside their group, representative value
     deltas, click-to-edit inline/drawer, dashed side-feed links, live execution status).
3. **Phase 3 — Custom Python hooks & `.flow.zip` packaging**:
   - Support `extra_functionality`, multi-run `evaluate`, and `check` Python blocks inside
     `.flow.zip` with explicit trust confirmation on import.
   - Worked reference Flow reproducing a Track-B-style cap → common carbon price → WACC branching →
     social-WACC evaluation pipeline end to end.
