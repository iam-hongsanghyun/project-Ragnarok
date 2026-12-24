# Ragnarok Modules — Configuration and Authoring Guide

Ragnarok's tabs are split into **core** and **modules**. This document is the
authoritative reference for that split, for managing external
modules, and for writing your own module.

> **Module ≠ plugin.** A **plugin** is a *small* extension — an importer, a
> panel, an analytics card — loaded through the plugin host and configured on
> the Plugins tab ([plugin.md](./plugin.md)). A **module** is *big*: a whole
> tab, which can run the model and analyse results exactly like a native
> Ragnarok tab. Modules may be first-party (shipped in the app) or third-party
> (added by the user from a folder or `.zip`).

## Table of contents

1. [Core vs module](#1-core-vs-module)
2. [Managing modules (Settings → External modules)](#2-managing-modules-settings--external-modules)
3. [Older projects](#3-older-projects)
4. [Writing an external module](#4-writing-an-external-module)
5. [The module context (what a module can do)](#5-the-module-context-what-a-module-can-do)
6. [Installing, updating, removing](#6-installing-updating-removing)
7. [Where modules are stored (and why it survives a cache clear)](#7-where-modules-are-stored-and-why-it-survives-a-cache-clear)
8. [Managing modules over MCP](#8-managing-modules-over-mcp)
9. [Adding a first-party module](#9-adding-a-first-party-module)
10. [Limits and roadmap](#10-limits-and-roadmap)

---

> **Backend half.** A module may also carry server-side code in `backend/<part>/<function>/` (names: [module-map.md](./module-map.md)), plugged into a run through
> declared hooks (constraint contributions, build steps, studies) rather than imports from the core. The hook kinds
> and the guards are in [backend.md §5.14](./backend.md#514-backend-modules-and-the-hook-registry-core-cleanup-step-7).

## 1. Core vs module

**Core** is everything the modelling loop needs: the workbook you edit, the run
you submit, the results you read, and the app chrome. Core tabs are always
present.

| Core tab | Role |
|---|---|
| Welcome | shell / entry point |
| Build | model authoring (map-driven) |
| Model | model authoring (sheet-level) |
| Market & Policy | inputs that change the solve — carbon price, constraints |
| Settings | run configuration, scenarios, solver, preferences |
| Analytics | the native results surface |
| History | run lifecycle — queue, stored runs, comparison |
| Plugins | the plugin manager (a *core* tab; plugins are not modules) |

**Modules** are tools that consume the core through its APIs. The built-in ones are always shown; the core does not depend on them, and the
loop works end to end without them.

| Module tab | id | What it adds |
|---|---|---|
| Data | `Data` | importers for public data sources, country starter packs |
| Forge | `Forge` | model transforms: reduction, capacity targets, retargeting, profiles |
| Physical Risk | `PhysicalRisk` | CLIMADA physical climate risk, adaptation, outage coupling |
| Siting | `Siting` | a renewable potential from a file, shared among the buses and added as plants: for expansion, as existing plants or for the market simulation; for the last two also the best mix of places within a stated total. Its part Screening is a statistical pre-screen of solar / wind sites and of regions on uploaded historical series: correlation, clustering, within- vs between-region structure, complementarity, portfolios; it hands chosen sites over. (Until 2026-12-24 Screening was a module; a project saved with that tab open opens this part of Siting.) |
| P2X | `P2X` | power-to-X use cases (H2, ammonia, methanol, e-fuels): chain builder, RFNBO matching, LCOH / LCOA / LCOM results |
| Control Panel | `ControlPanel` | switches for constraints PyPSA applies when a value is stated (ramp limits, start-up / shut-down ramps, min up / down times, `committable`, `p_min_pu`): a rule selects rows of a component by any column (carrier by default) and its values; switched off, the run solves its own copy with PyPSA's default for those attributes and lists the rule in its notes, while the workbook keeps every value. Rules live in the project (`ragnarok:control-panel:rules`); applied by the module's `submit` hook (`backend/policy/constraints/control_panel/`); MCP `get_control_switches` / `set_control_switches` |
| Day-ahead and real time | - (always on; run option `dayAheadConfig`) | each rolling window is planned on a forecast and then operated with the actual values (`backend/structure/day_ahead/`, `backend/run/engine/day_ahead.py`): a `constraints` hook makes the runner, a `post_solve` hook the `dayAhead` block, and a `guard` of the market studies refuses market simulation next to it. MCP `set_run_settings`, `get_study_result` (`day-ahead`) |
| Network security | - (run options `powerFlowConfig`, `contingencyConfig`, `nonLinearPowerFlowAfterOptimise`) | whether the network carries a dispatch (`backend/network/security/`): two `replace_solve` hooks (power flow, N-1 study), an `after_solve` hook (`acFeasibility`) and a `study` hook (`phaseShifters`) |
| Line expansion | - (run option `iterativeExpansion`) | the solve in rounds, because a line that grows changes its impedance (`backend/network/expansion/`): a `solve_loop` hook |
| Economic retirement | - (run option `retirementConfig`) | existing units become a size between 0 and today's `p_nom` at their yearly fixed cost (`backend/app/retirement/`): a `submit` hook and a `guard` refuse what cannot work, a `build_step` changes the network of the run, a `post_solve` hook makes the `retirement` block. MCP `set_run_settings`, `get_study_result` (`retirement`) |
| Capacity market | - (run option `capacityMarketConfig`) | a requirement on all credited capacity with its price, or a stated payment per credited MW (`backend/market/capacity/`): `submit`, `guard`, `constraints` (after the row of the reliability target, before the reserves), `post_solve` (`capacityMarket` block, read by the company results) and `hint` hooks. MCP `set_run_settings`, `get_study_result` (`capacity-market`) |
| Chain | `Chain` | plans that a rolling run follows: use of a yearly limit by date, or the level of a storage, with a price (sheet `RAGNAROK_ChainPaths`). The tab edits the plans, each plan's method and band, and the module settings (`ragnarok:chain:settings`) with their measured effect. *Make plans* queues an MT run (`options.chainStage`): the run window solved once on coarse steps, whose result becomes plans when applied (`stages.py`: a `submit` hook prepares the run's own copy of the model, a `post_solve` hook stores the plans as `chainPlan`). *Place maintenance* (`maintenance.py`, `backend/app/outages/pasa.py`) writes planned outages to `RAGNAROK_MaintenanceSchedule`, which `build_network` applies in every run, within the limits of `RAGNAROK_MaintenanceRules`. The user composes the chain from cards: stages, their order, each stage's own settings and the method of each link, or takes a template (`templates.py`); `GET /api/chain` gives the kinds, links and templates as data, and `definition.examine` names the card or link of every problem. *Run chain* (`options.chainRun`) first chooses extendable capacities with an LT run (`capacities.py`; a `post_solve` hook stores them as `chainCapacities`), places maintenance that has no dates (both in the run only), then solves MT and then ST on its plans as one queue item: a `submit` hook checks the chain definition (`ragnarok:chain:definition`, `definition.py`) and the solve worker calls `runner.solve`. With the setting `adequacyLoop` = `on`, LT and PASA repeat (`adequacy_loop.py`): PASA measures LOLE on LT's capacities and a `constraints` hook gives the next LT run a firm-capacity row, until `loleTarget` is met. With the setting `outages` = `samples`, units fail (`outages.py`, `backend/app/outages/samples.py`, sheet `RAGNAROK_OutageSamples`) and ST is solved once per outage sample; the sample with cost nearest the mean is stored, with the figures of all of them. *Results of Run chain* (`report.py`) compares the stored MT and ST runs, with the distance to each plan that the `post_solve` hook stores as `chainFollow`; *Run ST again* queues the stored ST run with the MT plans in `options.chainRun.plan`, and `runner.solve` then leaves MT out. A `submit` hook writes the settings into `options.chainSettings`; `guard`, `constraints` and `post_solve` hooks apply the plans (`backend/structure/stages/chain/`). MCP `get_chain_paths`, `set_chain_path`, `delete_chain_path`, `set_chain_settings`, `build_chain_paths`, `get_built_chain_paths`, `apply_chain_paths`, `get_chain_definition`, `set_chain_definition`, `preview_chain`, `submit_chain`, `list_chain_runs`, `get_chain_run`, `rerun_chain_st`, `apply_chain_capacities`, `get_maintenance_plan`, `place_maintenance`, `set_maintenance_schedule` |
| Actor market | `MarketSim` | a first tab (settings, check of the inputs, runs that stop and continue, one or several policy sets to compare, results of the whole run, runs side by side), a tab *Policies*, and a tab for each stage that is not off (when it decides, its rules, its results). Market simulation in which companies decide by year, month and day, where each of LT, PASA, MT and ST is off, optimised for least cost or simulated, with its own interval, look-ahead and time step, and LT goes first for all years or in a loop with the others: the rules of the market and what each company decides by (cards *Market rules* and *Company rules*, which edit the `RAGNAROK_Sim*` sheets), policy sets (card *Policies*: make, copy, switch, choose target and region, leave single projects and plants out, and see what holds for each), the price expected without a daily market, prices, decisions with reasons, statements, and the offers of a day as a game (`backend/market/`, `backend/policy/support/`, `backend/structure/stages/`). A part of the market adds its card with one line in `structure/stages/market_clock/cards.ts`: `tabs` says where it belongs (a card about policies: `['policies']`), and a result card also names the `stages` whose results it shows |
| Post-analysis | `PostAnalysis` | tools that read a finished run without re-solving |
| Training | `Training` | the guided course / interactive walkthroughs |

Each first-party module declares a manifest at
`frontend/Ragnarok_default/src/<part>/<function>/manifest.tsx`; the registry that
aggregates them is `src/app/shell/tabs/registry.ts`. The manifest's `area` says which menu of
the top bar holds the tab.

## 2. Managing modules (Settings → External modules)

Built-in modules are always in the menu bar; there is nothing to switch.

**Settings → External modules** (the *App* group in the section rail) manages
the modules you add: *Add module from folder* / *Add module from .zip*, a
checkbox per module that shows or hides its tab, and **Remove**. If something
navigates to the tab of an external module that is off or removed, the shell
goes to Welcome.

External module packages are not stored in the browser: they live on the
server, with their own enabled flag; see §7.

## 3. Older projects

Until 2026-12-24 built-in modules could be switched off. Projects, saved
settings and workbooks from before may still hold `enabledModules` and
`seenModules`; both are ignored, and every built-in module is shown. A project
saved with the tab `P2X` or `Screening` open opens Composites or the Screening
part of Siting.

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
  "description": "A sentence shown in Settings → External modules.",
  "area": "results",
  "order": 130,
  "entry": "index.js"
}
```

| Field | Required | Notes |
|---|---|---|
| `id` | yes | alphanumeric (dashes/underscores allowed); must not collide with a core tab or a built-in module id |
| `label` | no | tab name; defaults to `id` |
| `hint` | no | the line under the name in the menu |
| `area` | no | the menu of the top bar that holds the tab: `model`, `setup`, `results` or `risk`; anything else goes under **More** |
| `description` | no | shown in the module manager |
| `order` | no | position in the menu; core sits at 10–110, built-in modules interleave, external defaults to 200 (after everything) |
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

- **Install** — Settings → External modules → *Add module from folder* (pick the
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

Guards on install: ids must be alphanumeric and may not collide with a core tab
or built-in module; zip entries with `..`/absolute paths are refused; what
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

## 9. Adding a first-party module

To ship a module in the app itself (its folder and name: [module-map.md](./module-map.md#where-does-a-new-feature-go)):

1. Create `src/<part>/<function>/manifest.tsx` exporting a `TabModuleDefinition`
   (`id`, `label`, `hint`, `icon` via `lineIcon`, `area`, `order`).
2. Register it in the `TAB_MODULES` array in `src/app/shell/tabs/registry.ts`.
3. Add the id to `TabModuleId` in `src/app/shell/tabs/types.ts`.
4. Render the tab in `App.tsx` on `tab === '<id>'`.

`src/app/shell/tabs/registry.test.ts` pins the core/module split — add the id there
too, which is what stops a tab silently changing sides.

## 10. Limits and roadmap

Today:

- Module tabs still receive their data through `App.tsx` props (first-party) or
  the backend HTTP API (external). A typed **ModuleContext** — one object giving
  model access, run submission, results and events to both kinds — is the next
  step, after which a first-party module folder owns its own state.
- External modules render into a plain DOM element. They may use any technique
  that works on a DOM node; no React version is imposed or shared.
- Only TEXT files in a package are handed to the browser host; binary assets are
  stored but not inlined, so fetch them at runtime if you need them.
- There is no module marketplace and no signing. A module runs with the app's
  privileges — add only modules you trust.
