# Ragnarok Modules — Configuration and Authoring Guide

How the menu bar is built from the folders of the app, how to add a function to
it, and how to manage and write an **external module**.

> **Module ≠ plugin.** A **plugin** is a *small* extension — an importer, a
> panel, an analytics card — loaded through the plugin host and configured on
> the Plugins tab ([plugin.md](./plugin.md)). A **module** is *big*: a whole
> tab, which can run the model and analyse results exactly like a native
> Ragnarok tab. In this document a module is **external**: added by the user from
> a folder or `.zip`. What the app itself brings is a **function** of a part.

## Table of contents

1. [The menu bar](#1-the-menu-bar)
2. [Managing external modules (Plugins → External modules)](#2-managing-external-modules-plugins--external-modules)
3. [Older projects](#3-older-projects)
4. [Writing an external module](#4-writing-an-external-module)
5. [The module context (what a module can do)](#5-the-module-context-what-a-module-can-do)
6. [Installing, updating, removing](#6-installing-updating-removing)
7. [Where modules are stored (and why it survives a cache clear)](#7-where-modules-are-stored-and-why-it-survives-a-cache-clear)
8. [Managing modules over MCP](#8-managing-modules-over-mcp)
9. [Adding a function to the app](#9-adding-a-function-to-the-app)
10. [Limits and roadmap](#10-limits-and-roadmap)

---

> **Backend half.** A function of the app may also have server-side code in `backend/<part>/<function>/` (names: [module-map.md](./module-map.md)), plugged into a run through
> declared hooks (constraint contributions, build steps, studies) rather than imports from the core. The hook kinds
> and the guards are in [backend.md §5.14](./backend.md#514-backend-modules-and-the-hook-registry-core-cleanup-step-7).

## 1. The menu bar

The menu bar is the folder tree of the screen (`frontend/Ragnarok_default/src/`), on three levels: eight **groups**, the **parts** of a group, and one
entry for each **function** folder. A group without parts opens its functions directly.

| Group | Part | Functions, in the order of the menu |
|---|---|---|
| File | | Files, Log |
| Model | | Build, Check, Editor, Time |
| Component | Network | Reduction, Line rating, Security, Outages, Expansion |
| | Generation | Plants, Outages, Retirement, Expansion |
| | Renewables | Siting, Outages, Retirement, Expansion |
| | Storage | Plants, Outages, Retirement, Expansion |
| | Demand | Forecast, Flexible demand, EV, Power-to-X |
| | | All composites |
| Market | Market | Fuel, Rules, Companies, Reserves, Capacity, Contracts, Day-ahead |
| | Policy | Carbon, Limits, Support, Constraints |
| | | Procurement |
| Structure | | Horizon, Stages |
| Tools | | Data, Forge, Master model |
| Run | | Queue, Scenarios |
| Results | Results | History, Analytics, Reporting |
| | Analysis | Reliability, Prices, Company, Bidding, Contracts, Climate risk |

The id of a function is `<part>/<function>` and names no group (`policy/carbon` is in `market/policy/carbon/`). Saved projects hold it, so it stays when a
folder moves; the folder is stated beside it. Two ids name the part of before: `model/files` (now `file/files/`) and `model/composites` (`component/composites/`).

**Training**, **Plugins** and **Settings** stand at the right of the bar. Each is a part with one function. Settings holds only the settings of
the app (project defaults, appearance, limits, API keys, sessions); the settings of a run are at the function they belong to.
`app/` is in no menu: it holds what several parts use.

A function states its entry itself, in the `menu.tsx` of its folder: name, hint, icon and **items**. An item is one of two:

| Item | Has | Drawn by |
|---|---|---|
| Whole view | `tab`, the id of the view (`Model`, `Siting`, `Chain`), and `view(app)` | `app/shell/FunctionPage.tsx`, while that tab is open |
| Section | `render(props)`; `withNextRun` when the next run carries the study out | `app/shell/FunctionPage.tsx`, the page of the function |

| File in `src/app/shell/tabs/` | What it holds |
|---|---|
| `parts.ts` | the order and the names of the groups and their parts, nothing else |
| `registry.ts` | the menus in the order of use (the list is written from the folders), and the look-ups: which function a tab or an item belongs to |
| `types.ts` | what a `menu.tsx` states |
| `savedPlace.ts` | where an old tab or section opens today; the only file that knows them |
| `movedTools.ts` | the tools that were in Forge and the function each is at now |
| `sectionProps.ts`, `appParts.ts` | what `App.tsx` hands to the sections, and to the views and dialogs; types only |
| `viewsOnOffer.tsx` | the bar as it is shown, with the external modules |
| `external/` | external modules: list, host |

`registry.menu.test.ts` compares the list with the folders in both directions, so the menu and the folders cannot differ. Item ids and tab ids
never change, because links, tours and saved projects name them.

How some functions work in a run:

| Function | Folder | What it does |
|---|---|---|
| Data | `tools/data` | importers for public data sources, country starter packs |
| Forge | `tools/forge` | round and adjust values in bulk, capacity target of a carrier. Its other tools are at the part they are about (`app/shell/tabs/movedTools.ts`) |
| Siting | `renewables/siting` | a renewable potential from a file, shared among the buses and added as plants: for expansion, as existing plants or for the market simulation; for the last two also the best mix of places within a stated total. Its part Screening is a statistical pre-screen of solar / wind sites and of regions on uploaded historical series: correlation, clustering, within- vs between-region structure, complementarity, portfolios; it hands chosen sites over. |
| P2X | `demand/p2x` | power-to-X use cases (H2, ammonia, methanol, e-fuels): chain builder, RFNBO matching, LCOH / LCOA / LCOM results; a `guard` for the values of the matching |
| Physical Risk | `analysis/climate_risk` | CLIMADA physical climate risk, adaptation, outage coupling |
| Control Panel | `policy/constraints/control_panel` | switches for constraints PyPSA applies when a value is stated (ramp limits, start-up / shut-down ramps, min up / down times, `committable`, `p_min_pu`): a rule selects rows of a component by any column (carrier by default) and its values; switched off, the run solves its own copy with PyPSA's default for those attributes and lists the rule in its notes, while the workbook keeps every value. Rules live in the project (`ragnarok:control-panel:rules`); applied by the module's `submit` hook (`backend/market/policy/constraints/control_panel/`); MCP `get_control_switches` / `set_control_switches` |
| Day-ahead and real time | `market/day_ahead` | each rolling window is planned on a forecast and then operated with the actual values (`backend/market/market/day_ahead/`, `backend/run/engine/day_ahead.py`): a `constraints` hook makes the runner, a `post_solve` hook the `dayAhead` block, a `guard` refuses a forecast error for a carrier the model does not have, and a `guard` of the market studies refuses market simulation next to it. MCP `set_run_settings`, `get_study_result` (`day-ahead`) |
| Network security | `network/security` | whether the network carries a dispatch (`backend/component/network/security/`): a `guard` (an N-1 study needs a line rating), two `replace_solve` hooks (power flow, N-1 study), an `after_solve` hook (`acFeasibility`) and a `study` hook (`phaseShifters`) |
| Line expansion | `network/expansion` | the solve in rounds, because a line that grows changes its impedance (`backend/component/network/expansion/`): a `solve_loop` hook |
| Economic retirement | `app/retirement` | existing units become a size between 0 and today's `p_nom` at their yearly fixed cost (run option `retirementConfig`). One calculation for Generation, Renewables and Storage: each registers its assets in the `hooks.py` of its `retirement/` folder. A `submit` hook and a `guard` refuse what cannot work, a `build_step` changes the network of the run, a `post_solve` hook makes the `retirement` block. MCP `list_retirement_units`, `set_run_settings`, `get_study_result` (`retirement`) |
| Outages and maintenance | `app/outages` | one calculation of random outages and planned maintenance. Network, generation, renewables and storage each register their assets in the `hooks.py` of `<part>/outages` (kind `outage_part`). Generation also registers a `guard`: maintenance that the solve is to place must be stated and possible |
| Words an option may hold | `app/required_inputs` | one check for every run option: `run/queue`, `analysis/company`, `analysis/contracts` and the reliability, bidding and price modules hand over their documented options (kind `option_choices`), and any other word is refused. `analysis/bidding` also checks the length of a stated merchant price series (`guard` and `build_step` `merchant-price-series`) |
| Log | `app/log` | what was applied to the model in bulk, computed from the kept originals. Seven parts each register the rows whose entries stand in their log in the `hooks.py` of `<part>/log` (kind `log_part`); who owns an asset is the rule of `app/expansion` |
| Capacity market | `market/capacity` | a requirement on all credited capacity with its price, or a stated payment per credited MW (`backend/market/market/capacity/`): `submit`, `guard`, `constraints` (after the row of the reliability target, before the reserves), `post_solve` (`capacityMarket` block, read by the company results) and `hint` hooks. MCP `set_run_settings`, `get_study_result` (`capacity-market`) |
| Procurement | `market/procurement` | what one buyer should sign. A run with `procurementConfig.enabled` solves the site: `submit` takes its buses out of the model, `guard` names what is missing, `build_step` adds offers, tariff and export to the network, then `constraints`, `solve_loop`, `hint` (how much of a target can be reached), `post_solve`, `after_solve` (the least of the sizes that cost nothing), and `study` with the block `procurement`, which solves again for each level of risk where the table Risk has a row. Several years are the investment periods of the run. A run with `procurementGridConfig.enabled` solves the whole model with each site as one load (block `procurementGrid`); a loop of Flow solves it and the site in turns. `time_axis` keeps its series on the axis. Each table is there when it has rows. MCP `get_procurement`, `make_procurement_site`, `add_procurement_heat`, `set_procurement_rows`, `set_procurement_series`, `compare_procurement_cases`, `set_procurement_loop`, `get_procurement_loop` `flow_module` says what of it a Flow can hold cases of (its tables, the rows of its sites, `procurementConfig`). |
| Chain | `structure/stages/chain` | plans that a rolling run follows: use of a yearly limit by date, or the level of a storage, with a price (sheet `RAGNAROK_ChainPaths`). The tab edits the plans, each plan's method and band, and the module settings (`ragnarok:chain:settings`) with their measured effect. *Make plans* queues an MT run (`options.chainStage`): the run window solved once on coarse steps, whose result becomes plans when applied (`stages.py`: a `submit` hook prepares the run's own copy of the model, a `post_solve` hook stores the plans as `chainPlan`). *Place maintenance* (`maintenance.py`, `backend/app/outages/pasa.py`) writes planned outages to `RAGNAROK_MaintenanceSchedule`, which `build_network` applies in every run, within the limits of `RAGNAROK_MaintenanceRules`. The user composes the chain from cards: stages, their order, each stage's own settings and the method of each link, or takes a template (`templates.py`); `GET /api/chain` gives the kinds, links and templates as data, and `definition.examine` names the card or link of every problem. *Run chain* (`options.chainRun`) first chooses extendable capacities with an LT run (`capacities.py`; a `post_solve` hook stores them as `chainCapacities`), places maintenance that has no dates (both in the run only), then solves MT and then ST on its plans as one queue item: a `submit` hook checks the chain definition (`ragnarok:chain:definition`, `definition.py`) and the solve worker calls `runner.solve`. With the setting `adequacyLoop` = `on`, LT and PASA repeat (`adequacy_loop.py`): PASA measures LOLE on LT's capacities and a `constraints` hook gives the next LT run a firm-capacity row, until `loleTarget` is met. With the setting `outages` = `samples`, units fail (`outages.py`, `backend/app/outages/samples.py`, sheet `RAGNAROK_OutageSamples`) and ST is solved once per outage sample; the sample with cost nearest the mean is stored, with the figures of all of them. *Results of Run chain* (`report.py`) compares the stored MT and ST runs, with the distance to each plan that the `post_solve` hook stores as `chainFollow`; *Run ST again* queues the stored ST run with the MT plans in `options.chainRun.plan`, and `runner.solve` then leaves MT out. A `submit` hook writes the settings into `options.chainSettings`; `guard`, `constraints` and `post_solve` hooks apply the plans (`backend/structure/stages/chain/`). MCP `get_chain_paths`, `set_chain_path`, `delete_chain_path`, `set_chain_settings`, `build_chain_paths`, `get_built_chain_paths`, `apply_chain_paths`, `get_chain_definition`, `set_chain_definition`, `preview_chain`, `submit_chain`, `list_chain_runs`, `get_chain_run`, `rerun_chain_st`, `apply_chain_capacities`, `get_maintenance_plan`, `place_maintenance`, `set_maintenance_schedule` |
| Actor market | `structure/stages/market_clock` | a first tab (settings, check of the inputs, runs that stop and continue, one or several policy sets to compare, results of the whole run, runs side by side) and a tab for each stage that is not off (when it decides, its rules, its results). Market simulation in which companies decide by year, month and day, where each of LT, PASA, MT and ST is off, optimised for least cost or simulated, with its own interval, look-ahead and time step, and LT goes first for all years or in a loop with the others: the rules of the market and what each company decides by (cards *Market rules* and *Company rules*, which edit the `RAGNAROK_Sim*` sheets), policy sets (card *Policies*: make, copy, switch, choose target and region, leave single projects and plants out, and see what holds for each), the price expected without a daily market, prices, decisions with reasons, statements, and the offers of a day as a game (`backend/market/market/`, `backend/market/policy/support/`, `backend/structure/stages/`). A part of the market adds its card with one line `marketCards` in the `offers.ts` of its folder: `tabs` says on which stage tab it belongs, `home` names the function outside the stages that shows it (Market / Rules, Companies, Contracts, or Policy / Support), and a result card also names the `stages` whose results it shows |

## 2. Managing external modules (Plugins → External modules)

The functions of the app are always in the menu bar; there is nothing to switch.

**Plugins → External modules** manages the modules you add: *Add module from
folder* / *Add module from .zip*, a checkbox per module that shows or hides its
entry, and **Remove**. If something navigates to the tab of an external module
that is off or removed, the shell goes to Welcome.

External module packages are not stored in the browser: they live on the
server, with their own enabled flag; see §7.

## 3. Older projects

A project keeps the tab and the section that were open. Those of the old menu
(`Market`, `PostAnalysis`, `P2X`, `Screening`, and the sections that were in
Settings) still open the right place: `savedPlace.ts` translates them. Saved
settings may also hold `enabledModules` and `seenModules`, from when built-in
modules could be switched off; both are ignored.

## 4. Writing an external module

An external module is a directory (or a `.zip` of it) with two files:

```
my-analysis/
  tabmodule.json     the manifest
  index.js           CommonJS entry — exports mount(el, ctx)
```

`tabmodule.json`:

```json
{
  "id": "my-analysis",
  "label": "My analysis",
  "hint": "One line under the name in the menu",
  "description": "A sentence shown in Plugins → External modules.",
  "area": "results",
  "order": 130,
  "entry": "index.js"
}
```

| Field | Required | Notes |
|---|---|---|
| `id` | yes | alphanumeric (dashes/underscores allowed); must not collide with a tab of the app |
| `label` | no | tab name; defaults to `id` |
| `hint` | no | the line under the name in the menu |
| `area` | no | the part whose menu holds the entry, by its folder name (`network`, `results`, ...). The words of the old menu still work: `setup` is Structure, `risk` is Analysis. Anything else goes to **Tools** |
| `description` | no | shown in the module manager |
| `order` | no | position among the external modules of the part, 200 when not stated; they all come after the functions of the app |
| `entry` | no | entry file inside the package; defaults to `index.js` |

`index.js` — mount your UI into the element you are handed, and return a cleanup
function:

```js
module.exports = {
  mount(el, ctx) {
    el.innerHTML = '<h2>My analysis</h2><pre id="out">loading…</pre>';
    let disposed = false;

    (async () => {
      const meta = await fetch(
        ctx.apiBase + '/api/session/meta?session_id=' + encodeURIComponent(ctx.sessionId),
      ).then((r) => r.json());
      if (!disposed) el.querySelector('#out').textContent = JSON.stringify(meta, null, 1);
    })();

    return () => { disposed = true; };   // called when the tab unmounts
  },
};
```

A runnable example ships at [`example_modules/hello-tab/`](../example_modules/hello-tab/):
it reads the working session and run history, and shows the call that submits a
solve.

The module owns everything inside `el`; Ragnarok owns everything outside it. If
`mount` throws, the tab shows an error card naming the module — the app keeps
running.

## 5. The module context (what a module can do)

`mount(el, ctx)` receives:

| Field | Meaning |
|---|---|
| `ctx.apiBase` | the Ragnarok backend origin (`''` when same-origin) |
| `ctx.sessionId` | the working session id the app itself uses |

That is deliberately the *whole* backend HTTP API — the same reach a native tab
has, which is what makes a module able to "run the model and analyse like native
Ragnarok functions":

| Task | Call |
|---|---|
| what is loaded | `GET {apiBase}/api/session/meta?session_id={sessionId}` |
| read a sheet (paged) | `GET {apiBase}/api/session/sheet/{name}?session_id={sessionId}` |
| read a time series (windowed) | `GET {apiBase}/api/session/series/{name}?session_id={sessionId}` |
| edit a sheet | `PATCH {apiBase}/api/session/sheet/{name}` with `{ops, sessionId}` |
| **submit a solve** | `POST {apiBase}/api/queue` with `{sessionId, scenario, options}` |
| watch the queue | `GET {apiBase}/api/queue` |
| list finished runs | `GET {apiBase}/api/runs` |
| **read a run's analytics** | `GET {apiBase}/api/runs/{name}/analytics` |
| derived chart series | `GET {apiBase}/api/runs/{name}/derived/{metric}` |
| export a project | `POST {apiBase}/api/export/project` |

See [backend.md](./backend.md) for the full API. A module runs with the app's
privileges — an installed module is trusted local code, exactly like a plugin
entry file.

## 6. Installing, updating, removing

- **Install** — Plugins → External modules → *Add module from folder* (pick the
  directory containing `tabmodule.json`) or *Add module from .zip*. Paths are
  re-based to wherever the manifest sits, so a nested folder inside the archive
  is fine.
- **Update** — add the same `id` again: it replaces the package in place and
  keeps its enabled state. This is the iteration loop while developing.
- **Disable** — uncheck it. The tab disappears; the package stays installed.
- **Remove** — uninstalls the package. Nothing else in the app changes.

Packages live on the **server** — see the next section.

## 7. Where modules are stored (and why it survives a cache clear)

An installed module is **project content, not browser cache**, so the backend
owns it:

```
backend/data/modules/
  <id>/
    tabmodule.json
    index.js
    …
  .state.json          {"<id>": {"enabled": true}}
```

Both the package and its shown/hidden flag live there (gitignored; overridable
with `RAGNAROK_TAB_MODULES_DIR`). That is deliberate. Two separate wipes clear
`localStorage`:

| Wipe | When | What it clears |
|---|---|---|
| build-id reset ([`index.tsx`](../frontend/Ragnarok_default/src/index.tsx)) | **every app update / dev-server restart** | all `pypsa.*`, `ragnarok:*`, `ui:*` keys |
| "Clear cache" button | on demand | the same set |

A module kept in `localStorage` would therefore be uninstalled by the next
update. On the server it survives an update, a "Clear cache", and opening the app
in a different browser. Nothing module-related is written to `localStorage`.

The HTTP surface (also what the UI uses):

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/modules` | list installed modules (manifest, files, enabled) |
| `POST` | `/api/modules/install` | install/update from an uploaded `.zip` |
| `POST` | `/api/modules/install-path` | install/update from a server-side directory |
| `POST` | `/api/modules/{id}/enabled` | show/hide the tab |
| `DELETE` | `/api/modules/{id}` | uninstall |

Guards on install: ids must be alphanumeric and may not collide with a tab of
the app; zip entries with `..`/absolute paths are refused; what
the archive unpacks to is guarded (`RAGNAROK_MAX_MODULE_UNZIPPED_MB`, zip bombs), and its own size
is limited only by Settings > Limits > Uploaded file size; a malformed
module already on disk is logged and skipped rather than breaking startup.

## 8. Managing modules over MCP

The MCP server exposes the same operations, so an agent can scaffold a module in
a directory and register it without touching the UI:

| Tool | Effect |
|---|---|
| `list_tab_modules` | inventory (read-only): id, label, order, enabled, file names |
| `install_tab_module(path)` | install/update from a directory on this machine |
| `set_tab_module_enabled(id, enabled)` | show/hide the tab |
| `remove_tab_module(id)` | uninstall (flagged destructive) |

The three mutating tools respect the autonomy guard
(`RAGNAROK_MCP_AUTONOMY`): under the default `guided` they return a preview and
need `confirm=true` to apply. `list_plugins` remains the separate, unrelated
plugin inventory.

## 9. Adding a function to the app

Its folder and name: [module-map.md](./module-map.md#where-does-a-new-feature-go). For its place in the menu:

1. Write `menu.tsx` in its folder, `src/<group>/<part>/<function>/` or `src/<group>/<function>/`, with `export const menu: FunctionMenu`
   (`id` = `<part>/<function>`, `folder` = the folder below `src`, `label`, `hint`, `icon` via
   `lineIcon`, `order`, its place among the functions of its part, `items`).
2. Run `node scripts/generate-register.mjs`, or start the development server, which does it.
3. A section needs nothing more: `FunctionPage` draws it. Its props are `SectionProps` (`sectionProps.ts`).
4. A whole view draws itself: `view: (app) => <MyView model={app.workingModel.model} />`. Add its id to `KnownWorkspaceTab` in `src/app/types/index.ts`, and to
   `RESERVED_IDS` in `backend/plugins/tab_modules.py`, so that no external module takes it.

`registry.menu.test.ts` fails when a folder has no entry or an entry has no folder. A new part also needs its line in `parts.ts`.

Shared code in `app/` never imports the function: the function registers with it. Functions do not import each other either: on the screen what one offers
to others is in its `offers.ts` ([screen-register.md](./screen-register.md)).

## 10. Limits and roadmap

Today:

- The views of the app receive their data from `App.tsx` (`AppParts`), an external
  module through the backend HTTP API. A typed **ModuleContext** — one object giving
  model access, run submission, results and events to both — is not built.
- External modules render into a plain DOM element. They may use any technique
  that works on a DOM node; no React version is imposed or shared.
- Only TEXT files in a package are handed to the browser host; binary assets are
  stored but not inlined, so fetch them at runtime if you need them.
- There is no module marketplace and no signing. A module runs with the app's
  privileges — add only modules you trust.
