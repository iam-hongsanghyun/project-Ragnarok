# Plan: experimental functions are marked and can be switched off

Status: **built (way B: in place, marked, with a switch in Settings; not shown while the switch is off).**

## Implemented design

1. **Single source of truth**: `backend/data/config/experimental.json` holds both `entries` (experimental functions, their UI items, project sheets, run options, study ids, MCP tools, and `routes`: the method and address of each route of the app that changes or calculates something for them) and `confirmed` (confirmation log: who, date, project, note). Served to the screen inside `GET /api/config` (`bundle.experimental`) and read by `backend/experimental.py` for the app and MCP.
2. **Project setting**: `showExperimental` in Settings → Project defaults (`project_ragnarok_settings`), default `false` for new projects, persisted in `project.db` `_app_state` like every setting (`docs/project-file.md`).
3. **Screen (way B — in place, marked)**:
   - **Off** (owner, 2027-01-02; it replaces the way of 2027-01-01, in which they stayed in the menus): an experimental item is not shown: not in a menu, a left rail, a sub-tab, a card, a list of choices, or as a button that leads to one. A function, a part or a group stays while one thing in it is left, and goes only when everything in it is experimental. Changes and runs are refused. Settings says how many functions are hidden; a click on the line lists them.
   - **A hidden place** (a saved place, a link, a training step, a request of an agent, or the page that is open when the switch goes off) opens the nearest page that is shown: another item of the same function, then of the same part, then of the same group, else Welcome. A banner names the page that was asked for and has the button that turns the switch on and opens it. One place decides this: `app/shell/tabs/hidden.ts`.
   - **Saved projects**: projects that already contain experimental sheets, enabled experimental options, or were left on an experimental page still open without data loss. A run that uses an experimental function is refused until the user turns the switch on. The refusal names the functions and the switch; no banner says it beforehand (owner, 2027-01-02). Their sheets stay in the editor, and a stored result is shown as before.
   - **On**: every function stays in place, marked with an `Experimental` badge, a red accent border, and an inline confirmation notice on its page.
4. **MCP**:
   - **Off**: experimental tools — and `submit_solve` experimental options / `get_study_result` experimental studies — refuse cleanly with `status: "disabled"` and instructions pointing to Settings. The lists keep them, marked as off: `tool_catalogue` has `OFF.` before what the tool does, `call(action='search' or 'describe')` and `describe_studies` have a field `off`. They are not left out, because the list of tools is the same for every project and the switch belongs to one.
   - **On**: calls run normally and attach `experimental: true` and `experimentalWarning`.
5. **Runs (owner, 2026-12-30: the switch cannot be bypassed)**: while the switch is off, `POST /api/queue`, its dry run, a chain, a solve of a Flow, the LP
   export and the worker refuse a run that uses an experimental option (stated, or saved in the project), changes an experimental sheet with
   `modelOverrides`, or has rows in an experimental sheet of its model (`sheets` of the register; an empty or blank row, and a row with `enabled` = false, do not
   count). The message names the function and the sheet, and says to turn the switch on or to remove the rows. One check does it (`backend/run/queue/options/experimental_use.py`), with one message that names the functions and where the switch is;
   `/api/validate` and MCP give the same text. The switch is read from the project, not from the request; an item of the queue that is
   started again and ST of a chain solved again read it from the open project, not from their snapshot. A request without a project has it off.
6. **Routes (owner, 2027-01-01: no way round the switch)**: one dependency of the whole app (`options.refuse_route`, `refuse_route` in the same file) looks up
   the method and address of each request in the `routes` of the register, and answers 400 with the name of the function while the switch of the project of that
   session is off. No route has a check of its own, except the continue of a stored market run or game, whose session only the stored run knows
   (`options.refuse_while_off`). A new route of an experimental function that changes or calculates something goes into `routes`. Not in it, so always open: GET,
   previews and plans that write nothing, lists, stopping a run, the switch itself, and opening, saving and exporting a project. The general sheet editor stays
   open too, because it is how the rows are removed. The screen asks none of these routes by itself while the switch is off
   (`app/project_settings/ExperimentalSwitch.ts`).
7. **Initial experimental list (confirmed by user, 2026-12-26)**:
   - Actor market (Mago): `structure/stages` (`MarketSim`), `market/rules` (`actorRules`), `market/companies` (`actorCompanies`), `market/contracts` (`actorContracts`), `policy/support` (`actorPolicies`).
   - Non-PyPSA market simulation: `market/rules` (`marketsim`, auction / merit-order stack).
   - Stage chain: `structure/stages` (`Chain`, LT → PASA → MT/SDDP → ST).
   - External physical risk worker: `analysis/climate_risk` (`PhysicalRisk`).
   - Unconfirmed analysis modules: `analysis/bidding` (`bidding`), `analysis/reliability` (`outageMc`, `correlatedSampling`, `elcc`, `convergence`), `analysis/company` (`assetSwap`, `ess`), `analysis/contracts` (`procurement`).
8. **Not experimental any more (owner, 2027-01-01)**: what the OEP project uses (simulation window, rolling horizon) and what PyPSA does by itself (multi-year planning,
   stochastic, CVaR, near-optimal, SCLOPF, power flow, N-1, iterative expansion, clustering of the network). Ragnarok's own parts of the same menus stay: sampled
   blocks, two-stage sizing, the network slice, and the screen and totals of the network expansion. The records are in `confirmed`.

To promote a function to Core: remove its entry from `entries` and add a confirmation record to `confirmed` in `backend/data/config/experimental.json`.

## Why

Some functions are not yet confirmed by a person or by a project: the market simulation and its
structure, what is connected through Mago, and others. A user should see at once which functions
are confirmed and which are not, and be able to work without the unconfirmed ones.

A function leaves "experimental" only when a person has checked it or a project has confirmed it.

## Two ways (the user named both; **B is chosen**)

### A. A menu of its own

A top menu `Experimental`, with the unconfirmed functions inside it as sub-tabs grouped by
function. A setting turns the whole menu on or off. A function moves into its real menu when it
is confirmed.

- Clear separation: nothing unconfirmed in the main menus.
- Cost: folders match the menu at all three levels (`docs/structure-map.md`), so each confirmation
  moves a function's folder, on the screen and in the backend. The registry table and the move
  scripts make that possible, but it is a move each time.

### B. In place, marked

Each function stays in the menu where it belongs. An experimental one is marked (a colour such as
red or grey, and a label). A setting turns experimental functions on or off everywhere.

- No moves: confirming a function only removes its mark.
- Cost: unconfirmed functions sit next to confirmed ones, told apart only by the mark.

Decided: B. A is kept here only as the way not taken.

## To settle before building

1. ~~A or B.~~ Decided: B.
2. Where "experimental" is stated for a function: one field in its registration (the module map /
   the registry table), read by the menu, the screen and MCP alike. Not a second list.
3. What "off" means. Decided: hidden on the screen, listed as off over MCP, refused on every route. A saved
   project that already uses an experimental function must still open; its run is refused while the switch is off.
4. The rule "no on/off switches for built-in parts" stays. This switch is the one stated
   exception, and it applies only to functions marked experimental.
5. Who confirms, and where that is recorded (who, when, by which project).
6. The first list of what is experimental. The user names it; it is not guessed from the code.

The setting itself is saved in the project like every setting (`docs/project-file.md`).
