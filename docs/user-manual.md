# Ragnarok — User Manual

Ragnarok is a local web application for building, editing, and solving PyPSA
power-system optimization models without writing Python. A React/TypeScript
frontend communicates with a FastAPI backend that uses PyPSA and linopy to
formulate and solve linear programs with the HiGHS solver. Everything runs on
your own machine; no data leaves your computer.

This manual is the single reference for everything a user needs to know to
operate the application. For how the system is architected internally, see
[docs/architecture.md](architecture.md). For writing
your own plugins, see [docs/plugin.md](plugin.md).

---

## Table of contents

1. [Prerequisites and launching](#1-prerequisites-and-launching)
2. [Workspace tour](#2-workspace-tour)
3. [Model view — opening, editing, and saving](#3-model-view--opening-editing-and-saving)
4. [Build view — guided model construction](#4-build-view--guided-model-construction)
5. [Settings view](#5-settings-view)
   - 5.1 [Setup group](#51-setup-group)
   - 5.2 [Policy group](#52-policy-group)
   - 5.3 [Solve group](#53-solve-group)
   - 5.4 [App group](#54-app-group)
6. [Running a model](#6-running-a-model)
7. [Analytics view](#7-analytics-view)
   - 7.1 [Validation sub-tab](#71-validation-sub-tab)
   - 7.2 [Result sub-tab](#72-result-sub-tab)
   - 7.3 [Analytics sub-tab](#73-analytics-sub-tab)
   - 7.4 [Comparison sub-tab](#74-comparison-sub-tab)
8. [Run history](#8-run-history)
9. [Exporting your work](#9-exporting-your-work)
10. [Plugins](#10-plugins)
11. [Capabilities and limitations](#11-capabilities-and-limitations)
12. [Troubleshooting](#12-troubleshooting)
13. [P2X module — power-to-X chains, RFNBO matching, LCOH](#13-p2x-module--power-to-x-chains-rfnbo-matching-lcoh)
14. [Siting](#14-siting)
15. [Training — the power-market modelling course](#15-training--the-power-market-modelling-course)

---

## 1. Prerequisites and launching

### What you need

| Requirement | Notes |
|---|---|
| Node.js (includes npm) | Builds and serves the frontend |
| git | Required by the PyPSA pip dependency |
| Python 3.11 or later | Runs the FastAPI backend |
| A modern Chromium-based browser (Chrome, Edge, Arc) | Recommended. Firefox works but the save-file picker falls back to a plain download. |

`run.command` checks for npm, git, and Python 3.11+ on every startup and prints
a download URL if any are missing.

### Launching the application

From the project root, run:

```bash
bash run.command
```

On macOS you can also double-click `run.command` in Finder; on Windows use `run.ps1` / `run.bat` for local development, or `serve.ps1` / `serve.bat` (`serve.command` on macOS) to serve the committed production web build (`./build`) plus the MCP server without needing Node/npm.

When serving on a LAN (`serve.ps1` / `serve.command` server mode), optional security environment variables harden access:
- `RAGNAROK_AUTH_TOKEN=<secret>` — requires `Authorization: Bearer <secret>` (or `X-Ragnarok-Token` / `ragnarok_token` cookie) on all `/api/*` requests.
- `RAGNAROK_CORS_ORIGINS=<origins>` — overrides the default loopback-only CORS allow-list.
- `RAGNAROK_ALLOW_PLUGIN_INSTALL=1` — required to allow uploading plugins or tab-modules from non-loopback clients (loopback is allowed by default; remote uploads return HTTP 403 unless opted in).

The script performs the following steps in order:

1. Checks that `npm`, `git`, and Python 3.11+ are available.
2. Creates a `.venv-pypsa` virtual environment (first run only).
3. Installs backend Python dependencies (skipped when unchanged since last launch).
4. Installs frontend npm packages in the `node_modules/` directory (first run only).
5. Frees ports 3000 and 8000, killing any stale processes on those ports.
6. Starts the FastAPI backend (`uvicorn`) on `127.0.0.1:8000`.
7. Polls `http://127.0.0.1:8000/api/health` until the backend is ready.
8. Reads `plugins.env` (if present) and starts any registered plugin servers.
9. Starts the React frontend on port 3000 and opens it in your default browser.

The first launch is slower because it downloads Python packages and npm modules.
Subsequent launches typically start in a few seconds.

All processes — backend, plugin servers, and frontend — shut down cleanly when
you close the terminal or press Ctrl+C.

### Confirming the backend is running

Visit `http://127.0.0.1:8000/docs` in your browser after launch. If the FastAPI
automatic documentation page loads, the backend is ready.

---

## 2. Workspace tour

### Top bar

The top bar runs the full width of the window.

- **Ragnarok** (left): back to the Welcome page.
- **File** to **Results**: seven menus, in the order of use.
- **File name** (right): opens a small menu with **Clear** (discards the loaded model, keeps the settings) and
  **Clear cache** (also wipes the saved settings and reloads). Both ask first.
- Snapshot count and status message. The status reads "Ready. Open a workbook or import a project." when no model
  is loaded.
- **Training**, **Plugins**, **Settings**: one view each.
- **Run**: opens the Run dialog. While runs wait or run, a button **Running (n)** beside the file name lists them by name; each can be cancelled there.

### The menus

Click a menu, then a function. In **Component**, **Market** and **Results** the parts come first: click one to unfold its functions. With a menu open, moving the pointer to another menu opens that one; a
click elsewhere or Escape closes it. The function you are in stands beside the name of its menu, for example
"Market: Policy → Carbon". The arrow keys and Enter work too. A function with several items lists them at the side of the page or
above it, and opens the one that was open last.

An item whose inputs differ in meaning has **sub-tabs** at the top of the page, for example *Storage*, *Costs*, *Market prices* and *Sizes*. The switch *Mode* stays above them. A sub-tab with a **!** holds an input that is
missing or wrong, or something not saved yet: point at the mark to read what it is. The open sub-tab is saved in the project.

뜻이 다른 입력이 모인 항목은 화면 위쪽에 **하위 탭**이 있습니다. 예: *Storage*, *Costs*, *Market prices*, *Sizes*. *Mode* 스위치는 항상 그 위에 보입니다. **!** 표시가 있는 하위 탭에는 빠졌거나 잘못된 입력, 또는 아직 저장하지 않은 내용이 있습니다. 표시에
마우스를 올리면 이유가 나옵니다. 열어 둔 하위 탭은 프로젝트에 저장됩니다.

| Menu | Part | Functions |
|---|---|---|
| File | | Files (open, save, import, export), Log (what is applied to each part, and every edit) |
| Model | | Build (step-by-step wizard on a map, snap to buses, merge a network), Check, Editor (spreadsheets, cost curves), Time (snapshot window, temporal clustering, written samples) |
| Component | Network | Reduction (cluster, slice), Line rating (seasonal), Security (power flow, N-1, SCLOPF), Outages, Expansion (lines that may grow, iterative solve) |
| | Generation | Plants (composites, ramp limits, co-firing), Outages (rates, maintenance and its dates, relax maintenance), Retirement, Expansion |
| | Renewables | Siting (sites, screening, profiles), Outages (maintenance), Retirement, Expansion |
| | Storage | Plants (composites, hydro inflow), Outages, Retirement, Expansion |
| | Demand | Forecast, Flexible (demand response, value of flexibility), EV, Power-to-X |
| | | All composites (plants of every kind) |
| Market | Market | Fuel, Rules, Companies, Reserves, Capacity, Contracts, Day-ahead |
| | Policy | Carbon (price, SOx, NOx and dust), Limits (annual budgets), Support, Constraints (standard, advanced, Control Panel) |
| Structure | | Horizon (window, multi-year, rolling, stochastic, risk, near-optimal), Stages (Chain, Actor market) |
| Tools | | Data (import), Forge (bulk changes of numbers), Master model |
| Run | | Queue (with the solver settings), Scenarios, Flow *(Experimental)* |
| Results | Results | History, Analytics (dashboard, validation, comparison), Reporting (printable reports) |
| | Analysis | Reliability, Prices, Company, Bidding, Contracts, Climate risk |

Outages, Retirement, Expansion and the composites stand under each part with the assets of that part only. **Component > All composites** shows every composite plant, also one from a file that has no type.
Expansion also holds the growth limits of the carriers (new MW per investment period) and the limits on new capacity of the actor market, with the part each carrier belongs to. A carrier that no asset has is shown under each part.
**File > Log** shows what is applied to each part, and every edit. The buttons at the top choose one part, or the edits alone; a project saved on the Log of a part opens there with that part chosen.
A project or a link from an older menu opens the same page at its new place.
**Settings** holds the settings of the app itself: API keys, appearance, project defaults, limits and sessions.
The table shows every function. Those that are not confirmed yet are **experimental**, and a new project does not show them: turn on **Settings → Project defaults → Experimental functions** to see and use them. While they
are off, a menu has only its other functions. In **Component** only **Network** (Reduction, Security, Expansion) is left; in **Market** the parts Market (Reserves) and Policy (Carbon, Limits, Constraints); in **Structure** only Horizon. A project
or a link that leads to a hidden page opens a page near it and says so, with a button that turns the functions on and opens the page.

표에는 모든 기능이 나와 있습니다. 아직 확인되지 않은 기능은 **실험 기능**이며, 새 프로젝트에서는 보이지 않습니다. 보고 쓰려면 **Settings → Project defaults → Experimental functions**를 켜십시오. 꺼져 있는 동안 메뉴에는 나머지 기능만 나옵니다.
**Component**에는 **Network**(Reduction, Security, Expansion)만, **Market**에는 Market(Reserves)과 Policy(Carbon, Limits, Constraints)만, **Structure**에는 Horizon만 남습니다. 숨은 화면을 가리키는 프로젝트나 링크를 열면 가까운 다른 화면이 열리고 그 이유가
표시됩니다. 그 안내에 있는 단추를 누르면 실험 기능이 켜지고 원래 화면이 열립니다.

A tab module you install under **Plugins > External modules** appears in the part it names, otherwise under **Tools**.

Analytics, and the Results menu with it, shows a badge with the number of validation errors and warnings after a
validation. Plugins shows the number of installed plugins.

---

## 3. Model view — opening, editing, and saving

Open **Model > Model** in the top bar. This is the primary
editing surface. It has three resizable columns: sheet tree on the left, table
editor in the center, and a read-only topology map on the right.

### Opening an existing workbook

1. Click **Open** in the file toolbar at the top of the Model view.
2. Select an `.xlsx` PyPSA workbook in the file picker.
3. The workbook loads into the table editor. The status bar confirms the filename.

If your browser does not support the File System Access API (non-Chromium
browsers), the picker falls back to a standard file dialog. In that case,
**Save** always prompts for a filename rather than writing in place.

### Importing a project

A project carries every app setting with it — each module's
options, run controls, plugin settings — and opening it restores them exactly
(the page reloads once to apply them). **Save Project File** writes the project
as one `.db` file; an exported project workbook (`.xlsx`) carries inputs, solved
outputs and the same settings. Use **Import Project** (in the file toolbar) to
open either. The full run state — inputs, results, and run
settings — is restored, and a history entry is added to the run history rail.

### Sheet tree

The left column lists every component sheet grouped by category:

- **Static sheets**: network, carriers, buses, generators, loads, lines, links,
  storage units, stores, transformers, shunt impedances, processes, global
  constraints, line types, transformer types, snapshots.
- **Time-series sheets**: generators-p_max_pu, loads-p_set, and other per-component
  time-series profiles.

Click any sheet name to load it in the table editor. Sheets with validation
errors or warnings show a colored indicator next to their name.

### Table editor

The center column is a spreadsheet grid. Each column header matches a PyPSA
attribute name.

**Editing cells** — click any cell to edit it in place. Press Enter or Tab to
move to the next cell. Changes are applied immediately to the live model.

**Adding rows** — click the **+ Add row** button below the table, or paste
multiple rows from a spreadsheet using Ctrl+V (Cmd+V on macOS).

**Deleting rows** — click the delete control on the left side of the row.

**Adding columns** — use the **+ Add column** action in the column header area
to add a custom attribute column.

**Renaming and deleting columns** — right-click a column header to rename or
delete it.

**Importing time-series CSV** — when a time-series sheet is active, use the
**Import CSV** action to load a `.csv` file. The first column must contain
snapshot timestamps; subsequent columns must be named after the components they
profile.

**Undo and redo** — Ctrl+Z (Cmd+Z on macOS) undoes the last model edit. Ctrl+Shift+Z
or Ctrl+Y redoes. Every edit since the page was opened can be undone unless **Settings → Limits** sets a number.

### Piecewise cost and efficiency curves

A `marginal_cost`, `capital_cost` or `efficiency` can be a piecewise-linear curve instead of one
number (PyPSA 1.3+). Open **Model → Editor → Marginal cost curve → Piecewise breakpoints**, choose the component
(generators, links, processes, storage units, stores) and the curve, narrow the rows with filters,
and type the breakpoints (x, y). The editor checks the curve as you type: x must be strictly
increasing, start at 0 and (per-unit curves) end at 1, and per-unit curves need a fixed capacity.
It also tells you whether the curve is **convex** (solved as an LP) or **non-convex** (PyPSA adds
binaries and the run becomes a MIP). **Apply** writes the curve to a
`<component>-<attribute>-pw` sheet for every matched row; **Clear** removes it. A curve replaces the
scalar value of the same attribute on that row.

The sheet layout (one row per breakpoint, and what y means for each attribute) is in
[backend.md §5.7](backend.md#57-piecewisepy--piecewise-linear-curves). `capital_cost`
curves use absolute `p_nom` / `e_nom` / `s_nom` on the x axis and PERIODISED prices (per modelled
horizon, like `capital_cost`); PyPSA takes them as written and refuses a curve on a row that also has an `overnight_cost`. After a solve, the **Piecewise cost curves** card in
Analytics shows each curve and the average cost the optimiser realised on it. The curves round-trip
through netCDF, HDF5, the CSV-folder zip (PyPSA's own layout) and project workbooks. **Run → Queue → Solver →
Advanced → Piecewise formulation** chooses how PyPSA formulates each curve.

### Maintenance and phase shifters

Edit these as ordinary attributes in the Generators, Links, Processes and Transformers sheets
(Model view, table editor). The attribute hints explain each column.

- **Maintenance.** Set `maintainable` to true on a generator, link or process. Then set
  `maintenance_duration` (hours per event), `maintenance_events` (events per horizon) and
  `maintenance_pu` (fraction of capacity out during an event, 0 to 1). The solver places the
  events. The **Maintenance schedule** card on the Analytics dashboard shows them. Force-LP cannot relax
  maintenance (PyPSA has no switch): give the units fixed dates, or run the visible step **Relax maintenance** first.
- **Maintenance on fixed dates.** *Place maintenance* on the *Chain* tab finds the dates without a solve: the units that are
  hardest to place, then the largest, each on the days when load less wind and solar leaves most room. It first shows every unit,
  its dates and the reason; *Apply dates* writes them to the sheet `RAGNAROK_MaintenanceSchedule`. From then on **every** run
  takes the unit out on those dates and the solver does not place maintenance for it again, so rolling and Force-LP runs work.
  Type your own dates under *Schedule*: they stay, and the rest is placed around them. A unit whose `p_max_pu` is already 0 for a
  day or longer has its outage there and gets no other (not read from wind and solar; the length is a setting, and the column
  `maintenance_source` = `series`, `place` or `none` decides for one unit).
- **Limits on maintenance.** Under *Limits*: most units or MW out at once (*group*, *crew*), days between two outages of one
  unit (*gap*), and *allowed* or *excluded* periods (`06-01` to `08-31` repeats every year). *Column* and *Values* choose the
  units, for example `carrier` and `nuclear`; *Per* makes one limit for each value of a column, for example one unit per `bus`. When not
  everything fits, the message names the units and the limits that stop them, and nothing is written.
- **Phase shifters.** On a transformer, set `phase_shift_min` and `phase_shift_max` (degrees).
  The solver picks the angle inside that range. The **Phase shifters** card shows the chosen
  angles. The power-flow study does not use them.

The attribute checks are in [backend.md §5.8](backend.md#58-maintenance-and-phase-shifting-transformers).

### Topology map

The right column shows a read-only Leaflet map with bus positions, branch
connections, and component markers colored by carrier. This map updates live as
you edit the model. It is for reference only; editing is done in the table.

### File operations

All file operations are in the file toolbar at the top of the Model view.

| Action | Description |
|---|---|
| Open | Load a `.xlsx` workbook (inputs only). |
| Save | Write inputs back to the open file handle (Chromium only). Falls back to Save As if no handle is available. |
| Save As | Open a save dialog and choose a new name and location. |
| Import Project | Open a project file (`.db`: the model and every app setting) or a previously exported project workbook (`.xlsx` / `.zip`: inputs + results + settings). |
| Export Project | Save a `.xlsx` containing inputs, solved outputs, and run metadata. |
| Save Project File | Save the project as one `.db` file: the model plus every app setting — each module's options, run controls, plugin settings ([project-file.md](./project-file.md)). |
| Export Result | Save a results-only `.xlsx` (disabled until a run completes). |
| More formats... | Expand additional import/export options (see [Exporting your work](#9-exporting-your-work)). |

---

### Model check findings (Data and Forge views)

The **Data** and **Forge** views show a *Model check* box above their tools when the model in the session has something
that very likely differs from what you meant (it reads the workbook; it changes nothing by itself). Each finding names
the problem, says what to do and, where there is a visible workbook step for it, offers that step as a button:

- **Set weightings from timestamp spacing**: the timestamps are further apart than the snapshot weighting says (a 4-hourly
  import with weight 1 books a quarter of the energy). The button fills the snapshots sheet's `objective` / `stores` /
  `generators` columns with the gap to the next timestamp.
- **Clean placeholder bounds**: a bound cell such as `p_nom_max` or `e_sum_max` holds a finite `1e9` or more (`1e12` standing
  for "no limit"), which PyPSA uses as written (a huge right-hand side, poor conditioning). The button opens a preview of the
  cells; **Apply clean-up** blanks them so the row takes PyPSA's default (`inf`). A genuine finite cap is never touched. The same
  clean-up is **Model > Check > Clean placeholder bounds**.

Press **Check again** after editing the model by hand.

---

## 4. Build view — guided model construction

Open **Model > Build** in the top bar. The Build view is a step-by-step wizard that
guides you through authoring a model in PyPSA dependency order. It writes
directly into the same underlying model as the Model view; switching between the
two views at any point shows the same data.

### Build steps

The wizard has the following steps:

| Step | Primary sheet | Description |
|---|---|---|
| Network | network | Project metadata: name, coordinate reference system, base year. |
| Carriers | carriers | Energy carriers (electricity, gas, heat, etc.) and their CO2 emission factors. |
| Buses | buses | Network nodes. Every generator, load, and line attaches to a bus. |
| Generators | generators, generators-p_max_pu | Dispatchable and variable generation. Costs and capacity feed the optimization. |
| Loads | loads, loads-p_set | Demand at each bus, either as a static p_set or a time-series profile. |
| Storage | storage_units, stores | Storage units and stores. This step is optional. |
| Lines | lines | AC transmission lines between buses. |
| Links | links, transformers | Controllable links (HVDC, converters) and transformers. |
| Processes | processes | Sector-coupling conversion processes. Optional. |
| Constraints | global_constraints | Global constraints such as CO2 caps and expansion limits. |
| Review | network | Validate the model before solving. |

Each step shows a table editor scoped to that step's sheet on the left and an
issue detail pane on the right. The **Constraints** step is a read-only summary of the
`global_constraints` sheet; its button opens **Market > Policy > Constraints > Standard Constraints**, where the table is edited.

#### Time units (ramps and minimum times)

On the **Generators**, **Links** and **Processes** steps the **Time units (n)** button in the guidance bar opens the time-units
editor. PyPSA counts *snapshots* in `ramp_limit_up` / `_down` / `_start_up` / `_shut_down` (a fraction of `p_nom` per snapshot) and in
`min_up_time` / `min_down_time` / `up_time_before` / `down_time_before`, so a number typed in those columns is right for one snapshot
length only. State the value here instead: a ramp **per hour** or **per minute** (fraction of `p_nom`), a time in **hours** or
**minutes**. Pick the component, the attribute, type the value and press **Add row**; change a value or unit in the table, or **Remove**
a row. The rows are the `RAGNAROK_TimeUnits` sheet (visible in the Model view, saved with the project). A row replaces the value typed in
the component column; the run converts it with the weights it uses (ramp = min(1, rate × step), blank when 1 or more; times =
ceil(hours / step)), says so in its notes, and PyPSA enforces the result. **Preview per-snapshot values** shows what the server would
write at the workbook's own weightings (the step in hours, the PyPSA value, a note where a time was rounded up); a run with another
resolution, window or sampling converts at its own step.

### Placing buses on the map

The center of the Build view is an interactive map for geo-aware sheets (buses,
lines, links, transformers).

1. Navigate to the **Buses** step.
2. Click anywhere on the map to drop a new bus at that location. Ragnarok assigns
   an auto-generated name such as `bus_1`.
3. Drag an existing bus marker to update its `x` and `y` coordinates in the table.

### Drawing lines and links on the map

1. Navigate to the **Lines** or **Links** step.
2. Click the source bus marker, then click the destination bus marker. A branch
   row is added to the sheet with `bus0` and `bus1` set automatically.

### Adding a plant (the plant-type picker)

On the **Generators** step the right-hand panel starts with **Add a plant**: one picker for every kind of plant.
Pick a type, a **bus** and a **capacity** (a fixed MW, or *Let the solver size it*), fill the few key fields, and press
**Add**. No number is filled in for you: a value the plant needs and does not have (a fuel price, a cost when the solver sizes it) is named in
red, a blank efficiency means no loss, a blank lifetime means no end, and every other blank switches its feature off. A live preview says what
will be created ("Creates: 1 links, 1 generators, ...") and lists warnings before anything changes.

| Type | What it makes | Key fields |
|---|---|---|
| Generator | One generator | carrier, marginal cost; advanced: capital cost, lifetime, efficiency, build year |
| BESS | One storage unit (inverter + Li-ion storage, cost from technology-data) | capacity, duration (h); advanced: one-way efficiency |
| Pumped hydro | One storage unit whose pump may be smaller than its turbine; closed loop, no natural inflow. It has no default numbers: the form names each one that is missing | turbine capacity, pump power, hours at full output, pump and turbine efficiency; an overnight cost and a lifetime when the solver sizes it |
| CCGT / OCGT | A gas-to-electricity Link, the gas bus, a gas supplier and the gas carrier (an existing gas bus and supplier are reused) | capacity (MW electric), *Unit commitment*; advanced: gas price, efficiency, parameter overrides |
| Gas + H2 co-firing (simple) | One generator on a fixed gas / H2 blend | turbine, H2 share and its basis (vol % or energy %), H2 price |
| Gas + H2 co-firing (fuel network) | Gas bus and H2 bus feeding a turbine-fuel bus through two feeder Links, and the turbine Link | turbine, H2 bus (an existing one, e.g. a P2X chain's, or a new one with an H2 supplier), maximum / minimum H2 share, basis, hourly or period |
| P2X chain | The P2X chain (electrolyser, H2 storage, optional ammonia / methanol / e-fuel synthesis, offtake), built by the same code as the P2X tab | product, H2 storage, offtake MW |
| Hydro cascade | Several dams on one river: per dam a water bus, a reservoir (Store), a turbine, a spillway and the river to the next dam | one row of data per dam, see *Hydro cascade* below |

**One plant is one unit.** Every component a template creates carries the plant's name in a `plant` column, and one
`RAGNAROK_PLANTS` row stores its type and settings. Below the picker the **Plants** list shows one card per plant,
expandable to its components, with **Edit** and **Delete**. The Model tab lists the same cards above the sheet tree, and
both maps draw **one marker per plant** (a violet ring at its bus) instead of one per component.

- **Edit** reopens the picker on that plant. Saving *re-derives all its components* from the stored settings plus your changes
  (a hand edit of one of its rows is replaced; edit the plant, not its rows). The plant keeps its name.
- **Delete** removes every component of the plant and nothing else. A bus or carrier that another component still uses (a
  gas bus two plants share, the electricity bus, a carrier another generator has) is **kept**; the confirmation says which.
  If a kept bus has nothing feeding it any more, the message says so.
- A plant opened from a PyPSA file has the `plant` column but no registry row: it is listed and can be deleted, but not edited.
- The `plant` column and the registry sheets are saved with the workbook, the project, the session and the PyPSA netCDF / CSV /
  Excel exports (the column; the registry is a Ragnarok sheet).

**Unit commitment (CCGT, OCGT, co-firing).** Tick *Unit commitment* and the plant's operating characteristics take effect: a
minimum load (CCGT 40 %, OCGT 20 % of rated output, DEA), minimum up / down time, a start-up cost per start (per MW x the plant's
MW) and the ramp limits. The minimum times are stored in **hours** and the ramp as a rate **per minute** in the `RAGNAROK_TimeUnits`
sheet (edit it as a workbook sheet, through the API or MCP `set_time_units`); each run converts them with the snapshot weights it uses (`ramp = min(1, rate per hour x hours per snapshot)`, blank when
a snapshot is long enough to reach full output; `snapshots = ceil(hours / hours per snapshot)`), so the same plant is right at 5 minutes and at 4 hours.
The solve becomes a MILP; the Analytics commitment view
shows the starts. Unit commitment needs a fixed size: with *Let the solver size it* the fields are not written and the preview says
so (`committable` and `extendable` cannot be combined on one unit). Out of the box a plant has one start-up cost and the rated
efficiency at every load; the three options below are **off until you fill their fields** (Advanced, committable and fixed size only).

- **Efficiency at minimum load** (per unit, LHV). With the rated efficiency it defines a heat-rate line through the two points: fuel at
  minimum load and at full load are reproduced exactly, and the plant burns a *no-load fuel* while it is on plus an *incremental* amount per MWh.
  The form shows the derived values (no-load fuel in MW_th, incremental heat rate in MW_th/MW_el) and how they are written: a gas turbine gets PyPSA's
  piecewise efficiency curve (its fuel is a real gas flow, so cost and CO2 include it); a co-firing generator gets a stand-by cost per hour on
  and a marginal cost per MWh. The efficiency at minimum load cannot exceed the rated one. Enter plant data: the data file has no value.
- **Hot / warm / cold start costs** (EUR per MW per start, and the hours offline after which a start counts as warm / cold). PyPSA's start-up
  cost becomes the hot cost and a start after a long outage adds the difference to the objective (nothing is counted twice). The costs must not
  fall with the offline time. The run notes list the term; the thresholds are converted to snapshots with the run's step. Needs one contiguous
  single-period run (refused with rolling horizon, stochastic, sampled blocks or a pathway); under Force-LP it is a relaxation. Results by
  plant show the starts by type and their cost. The rows are the sheet `RAGNAROK_StartCosts`.
- **Start-up / shut-down time** (minutes to go between standstill and minimum load): PyPSA's start-up and shut-down ramp limit, stored per
  minute in `RAGNAROK_TimeUnits`. It limits the output of the start (shut-down) step only, so it matters when the step is longer than these minutes.

#### Gas + H2 co-firing

*Simple.* One generator burns a fixed blend. With H2 energy share `s`, rated efficiency `eta`, gas price `c_g`, H2 price `c_h`
(EUR/MWh of fuel, LHV), gas CO2 factor `e_g` (0.198 tCO2/MWh) and variable O&M `v`:
`marginal cost = ((1 - s) c_g + s c_h) / eta + v` and the blend carrier's `co2_emissions = (1 - s) e_g`. A share entered as
**vol %** is converted with the lower heating value per normal cubic metre (H2 10.78 MJ/Nm3, CH4 35.8 MJ/Nm3):
`s = x L_H / (x L_H + (1 - x) L_G)`, so **30 vol % is 11.4 % of the energy**.

*Fuel network.* The solver chooses the blend. Gas and H2 each enter the plant's fuel bus through a feeder Link (efficiency 1, LHV
basis); the turbine Link runs from the fuel bus to the electricity bus. Set the limits on the plant (maximum / minimum H2 share,
vol % or energy %, hourly or over the period) and they are enforced in every solve:

- *hourly*: `h_t <= s_max (h_t + g_t)` and `h_t >= s_min (h_t + g_t)` for every snapshot (`h` = H2 flow, `g` = gas flow, MW LHV);
- *period*: the same with the snapshot-weighted sums, so the H2 may pile into the hours it is cheap. A period limit is never
  tighter than the hourly one.

A run option overrides the stored limits: `options.cofiringConfig` (`describe_run_options` documents it; `{enabled: false}`
switches them off). With rolling horizon the period is each window.

An H2 derate of the turbine (efficiency or capacity) is **off (zero)**: no citable source was available, so no number is entered. You
can switch it on for a sensitivity with the parameter overrides (`fuels.h2_derate_efficiency_per_share`) using an OEM or peer-reviewed figure,
and the preview then says it is an assumption.

**Hydro cascade (dams on one river).** Water a dam turbines or spills reaches the dam below it after a travel time and can be used again there.
Choose *Hydro cascade*, give the electricity bus the dams use by default, and press **Add dam** once per dam:

| Field | Unit | Blank means |
|---|---|---|
| Dam | letters, digits, underscores | required |
| Downstream dam | another dam of the list; several may share one (tributaries) | the last dam: its water leaves the system |
| Electricity bus | | the plant's bus |
| Turbine capacity | MW | required |
| Reservoir volume | m3 | a run-of-river dam that cannot hold water |
| Energy per unit of water, **or** net head and efficiency | kWh/m3, or m and per unit | one of the two is required; a blank efficiency is 1 (no loss) |
| Natural inflow | m3/s | only water from upstream |
| Travel time to the downstream dam | whole hours | the water arrives at once |
| Release before the start | m3/s | the river below the dam is empty when the run starts, and the preview warns that nothing arrives at first |
| Minimum / maximum release | m3/s, turbined + spilled | no limit |
| Spill limit | m3/s | no limit; a limit can make the run infeasible in a flood |
| Volume at the start / at the end, at least | m3 | empty / free |
| End level = start level | tick | not tied |
| Variable cost | currency per MWh | 0 |

*Natural inflow* takes one number, one number per snapshot (paste a spreadsheet column), or `sheet:column` to copy a time-series column that holds m3/s.
A series is stored once, in the sheet `generators-p_set` (column `<plant>_<dam>_inflow`, thousand m3/h), and is saved with the project.

The reservoir is an ordinary Store named `<plant>_<dam>_reservoir`. Water rows are in thousand m3 and thousand m3 per hour, not MWh and MW.
Things to know: the **head is constant**, so the effect of the water level on the energy per m3 is not modelled; a travel time needs snapshots of equal
length, and is rounded up to whole steps; water still in the river when the run ends has no value to the solver; a cascade belongs to one river, so
*Place on buses* and *Save as template* are off for it; adding or changing a cascade that has an inflow series cannot be undone with Undo (edit or
delete it instead). **Analytics > Composites** shows the water balance of every dam. Equations: [ALGORITHM.md](./ALGORITHM.md).

*Results* (MCP `get_plant_results`, `GET /api/build/plant/results/{run}`): per plant the generation, capacity factor, full-load
hours, starts (solved for committable units), costs, and for the gas plants the gas and H2 use, the **H2 share per hour (energy %
and the vol % equivalent)**, the CO2 emitted and the **CO2 avoided against the same dispatch burnt as 100 % gas**
(`e_g x H2 energy`). Fuel is valued at the nodal price of the plant's fuel bus, so a supplier shared by two plants is not booked
on the one that created it. Results can be grouped by plant for any run with plants.

**Data and sources.** Ragnarok ships no technology values: efficiencies, costs, lifetimes and fuel prices are yours to state, in the currency of the project.

---

## 5. Settings view

Click **Settings** in the top bar. The Settings view has a left navigation panel
organized into four groups: **Setup**, **Policy**, **Solve**, and **App**. Click
any item in the nav to open that section.

---

### 5.1 Setup group

#### Scenarios

A scenario preset captures the full set of run parameters — simulation window,
carbon price, pathway configuration, rolling-horizon configuration, constraints,
discount rate, and load-shedding settings — under a named label. Switching
between presets instantly applies all saved parameters.

The Scenarios table shows one row per scenario and only the settings that
**differ** across them (toggle **show all settings** to reveal the rest).
This surface is for naming and running scenarios; model values are edited in
Model/Forge.

**Actions:**

| Control | Effect |
|---|---|
| Scenario name | Click to rename the scenario inline (Enter or click away to save). |
| + Add current settings as scenario | Save the live run configuration as a new named scenario (prompts for the name). Also available in the Run console as "Add as Scenario". |
| Load | Apply a scenario's settings to the live run controls. |
| Delete | Remove a scenario. Disabled when only one remains. |
| Row checkbox | Include the scenario in "Run all" (none checked = run all). |
| In order / In parallel + Run | Queue the selected scenarios sequentially or in parallel (up to N at once). |
| Compare results → | Jump to Analytics → Comparison. |

The network topology and custom-DSL constraints are shared across all scenarios.

#### Simulation window

Controls which portion of the snapshot index is submitted to the solver.

- **Dual-range slider** — drag the left handle to set the start snapshot index
  and the right handle to set the end index. The label shows how many of the
  total available snapshots are selected.
- **Resolution** — the workbook's own resolution (the hours each snapshot represents, i.e. its
  snapshot weighting). The buttons (1h, 2h, 3h, 4h, 6h, 12h; also in the Run dialog) are a visible
  **Resample** transform, the same as Model → Time → Temporal clustering: the reduced snapshots, their weightings and
  the block-mean series are written into the workbook (the solver never strides your data). It can only
  coarsen; to go back to finer data reload it. Block means smooth peaks, so check the answer at two
  resolutions. A preset saved with an old stride (`snapshotWeight` above 1) shows a notice and runs at
  the workbook's resolution; a run that still asks for a stride is refused with the way to do it.
- **Set weightings from timestamp spacing** — shown when the timestamps are further apart than the
  weighting says (a 4-hourly workbook with weight 1 books a quarter of the energy). It fills the
  snapshots sheet's `objective` / `stores` / `generators` columns with the gap to the next timestamp
  (irregular spacing and pathway periods handled). Also in Build → Snapshots and, on a model-check
  warning, as an action. Nothing is changed until you press it.
- **Sampled blocks (test run)** — in an item of its own under Horizon, Experimental: a reduced set of blocks whose weightings represent the whole window.
  The kind, the block size, and the number of blocks or the gap are blank until you enter them; a run without them is refused by name.
  The run applies it and says so in its notes; `POST /api/transform/sample` (MCP `sample_workbook`) writes the
  same sampled snapshots and weightings into the workbook. `start_up_cost` / `shut_down_cost` of
  committable units are multiplied by the same factor (PyPSA charges them per start, unweighted). The
  **Start-up and shut-down costs** switch under the sampling buttons chooses *Scaled to the window* (the default) or
  *As written* (only the events inside the sampled blocks are charged). It is part of the scenario preset and is
  saved only when switched to *As written*.

When pathway mode is enabled, the slider is hidden because the solver uses the
full horizon defined by the pathway periods.

#### Multi-year planning

Toggles between **Single period** and **Pathway** mode.

In **Single period** mode (the default), one optimization covers the full
snapshot window, optimizing dispatch and — when assets are marked
`p_nom_extendable` — capacity simultaneously.

In **Pathway** mode, you define a table of investment periods. Each row has:

| Column | Description |
|---|---|
| Period | The investment year (e.g. 2030, 2040). |
| Obj. weight | Weight of this period's costs in the objective — a discounting device. Set it to the discounted number of years the period stands for (at 5 % and ten years: 8.1078, 4.9775, 3.0558 for 2030, 2040, 2050). Only the ratios between periods change the plan. |
| Years | Calendar years the period stands for. PyPSA multiplies a period's energy-sum constraints by it — a CO2 cap on a period is a cap on its annual emissions times Years — but not its costs. A cap constant and the Years value are one decision. |

Clicking **Pathway** pre-fills 2030 and 2040 with weight 1 and Years 5 and 10; **Add period** appends a row 10 years later with weight 1 and Years 10. Treat these as
placeholders. PyPSA annuitises each row's `overnight_cost` with that row's `discount_rate`
and `lifetime` (Settings → Project defaults → Fill discount_rate writes the project rate into the rows)
and charges the annual figure in every period an
asset is active (`build_year` ≤ period < `build_year` + `lifetime`); the objective
weights are separate numbers you type and are not derived from that rate. The solve
is one perfect-foresight problem; there is no myopic (period by period) mode.

Add periods with **Add period** and remove them with the × button on each row.

You also choose how snapshots are mapped to periods:

- **Use snapshots.period column** — your `snapshots` sheet must have a `period`
  column assigning each snapshot to an investment period.
- **Repeat all snapshots for each period** — the full snapshot window is used for
  every period.

#### Rolling horizon

Enables rolling-horizon dispatch, which solves a sequence of overlapping windows
across the snapshot timeline. This is useful for long time series that exceed
practical LP memory limits. Storage state is forwarded between windows by the
backend.

**Parameters** (the window and the overlap are blank until you enter them, and a run or a chain without them is refused; 0 is a valid overlap):

| Parameter | Description |
|---|---|
| Chunks | Number of solve windows to divide the snapshot range into. Minimum 2. |
| Overlap (hours) | Hours that adjacent windows share, converted to PyPSA's snapshot count with the weights of the run (`ceil(hours / step)`). A higher overlap improves accuracy at the boundary between windows. |
| Terminal SOC target | Off by default. On adds a penalised soft target to the last window (storage ends the horizon with at least its starting energy); the run notes declare it. |
| Terminal SOC penalty | Shown when the target is on. The price, in currency per MWh, of one MWh of shortfall against the starting energy. Blank = automatic: twice the highest generator marginal cost (floor 1). It steers the solver only; reported costs exclude it. |

PyPSA carries storage, dispatch and commitment from one window to the next, so ramp limits and minimum up / down times are coupled across windows.
Rolling horizon **refuses cyclic storage** (end = start inside a window contradicts the carried state): press **Make non-cyclic for rolling**
(or `POST /api/model/make-noncyclic`) to write the flags into the workbook.

A rolling-horizon timeline below the inputs of the sub-tab *Windows* shows each window's start
and end timestamps, with overlap regions highlighted. The summary line displays
total windows, horizon length, and step size.

Rolling horizon cannot be combined with stochastic mode or SCLOPF.

#### Operating reserve by region

*Market → Market → Reserves → Operating reserve*. *Requirement for* is the whole system, or each region of a column of the buses sheet. By region, a table lists the regions: a blank field has the value of
the product, and *None* is a region without a requirement. *Add sharing* states how many MW for a region may be held in another one, or in all others together; without a row a region holds
all of its own. The lines between the regions are not checked, so state what they allow. Further products have the same choice. The result shows for each region the requirement, what is held
there, what comes from other regions, what is missing, the price and the income of the units.

#### Day-ahead and real time

*Market → Market → Day-ahead → Day-ahead and real time*. Needs rolling horizon: each window (for example 24 hours) is one day-ahead decision.

1. Day-ahead solves the window with the **forecast** of load, wind and solar. It fixes which slow units are on.
2. Real time solves the same hours again, one interval after the other, with the **actual** values, which are those of the model. Slow units keep their state; output, storage and
   fast units change. The held reserve may be used.
3. The next window starts from what real time left.

Limits (budgets, emissions, fuel contracts) and flexible demand count what real time did, not the plan. If a load differs from its forecast, a shifted load can miss its lower power limit; the
run notes say so, and also when a wrong forecast makes a limit impossible to keep. Market simulation replaces the solve, so it cannot be combined with this: switch one of them off.

Set the forecast errors in %, or give your own forecast in the sheets `RAGNAROK_ForecastLoad` (MW, one column per load) and `RAGNAROK_ForecastAvailability` (share of capacity, one column per
generator). With all errors at 0 and no sheet, the forecast is perfect. A unit is slow when its minimum up time reaches the number in the settings; the column `day_ahead_slow` (true or false)
on the generators or links sheet decides for one unit. Only committable units have an on/off state.

All results of the run are those of real time. The card **Day-ahead and real time** compares both: cost, load not served, forecast error, redispatch, and the settlement, where the day-ahead quantity is
paid at the day-ahead price and the change from it at the real-time price. A run takes longer than a rolling run: one more solve per interval, and another one for prices when units
are committable.

---

**Plans for a rolling run (*Chain* tab).** A window cannot see the rest of the year, so a yearly limit or a reservoir can
be used up too early. On the *Chain* tab, *Add plan* states how much of a limit may be used by each date, or the level a
storage should hold, with a price per unit (one line per point: time, value, price). *Method* and *Band* set how closely
the run follows it, for one plan or, under *How a rolling run follows its plans*, for all that state none of their own. The measured effect is
written beside the setting. Plans act only when rolling horizon is on.

*Make plans* on the same tab calculates them instead: an MT run solves the whole run window once on coarse time steps and
reads from it the use of every yearly limit, the level of every long storage, and their prices. It is a normal run in the
Queue and in History. The tab shows what it made, and what got no plan and why; *Apply* writes one or all into the
project. Three settings decide the MT run: its time step, unit commitment (*off* or *relaxed*), and the smallest storage
that gets a plan. All capacities must be fixed, and maintenance must have dates (*Place maintenance*). The usual order is *Make plans*, *Apply all*,
then a run with rolling horizon on.

*Run chain*, at the top of the tab, does this in one go: LT chooses the capacities that are extendable (a switch), PASA gives dates to maintenance that has none (a switch), MT makes the plans, then a rolling run (ST) follows them. It is one job in
the Queue, which shows the stage it is in, and leaves two results in History. Dates and plans stay in the run; those of the project
do not change. MT and ST have the same dates, and the results show them. *Check* says whether the chain can run and with which settings, without running it. Use
*Make plans* instead when you want to look at the plans, or change them, before they are used.

*Composing a chain.* The chain stands on the tab as one card per stage, in the order they run. *Template* gives a ready chain: which stages, and how
fine (*project settings* states no number, *fast*, *standard* and *detailed* do). It replaces the cards and links, and you can then change everything. *Add a stage*, *Earlier*, *Later* and *Remove*
change the stages, and the menu on a card changes its kind. *Settings of this stage* holds the stage's own values, for example the time step of MT, or the windows of
ST (fixed hours, or calendar months with a look-ahead). A field left empty uses the project's setting, which it shows in grey. A value on a card counts only in *Run chain*, not in *Make plans*.
The table below the cards says what passes: yearly limits and storage levels, each with its method (*target*, *hard*, *price*) and band; capacities and dates always pass as they are.
When a chain cannot run, the reason stands at the card or link, and *Run chain* waits. Today the stages run only in the order LT, PASA, MT, ST, each once;
LT and PASA can be left out. The chain is saved in the project, also while it is unfinished.

*Capacities in a chain (LT).* When the model has extendable assets, LT solves the run window once on coarse time steps, with every
capacity free, and the later stages run on what it chose, fixed. Its time step and unit commitment are under *How LT chooses capacities*.
LT sees only the mean of each step: a shorter peak, or maintenance without dates, can leave too little capacity. Then ST sheds load, or stops
at a window when load shedding is off; the results say so and advise a shorter step. The results list every asset before and after, the
investment cost (it is not in the cost of MT and ST), the cost of the whole chain with it, and how far that can be above the best
possible cost. *Apply capacities* writes the values into the project as fixed ones. Iterative transmission expansion does not work in a chain.

*Several investment periods in a chain.* With **Pathway** on in the run settings, LT solves all periods together on coarse steps. Each period is then
a year of its own, with the assets that exist in it, and goes through PASA, MT and ST, one period after the other. LT must be in the chain.
A limit with an `investment_period` covers all years of the period, so each year gets the limit divided by *Years*. A limit over all
periods is divided by what LT used in each; what LT left over is shared out by *Years*. Every period starts its storage at the stated level.
*Investment periods* in the results shows the years, weight, investment, MT and ST cost and load shed of each period, and the total: the sum of investment and ST cost times the
weight, with how far it can be above the best possible cost. *Show 2030* opens the comparison of that period below the table. *Run ST again*
solves only the period shown; the total then uses that run. Not possible with several periods: *Build to a reliability target*, the sheets
`RAGNAROK_PeriodBudgets` and carrier output cap or floor, and custom constraints. History lists the runs of one chain together under one heading.

*A reliability target in a chain.* Switch on *Build to a reliability target* under *Run the chain*. PASA then draws outages on the capacities LT
chose and counts the hours per year without enough power (LOLE). Above the target, LT is solved again and must build more firm capacity, until
the target is met or the most LT runs are used. The results show LOLE, the missing MW and the investment of every pass, and whether the target is
met. An extendable row that stands for several units needs `outage_unit_mw`: without it the row fails as one block, and building more of it does
not lower LOLE. PASA sees the electric system as one bus, unless *Transmission limits in PASA* further down the tab makes regions. Reservoir inflow counts: the `inflow`
of a storage unit, and the natural inflow of a dam of a hydro cascade that has a reservoir. Water released by one dam is not passed on to the next.

*Forced outages in a chain.* Switch them on under *Run the chain*. *Average* makes every unit smaller by its outage rate, all the time. *Samples* lets units
fail at drawn times and solves ST once per sample, one after the other, so ten samples take ten times as long. The results then show mean, standard error,
lowest and highest of cost, load shed, emissions and price. History keeps the sample with cost nearest the mean; its outages are in its sheet
`RAGNAROK_OutageSamples`. The same seed gives the same outages. Dispatchable generators fail, and links that state a rate; the columns
`forced_outage_rate` (0.05 = 5 % of the time), `mean_time_to_repair` (h) and `outage_unit_mw` (size of one unit, for a row that stands for several) set one
unit, and the settings serve blank cells. *Partial outages*, further down the tab, lists the units that can also be partly out: share of time, capacity left and
mean length. The rows are saved with the model. A chain and the outage studies both use them, and draw the same outages from the same seed.
An outage study of a run that already has outages draws its own in their place, so the rate acts once. Switch load shedding on: without it, a sample in which too much fails has no solution, and then there is no mean.

*Transmission limits in PASA*, on the same tab, is off to start with. *column* makes one region for each value of a column of the sheet `buses`, *auto* makes the number of
regions you state, with the weakest ties between them. *Show regions* lists the buses, load and capacity of each region, what can pass between them, and how much work the
number of regions is: one more doubles it. The results then give the unserved load of each region, the regions that are short together with the assets that limit their imports, and
the LOLE without the limits. Voltage angles are left out, so the shortfall is a lower estimate. The placement of maintenance does not use the regions.

*Water values from inflow scenarios*, on the same tab, is off to start with. Without it MT knows one inflow, and its value of stored water knows no dry year. Add rows for the inflows you
want: the inflow of the model times a factor, another year of the inflow in the model (*Add one per year in the model*), or a series of your own (*Start the series of ...* writes
the inflow of the model into the sheet `RAGNAROK_InflowSeries`, where you change it). Probabilities are weights; leave all of them blank for equal ones. The table shows how much water
each scenario has. Switch the setting on, and MT is solved once more for each scenario that differs from the model; ST gets the mean value of water. To let that value alone guide ST,
set the method of the storage plans to *price*; *target* and *hard* also hold ST near the mean level. The results show the value of water in each scenario, the mean and the standard
deviation, and *Over time* draws them. Each scenario knows its own future, so the value of keeping water back is usually too low. *Plans for the reservoirs of a hydro cascade* gives
dams a plan too, in 1000 m3. *Mean over time* covers the whole run, weighted by time; the value 0 at the very end does not count in it.

With *sddp* instead of *on*, the same scenarios are what can happen in each stage of the run, a week to begin with, and the plan does not know the next stage. MT works out what the water left at the end of a stage saves
later, for every level, and ST adds that at the end of each window; the storage plans get the method *cuts*. More settings appear: length of a stage, the chance that a dry stage goes on, number of
sampled paths, tolerance, seed. The results show whether it converged, the lower bound and the simulated cost with its interval, and the value and level of each storage over the paths. *Over time* draws them and the
future cost by level. Leave the method of the storage link and of the plans blank, or ST uses the mean level and value instead. It needs storages that are not cyclic, and dams in a line get their plans without the other switch.

*Results of Run chain*, below it, compares the two runs. Choose an ST run; runs on the same MT plans name the same MT run.
The first table sets MT beside ST: cost with load shedding, load shed, emissions and average price. The second shows, for
every plan, where ST ended and how far it was above and below the plan, with the dates. A warning appears when ST sheds load
that MT did not, when the costs differ by more than *Warn when ST and MT differ in cost by more than*, and when a plan was
left by more than *Warn when ST leaves a plan by more than*. Both limits are project settings under the tables. MT has longer
time steps and may leave out unit commitment, so it is usually cheaper. The difference holds that and the loss from solving
in windows; it is not the distance of ST to the best possible result.

*Run ST again* solves only ST, on the same MT plans, with the methods, bands, ST windows, number of outage samples and seed now on the tab. The model and all
other settings are those stored with the chosen run, so a different result comes from what you changed on the tab. The new run
joins the list. If the MT run was deleted, only the ST numbers remain and *Run chain* is needed. Runs made before this
comparison existed have no table of plans.

### 5.2 Policy group

#### Economic retirement

*Component → Generation, Renewables or Storage → Retirement*. Each shows its own units and may state its own values; the common values, for all three, are in the sub-tab *Common values* of each. The run chooses how much of an existing unit is kept, between 0 and today's `p_nom`. It works in a single run and in a chain with LT.

1. Give each unit its yearly fixed cost of staying open in the column `fom_cost` (currency per MW and year; the older `retirement_fixed_cost` is read where that is blank or 0). A unit without it cannot retire.
2. Say which units may retire: all with a stated cost, by rule (sheet, column, values), or one by one with the column `can_retire` (true or false).
3. Choose any MW or whole units. The size of a unit is `p_nom_mod`, else `outage_unit_mw`.

The investment of the past is not in the cost. The answer is for the modelled period: it is not a year of closure. The card **Economic retirement** shows MW kept and retired and the fixed cost saved.

#### Capacity market

*Market → Market → Capacity → Capacity market*. Units also earn money for capacity, which decides with energy which ones stay and which are built.

- **Requirement with a price**: the credited capacity of all units must reach the highest load + a margin, a number of MW, or what the reliability target of the chain asks for. The
  price is what one more MW would cost. *Price of missing capacity* is the highest price; blank = none may be missing.
- **Fixed payment**: a stated amount per credited MW and year.
- **Capacity credit**: the share of a unit's MW that counts, by carrier or in the column `capacity_credit` (0 to 1). With the reliability target PASA gives it.

The payment goes from consumers to units, so it is not in the system cost. The card **Capacity market** shows the price, the credited MW and the income of each unit; the company statement has a
line for it. The numbers have no starting value: a run asks for them.

#### Procurement (Experimental)

*Market → Procurement*. For a buyer of electricity: which offers to sign and how much, under the tariff, with own equipment, so that the cost is least. Every part is there when it has rows. Solar alone, a tariff with a
battery, or offers alone can each be run.

1. **Site**: *Add site* makes a bus and a load (the same every hour, the energy of a year with a shape, or values hour by hour), or takes buses of the model. Set **A run solves** to *The site*. The market price is
   needed by index, floor, cap, collar and settled offers only. *Heat and gas* adds the heat of the site: the heat demand, or the gas its boiler uses today with the efficiency of the boiler.
2. **DER**: own equipment behind the meter. The buttons open the usual builders with the bus of the site filled in. Where the size may change (`p_nom_extendable`), the run chooses it. *Heat and CHP* adds a heat pump, an electric boiler, a CHP or a heat store; efficiencies and costs are yours to enter.
3. **Offers**: *Basics* (kind, seller, in force already, and a group of which at most one is signed, such as two terms of one seller), *Price* (the structure and only the prices it uses) and *Volume* (most and least MW, lots, output by hour, take-or-pay, surplus). *Energy* is power or gas. The kind *Certificate* is proof of renewable energy without energy: a price and, if you like, a most for a year.
4. **Tariffs**: lines with a price for months, days and hours. Lines that hold in the same hour add up. The table below shows the sum by hour; "none" is an hour without a price. *Use tiers by monthly quantity* adds from and to in MWh a month. *Fixed part* is paid by the
   month, and *Levies* are shares of other lines. *Demand charge* is paid for the highest power, bought under the tariff or, with *Power that counts*, all through the meter: of each month, of the month with a share of the months before, or one contracted power for the year. Only the fields of
   the chosen basis are shown. Several tariffs of one energy for one site need the same group in *Basics*; the run solves the site once with each and takes the cheapest.
5. **Target**: the renewable share of all power the site uses, over the year, in each month or in each hour. By hour, only renewable energy of the same hour counts, and certificates do not. *Own equipment* says which generator is renewable. With a price of
   missing energy the run may miss the target and pay; without one it must be met, and a run that cannot names the share that can be reached.
6. **Programs**: who pays own equipment to be ready and to deliver when called. Enter the payment for readiness or delivery and the longest call. Calls are a series you enter (the share of the promised power in each hour); without it the power is only kept
   ready and nothing is delivered. What is promised does not lower the bill in the same hour.
7. Save each page, start a run as usual, and read **Result** or the card in Results → Analytics: the plan (offers not taken show the price at which they would be), the bill by line, the
   demand charge by month, the bill under each tariff, the targets with the share by year, month and hour, the programs, the own equipment and the total. A site with gas also shows gas, power, both bills and CO2 (where the carriers state it) against the equipment of today.

A size that costs nothing in itself (an offer without a fixed cost) is reported as the least that is enough; the plan says up to which MW the cost would be the same.

**Several years.** With investment periods switched on in *Multi-year planning*, the pages show the years; with one year nothing new has to be filled in.

- *Offers → Years and term*: the first and last year in which an offer can begin, its term, and the yearly change of its prices. The run signs it once, in the year that is best. The change counts from the year the prices are entered for; blank is the year in which the contract begins. For a contract in force, enter the year in which it began.
- *Tariffs → Years*: for each line its first and last year and a yearly change. For a new price from a year on, end the old line and add one. Each modelled year needs an energy line.
- *Target*: the year in which it holds, so the share can rise with one target for each year.
- *DER*: own equipment is built in its `build_year` and stands for its `lifetime`. To let the run choose the year, enter one row for each.
- *Result*: contracts, equipment, bill and share by year; the total as present value, with the weights of the periods, and undiscounted.

A period of five years counts as its first year, five times. A contract that ends inside a period counts to the end of it, and the result says so.

A missing or wrong value is named on the page, by *Check what a run would use*, in the dry run and in the run. Amounts are for the hours the run stands for: a run of one day shows the cost of one day. A demand charge and
the limits of tiers are taken for the part of the month that is in the run. A demand charge needs every hour, so sampled or averaged hours are refused. Market prices are taken as given.

**Risk.** The page *Risk* asks how far the cost can move when the market price does. Add a row, enter the *CVaR level* (0.95 looks at the worst 5 % of the scenarios), and say where the scenarios come from: a number to draw from the days of the run, a spread of
the price level, or scenarios of your own in the second table. Load and output of contracts move only if you enter a spread or a factor for them. *Weight of risk* (0 = only the expected cost, 1 = only the bad cases) and *CVaR at most* each take one value or a
list; each value gives one mix of contracts. *Result → Risk* shows the cost in every scenario, each contract with its spread, and the mixes. A fixed price has no spread, an index price has all of it, a cap cuts the dear cases. The battery and the heat pump
do not react to a scenario.

**Comparison.** Name each case in Run → Scenarios and change what makes it different, for example the column *active* of one offer to `no`. Run the cases, then choose them in *Result → Comparison*: what is signed, each line of the bill, share, peak and
CO2 side by side, with the change against the first. *Results → Reporting*, perspective *Procurement*, writes plan, bill, cases, risk, inputs and limits as a report; *Compare with* adds the cases. The exported workbook holds the same figures.

**A buyer so large that it changes the price.** A run takes the market price as given. Where your draw moves it, open *Price loop*. The grid model and the site are then solved in turns: the grid gives the price at the meter, the site answers with what it
draws, and the grid is solved again with that draw.

1. The model needs the grid beside the site. If no line joins the site to it, enter the bus at which it draws on the page *Site* (*and its bus*).
2. *Offers → Volume*: say for each delivered offer whether the grid model makes its energy already. Answer *No: it comes from outside* for a plant that is not in the model. If you say nothing, it counts as made in the grid, and the result names the offer.
3. Enter the *Tolerance* (the change of price and draw that you accept, 0.01 = 1 %) and the *Most passes*. Press *Start* and keep the page open; if you leave it, press *Continue* when you are back.
4. The table shows each pass: load in the grid, mean price, answer of the site, cost, and the change of price and draw. *Settled* means that both are within the tolerance. *Not settled* means that the passes ran out.

Often the draw jumps: at a high price the site runs its own unit, the price falls, and it buys again. Then enter a *Damping*, for example 0.5: the grid takes over half of the change in each pass. The end shows the plan, its cost against the plan at the
first price, and the change of the price. It is a plan that is best at the price it leads to. It does not show what a buyer could gain by holding back its draw on purpose, nor that there is no other such plan. The loop is an ordinary Flow: *Show in Flow* opens it.

**From an older project.** What the former page *Hedging mix* held is offered once at the top of *Offers* and *Risk*: add it as rows or leave it.

*시장 → 조달 (Market → Procurement, 실험 기능)*. 전력을 사는 쪽의 도구입니다. 요금제와 자체 설비가 있을 때 어떤 제안을 얼마나 계약해야 비용이 가장 적은지 구합니다. 각 부분은 행이 있을 때만 들어갑니다. 태양광만, 요금제와
배터리만, 제안만 넣고도 실행할 수 있습니다.

1. **Site**: *Add site*로 모선과 부하를 만들거나(매시간 같은 값, 연간 사용량과 형태, 시간별 값) 모델의 모선을 고릅니다. **A run solves**를 *The site*로 둡니다. 시장가격은 index, floor, cap, collar, settled 제안에만 필요합니다. *Heat and gas*에서 사업장의 열을 넣습니다. 열 수요를 넣거나, 지금 보일러가 쓰는 가스와 보일러 효율을 넣습니다.
2. **DER**: 계량기 뒤의 자체 설비입니다. 버튼을 누르면 기존 작성 화면이 사업장 모선이 채워진 채로 열립니다. 크기가 바뀔 수 있으면(`p_nom_extendable`) 실행이 크기를 정합니다. *Heat and CHP*에서 히트펌프, 전기보일러, 열병합, 축열조를 더합니다. 효율과 비용은 직접 넣습니다.
3. **Offers**: *Basics*(종류, 판매자, 이미 발효된 계약, 그리고 하나만 계약하는 묶음. 예: 한 판매자의 두 가지 조건), *Price*(구조와 그 구조가 쓰는 가격만), *Volume*(최대·최소 MW, 단위 물량, 시간별 출력, 의무인수, 잉여). *Energy*는 전력 또는 가스입니다. *Certificate*는 에너지 없이 재생에너지임을 증명하는 인증서로, 가격과 필요하면 연간 최대량을 넣습니다.
4. **Tariffs**: 월, 요일, 시간별 단가를 줄로 넣습니다. 같은 시간에 걸리는 줄은 더해집니다. 아래 표가 시간별 합계를 보이며, "none"은 단가가 없는 시간입니다. *Use tiers by monthly quantity*를 누르면 월 사용량 구간(MWh)을 넣을 수 있습니다.
   *Fixed part*는 월 단위로 내고, *Levies*는 다른 줄에 대한 비율입니다. *Demand charge*(기본요금)는 최대전력에 냅니다. *Power that counts*에서 이 요금제로 산 전력만 셀지, 계량기를 지나는 전력 전부를 셀지 고릅니다. 매월 최대, 이전 달들의 일정 비율을 반영한 최대, 연간 계약전력 가운데 고르며, 고른 방식에 필요한 칸만
   보입니다. 한 사업장에 같은 에너지의 요금제가 여럿이면 *Basics*에 같은 묶음 이름을 넣습니다. 실행은 요금제마다 한 번씩 풀어 가장 싼 것을 택합니다.
5. **Target**: 사업장이 쓰는 전력 전체 가운데 재생에너지 비율을 연간, 월별, 시간별로 정합니다. 시간별이면 같은 시간의 재생에너지만 세고 인증서는 세지 않습니다. *Own equipment*에서 어느 발전기가 재생에너지인지 정합니다. 부족분 가격을 넣으면 목표에 못 미친 만큼
   값을 치를 수 있고, 비워 두면 반드시 달성해야 합니다. 달성할 수 없으면 가능한 비율을 알려 줍니다.
6. **Programs**: 자체 설비가 대기하거나 호출에 응하면 대가를 주는 제도입니다. 대기 또는 공급에 대한 대가와 가장 긴 호출 시간을 넣습니다. 호출은 직접 넣는 시계열(시간별로 약속한 전력 중 호출되는 비율)입니다. 넣지 않으면 대기만 하고 공급은 없습니다. 약속한 전력은
   같은 시간에 요금을 낮추는 데 쓰지 않습니다.
7. 화면마다 저장하고 평소처럼 실행한 뒤 **Result** 또는 Results → Analytics의 카드를 봅니다. 구매 계획(계약하지 않은 제안은 계약하게 되는 가격), 항목별 요금, 월별 기본요금, 요금제별 비용, 목표 달성률(연간, 월별, 시간별), 제도별 수입, 자체 설비, 합계가 나옵니다. 가스를 쓰는 사업장은 지금 설비와 비교한 가스, 전력, 두 요금, CO2(에너지원에 배출계수가 있을 때)도 보입니다.

크기 자체에 비용이 없으면(고정비가 없는 제안) 필요한 만큼의 가장 작은 크기를 보입니다. 몇 MW까지 비용이 같은지도 함께 나옵니다.

**여러 해.** *Multi-year planning*에서 투자 기간을 켜면 화면에 연도 칸이 나타납니다. 한 해만 다룰 때는 새로 채울 것이 없습니다.

- *Offers → Years and term*: 제안이 시작될 수 있는 첫해와 마지막 해, 계약 기간, 가격의 연간 변화율입니다. 실행은 가장 유리한 해에 한 번만 계약합니다. 변화율은 가격을 적은 기준 연도부터 셉니다. 비워 두면 계약이 시작되는 해입니다. 이미 발효된 계약에는 시작된 해를 넣습니다.
- *Tariffs → Years*: 줄마다 첫해, 마지막 해, 연간 변화율을 넣습니다. 어느 해부터 단가가 바뀌면 기존 줄을 끝내고 새 줄을 더합니다. 다루는 해마다 에너지 단가가 있어야 합니다.
- *Target*: 목표가 적용되는 해입니다. 해마다 목표를 하나씩 두면 비율을 높여 갈 수 있습니다.
- *DER*: 자체 설비는 `build_year`에 지어 `lifetime` 동안 서 있습니다. 짓는 해를 실행이 고르게 하려면 해마다 행을 하나씩 넣습니다.
- *Result*: 연도별 계약, 설비, 요금, 달성률과 합계입니다. 합계는 기간 가중치를 쓴 현재가치와 할인하지 않은 값으로 나옵니다.

5년짜리 기간은 첫해가 다섯 번 반복되는 것으로 봅니다. 기간 중간에 끝나는 계약은 그 기간 끝까지 세며, 결과에 그렇게 적힙니다.

빠지거나 틀린 값은 해당 화면, *Check what a run would use*, 시험 실행, 실행에서 이름으로 알려 줍니다. 금액은 실행이 대표하는 시간의 값입니다. 하루를 실행하면 하루 비용입니다. 기본요금과 구간 한도는 그 달 중 실행에 들어간
부분만큼 적용합니다. 기본요금에는 모든 시간이 필요하므로 표본이나 평균으로 줄인 시간은 거부합니다. 시장가격은 주어진 값으로 봅니다.

**위험.** *Risk* 화면은 시장가격이 움직일 때 비용이 얼마나 달라지는지 봅니다. 행을 더하고 *CVaR level*(0.95면 가장 나쁜 5 %의 시나리오)을 넣은 뒤, 시나리오를 어디서 얻을지 정합니다. 실행한 날들에서 뽑을 개수, 가격 수준의 변동 폭, 또는 둘째 표에 직접 적는
시나리오입니다. 부하와 계약 출력은 변동 폭이나 배수를 넣을 때만 움직입니다. *Weight of risk*(0이면 기대비용만, 1이면 나쁜 경우만)와 *CVaR at most*에는 값을 하나 또는 여럿 넣을 수 있고, 값마다 계약 조합이 하나씩 나옵니다. *Result → Risk*에서 시나리오별 비용, 계약별
변동 폭, 조합을 봅니다. 고정가격은 변동이 없고, 연동가격은 변동을 모두 받으며, 상한은 비싼 경우만 줄입니다. 배터리와 히트펌프는 시나리오에 반응하지 않습니다.

**비교.** Run → Scenarios에서 사례마다 이름을 붙이고 다른 점만 바꿉니다. 예를 들어 한 제안의 *active*를 `no`로 둡니다. 실행한 뒤 *Result → Comparison*에서 고르면 계약 내용, 요금 항목, 비율, 최대전력, CO2가 나란히 나오고 첫 사례와의 차이도 보입니다.
*Results → Reporting*의 *Procurement* 관점은 계획, 요금, 사례, 위험, 입력, 한계를 보고서로 씁니다. *Compare with*로 사례를 더합니다. 내보낸 통합문서에도 같은 값이 있습니다.

**가격을 움직이는 큰 수요자.** 실행은 시장가격을 주어진 값으로 봅니다. 사업장의 수요가 가격을 바꿀 만큼 크면 *Price loop* 화면을 씁니다. 전력망 모델과 사업장을 번갈아 풉니다. 전력망이 계량기 지점의 가격을 내고, 사업장이 그 가격에서 얼마나 받을지 답하고,
그 수요로 전력망을 다시 풉니다.

1. 모델에 사업장과 전력망이 함께 있어야 합니다. 사업장과 모델을 잇는 선로가 없으면 *Site* 화면의 *and its bus*에 전력을 받는 모선을 넣습니다.
2. *Offers → Volume*에서 인도형 제안마다 그 전력을 전력망 모델이 이미 만드는지 적습니다. 모델에 없는 발전소라면 *No: it comes from outside*를 고릅니다. 적지 않으면 전력망이 만드는 것으로 보고, 결과에 그 제안의 이름이 나옵니다.
3. *Tolerance*(허용할 가격과 수요의 변화, 0.01 = 1 %)와 *Most passes*(최대 반복 횟수)를 넣습니다. *Start*를 누르고 화면을 열어 둡니다. 화면을 떠났다면 돌아와서 *Continue*를 누릅니다.
4. 표에 반복마다 전력망에 넣은 부하, 평균 가격, 사업장의 답, 비용, 가격과 수요의 변화가 나옵니다. *Settled*는 둘 다 허용 범위 안이라는 뜻이고, *Not settled*는 정한 횟수를 다 썼다는 뜻입니다.

수요가 두 계획 사이를 오가는 일이 흔합니다. 가격이 높으면 자체 발전기를 돌리고, 그러면 가격이 내려가 다시 삽니다. 이럴 때 *Damping*에 0.5 같은 값을 넣으면 반복마다 변화의 절반만 반영합니다. 끝나면 계획, 첫 가격에서 세운 계획과의 비용 차이, 가격 변화가 나옵니다.
이 계획은 스스로 만든 가격에서 가장 싼 계획입니다. 수요를 일부러 줄여 얻을 수 있는 이익을 보여 주지 않으며, 다른 해가 없다는 증명도 아닙니다. 반복은 일반 Flow이며 *Show in Flow*로 열 수 있습니다.

**이전 프로젝트.** 예전 *Hedging mix* 화면의 내용은 *Offers*와 *Risk* 위쪽에 한 번 제시됩니다. 행으로 더하거나 그대로 둘 수 있습니다.

#### Carbon price

Applies an economy-wide carbon cost to all generators: price × the carrier's
`co2_emissions` ÷ the generator's efficiency × its output. The carbon-pricing module sends it to
PyPSA as an extra term of the objective; your `marginal_cost` column is **not** changed and stays
the fuel cost. The results report fuel and carbon as separate lines. Anyone who solves an exported
PyPSA file will not see the price in it: it is a run setting.

**Scalar price** — enter a flat rate in currency per tonne CO2. This value is
applied to every snapshot when no schedule is defined.

**Schedule** — add year-indexed rows to ramp the carbon price over time. When a
schedule is active, the scalar price input is disabled. Each snapshot uses the
price from the most-recent schedule entry whose year is at or before the
snapshot's year. For pathway runs, the investment period year is used; for
single-period runs, the snapshot timestamp year is used. Schedule rows are
automatically kept in ascending year order.

The carbon price is a flat per-tonne adder. There is no ETS permit curve, permit
banking, or endogenous carbon market clearing.

#### Annual budgets

PyPSA's generator `e_sum_min` / `e_sum_max` and the `constant` of a GlobalConstraint (a CO2 cap, an
operational limit) are **totals over the modelled horizon**. They are never scaled to it: a cap of
1,000,000 t typed for a 168 h run is the whole allowance of that week, which is effectively no cap.
To state a **yearly** budget, add a row here (component, name, attribute, per-year value). The module
writes `annual × Σw / 8760` into PyPSA, where Σw is the sum of the generators snapshot weighting in
hours (a 168 h run gets 168/8760 of it; a 4-hourly model with weight 4 counts real hours). The table
shows the per-year value, the horizon and the value PyPSA gets; **Write into the workbook** puts it
into the component rows (apply again after changing the snapshots). Each run recomputes it for its
own window and lists it in the run notes.

*Pathway runs:* a generator `e_sum` is one total for the whole horizon (energy may move between
periods). A GlobalConstraint with an investment period is that period's total, annual × its hours /
8760 × its Years weight; without a period it covers all periods, each weighted by its Years. Caps you
type directly in the Constraints tables are totals and stay as typed. *Rolling horizon:* an `e_sum`
budget is split across the windows by their share of the hours; a GlobalConstraint budget is refused.

If the timestamps are 4 h apart but the snapshot weighting is 1, the notes and the model check warn
that every total is a quarter of the real one; nothing is changed for you.

#### Fuel costs

Fuel prices are a time series per fuel; a thermal unit pays `fuel price / efficiency + variable O&M` for each MWh of
electricity. The fuel-costs module turns the prices into each unit's marginal cost **when the run starts**; the workbook's
`marginal_cost` column is not rewritten. Three inputs, all visible in the workbook:

* **RAGNAROK_FuelPrices** (a time-series sheet): `snapshot` plus one column per fuel carrier, in currency per MWh of
  *thermal* energy. A blank cell means no price for that carrier at that hour; the unit keeps the marginal cost the workbook
  has there, and the run notes say so.
* **carriers.fuel_cost_thermal**: a constant price, used for a carrier that has no column in the price sheet. The
  **Fuel & commodity prices** importer writes it (it no longer touches any generator).
* **RAGNAROK_VariableOM** (a table): `component` (Generator or Link), `name` (or `carrier` for every unit of a carrier;
  the name row wins), `vom` in currency per MWh of electricity. A unit without a row has VOM 0 and is listed in the run notes, except a CCGT-style Link whose fuel is priced on its supply generator: it keeps its own `marginal_cost` (VOM x efficiency, as the plants catalogue writes it) as its VOM.

A **Link** that burns fuel (a CCGT from a gas bus to the electric bus) is priced per MWh of its input: when a fuel-supply
generator sits on its input bus the fuel is priced there (`marginal_cost = fuel price`) and the Link carries
`VOM x efficiency`; with no supplier the Link carries `fuel price + VOM x efficiency`. A priced unit with no efficiency is
refused with an error, because dividing by a silent 1 understates the fuel cost. Carbon is not part of the marginal cost: the
carbon price is added to the objective by the carbon-pricing module, and the system marginal price is a result of the run.
Switch the module off with `options.fuelCosts.enabled = false`.

*Stochastic runs.* Each scenario gets its own series, `fuel price / efficiency + VOM` with the scenario's own fuel price and
efficiency. Scenario fuel prices come from the table **RAGNAROK_FuelPriceScenarios** (`scenario`, `carrier`, `snapshot` blank
for all hours, `price` or `multiplier`; it is a separate table because the price sheet is one row per snapshot) or from stochastic
override rows (`carriers.fuel_price`, see Stochastic above). The results then show `fuelCosts.scenarios` (each scenario's breakdown
and LCOE), `fuelCosts.expected` (probability-weighted means) and, as the main rows, the highest-probability scenario, named in
`representativeScenario`. The preview shows each scenario's mean marginal cost.

**Market > Policy > Carbon > Carbon price > Fuel costs > Preview fuel costs** lists, per unit, the marginal cost the run would send and its
fuel / VOM / carbon split per MWh, without solving. The run's **fuelCosts** result adds dispatch-weighted components and each
unit's levelised cost over the horizon: (capex + fixed O&M from PyPSA's statistics + fuel + VOM + carbon) / generation; a unit
that did not generate has none.

#### Standard Constraints

This section contains two editors side by side:

**Custom solver constraints** — a table of UI-authored linopy constraints applied
via `extra_functionality`. Each row has an enabled toggle, a label, and constraint
parameters. Supported metrics:

| Metric | Description |
|---|---|
| `co2_cap` | CO2 emission intensity cap (kg CO2e/MWh system average). |
| `max_load_shed` | Total load shedding cap (MWh over the modelled window). |
| `carrier_max_gen` | Generation cap for a named carrier (MWh). |
| `carrier_min_gen` | Generation floor for a named carrier (MWh). |
| `carrier_max_share` | Dispatch share cap for a named carrier (%). |
| `carrier_min_share` | Dispatch share floor for a named carrier (%). |
| `carrier_max_cf` | Capacity factor cap for a named carrier (fraction 0–1). |
| `carrier_min_cf` | Capacity factor floor for a named carrier (fraction 0–1). |
| `carrier_max_cap` | Total capacity cap for a named carrier (MW). Binds only where the carrier has extendable capacity. |
| `carrier_min_cap` | Total capacity floor for a named carrier (MW). Binds only where the carrier has extendable capacity. |
| `carrier_max_cap_share` | Capacity share cap for a named carrier (carrier MW / total MW, %). |
| `carrier_min_cap_share` | Capacity share floor for a named carrier (carrier MW / total MW, %). |

**PyPSA global_constraints sheet** — a table editor for the native PyPSA
`global_constraints` workbook sheet. Changes here persist directly into the
workbook and are included in any subsequent export. Use this for PyPSA-native
system-wide constraints such as CO2 budget limits and primary energy limits.

#### Advanced Constraints

A free-text editor for a custom DSL (domain-specific language). Write one
constraint per line; `#` starts a comment.

**DSL grammar and examples:**

| Expression | Meaning |
|---|---|
| `gen(carrier)` | Total energy dispatched by a carrier (MWh). Bare `gen` = all supply. |
| `cap(carrier)` | Installed capacity (MW). Bare `cap` = all supply. |
| `emissions(carrier)` | Total CO2 emissions (tCO2). Bare `emissions` = system total. |
| `load_shed` | Unserved energy (MWh). |
| `cf(carrier)` | Capacity factor for a carrier (fraction 0–1). |
| `gen(solar & wind)` | Union selector: sums over carrier `solar` *or* `wind`. Works in `gen`/`cap`/`cf`/`emissions`. |
| `cap(type, solar & wind)` | Column selector: sums over generators whose `type` column is `solar` or `wind` — any generator column works, e.g. a joint 100 GW VRE cap: `cap(type, solar & wind) <= 100000`. |

Combine terms with `+`, `-`, and `*` with a scalar constant, and close with `<=`,
`>=`, or `=` and a right-hand-side value.

```
# Require coal dispatch to stay below 200 GWh
gen(coal) <= 200000

# Cap nuclear capacity factor
cf(nuclear) <= 0.85

# Require combined solar + wind to supply at least 5 GWh
gen(solar) + gen(wind) >= 5000

# Emission intensity cap: average emissions per MWh <= 0.4 tCO2
emissions <= 0.4 * gen
```

After each run, the **Applied constraints (last run)** list below the editor
shows every constraint that was active — from the custom table, DSL, or
installed plugins — along with its source badge and, where available, its dual
variable (shadow price, labelled λ).

---

### 5.3 Solve group

#### Stochastic

Configures two-stage stochastic scenario planning. Investment (capacity)
decisions are shared across all scenarios; dispatch is scenario-specific. At
least two scenarios are required.

**Enabling** — click **On**. The button is disabled when rolling horizon is
active; disable rolling horizon first.

Each scenario row has:

| Field | Description |
|---|---|
| Name | A label for the scenario (e.g. `high_demand`, `low_wind`). |
| Weight | Relative probability weight. Weights are normalized to sum to 1 at solve time. |
| Advanced overrides | Per-cell value overrides for any sheet column (for creating variant input data per scenario). To change a **fuel price** in one scenario choose sheet `carriers`, attribute `fuel_price`, scope by carrier name, `multiply` (or `set`): it scales the fuel term of the fuel-costs module only (not the variable O&M). A `marginal_cost` override of a unit that module prices is refused with an error naming the scenario; use the fuel price instead. `efficiency` overrides are honoured. |

Add scenarios with **+ Add scenario** and remove them with the delete button on
each row.

Stochastic mode cannot be combined with rolling horizon or SCLOPF.

CVaR risk aversion is not in the GUI. Set it through the API or MCP with `options.riskPreference`
(see [backend.md §7.3](backend.md#73-stochastic)).

#### Security-constrained (SCLOPF)

Enables N-1 security-constrained linear optimal power flow. Every dispatch
decision must remain feasible under the outage of any single passive branch
(line or transformer) in the network.

**Enabling** — click **On**. The button is disabled if rolling horizon or stochastic mode is
active; disable that mode first.

When enabled, the section shows the count of branches in N-1 coverage, broken
down by lines and transformers.

SCLOPF cannot be combined with rolling horizon or stochastic mode. It works with multi-period
pathway. The API can limit the secured branches to a subset (`securityConstrainedConfig.branchOutages`);
the GUI secures all of them.

#### Solver

Settings for the optimisation step.

| Setting | Options | Default | Notes |
|---|---|---|---|
| Threads | auto, 1, 2, 4, 8 | auto | `auto` lets HiGHS use all available cores. Concurrent queued solves share the cores. |
| Method | Auto, Simplex, IPM, PDLP, HiPO | Auto | HiGHS's LP method. `Auto` lets HiGHS choose. HiPO falls back to IPM where the HiGHS build lacks it. Method does not apply to MIP or unit-commitment runs. |
| Crossover | On, Off, Auto | On | The step after an interior-point solve (IPM / HiPO, on HiGHS and TZ-HiGHS) that moves the solution to a vertex. It does nothing for simplex. Off skips it: faster on large models, but dispatch and prices can be a mix between equally cheap optima. Auto runs it only when interior point ends without proving optimality. With Off or Auto, the run's notes say the solution is not a vertex solution. |
| Solution acceptance | Lenient, Strict | Lenient | What counts as a successful solve. Lenient accepts any solution the solver toolchain validated, including interior-point (IPM / HiPO) runs that finish without crossover. Strict requires an optimal vertex solution. |
| Auto-scale objective | Off, On | On | Scales the objective before the solve. It can speed up simplex. |
| Fixed limits as bounds | Off, On | Off | Saves solver memory on large models: the output limits of units with a fixed capacity go to HiGHS as simple bounds instead of separate constraints. On one full-year model peak memory fell from 19.2 to 10.7 GB with the same results; the solve is not faster. Where several solutions cost the same, the solver may return a different one. Applies to a single LP solve; rolling, pathway, stochastic, N-1, two-stage, iterative expansion and unit-commitment (integer) runs ignore it. |

The sub-tab **Advanced** holds:

- **Solver**: the solvers installed in the backend environment. HiGHS is the default.
  **TZ-HiGHS (faster HiPO)** is TransitionZero's fork of HiGHS for large energy-system models. It is listed once it is
  installed: `python -m backend.scripts.install_tz_highs` from the repository folder, with the backend's Python. Choose
  **HiPO** as the method to benefit. It is a research prototype and can need more memory than HiGHS; results should match
  HiGHS within solver tolerances. The run's notes and its History chip say which build solved it.
- **Committable big-M (MW)** and **Cycle basis method** (`bfs-refined` or `paton`).
- **Transmission losses**: secant-based line and link losses. This adds constraints per branch.
- **Linearised unit commitment**: relaxes committable binaries to an LP.
- **Compute infeasibilities (IIS)**: on an infeasible solve, appends the solver's IIS. Gurobi and Xpress only.

The sub-tab **Piecewise costs** holds the **Piecewise formulation**: how PyPSA formulates each piecewise curve (see above).

#### Power flow

Runs a power-flow study instead of an optimisation. **Mode** is **Off (optimise)** or **On**; **On** is
disabled while a mode that conflicts with it is active. **Method** is **AC (Newton-Raphson)** or **Linear (DC)**. The study does not dispatch. It cannot be
combined with rolling horizon, stochastic mode, SCLOPF, pathway or sampled blocks.

---

### Cost columns (PyPSA semantics)

Ragnarok passes the cost columns to PyPSA unchanged, and they mean what PyPSA says:

| Column | Meaning |
|---|---|
| `capital_cost` | Cost per MW (MWh, MVA) for the **modelled horizon** (your snapshots), as is. A year of snapshots makes it a yearly cost; three hours makes it a three-hour cost. No annuity, no scaling. |
| `overnight_cost` | The upfront price. PyPSA turns it into the horizon cost: `overnight × annuity(discount_rate, lifetime) × years in the horizon`. Needs the row's `discount_rate`; a blank `lifetime` is infinite (the annuity is then just the rate). When both columns are filled, `overnight_cost` wins. |
| `fom_cost` | Fixed O&M per MW and **year**. A run multiplies it by its own length in years. |
| `discount_rate`, `lifetime` | Read from the row. **Settings → Discount rate → Fill discount_rate** writes the project rate into the rows that have an `overnight_cost`. |

The Capacity Expansion card reads these back from PyPSA's own statistics: CAPEX over the horizon, split into
new build and already built (sunk), the overnight cost and the fixed O&M; "CAPEX per year" is the horizon figure divided
by the years in the horizon.

**Older workbooks.** A workbook saved before this basis (no `ragnarok_schema_version`) kept an overnight price in
`capital_cost` and Ragnarok annuitised it when it ran. Opening one moves those numbers once to `overnight_cost`
(setting `discount_rate`, and a 20-year `lifetime` where it was blank) so the result is unchanged, and shows you the list of rows it
changed; a piecewise capital curve is flagged for you to review, and a saved scenario that overrides `capital_cost` now overrides `overnight_cost`. Older stored runs are re-read the same way.

### 5.4 App group

#### Appearance

A list of every carrier defined in the model with a color swatch for each. Click
a swatch to open the color picker and change that carrier's color across all
maps, legends, and charts. Drag a row by its grip handle to reorder carriers;
the order controls legend and chart stacking order throughout the application.

#### Project defaults

Settings that affect parsing and display across all sessions.

| Setting | Options | Default | Effect |
|---|---|---|---|
| Date format | Auto-detect, YYYY-MM-DD (ISO), DD-MM-YYYY, MM-DD-YYYY | Auto-detect | Declares the format of snapshot timestamps in the input workbook so the parser can resolve ambiguous strings. Display is always canonical ISO. |
| Currency | Dropdown of common currencies | USD ($) | Sets the symbol shown in KPI strips, carbon price fields, and chart labels. |
| Discount rate | Fraction (0–1) | 0.05 | The project discount rate (0.05 = 5% WACC). It changes no cost at run time: the buttons beneath it (a Forge action) write it into the `discount_rate` column of every row that has an `overnight_cost`; PyPSA annuitises with the row's own rate, and a run is refused if such a row has none. |
| Load shedding | Off / On | Off | When On, PyPSA's `add_load_shedding` puts a VOLL (value of lost load) generator (`<bus> load shedding`, carrier `LoadShedding`) at each bus, sized by the system peak of static and time-series loads, rather than causing solver infeasibility. |
| Value of lost load | Currency/MWh | 2000 | Visible only when load shedding is On. Sets the penalty cost for unserved energy. |
| Show experimental functions | Off / On | Off | Unconfirmed experimental features (such as Actor market, Stage chain, Physical risk, Bid strategy, Reliability studies, Procurement, and Flow) are hidden when Off: they are in no menu, list or page, and are refused in the app, over the API and over MCP. The setting says how many are hidden; click the line to see which. When On they are shown at once with a red **Experimental** badge and work, and experimental MCP tools return a warning. Saved projects that already use an experimental feature still open, save and export, with an on-screen notice, and keep their data. A run of one is refused while the switch is Off, also when only a sheet of the feature has rows (for example fuel prices or pollutants): turn the switch On, or remove the rows. 꺼져 있으면 실험 기능은 메뉴, 목록, 화면 어디에도 보이지 않고 실행도 거절됩니다. 설정 화면에 숨은 기능의 수와 이름이 나옵니다. 켜면 바로 **Experimental** 표시와 함께 나타납니다. 이미 실험 기능을 쓰는 프로젝트는 그대로 열리고 데이터도 남습니다. |

#### Limits

Limits on how large a study or request may grow. Every box starts blank, and a blank box means **no limit**. Enter a number to set
one; clear the box to remove it. The limits are saved in the project. When one applies, the app says so and names it.

| Limit | What happens beyond it |
|---|---|
| Siting weather points | A larger weather grid is cut to this many points and says so; without a grid, more places are refused |
| ESS sweep steps, Bid sweep steps | The sweep solves this many points and the result says so |
| Company finance horizon (years) | Cash flows stop there and the result says so |
| Runs compared side by side | No more runs can be added in Analytics → Comparison |
| Demand database years | The request is refused |
| Screening dataset sites, analysis sites, region structure sites, longest lag (hours) | The upload or analysis is refused |
| Network matrix size (branches) | Network analysis leaves the matrix out and says so |
| Near-optimal carriers | The near-optimal study explores this many, two solves each, and names the rest |
| Result table rows | Ranked tables (LMP lines, worst adequacy periods, fuel-cost notes, frequent values, sectors) show this many rows and say so |
| Statistics time steps | A statistics time series is averaged into this many steps and says so |
| Series in one chart | The chart draws this many lines or bar groups and says so |
| Uploaded file size | A larger screening dataset, Siting potential, plugin, plugin data file or tab module is refused |
| Run file loaded whole | Result cards that need the whole run are refused for a larger run. Set it when the server has little memory |
| Edit history entries, Edit history size | The oldest Journal edits, or their undo copies, are removed. Blank keeps all of them, and they take disk space |
| Undo steps on the screen | The Undo button goes back this many edits |

Large values take longer and use more memory: a sweep solves once per step, and a matrix grows with the square of its size.

---

## 6. Running a model

### Opening the Run dialog

Click the **Run** button in the top bar. The Run dialog opens.

### First page: what to run

A run solves exactly one thing.

- **What to solve**: grid optimisation, stages in order (LT-PASA-MT-ST), simulation of companies, market clearing, procurement of a site, a grid check (power flow, N-1 contingency), or the Flow of the project.
  The function of the open page is already chosen: from *Market → Procurement* it is the site. If that function cannot run, the grid optimisation is chosen.
- **Flow** solves several things in order, as its boxes say. Build it in *Run → Flow*. It can be chosen once it has a box that solves and no box lacks anything.
- A grey row cannot be chosen now. It says why, and a link opens the page where the missing value is entered.
- If two things to solve are switched on in the project, the page says so and chooses none. Pick one; starting it switches the others off.

Experimental functions are in the list only while *Settings → Project defaults → Experimental functions* is on.

**Cancel** closes the dialog on both pages, starts nothing and changes no setting. What you choose holds for the run that you start, queue or store: it is not on in later runs. To keep a function on, switch it on at its own page. Something that is on there and that you leave out of a run is switched off. **Next** leads to the conditions, **Back** returns.

실행 창의 **첫 화면**에서 무엇을 실행할지 고릅니다. 한 번의 실행은 한 가지만 풉니다.

- **What to solve** (무엇을 풀지): 전력망 최적화, 단계별 실행(LT-PASA-MT-ST), 여러 해에 걸친 기업 시뮬레이션, 시장 청산, 사업장의 조달, 전력망 점검(조류 계산, N-1 상정고장), 프로젝트의 Flow 가운데 하나입니다.
  지금 열어 둔 화면의 기능이 미리 골라져 있고, 그 기능을 실행할 수 없으면 전력망 최적화가 골라집니다.
- **Flow**: 여러 가지를 순서대로 풉니다. *Run → Flow*에서 만들며, 풀이 상자가 있고 빠진 값이 없을 때 고를 수 있습니다.
- 회색 항목은 지금 고를 수 없습니다. 이유가 적혀 있고, 링크를 누르면 빠진 값을 넣는 화면이 열립니다.
- 프로젝트에 풀 것이 두 가지 켜져 있으면 그 사실을 알리고 아무것도 미리 고르지 않습니다. 하나를 고르고 실행하면 나머지는 꺼집니다.

실험 기능은 *Settings → Project defaults → Experimental functions*가 켜져 있을 때만 목록에 나옵니다.
**Cancel**은 두 화면 모두에서 창을 닫으며, 실행도 설정 변경도 하지 않습니다. 고른 내용은 그 실행(대기열, 저장한 시나리오 포함)에만 적용되고 다음 실행에는 남지 않습니다. 계속 켜 두려면 그 기능의 화면에서 켜세요. 화면에서 켜 둔 것을 빼고 실행하면 그 스위치는 꺼집니다. **Next**를 누르면 조건 화면으로 가고, **Back**을 누르면 돌아옵니다.

### Second page: the conditions

The title names the choice. What the choice does not have is absent, and *Not with this choice* says why: a power flow has no LP file, for example.

**Way of solving** and **Also decided or studied in this solve** hold the conditions that the choice takes, for example *Rolling horizon* or *Operating reserve*: as many as go together. One that does not go with
another is grey and says why; take the other back and it is free again. One that is on in the project but not taken by the choice is red: take it back, then the run can start.

**In the run as part of the model** lists fuel prices, carbon price, policies and constraints. They are in every run and are no choice.

For a **Flow** the page shows its name and how many solves are to be made. **Run Flow** starts what is not solved yet and opens *Run → Flow*. A box that waits for the result of another is solved when you run the Flow again
after that result is there.

제목에 고른 내용이 나옵니다. 그 선택에 없는 기능은 보이지 않고, *Not with this choice*에 이유가 적힙니다.

- **Way of solving** (푸는 방법)과 **Also decided or studied in this solve** (함께 결정하거나 분석할 것): 고른 풀이가 받아들이는 조건만 나오며, 함께 쓸 수 있는 것은 여러 개 켤 수 있습니다. 함께 쓸 수 없는 조건은 회색이 되고 이유가 적힙니다.
  프로젝트에 켜져 있지만 고른 풀이가 받아들이지 않는 조건은 빨간색입니다. 끄면 실행할 수 있습니다.
- **In the run as part of the model**: 연료 가격, 탄소 가격, 정책, 제약은 모든 실행에 들어가므로 고르는 항목이 아닙니다.
- **Flow**를 고르면 이름과 풀어야 할 풀이 수가 나옵니다. **Run Flow**를 누르면 아직 풀지 않은 것을 실행하고 *Run → Flow*를 엽니다. 다른 결과를 기다리는 상자는 그 결과가 나온 뒤 Flow를 다시 실행하면 풀립니다.

**Planning summary** (read-only) — shows:

- Which scenario preset is active, or "ad hoc" if no preset is selected.
- Whether the solve is single-period or a multi-year pathway, and how many periods.
- Whether rolling-horizon mode is enabled, and its horizon and overlap.
- The snapshot range (`start → end`) and the workbook's resolution (e.g. "1h resolution (workbook)"); the Resolution buttons resample the workbook visibly.
- The number of active custom constraints.

**Optimization settings** — two toggles:

- **Force LP** — PyPSA's linearized unit commitment: the `committable` on / off variables become
  continuous (0 to 1) and every operating constraint stays (minimum load while running, start-up cost,
  minimum times), so it is a bound on the committed answer and the only commitment run that prices.
  Nothing in the model is cleared. PyPSA cannot relax scheduled maintenance, so a model with
  `maintainable` units is refused until they have fixed dates (*Chain* tab) or you run **Relax maintenance** (writes `maintainable = false`).
- **Dry run** — when active, the action button label changes to **Validate**.
  Clicking it sends the model to the backend's validation endpoint instead of
  the solver. Results appear in the Analytics view under the Validation sub-tab.

**Action buttons**: **Run model** (or **Validate** in dry-run mode) submits the job. **Queue next Run** stores it in the queue without starting it,
**Add as Scenario** keeps it as a named scenario, and **Export LP** writes the problem to a file without solving it.

The **Resolution** buttons change the workbook at once, not only this run, and *Cancel* does not undo that.

### Monitoring a run

While a run waits or is solved, the top bar shows **Running (n)**. Click it to see the runs by name. **Cancel** beside a run asks once: a run that is
going stops and keeps nothing, a run that waits leaves the queue. A simulation of companies is in the list too; its finished steps stay, and it can go on later in *Structure → Stages → Actor market*.

실행 중이거나 기다리는 실행이 있으면 위쪽 막대에 **Running (n)**이 나옵니다. 누르면 실행이 이름으로 나오고, 옆의 **Cancel**을 누르면 한 번 확인한 뒤 취소합니다. 진행 중인 실행은 멈추고 결과를 남기지 않으며, 기다리던 실행은 대기열에서 빠집니다.
기업 시뮬레이션도 여기에서 멈출 수 있습니다. 끝난 단계는 남고, 나중에 *Structure → Stages → Actor market*에서 이어서 할 수 있습니다.

The backend job runs independently; a brief network interruption retries polling silently and does not kill the solve. If the backend restarts during a
solve, Ragnarok reports "Run disconnected — server restarted" and you must run again.

The queue, History and the header of an opened result name what the run solved. A run from before this was recorded shows nothing there.

대기열, History, 열어 둔 결과의 머리줄에 그 실행이 무엇을 풀었는지 나옵니다. 이 기록이 생기기 전의 실행에는 표시가 없습니다.

### Managing the Run Queue (`Run > Queue`)

Each queued, running, paused, or finished job renders on a single horizontal-scroll row (checkbox, status, job name, timing/progress, and chips aligned flush left; a `⋮` menu button pinned to the right edge).

- **Single actions:** right-click any row (or click its `⋮` button) to **Run** (paused), **Rerun**, **Cancel**, **Import project**, or **Delete**.
- **Batch actions:** check rows, use **Select all**, or **Shift+click / Ctrl(Cmd)+click** to select multiple rows, then right-click any selected row to apply **Run**, **Rerun**, **Cancel**, or **Delete** across all matching selected items at once.

### Graphical project flows (`Run > Flow`, Experimental)

**Run > Flow** opens a graphical scenario-tree editor. It is in the menu once you turn on **Settings → Project defaults → Experimental functions**:

- **Left (process groups):** groups and `↻ Loop` containers (yearly or convergence feedback loops). Each can be renamed (double-click or `✎`), moved, folded or deleted; **New** makes a group below it. A group stands beside its band and is as high as it.
- **Right (scenario tree):** a band for each group with its boxes. **+** on a band or a box opens **What to add?**: type a part of a name, a page or a menu, such as `carbon` or `market > reserves`, and choose with the arrow keys and Enter, or the mouse. Without text it shows everything. What you choose goes where you pressed **+**; you are asked only where several boxes are possible. Fold the groups you do not need. Sequential steps stack vertically downward and sibling branches sit side-by-side horizontally. Boxes can be dragged within their group with 20 px grid & column/row magnetic snapping (**Auto-layout** resets manual positions), copied and pasted onto one or multiple branches, and connected via dashed side-feed arrows (e.g. extracting a CO₂ cap dual price into another branch) that route around intermediate cards.
- **Sharing:** **Import Flow** / **Export Flow** (and **Export + Model**) write portable `.flow.json` packages from either **Run > Flow** or **File > Files**.

**Modules with cases.** A case is a variant of the inputs of a module, for example Procurement with another PPA price. It keeps only what differs from the project and follows the project for the rest. Nothing you enter in a case changes the project.

1. Press **+** on a band or a box and choose a function, such as `Procurement`. It gets one case and a solve box. The choice below the results says what that box solves.
2. Press **+** on the band of the module and choose **Case** for another case, or **Copy** for one with the same differences. **Under...** hangs a case under other boxes, and **Under all** under each of them. The number of solves stands beside **Run Flow**.
3. Press **Open** to edit a case. **Inputs** is the page of the module as you know it; links to other pages work too, and **Back to ...** leads back. **Compare** has the project and all cases as columns; a cell can be edited there, and **Take back** makes a value follow the project again. At first only the rows that differ are shown; **Show all** gives the rest.
4. **Save** writes into the case. **Cancel** or Escape takes back everything since you opened the window, and asks once if something was changed.
5. Press **Run Flow**, then **Results** to see the cases beside each other.

**Keep** fixes all values of a case, so a later change of the project does not reach it; **Release** ends that. **Apply to project** writes the differences of one case into the project. If the project has renamed or removed a row that a case changes, the case says so and does not run until you take the change back or enter it again. Every page that takes inputs is a module. Some things cannot be done in a case, and the window says why: a run (the Flow runs), opening another model or project, changing stored runs or uploaded siting files, and settings of the installation such as API keys.

**모듈과 사례.** 사례는 모듈 입력의 한 변형입니다. 예를 들어 PPA 가격만 다른 조달(Procurement)입니다. 사례는 프로젝트와 다른 값만 저장하고 나머지는 프로젝트를 따릅니다. 사례에 넣은 값은 프로젝트를 바꾸지 않습니다.

1. 띠나 상자의 **+**를 누르면 **What to add?**가 열립니다. 이름, 화면, 메뉴의 일부(예: `carbon`, `market > reserves`)를 입력하고 화살표와 Enter, 또는 마우스로 기능을 고릅니다. 고른 것은 **+**를 누른 자리에 들어가며, 걸 수 있는 상자가 여럿일 때만 어디에 걸지 묻습니다. 사례 하나와 풀이 상자가 생깁니다. 그 상자가 무엇을 푸는지는 검색 결과 아래에서 고릅니다.
2. 모듈 띠의 **+**에서 **Case**를 골라 사례를 더하고, **Copy**로 같은 차이를 가진 사례를 만듭니다. **Under...**는 사례를 다른 상자 아래에도 걸고, **Under all**은 모든 상자 아래에 겁니다. 풀이 횟수는 **Run Flow** 옆에 나옵니다.
3. **Open**으로 사례를 고칩니다. **Inputs**에는 모듈의 화면이 그대로 있습니다. 다른 화면으로 가는 링크도 되며, **Back to ...**로 돌아옵니다. **Compare**는 프로젝트와 모든 사례를 열로 보이며, 칸에서 바로 고칠 수 있고 **Take back**을 누르면 그 값은 다시 프로젝트를 따릅니다. 처음에는 다른 행만 보이고, **Show all**을 누르면 전부 보입니다.
4. **Save**는 사례에 저장합니다. **Cancel**이나 Escape는 창을 연 뒤의 변경을 모두 되돌리며, 바뀐 것이 있으면 한 번 묻습니다.
5. **Run Flow**로 실행한 뒤 **Results**에서 사례를 나란히 봅니다.

**Keep**은 사례의 모든 값을 고정하여 이후 프로젝트의 변경을 따르지 않게 하고, **Release**는 이를 풉니다. **Apply to project**는 한 사례의 차이를 프로젝트에 씁니다. 사례가 바꾼 행의 이름이 프로젝트에서 바뀌었거나 그 행이 없어졌으면 사례에 그 내용이 나오고, 되돌리거나 다시 넣을 때까지 실행되지 않습니다. 입력을 받는 모든 화면이 모듈입니다. 사례에서 할 수 없는 일은 창이 이유와 함께 알립니다. 실행(Flow가 실행합니다), 다른 모델이나 프로젝트 열기, 저장된 실행과 올린 입지 파일의 변경, API 키 같은 설치 설정이 그렇습니다.

When the solve completes, open **Results > Results > Analytics**.

---

## 7. Analytics view

Open **Results > Results > Analytics** after a run. The Analytics view has four
sub-tabs across the top: **Validation**, **Result**, **Analytics**, and
**Comparison**. A run history rail occupies the right side of the view.

---

### 7.1 Validation sub-tab

Shows structural issues detected in the model. Issues are grouped into:

- **Errors** — block the solve or indicate invalid data.
- **Warnings** — may degrade results but do not prevent running.
- **Notes** — informational items.

Click any issue row to navigate directly to the relevant sheet and row in the
Model view.

You can trigger validation without running the full solver by opening the Run
dialog, pressing **Next**, enabling **Dry run**, and clicking **Validate**. The Validation sub-tab
button shows a badge with the total error count when issues are present, and an
"ok" badge when validation passed cleanly.

---

### 7.2 Result sub-tab

A curated KPI dashboard for the current run.

**KPI strip** — nine headline metrics across the top:

| KPI | Unit |
|---|---|
| Total cost | Currency |
| Dispatch | MWh |
| Avg price | Currency/MWh |
| Min price | Currency/MWh |
| Max price | Currency/MWh |
| Peak load | MW |
| Load factor | % |
| Renewables share | % |
| Emissions | tCO2 |
| Snapshots | count × weight |

The full Result dashboard below the KPI strip shows an overview of the run in a
fixed layout. The layout is saved in your browser's local storage and persists
between sessions.

Two cards appear when the run has the thing they read:

- **Pathway: all periods** (a multi-period run). One row per investment period and a *Whole run* row: the Years weight,
  generator and storage capacity active in the period (build year and lifetime applied, so capacity is a level and has no
  whole-run figure), generation, total cost (each period carries its objective weight), emissions (each carries its Years
  weight), average price and peak load. The periods add up to the whole-run row for cost, emissions and generation. Every figure is
  the server's: the same numbers as the KPI strip with the period selector on each period in turn.
- **Annual budgets (budget, achieved, dual)** (a run that applied budgets from **Market > Policy > Limits > Annual budgets**). Per budget:
  the per-year figure, the horizon total written into PyPSA, the **achieved** value read back from the solved network (a generator's
  energy for an `e_sum`, the constraint's left-hand side for a CO2 cap; *not reported* for other constraint types), whether it is
  *Binding* or *Slack*, and the **dual** of a GlobalConstraint (its price per tonne; negative on a cap, zero when slack). PyPSA stores
  no dual for an `e_sum`, so that column is blank for generator budgets.

---

### 7.3 Analytics sub-tab

A free-form dashboard where you add, remove, resize, and rearrange chart cards
to build custom views of the results.

#### Adding and arranging cards

Click **+ Add card** (or use a preset) to add a chart card to the dashboard.
Each card occupies a resizable cell in a row layout. Drag cards to rearrange
them. Resize rows by dragging the row's bottom edge.

#### Chart card settings

Each chart card has a gear icon. Click it to configure:

| Setting | Options |
|---|---|
| Metric | See metric list below. |
| Chart type | Line, area, bar, donut (donut is available only for metrics that support it). |
| Time aggregation | Hourly or daily. |
| Stacked | Whether to stack series. |
| Focus | System (all assets) or a specific asset type and selection. |
| Group by | Carrier or individual asset name (for multi-asset metrics). |
| Bus filter | Narrow generator or storage metrics to assets attached to specific buses. |
| Carrier filter | Narrow generator metrics to specific carriers. |

#### Available metrics

**System focus** (all assets):

| Metric key | Label | Unit |
|---|---|---|
| dispatch | Dispatch by carrier | MW |
| dispatch_by_gen | Dispatch by generator | MW |
| load | Total load | MW |
| system_price | System marginal price | Currency/MWh |
| system_emissions | System emissions | tCO2e |
| storage_power | Storage power (charge/discharge) | MW |
| storage_state | Storage state of charge | MWh |

**Generator focus** (single or all generators):

| Metric key | Label | Unit |
|---|---|---|
| output | Output | MW |
| available | Available output | MW |
| curtailment | Curtailment | MW |
| emissions | Emissions | tCO2e |

**Bus focus** (single or all buses):

| Metric key | Label | Unit |
|---|---|---|
| load | Load | MW |
| generation | Generation | MW |
| smp | SMP (nodal marginal price) | Currency/MWh |
| emissions | Emissions | tCO2e |
| v_mag_pu | Voltage magnitude | p.u. (shown only when data is present) |
| v_ang | Voltage angle | deg/rad (shown only when data is present) |
| gen_output_by_bus | Generator output by bus | MW |
| gen_available_by_bus | Generator available by bus | MW |
| gen_curtailment_by_bus | Generator curtailment by bus | MW |
| gen_emissions_by_bus | Generator emissions by bus | tCO2e |

**Storage unit focus**:

| Metric key | Label | Unit |
|---|---|---|
| dispatch | Dispatch | MW |
| storage_power | Storage power (charge/discharge) | MW |
| state | State of charge | MWh |

**Store focus**:

| Metric key | Label | Unit |
|---|---|---|
| energy | Energy | MWh |
| power | Power | MW |

**Branch focus** (lines, links, transformers):

| Metric key | Label | Unit |
|---|---|---|
| terminal_flows | Terminal flows (P0, P1) | MW |
| loading | Loading | % |
| losses | Losses | MW |

**Process focus**:

| Metric key | Label | Unit |
|---|---|---|
| throughput | Throughput | MW |
| terminal_flows | Terminal flows (P0, P1) | MW |

**Shunt impedance focus**:

| Metric key | Label | Unit |
|---|---|---|
| active_power | Active power | MW |
| reactive_power | Reactive power | MVar |

#### Dashboard presets

Click **Presets** to load one of fifteen built-in layouts. Loading a preset
replaces the current layout; you can then resize, rearrange, and modify cards.

| Preset | Description |
|---|---|
| At a glance | Three energy/generator/storage mix donuts; one hero dispatch chart; load and price side-by-side. |
| Operations log | Four full-width time series: dispatch, load, price, emissions. |
| Daily digest | Daily-aggregated bars in a 2x2 grid, then hourly dispatch. |
| Supply mix | Dispatch stacked by carrier and by individual generator, with donuts. |
| Market & price | Price front-and-centre with daily summary, load, and energy-mix context. |
| Storage cycle | State of charge, charge/discharge power, then dispatch and load. |
| Emissions tracker | Hourly emissions, daily bar comparison, dispatch mix. |
| Trader board (3x3) | Nine compact tiles: load, price, emissions; dispatch views and donut; storage and notes. |
| Briefing | Run notes at top, then hero dispatch, then load and price. Good for screenshots. |
| Map operations | Hero map with line loadings; fleet-wide generator charts. |
| Generator fleet | Whole generator fleet output, curtailment, emissions, and availability. |
| Nodal view | Per-bus marginal price and load with a nodal map. |
| Storage fleet | Per-storage state, dispatch, and power across the whole fleet. |
| Branch loading | Line/link/transformer loading and losses with dispatch context. |
| Blank | One empty chart card for starting from scratch. |

#### Analytics map

The analytics map shows bus positions, line loading (line thickness), and bus
nodal prices (bus color). Click any bus, generator, storage unit, or branch on
the map to switch chart focus to that asset. Charts configured for per-asset
focus update to show data for the selected asset. Clicking an asset also opens
its per-asset detail card.

#### Notes card

The Trader board and Briefing presets include a Notes card, which is a free-text
field for recording observations about the run. Notes are stored with the run
history entry.

---

### 7.4 Comparison sub-tab

Shows a side-by-side KPI table for all runs currently included in the comparison
list. Use the checkboxes on run history cards in the right-hand rail to include
or exclude individual runs from the comparison. Any number of runs fits: with more than five, the table scrolls
sideways. **Settings → Limits** can set a maximum.

---

## 8. Run history

After each successful run, Ragnarok saves the run on the backend and adds an entry to the run
history rail on the right side of the Analytics view. The rail reloads the list from the backend every
few seconds, so entries survive a page reload.

Every run is kept until you delete it.

### What each history card shows

- Run label (editable; defaults to "Run 1", "Run 2", ...).
- Relative time saved and source filename.
- Snapshot count, snapshot weight, carbon price (if non-zero), and number of
  active constraints.
- Two headline KPIs: system emissions and system price.
- A checkbox to include or exclude this run from the Comparison sub-tab.

### Actions on a history card

| Action | How |
|---|---|
| View results | Click **View results** to restore this run's inputs and results as the active state. |
| Rename | Click the label text to edit it in place. Press Enter or click away to confirm. |
| Pin / Unpin | Click **Pin** to protect the entry from auto-expiry. Click **Unpin** to remove the protection. |
| Include in Comparison | Check or uncheck the checkbox in the top-left of the card. |
| Delete | Click **Delete**, then confirm with **Yes** in the inline confirmation. |
| Clear all | Click **Clear all** in the rail header to remove every entry, including pinned ones. Prompts for confirmation. Does not affect the live model or the currently displayed result. |

### What "View results" does

Clicking **View results** on a history card:

1. Loads that run's input model back into the live editable state (visible in the
   Model and Build views and used by any subsequent export).
2. Displays that run's results in the Analytics view.
3. Restores the run's snapshot range, snapshot weight, and carbon price to the
   live settings.
4. Keeps you on your current view and sub-tab.
5. Pushes the previous live model onto the undo stack so you can undo the restore
   with Ctrl+Z.

---

## 9. Exporting your work

All export actions are in the file toolbar at the top of the Model view (click
**M** to reach it).

### Export Project

Saves a single `.xlsx` workbook containing both model inputs and solved outputs
(if a run has been completed). This is the recommended archive format because it
can be re-imported with full state restoration via **Import Project**.

If no run has been completed, only the inputs are written; the file is still
valid for the next session.

The export always reflects the run you are currently viewing. To export a
different run, restore it from the run history rail first, then export.

**Steps:**

1. In the Model view, click **Export Project**.
2. A save dialog opens (File System Access API on Chromium, fallback download on
   other browsers).
3. Choose a folder and filename. The suggested name is `<filename>_project.xlsx`.
4. Click Save.

### Export Result

Saves a results-only `.xlsx` containing the solved output sheets (dispatch,
price, emissions, capacity, etc.). This button is disabled until a run has been
completed.

Suggested name: `<filename>_results.xlsx`.

### More formats

Click **More formats...** in the file toolbar to expand additional options:

| Action | Format | Notes |
|---|---|---|
| Import CSV folder | `.zip` of CSVs | PyPSA CSV-folder layout. Unknown files are skipped. Frontend-side; no backend call. |
| Import netCDF | `.nc` | Backend conversion via PyPSA. Backend must be running. |
| Import HDF5 | `.h5` / `.hdf5` | Backend conversion via PyPSA. Backend must be running. |
| Export CSV folder | `.zip` of CSVs | Inputs only, PyPSA-native. Frontend-side; no backend call. |
| Export netCDF | `.nc` | Inputs only. Backend must be running. |
| Export HDF5 | `.h5` | Inputs only. Backend must be running. |

---

## 10. Plugins

Click **Plugins** in the top bar. The Plugins view has a left rail for managing
installed plugins and a main panel showing the selected plugin's interface.

There are two kinds of plugin. Ragnarok ships neither — plugins are 3rd-party
and you install them yourself:

- **Frontend plugins** run in the browser. They never contact the Ragnarok
  backend (a plugin that needs server-side computation runs its *own* local
  server — see [Plugin servers](#plugin-servers) below).
- **Backend plugins** run inside the Ragnarok backend process. Their build
  output is written straight into the server-side session, so large models
  never pass through the browser. They appear in the rail under a
  **Backend (server-side)** group.

> **Trust note:** installing a backend plugin means the server runs that
> plugin's Python code. Only install plugins you trust.

### Installing a plugin

1. Click **Install plugin...** in the left rail.
2. Select a plugin `.zip` file. The kind is detected automatically: a zip with
   `module.json` + a JavaScript entry file installs as a frontend plugin (it
   runs in the browser and is saved in the project); a zip with `manifest.json` + `plugin.py` uploads to the server
   as a backend plugin.
3. The plugin appears in the rail and its interface renders immediately.
   Re-installing a zip with the same id replaces the existing plugin.

There is no enable/disable toggle. A plugin is simply installed or not.

A frontend plugin that came with a project file, or that Claude added, shows its files and waits: click
**Allow this plug-in to run** when you trust where it comes from.

### Using a plugin

Select the plugin in the rail. The main panel shows the plugin's interface,
typically organized into tabs such as **Description**, **Input**, and **Output**.

- Fill in the plugin's **Input** form and use its action buttons (for example,
  an importer's "Send model to Ragnarok" button).
- A plugin can replace the entire workbook model, merge additional sheets, or
  append custom DSL constraint lines. Constraints contributed by a plugin appear
  in **Market > Policy > Constraints > Advanced Constraints** and are applied on the next **Run**.
- After a solve, the plugin's **Output** tab may display post-solve analysis
  rendered by the plugin's `analyze(result, config)` hook.

For a **backend plugin**, heavy input files (e.g. a model workbook) are
uploaded once into the plugin's server-side file store via its file picker and
referenced by name afterwards — the file never lives in the browser. Apply
actions run on the server and the editor refreshes from the session when they
finish. Whatever a plugin does, only the model it *returns* is applied — a
plugin cannot change your session as a side effect.

### Plugin servers

Some plugins do heavy work in their own local server (for example, a custom
data-import backend or a PyPSA variant). Such a server is not the Ragnarok
backend; it is a separate process that the plugin connects to over `localhost`.

To have `run.command` launch a plugin server automatically:

1. Copy the example file: `cp plugins.env.example plugins.env`
2. Open `plugins.env` and add one line per server in the format:

   ```
   <absolute path to server directory>|<run command>
   ```

   Example:

   ```
   /Users/you/my-plugin/backend|python server.py --port 8765
   ```

   Blank lines and lines starting with `#` are ignored.
3. The plugin's **Server setup** panel (if present) shows the exact line to add.
4. On the next `run.command` launch, Ragnarok starts each registered server
   using the server directory's own `.venv` if one exists, so plugin dependencies
   stay isolated from Ragnarok's Python environment.

### Uninstalling a plugin

Click the **x** button next to the plugin's name in the rail. The plugin is
removed immediately. Uninstalling a backend plugin also deletes its uploaded
data files from the server.

For authoring your own plugins, see
[docs/plugin.md](plugin.md).

---

## 11. Capabilities and limitations

### Supported components

Every component below is editable in the Model and Build views. The schema is
generated from PyPSA's own component registry.

| Component | Sheet | Map marker |
|---|---|:---:|
| Bus | buses | Yes |
| Carrier | carriers | — |
| Generator | generators | Yes |
| Load | loads | — |
| Line | lines | Yes |
| Link | links | Yes |
| StorageUnit | storage_units | Yes |
| Store | stores | Yes |
| Transformer | transformers | Yes |
| ShuntImpedance | shunt_impedances | — |
| Process | processes | — |
| GlobalConstraint | global_constraints | — |
| LineType | line_types | — |
| TransformerType | transformer_types | — |
| Snapshots | snapshots | — |

### Supported study modes

The optimising modes call `network.optimize()` (LOPF) through the selected solver, HiGHS by default.

| Mode | Description | Incompatible with |
|---|---|---|
| Single-period | One optimization over the full snapshot window. | — |
| Multi-period pathway | Joint investment + dispatch across defined periods. | Sampled blocks |
| Rolling horizon | Sequence of overlapping window solves. | Stochastic, SCLOPF |
| Two-stage stochastic | Shared capacity, scenario-specific dispatch. | Rolling horizon, SCLOPF |
| Security-constrained (SCLOPF, N-1) | Dispatch feasible under any single branch outage. | Rolling horizon, Stochastic |

Combining incompatible modes returns a 400 error from the backend.

### Capability matrix

| Feature | Supported | Notes |
|---|:---:|---|
| Single-period LOPF | Yes | |
| Multi-period pathway | Yes | |
| Rolling-horizon dispatch | Yes | Cannot combine with stochastic or SCLOPF |
| Two-stage stochastic | Yes | Cannot combine with rolling horizon or SCLOPF |
| Security-constrained LOPF (N-1) | Yes | Cannot combine with rolling horizon or stochastic; works with pathway |
| Unit commitment (MIP) | Yes | Per-generator `committable` flag; Force-LP override available |
| Custom linopy constraints (table) | Yes | 8 metric types |
| Custom DSL constraints | Yes | Free-text; `gen`, `cap`, `emissions`, `load_shed`, `cf` |
| Native global_constraints | Yes | |
| Carbon price (flat adder) | Yes | Scalar or year-indexed schedule; no ETS curve or banking |
| Load shedding (VOLL backstop) | Yes | Configurable cost; per-bus |
| Annuitised CAPEX (expansion) | Yes | |
| HiGHS solver (default) | Yes | Method Auto / Simplex / IPM / PDLP / HiPO; thread count configurable |
| Other installed solvers | Yes | Run → Queue → Solver → Advanced lists the solvers installed in the backend |
| Piecewise cost and efficiency curves | Yes | Model → Editor → Marginal cost curve; Piecewise cost curves (solved) card |
| Maintenance scheduling | Yes | Generator / link / process attributes; Maintenance schedule card; Force-LP does not relax it |
| Phase-shifting transformers | Yes | Transformer attributes; Phase shifters card; the power-flow study ignores the angles |
| Temporal clustering | Yes | Model → Time → Temporal clustering |
| Power-flow study (LPF / AC PF) | Yes | Component → Network → Security → Power flow; no optimisation |
| CVaR risk aversion | No | API and MCP only (`options.riskPreference`) |
| Iterative transmission expansion | No | API and MCP only (`options.iterativeExpansion`) |
| MATPOWER / pandapower import | No | API and MCP only |
| Map-based network visualization | Yes | Leaflet |
| Dispatch / price / emissions charts | Yes | Recharts |
| Per-asset detail card | Yes | Generators, buses, lines, links, storage, processes, shunt impedances |
| LMP (nodal marginal prices) | Yes | Per-bus time series |
| Session run history | Yes | Every solved run is persisted server-side and listed in History |
| Scenario presets | Yes | Saved in the workbook (`RAGNAROK_Scenarios` sheet) |
| Open / Save workbook (.xlsx) | Yes | Inputs only |
| Import / Export Project (.xlsx) | Yes | Inputs + solved outputs + metadata |
| Export Result workbook (.xlsx) | Yes | Full output dataset |
| CSV folder (import + export) | Yes | PyPSA-native; zipped; frontend-side |
| netCDF (import + export) | Yes | Backend-side conversion |
| HDF5 (import + export) | Yes | Backend-side conversion |
| Frontend plugin system | Yes | .zip install; JS hooks in browser; optional local server |
| Backend plugin system | Yes | .zip install; Python hooks in the backend process; server-side file store |
| Cloud / multi-user deployment | No | Local only; no authentication |
| Time-series data fetching | No | User must supply all time-series sheets |

### Current limitations

**Power flow is a study mode, not a workflow.** Component → Network → Security → Power flow runs PyPSA's linear or AC
power flow on the model. It does not optimise, and there is no separate power-flow view.

**HiGHS by default.** Other solvers appear in Run → Queue → Solver → Advanced only when they are
installed in the backend environment. Ragnarok does not install them.

**Local backend only.** The FastAPI process runs at `http://127.0.0.1:8000`. There
is no authentication layer, cloud deployment, or multi-user session management.
Ragnarok is not intended for public network exposure as shipped.

**Run history lives on the backend.** Every successful run is stored in the backend's run store and
listed from `GET /api/runs`, so it survives a page reload. Export Project keeps only the current run;
earlier runs stay with the backend that solved them.

**Copper-plate unless impedances and limits are provided.** A network with buses
but no lines (or lines with `s_nom = 0` and no resistance/reactance) behaves as
a copper-plate system. Transmission constraints and nodal price separation are
only active when line impedances and `s_nom` limits are provided.

**Carbon price is a flat per-tonne adder.** There is no ETS permit curve, no
permit banking or borrowing between periods, and no endogenous carbon market
clearing.

**No built-in time-series generation.** Load profiles, renewable capacity factors,
and price series must be supplied by the user in the corresponding time-series
sheets. Ragnarok does not fetch weather data, ENTSO-E profiles, or any external
time-series source.

**Plugin UI is manifest-driven, not arbitrary React.** Plugins cannot inject
custom React components, register new sidebar panels, or add workbook sheets
dynamically at runtime. There is no remote plugin registry.

---

## 12. Troubleshooting

### Error: "Failed to start run" or the Run button appears to do nothing

**Cause**: The local FastAPI backend is not running or is not reachable at
`http://127.0.0.1:8000`.

**Fix**: Confirm the backend is up by visiting `http://127.0.0.1:8000/docs`. If
the page does not load, restart the application with `bash run.command`. Then
click Run again.

### Run fails with "objective function could not be created" or "ValueError: objective function empty"

**Cause**: The model has no generator or storage component with a non-zero cost.
PyPSA requires at least one cost term to form an objective function.

**Fix**: Add `marginal_cost` or `capital_cost` values to at least one generator
or storage unit. Even a small marginal cost (e.g. 0.01) on a dispatchable
generator is sufficient.

### Run fails with "INFEASIBLE" solver status

**Cause**: One or more constraints conflict and the model has no feasible solution.
Common causes: load exceeds available generation capacity for some snapshots; a
CO2 budget constraint in `global_constraints` is too tight; or a custom constraint
contradicts the model data.

**Fix**: Enable **Load shedding** in **Settings > Project defaults** as a
temporary diagnostic. If the model solves with load shedding on, find the
snapshots with non-zero shed load and review the capacity and availability data
for those periods. Check `global_constraints` for budget limits that may be
infeasible given the installed capacity.

### Incompatible modes error (400 from backend)

**Cause**: You have enabled a combination of study modes that cannot run together:
stochastic + rolling horizon, SCLOPF + rolling horizon, SCLOPF + stochastic, or a
power-flow study or N-1 contingency run combined with another study mode.

**Fix**: Go to **Settings** and disable the conflicting mode before running. The
SCLOPF and Stochastic section headers show a warning message identifying the
blocking mode.

### "Export Result" button is greyed out

**Cause**: No run has been completed in the current session, or no results are
associated with the currently viewed run.

**Fix**: Run the model first. The button enables as soon as results are available.

### Export does nothing — no save dialog, no download

**Cause**: Some browsers block file-save dialogs triggered outside a direct user
interaction. This is rare.

**Fix**: Use a Chromium-based browser (Chrome or Edge). If the issue persists,
use the CSV folder export, which triggers a standard download without the File
System Access API.

### netCDF or HDF5 import/export fails

**Cause**: These operations route through the backend. The backend must be running.

**Fix**: Confirm the backend is running at `http://127.0.0.1:8000`. Check the
backend terminal output for error details.

### Run history is empty after refreshing the page

**Cause**: The history list comes from the backend (`GET /api/runs`). An empty list means the backend
that answers is not the one that solved your runs.

**Fix**: Check the address the browser uses. To keep a run on another machine, use **Export Project**
and re-import the file with **Import Project**, which restores that run as an entry in the history rail.

### "Run disconnected — server restarted"

**Cause**: The backend process stopped and restarted while a solve was in progress.
The job was lost.

**Fix**: Confirm the backend is stable, then click Run again.

### Validation badge appears on the Analytics button but the model looks correct

**Cause**: The badge reflects live structural issues detected by the client-side
validator (for example, a bus name referenced in a generator that does not exist
in the buses sheet).

**Fix**: Open **Results > Results > Analytics**, then the **Validation** sub-tab. Review
the listed issues. Click any issue row to navigate to the relevant sheet and row
in the Model view.

### Date parsing produces unexpected snapshot order

**Cause**: Ambiguous date formats (e.g. `01-02-2030` could be January 2 or
February 1 depending on locale).

**Fix**: Set the **Date format** in **Settings > Project defaults** to the
explicit format your input file uses: YYYY-MM-DD, DD-MM-YYYY, or MM-DD-YYYY.
"Auto-detect" works for unambiguous ISO dates but can misparse ambiguous strings.

### A plugin's server is not starting

**Cause**: The plugin server line in `plugins.env` may be missing or malformed,
or the referenced directory does not exist.

**Fix**: Check that the line in `plugins.env` follows the format
`<absolute path>|<run command>` with no leading or trailing spaces. Verify the
directory path is correct and that the run command works if you execute it
manually in that directory. Restart `run.command` after making changes.

---

## 13. P2X module — power-to-X chains, RFNBO matching, LCOH

P2X builds power-to-X use cases into the
working model as ordinary components and reads the results from the P2X angle; there is no separate solver. Open the
**P2X** tab. It has three sections.

### 13.1 Chain designer

1. Pick the **products**: hydrogen (always), ammonia, methanol, e-fuel (Fischer-Tropsch liquids).
2. Choose the **electricity bus** the electrolyser draws from and the **H2 bus** (a new one, or an existing bus).
3. **Electrolyser**: alkaline or PEM, extendable (the solve sizes it) or a fixed size, the commissioning year (the
   reference for additionality), the DEA availability (forced and planned outage) and, for a fixed size only, the
   minimum load (this makes the solve a MIP: `committable` and `extendable` cannot be combined).
4. **Hydrogen storage**: none, compressed tank or salt cavern, with an optional explicit compressor that draws electricity.
5. **Synthesis**, CO2 supply (direct air capture or point source) and product tanks for the derivatives. Ammonia adds an
   air separation unit for the nitrogen.
6. **Offtake**: tonnes per year (flat) or an uploaded profile (one value per snapshot, normalised to a mean of 1). A
   chain only runs for what is asked of it.
7. **Designated renewable generators**: the RES the electrolyser is matched to (the PPA).
8. **Technology values**: the inputs of the technologies you chose, blank until you state them. LCOH, LCOA and LCOM need the cost of every component; one that is missing is named in the results.

**Preview** shows the components that would be added, with sizes, efficiencies and overnight costs. **Apply to model**
merges them (it is enabled only for the inputs you previewed). Costs use PyPSA's own split: each priced component carries an
`overnight_cost`, a `fom_cost` (fixed O&M per year), a `lifetime` and a `discount_rate` (from Settings), and PyPSA annualises the overnight cost and scales it by the
modelled horizon (`n.nyears`). `capital_cost` stays blank.

The synthesis steps (Haber-Bosch, methanolisation, Fischer-Tropsch), the air separation unit and the CO2 capture are PyPSA 1.4
**Process** components (`rate0 = -1` on the H2 or electricity input, `rate1..3` the product and the other inputs); the
electrolyser, compressor and H2 discharge stay **Links**. A Process and a multi-port Link with the same ratios are the same LP
(identical objective, dispatch, LCOH / LCOA / LCOM); a chain saved earlier with Links reads exactly as before, and
`componentType: "link"` in the chain spec builds the Link form. The same chain can also be added from **Build -> Generators ->
Add a plant -> P2X chain**.

### 13.2 RFNBO

RFNBO rules follow Commission Delegated Regulation (EU) 2023/1184. The settings are stored for the session and used by
the next solve that does not set its own `rfnboConfig` option.

- **Temporal correlation (Art. 6)**: *hourly* adds, for every snapshot, electrolyser electricity <= designated RES
  output. *Monthly* does the same summed over each calendar month (allowed until 31 Dec 2029; hourly from 1 Jan 2030).
  *Auto* switches at the date you give.
- **Additionality (Art. 5(a))**: the designated generator came into operation not earlier than 36 months before the
  electrolyser (by build year). This is a check, and with *Drop designated generators that fail* a candidate filter, never an
  LP constraint. An extendable generator without a build year is new. Art. 5(b), no operating or investment aid, cannot be
  read from a model and is listed for attestation.
- **Geographic correlation (Art. 7(1)(a))**: same bus or same `bidding_zone`, `zone` or `country` value.
- **Art. 4 grid alternatives** (zone renewable share above 90 %, emission intensity below 18 gCO2e/MJ) are reported after
  a solve, never enforced.

The tab shows the check results before the solve. A solve with matching on and no electrolyser or no eligible designated
generator is refused with a sentence saying why.

### 13.3 Results

Choose a stored run (for a pathway run a **period** picker lists the run's investment periods; a single-period run has none) and the electricity cost basis: **nodal** (nodal price x
consumption) or **PPA** (the designated generators' cost, with unmatched energy at the nodal price). You get LCOH per kg H2,
LCOA per t NH3, LCOM per t MeOH and the e-fuel cost per MWh and per litre; the electrolyser capacity factor and full-load
hours; a cost waterfall per product; the electrolyser dispatch against the designated RES (zoomable); the H2 store state of
charge; and the compliance table (share of compliant hours and the unmatched electricity, hourly and monthly, whether
or not matching was on in the solve), the additionality and geographic checks and the Art. 4 reports.

### 13.4 Limits

- Heat from synthesis, the electrolyser and DAC is not credited; only the energy flows listed in the preview are modelled.
- Additionality is tested on calendar years (the model's resolution). Storage behind the connection point (Art. 6) and
  the day-ahead price conditions of Art. 7(1)(b)/(c) are not modelled.
- With rolling horizon, monthly periods are cut at the window edge.
- Costs are in the model's currency, as you state them.
- Agents reach the same functions through the MCP tools `get_p2x_chain_defaults`, `preview_p2x_chain`, `get_p2x_results`
  (read-only) and `build_p2x_chain` (gated by `confirm`). RFNBO options go through `submit_solve` as
  `options.rfnboConfig` (see `describe_run_options`).

---

## 14. Siting

One module with two parts at the top of its screen: **Potential to plants** (a renewable
potential from your file becomes plants in the model) and **Screening** (a statistical pre-screen of solar and wind
sites, and of the regions they sit in, on the history you already hold).
Screening only analyses. **Open in Siting** hands the sites you tick to the first part, which adds plants.

### 14.1 Screening

Open **Component > Renewables > Siting** and choose **Screening**. It answers: which sites (or regions) repeat each other (redundant), which
complement each other, whether spreading across regions buys diversification, and what portfolio is steadiest. It
uses only the series you upload; nothing touches the model until you add sites.

**1 · Data.** Choose a series file (CSV or xlsx) and a site table.

- *Wide* series: a timestamp column and one column per site. *Long* series: columns `site`, `timestamp`,
  `value`.
- Site table columns: `name`, `lat`, `lon`, `technology` (solar, wind or other), optional `region`, `unit`
  (`cf` for a capacity factor 0-1, or `mw`) and `capacity_mw` (needed for `mw`, so the series can be
  divided by it).
- **Region series** (the *Region series* button): one series per region (a national or zonal capacity factor or
  generation, wide or long) with a region table: `name`, optional `lat` / `lon` (the centroid for the map), `technology`,
  `unit`, `capacity_mw`, and optionally a GeoJSON polygon, either in a `geometry` column or as a GeoJSON file whose
  features carry `properties.name`. A region with a polygon but no centroid gets the polygon's. The same validation as
  for sites applies (timestamps, duplicates, gaps, time zone, capacity factor 0-1).
- Pick the **time zone** of timestamps that carry no offset (default UTC; type any IANA name such as
  `Asia/Seoul`). Everything is stored in UTC.
- **Validate** reports timestamps that could not be read, duplicates (averaged), gaps per site, how the time
  zone was read, and unit problems (a capacity factor outside 0-1 is rejected, with a hint if it looks like a
  percentage). **Gaps**: *Interpolate short gaps* fills holes up to the length in Settings > Calculation and drops the rest; *Drop*
  removes every timestamp with a hole. **Upload** stores the dataset on the server for this session; it is
  still there after a reload. Click a stored dataset to make it the active one; **Delete** removes it.
- **Reference series** stores a load or price series (MW or currency per MWh) to correlate the sites with.

**2 · Level.** *Site* | *Region* (below). **3 · Analysis** (all computed on the server).

| Control | What it does |
|---|---|
| Sites in scope | All, selected, solar only, wind only (at most 60 per analysis; at the region level: all or selected regions) |
| Basis | Hourly (raw), daily, weekly, monthly, seasonal (one value per season and year; optional mapping such as `wet:6-9; dry:12,1,2`), diurnal (24 hour-of-day means), month x hour, or any pandas offset alias (`6h`, `2W`, `QS`) |
| Method | Pearson, or Spearman (rank based, robust to the many zeros of solar) |
| Anomalies | Correlate hourly values with the diurnal and seasonal cycle removed, so two solar sites do not look alike only because the sun rises. Not offered on the diurnal bases |
| Date range, Months only | Restrict the history, for example `6-8` for summer |
| Clock = UTC + | Shifts the analysis clock so diurnal shapes follow local time |
| Clusters | Empty until you enter it: number of clusters of the hierarchical clustering on 1 - correlation |
| Reference series | Correlate each site with the model's load, the system price of the active run, or an uploaded series; *same calendar hour, any year* matches a reference from another year |

**Reading the results.**

- **Site map.** Colour by technology, by cluster or by correlation. Click a site to focus it: the other sites
  get a line and fill coloured by their correlation with it (blue positive, orange negative). Tick sites in
  the table to select them (rings on the map); *Select cluster n* picks a whole cluster.
- **Correlation heatmap.** Sites ordered by cluster, so blocks of similar sites sit together. Hover for the
  value; drag the colour scale to filter by correlation.
- **Correlation vs distance.** One point per site pair, one legend entry per technology pair (click to
  hide). Scroll to zoom, drag to pan.
- **Profiles.** For the selected sites (all in scope when none is selected): diurnal, monthly, per season, or the time series. Click a
  legend entry to hide a line; the time series zooms with the wheel and the slider.
- **Lagged correlation.** The focus site against the others for lags of up to the hours you enter. A positive best lag
  means the other site repeats what the focus site did that many hours earlier (a front moving between them).
- **Portfolio.** Tick sites, set weights (scaled to sum 1) or press **Optimise** (minimum variance, optionally at
  least a target mean CF; or maximum mean CF under a cap on the standard deviation; a per-site weight cap and
  region caps such as `north:0.5`). The table shows mean CF, coefficient of variation, P10 / P50 / P90 (P90 is
  the output exceeded in 90 % of the hours), the share of hours below the low-output threshold and the loss of
  output in the worst N hours, for the portfolio and each site; the pair table shows how often two sites are
  low together against what independence would give, and the correlation of their ramps. The combined output
  duration curve (legend: show a site's own curve) and the risk / return plot with the efficient frontier are
  interactive.

**Region level.** Press *Region* under *2 · Level* and every panel above reads regions instead of sites.
The region series come from one of two places:

- *Aggregated from the sites* of the active site dataset: the capacity factor of a region is
  `CF_region = sum(w x CF_site) / sum(w)` over its sites. The weights `w` are *equal*, the *installed capacity*
  of each site (then it is the region's output over its installed capacity; every site needs a `capacity_mw`) or
  *custom* (`NOR1:2, NOR2:1`; a site not listed counts 0). *One series per region and technology* splits
  `north` into `north | wind` and `north | solar`; *Technology* keeps only one technology. A site with no region
  label is left out and reported. The region centroid is the weighted mean of its sites.
- An *uploaded region dataset* (above), used as it is.

What the region panels show:

- **Region map.** Polygons when uploaded, centroids always (marker size grows with the number of sites); colour by
  region, cluster or correlation. Click a region: the others get a line and fill coloured by their correlation with it.
- **Region heatmap, correlation vs distance (between centroids), profiles and lagged correlation.** The site panels,
  on the region series, on every basis (hourly to month x hour, custom, anomalies, date range) and both methods.
  The optional reference series is correlated with each region.
- **Within- vs between-region correlation** (needs sites, so it reads the active site dataset). A box plot of the
  pairwise site correlations *inside* each region and *across* each region pair (hover for count, mean, median,
  quartiles and range; the diamond is the correlation of the two aggregated region series, always higher than the
  pair mean because averaging removes local noise). The text under it gives the pooled means and their gap: a
  large gap means region borders carry information, so spreading capacity across regions buys diversification; a
  gap near zero means they do not. The table below it gives each site's correlation with its **own region** (with
  the site left out of the region series, so it is not compared with itself) and with the closest other region,
  and flags sites that behave more like another region than their own (*Only sites that behave like another
  region* filters to them).
- **Region portfolio.** The Portfolio panel on region series: weights per region, metrics, duration curve, and
  *Optimise* with a per-region weight cap and region caps (with one series per region and technology, a cap limits
  the region's total across technologies). Region portfolios are for screening only.

**Open in Siting.** Tick sites in the table (site level) and press the button next to *Select all*. State the greatest
capacity of each site in MW; a site with a capacity in the site table keeps it. The sites become a potential in
Siting, with their hourly series. A site without a capacity is listed there as a row that cannot be used.
Nothing is in the model until you add it in Siting.

### 14.2 Potential to plants

Open **Component > Renewables > Siting**. Ragnarok does not work out a potential itself: it has no land cover, slope or
exclusion data. You bring the result of such an analysis, and Siting attaches it to your buses.

**The files.** One upload can hold several files that belong together.

| What | Files |
|---|---|
| Points in a table | CSV, XLSX, with latitude and longitude |
| Points or areas on a map | GeoPackage (choose the layer), shapefile (a zip, or `.shp`, `.shx`, `.dbf`, `.prj` and, for text that is not English, `.cpg` chosen together), GeoJSON, KML, KMZ, FlatGeobuf, GML, GeoParquet, TopoJSON, a zipped file geodatabase |
| Raster | GeoTIFF (also cloud-optimised), ASCII grid, NetCDF (choose the variable), Erdas Imagine |

Any coordinate system works. If a file states none, Siting asks for it, for example `EPSG:5179`; it does not guess. A TopoJSON file and an ASCII grid without its `.prj` state none.

In a table or map, each
place needs a carrier and its greatest capacity in MW. It can also have a name, a mean availability (0-1), a class, an
overnight cost, a capacity already built and a region. The left side then asks, in this order:

1. **What the raster holds** (raster only). The band, the carrier, and the value of a cell: MW, MW per km2, or the usable share of its surface (0-1 or %) with your own MW per km2 of usable surface. The surface is the true one on
   the earth, not that of the map. If the file does not say which value means empty, state it. A *second raster* of the same place, or another band, can hold the mean availability or the class, which sets the order of the plants;
   it can have other cells and another coordinate system. A raster is shared by nearest bus only. Its hourly series are named as the buses.
   **Columns of the file** (all others). Columns that fit by name are set; check them. A file without a carrier column can have one carrier for all.
2. **Hourly availability.** A CSV or XLSX with a time column and one column for each place, named as the place (`name:carrier` where a
   name has several carriers). State how many hours the clock of the model is ahead of UTC. For places without a series you can leave
   them out, use one value all year, or *fill them from the weather* (source, days, solar or wind, performance ratio of solar). The screen says
   which places took the weather.
3. **Share among the buses.** *Nearest bus*: an area that crosses the border between two buses is split by its surface, and the MW go with it. *Buses of the same
   region*: choose the region column of the sheet `buses`, and nearest, equally or by mean load inside a region. A greatest distance can be set on
   top of either. You can choose the buses by voltage, carrier or name.
4. **Cut into plants.** The greatest size of one plant, for each carrier. 950 MW with a size of 100 are nine plants of 100 and one of 50, the best availability first. With classes, you can say which class is the best where the availability is the same.
   Plants that are alike do not change a linear run and only make it slower; the screen says how many are. *Whole plants only* makes a size matter, and the run an integer problem.
5. **Capacity that stands.** Whether the MW of the file can all still be built, or include what is built: from a column of the file, or from the plants in the model.
6. **Into the model.** One of three ways, in the table below.
7. **Best mix (optional).** Enter only a stated total, from the best places. See further down.


| Way | What is added | What it needs |
|---|---|---|
| Expansion | extendable generators with `p_nom_max` and overnight cost | cost, life, discount rate. With *years it can be built in*, one copy for each year; together they never pass the potential |
| Existing plants | generators with `p_nom` | nothing more |
| Market simulation | rows of `RAGNAROK_SimProjects`, and a `total` for each bus and carrier in `RAGNAROK_SimBuildLimits` | cost, life, fixed and variable cost, years from decision to operation, a row of `RAGNAROK_SimFinance` |

A connection cost per MW and km is added by distance. No number is filled in for you; *Still needed* lists what is missing.

**The best mix within a stated total.** Without it the whole potential enters. With it you state how many MW enter, and Siting finds the places. It works for existing plants and for the market simulation. For
expansion it is not offered, because there the run itself chooses, with costs and grid.

- **Totals** by carrier, for all buses together or for each region (a column of the sheet `buses` that you pick). A carrier without any total enters whole. If a total is above the potential, the screen says where and by how many MW, and
  calculates no mix.
- **What is best** you say with two weights, one alone or both: *generation* (many MWh) and *residual load* (load less renewables; small is good). Each is measured by its own range, from its best to its worst value, so 1 and 1
  count alike and 2 and 1 count one twice.
- **What counts of the residual load**: its *squares* (all hours, large MW more), its *peak* (the highest hour only), or *the part above zero* (energy that other plants must still give; surplus is ignored). Its plain sum is not
  offered, because that is generation again.
- **Whose residual load**: that of the whole system, or of each region on its own. Tick which plants of the model are taken off the load first, or *None*.
- **By month and hour**: each of the two can count differently in each month and hour. Type a weight, then click a cell, draw over several, or click a month, an hour or *All* at the edge. Blank cells count as 1. An
  example: with generation at 3 on summer evenings, a place that produces then can beat one that gives more over the year at spring noons. For the peak, a weight scales the MW of the hour.

The preview then shows the mix beside the best for each of the two alone, so you see what one costs the other, and the peak, the energy above zero and the surplus before and after. On the map a place is paler the less of it enters.
It looks at generation and load only: **it sees neither the grid nor costs**. A place without an hourly series counts as the same output in every hour, so the residual load cannot tell when it produces.

**The preview** changes with every answer: MW given, attached and left out, a map with each place in the colour of its bus, the MW and plants for each
bus and carrier, what is left out and why, and rows of the file that cannot be used.

**Add to the model** is one edit, and **Undo the last change** or the Journal takes it back. The same potential, also from another copy of the file, is not added twice
unseen: you choose *Replace it* or *Add it once more*. *In the model* lists what was added; **Take out** removes the plants with their series, projects and limits, and
nothing else.

The answers are saved in the project. The uploaded file stays on the computer; on another one, upload it again. Plants that were added need no file.

After a run the table *Built in the shown run* shows what was built of these plants.

---

## 15. Training — the power-market modelling course

The **Training** tab (in the top bar) holds one course,
*Power market modelling with Ragnarok*: nineteen modules from an empty sheet to a policy-tested investment case. It
teaches the modelling idea and the Ragnarok control together, on the real app, and never edits your model for you.

**How a module works.** Each step shows, in order: *where* (the view and control), the *concept* (the modelling idea,
independent of the tool), what to *do*, any *values to type* (shown verbatim, copyable, never auto-applied — you type
them, so you learn which sheet and column they live in), the *run* to start, and *verify* — observable facts that tell
you the step worked. **Show me** walks real controls with a ring and a note; it never blocks input. The first step of
every module offers a three-way start: from nothing, from the model the module begins with, or from the model it ends
with. Nothing loads on its own; loading replaces the session model. Progress is stored per course in the browser.

**Numbers are checked.** Every figure a lesson states was produced by solving that module's own bundled example through
the app's build path, and `backend/tests/training/test_training_checkpoints.py` re-solves each one (`test_module_N_*`). If a
solver or model change moves a number, the test fails before the lesson lies.

| Module | Level | Starts from |
|---|---|---|
| 1 Foundations to 15 Market design | Beginner to Expert | `training_m1` … `training_m11`, `training_m7_year` (one growing model) |
| 16 The multi-year pathway | Expert | `training_m16_start`; finished model `training_m16` |
| 17 Batteries in depth | Expert | `training_m17_start`; finished model `training_m17`; `training_m17_store` for step 10 |
| 18 Power-to-X | Expert | `training_m18_start`; finished model `training_m18` |
| 19 Gas + H2 co-firing and CCGT operations | Expert | `training_m19_start`; finished model `training_m19` |

Bundled examples are listed under Welcome > Start with Examples and loadable by id (`/api/examples/{id}/load`). They are
authored by `backend/scripts/make_examples.py`; regenerate one with
`.venv-pypsa/bin/python -m backend.scripts.make_examples <id>`.

### Module 16 — the multi-year pathway

A one-bus system over 2030, 2040 and 2050, each period one representative day (24 snapshots weighted 365) standing for a
year. Existing coal retires through `build_year` + `lifetime`; wind, solar and a 4-hour battery are offered as one
*vintage* per period at falling overnight cost; demand grows 20 % a decade. You set up **Structure > Horizon > Multi-year
planning** (objective weights 8.1078 / 4.9775 / 3.0558, Years 10), read the period selector in **Analytics > Result**, and
then add a carbon-price schedule (**Market > Policy > Carbon > Carbon price**) and a per-period CO2 cap (**Market > Policy > Constraints > Standard Constraints**,
one `global_constraints` row per period with `investment_period`).

What it establishes, each pinned by a test:

- **Two weights, two jobs.** The objective weight discounts cost; only its ratios matter (weights 1/1/1 and 10/10/10 give one
  plan, cost ×10). The Years weight multiplies energy-sum constraints. A cap typed per period with Years 1 is ten times
  too loose and never binds; annual tonnes typed with Years 10 are ten times too tight (+45 % cost). Neither warns.
- **Period views** mask assets that are not active, sum energy, weight money by the period's objective weight (so the
  period totals add to the run) and report emissions as annual × Years. Served by `GET /api/runs/{name}/period/{period}`
  and `/api/runs/{name}/kpis?period=`.
- **Annuity vs overnight.** `overnight_cost` is the upfront price; PyPSA annuitises it (with the row's `lifetime` and
  `discount_rate`) and charges the annual figure in every active period. `capital_cost` is PyPSA's other column: already
  periodised, left alone. Entering an annual cost in `overnight_cost` would annuitise it twice.
- **Retirement** is an input: extending `coal_old` to 60 years raises 2040 emissions and lowers the unconstrained cost, and
  changes nothing under a binding cap.
- **Perfect foresight.** A cap that applies only in 2050 changes what is built in 2040. There is no myopic mode.
- A cap's shadow price is a dual of the *discounted* objective per period-tonne; in the period's own money per annual
  tonne it is `mu × years / objective weight`.

### Module 17 — batteries in depth

A solar-heavy single bus over three summer days (the middle one overcast): 700 MW of solar, a 300 MW CCGT at 80, a
200 MW peaker at 140, 393 MW evening peak. Module 4 is not repeated; this module covers:

- **Duration and power** — each extra hour of energy is worth less than the last (39 900, 39 119, then 23 079 and 13 432 an
  hour) and eight hours equals sixteen; power matters only until the peak is shaved.
- **Efficiency** — the round trip is the product of the two legs; typing a round-trip figure into both legs double-counts.
- **Standing loss** — a per-hour fraction of the stock (`standing_loss` 0.01 is 21.4 % a day).
- **State-of-charge edges** — non-cyclic with initial energy is free energy; short cyclic windows forbid carrying energy;
  rolling horizon carries a soft **terminal state of charge** on its last window (default off; **Structure > Horizon > Rolling horizon >
  Storage at the end > Terminal SOC target**, with its penalty beside it; `rollingConfig.terminalSoc` and `terminalSocPenalty` in the API/MCP).
- **What a battery earns** — **Results > Analysis > Company > ESS business case** is a price-taker sweep on the base run's prices
  (equivalent full cycles, throughput, average charge and discharge price, spread, NPV/IRR); inside the model the same
  battery earns less at the prices it makes and saves the system something in between. Storage energy-balance duals are in
  the run's output series `storage_units-mu_energy_balance`.
- **Capacity value** — the 100 MW battery's ELCC (**Results > Analysis > Reliability > ELCC**) rises with duration: 20.0 / 20.0 / 24.2 /
  45.6 / 93.0 % at 1 / 2 / 4 / 6 / 8 hours.
- **Sizing** — an extendable StorageUnit fixes energy = `p_nom` × `max_hours`; a Store with two Links sizes charging power,
  discharging power and energy separately. Changing `max_hours` without changing the cost (`overnight_cost`) changes the price of energy.

Both modules use a short window or representative days; the lessons state where a per-year figure is a three-day (or
one-day-per-year) sample scaled up.

### Module 18 — Power-to-X

One bus over one March week of 2030: 120 MW of solar and 100 MW of wind (built 2029) and 400 MW of gas at 70 against
150–205 MW of demand, so gas sets the price in every hour and no renewable output is spare. You read the alkaline
electrolyser's data, add a **P2X chain** from **Build > Generators > Add a plant** (solver-sized electrolyser, tank, a flat
30 MW hydrogen offtake, solar and wind designated through *Chain spec overrides*), and read **P2X > Results** for three
runs: no matching, **P2X > RFNBO** monthly, and hourly.

What it establishes, each pinned by a test:

- **The chain is ordinary components** — an H2 bus, the electrolyser Link (efficiency 33.33 / 53.57 = 0.6222), a cyclic
  tank Store and a Load; the ammonia product adds an air separation unit and Haber-Bosch synthesis as **Processes**.
- **LCOH is the model's own cost split** — 4.34 per kg with no matching, 3.75 of it electricity (70 × 53.57 kWh/kg).
- **Hourly matching is paid in hardware** — the electrolyser grows from 51.30 to 66.43 MW, its capacity factor falls from
  94.0 % to 72.6 %, a 651.5 MWh tank appears and the LCOH rises 12.1 % (4.87). Monthly matching on a one-week window is a
  volume match and does not bind. With ammonia the storage moves to a 622.5 MWh ammonia tank (LCOA 1,070.4 vs 989.9 per t).
- **Matching is not emissions** — 9,886.1 tCO2 in all three runs: the designated plant was already fully used by the grid,
  so every electrolyser MWh is gas at the margin (21.4 kg CO2 per kg H2). Additionality is checked as a date test
  (36 months), which these plants pass.

Money in the P2X results is in the currency of the project. The RFNBO settings are a session setting and are not in the checkpoint.

### Module 19 — gas + H2 co-firing and CCGT operations

One bus over three June days: 250 MW of solar, a 400 MW oil peaker at 160 and an `h2` bus with a 50 MW pipeline at 100 per
MWh. You add a **CCGT** from the plant picker (gas-only reference, 720,242), replace it with a **Gas + H2 co-firing (fuel
network)** plant on the `h2` bus, and change one plant field at a time with the plant card's **Edit**. Plant-level results
(H2 share per hour, fuel, CO2 avoided, starts) are an API read, `GET /api/build/plant/results/{run}` (MCP
`get_plant_results`); there is no Analytics card for them.

What it establishes, each pinned by a test:

- **Volume and energy shares** — 30 vol% H2 is 11.43 % of the energy, from the data file's LHVs (10.78 and 35.8 MJ/Nm3);
  0.3 on the energy basis is 58.7 vol%.
- **A cap is not a mandate** — a maximum share alone burns no hydrogen at 100 against gas at 28.4; a fixed 30 vol% blend
  costs 137,533 for 380.41 t avoided, 361.5 per t, the break-even carbon price.
- **Hourly vs period** — with a 25 MW pipeline the hourly blend derates the turbine to 126.86 MW and system emissions rise
  above the gas-only plant's; the period share lets the turbine burn pure hydrogen at noon.
- **Operations** — unit commitment writes minimum load 0.4 and a start cost; minimum up and down times are `RAGNAROK_TimeUnits`
  rows in hours (**Build > Links > Time units**), converted per run; part-load efficiency (0.52 at minimum load, plant data)
  becomes a piecewise efficiency curve with 26.5 MW_th of no-load fuel; a warm-start tier of 120 per MW after 5 hours
  offline makes the unit shorten its noon stop to 4 hours rather than pay it.

The part-load efficiency and the warm-start cost are not in the data file; the module types them as stated assumptions.

### Adding a module (authors)

One file per module under `frontend/Ragnarok_default/src/training/logic/course/`, one entry in `COURSE_MODULES` in
`course/index.ts` (catalog card and steps together; order is teaching order and the `N · ` prefix of the section must match),
the module's example(s) in `make_examples.py`, and `test_module_N_*` tests that solve each stated number.
`catalog.test.ts` checks the section join, the numbering, and that every example id a module names exists.
