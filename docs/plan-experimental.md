# Plan: experimental functions are marked and can be hidden

Status: **built (way B: in place, marked, with a switch in Settings).**

## Implemented design

1. **Single source of truth**: `backend/data/config/experimental.json` holds both `entries` (experimental functions, their UI items, project sheets, run options, study ids, and MCP tools) and `confirmed` (confirmation log: who, date, project, note). Served to the screen inside `GET /api/config` (`bundle.experimental`) and read by `backend/experimental.py` for the app and MCP.
2. **Project setting**: `showExperimental` in Settings → Project defaults (`project_ragnarok_settings`), default `false` for new projects, persisted in `project.db` `_app_state` like every setting (`docs/project-file.md`).
3. **Screen (way B — in place, marked)**:
   - **Off**: fully experimental functions are hidden from the menu bar; experimental items inside mixed functions (`analysis/bidding`, `analysis/company`, `analysis/contracts`) are hidden from the function page.
   - **Saved projects**: projects that already contain experimental sheets, enabled experimental options, or an open experimental tab still open without data loss. A run that uses an experimental function is refused until the user turns the switch on. A dismissible project banner and an inline notice explain this and offer one-click enabling.
   - **On**: every function stays in place, marked with an `Experimental` badge, a red accent border, and an inline confirmation notice on its page.
4. **MCP**:
   - **Off**: experimental tools — and `submit_solve` experimental options / `get_study_result` experimental studies — refuse cleanly with `status: "disabled"` and instructions pointing to Settings. `tool_catalogue` marks them with `experimental`.
   - **On**: calls run normally and attach `experimental: true` and `experimentalWarning`.
5. **Runs (owner, 2026-12-30: the switch cannot be bypassed)**: while the switch is off, `POST /api/queue`, its dry run, a chain, a solve of a Flow, the LP
   export and the worker refuse a run that uses an experimental option (stated, or saved in the project) or changes an experimental sheet with
   `modelOverrides`. One check does it (`backend/run/queue/options/experimental_use.py`), with one message that names the functions and where the switch is;
   `/api/validate` and MCP give the same text. The switch is read from the project, not from the request; an item of the queue that is
   started again and ST of a chain solved again read it from the open project, not from their snapshot. A request without a project has it off.
   The actor market does not go through the queue: its check, start and continue, the game, a trial day, the price outlook and the baseline refuse with
   `options.refuse_while_off` of the same file.
6. **Initial experimental list (confirmed by user, 2026-12-26)**:
   - Actor market (Mago): `structure/stages` (`MarketSim`), `market/rules` (`actorRules`), `market/companies` (`actorCompanies`), `market/contracts` (`actorContracts`), `policy/support` (`actorPolicies`).
   - Non-PyPSA market simulation: `market/rules` (`marketsim`, auction / merit-order stack).
   - Stage chain: `structure/stages` (`Chain`, LT → PASA → MT/SDDP → ST).
   - External physical risk worker: `analysis/climate_risk` (`PhysicalRisk`).
   - Unconfirmed analysis modules: `analysis/bidding` (`bidding`), `analysis/reliability` (`outageMc`, `correlatedSampling`, `elcc`, `convergence`), `analysis/company` (`assetSwap`, `ess`), `analysis/contracts` (`procurement`).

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
3. What "off" means: hidden on the screen only, or also absent from MCP and the routes. A saved
   project that already uses an experimental function must still open; its run is refused while the switch is off.
4. The rule "no on/off switches for built-in parts" stays. This switch is the one stated
   exception, and it applies only to functions marked experimental.
5. Who confirms, and where that is recorded (who, when, by which project).
6. The first list of what is experimental. The user names it; it is not guessed from the code.

The setting itself is saved in the project like every setting (`docs/project-file.md`).
