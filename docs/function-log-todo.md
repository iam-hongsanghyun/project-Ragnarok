# Functions that still overwrite values without a log

State of 2026-12-25, read from the code, not run. How the log works: [backend.md](./backend.md), section `app/log/`. On the log already: Forge adjust and query, demand forecast,
driver forecast, EV reshape, EV fleets, demand response.

## How a function writes through the log

1. `store.change(session_id, summary, lambda book: ...)` (`backend/app/log/store.py`) in the route, and in it `book.before(kind, sheet, column, names, mode)` for the values to start from and
   `book.apply(function, kind, sheet, column, {name: amount}, parameters=..., target=..., source=..., mode=..., **store.now())` once per sheet, column and owner.
2. A new operation is registered with `kinds.register(kind, effect, words)` in an `on_log.py` in the function's own folder, which the `hooks.py` of that folder (or `<part>/log/hooks.py`) imports.
   Example: `backend/component/demand/ev/on_log.py`, called by `backend/component/demand/ev/routes_demand.py`.

So nobody has to edit `backend/app/log/`. The column "Uses" names what is described below the table. To remember:

- `function` is the part that owns the rows: `parts.owner_of(book.rows)(sheet, row)`. Rows of several parts give one entry each (`_file` in `backend/tools/forge/on_log.py` shows it).
- The column of a series sheet is `""`; the names are its assets. `apply` refuses an asset that has no column yet: first `book.open_series(sheet, assets)`.
- An effect gets the parameters with `name` and `stamps` (snapshot labels) added for a series. An entry replaces only entries of the same `kind`, sheet and column.
- Several entries of one operation belong together when the later ones have the parameter `with` = number of the first: they are taken out together.
- The answer of a route keeps its keys. A route that returns a whole workbook for the caller to save must return it with all of its `RAGNAROK_Log...` sheets, or saving it deletes the log.
- Each function keeps to its own files, except `<part>/log/hooks.py`: import the `on_log.py` from the function's own `hooks.py` where it has one.

## The functions

"By owner" = the part of each row. "Own kind" names are proposals; they must differ from each other. All of them are registered in the function's `on_log.py`, not in `kinds.py`.

| Function | Route / MCP tool | File that overwrites | Log of | Compounds today | Kind | Uses |
|---|---|---|---|---|---|---|
| Transform a series | `POST /api/session/series/{name}/transform` / `transform_series` | `backend/app/session/sqlite_store.py` `transform_series`, `backend/app/session/timeseries.py` `transform_rows` | by owner of the asset | **Yes**: scale, offset, grow, shift. Set, clip and interpolate lose the original | existing `multiply` (scale) and `set`; own kinds `offset`, `grow_in_window`, `shift`, `clip`, `interpolate`. One kind each, or a shift would replace a clip. Not the existing `add`: it refuses values below zero | blanks for shift without wrap |
| Seasonal line rating | `POST /api/transform/seasonal-rating` / `apply_seasonal_rating` | `backend/file/files/pypsa_io/pypsa_io.py` `seasonal_rating_transform` (route `backend/component/network/line_rating/routes.py`; the caller saves the answer) | network | **Yes** with `compose` (preset): multiplies into the present `lines-s_max_pu` | own `seasonal_rating`: factor by month from `stamps`; parameters: ratings / `s_nom` per line, summer months, compose, static `s_max_pu` where there is no series | `open_series` |
| Capacity of a carrier to a target | `POST /api/transform/scale-carrier-capacity` / `adjust_carrier_capacity` | `backend/tools/forge/carrier_capacity.py` (the caller saves the answer) | by owner of the generator | No, but "proportional" uses the present shares, so "equal" before it changes its result | own `capacity_target` on `p_nom` or `p_nom_max`, own `capacity_extendable` on `p_nom_extendable`. Entries of the other mode (cap, fix) have to be removed by the function | switches |
| Round | no route: the tool and the screen rewrite the sheet / `round_values` | `backend/mcp/tools/model/sheets.py` `round_values`, `frontend/Ragnarok_default/src/tools/forge/logic/transforms.ts` `applyRounding` | by owner | No; digits are lost | own `round`: parameters decimals and op (round, ceil, floor). Needs a new route that both call | snapshots, when it rounds that sheet |
| Capacities chosen by LT | `POST /api/chain/capacities/apply` / `apply_chain_capacities` | `backend/market/structure/stages/chain/capacities.py` `fix`, `backend/market/structure/stages/chain/routes.py` | by owner | No; the original is lost | own `lt_capacity` on the nominal column, own `lt_extendable` on its `_extendable` | switches |
| Renewable profiles | `POST /api/transform/renewable-profiles` / `attach_renewable_profiles` | `backend/tools/data/routes_profiles.py` (the caller merges the answer) | renewables (by owner) | No; the original is lost | own `weather_profile`: the values of the series are the operation | given series |
| Hydro inflow | `POST /api/transform/hydro-inflow` / `attach_hydro_inflow` | `backend/tools/data/routes_profiles.py` (the caller merges the answer) | storage (by owner) | No; the original is lost | own `hydro_inflow`: as above | given series |
| Fill the discount rate | `POST /api/forge/fill-discount-rate` / `fill_discount_rate` | `backend/model/check/repairs.py` `fill_discount_rate`, `backend/model/check/routes.py` | by owner | No; with `overwrite` the original is lost | own `fill_rate`: = amount, as `set`, so that it does not replace a `set` of the Forge | |
| Clean placeholder bounds | `POST /api/forge/clean-placeholder-bounds` / `clean_placeholder_bounds` | `backend/model/check/repairs.py` `clean_placeholder_bounds`, `backend/model/check/routes.py` | by owner | No; the bound is lost | own `blank`: the cell becomes blank | blanks |
| Apply annual budgets | `POST /api/annual-budgets/apply` / `apply_annual_budgets` | `backend/market/policy/limits/annual_budgets/__init__.py` `apply_to_workbook`, `routes.py` beside it | by owner of the unit | No: computed from `RAGNAROK_AnnualBudgets`; the original of the column is lost | own `annual_budget`: = amount per unit; one entry per column | |
| Weightings from the spacing | `POST /api/model/set-weightings-from-spacing` / `set_weightings_from_spacing` | `backend/app/utils/weightings.py` `set_weightings_from_spacing`, `backend/model/time/routes.py` | model | No; the original is lost | own `spacing_weight`: = hours per snapshot, on `objective`, `stores`, `generators` | snapshots |
| Relax maintenance | `POST /api/model/relax-maintenance` / `relax_maintenance` | `backend/run/engine/network/force_lp.py` `relax_maintenance`, `backend/component/generation/outages/routes.py` | by owner | No; which units had it is lost | own `switch_off` on `maintainable` | switches |
| Storage not cyclic, for rolling | `POST /api/model/make-noncyclic` / `make_noncyclic_for_rolling` | `backend/run/engine/rolling.py` `make_noncyclic`, `backend/model/time/routes.py` | by owner | No; which units were cyclic is lost | own `not_cyclic` on the cyclic columns | switches |

## What the log can do besides numbers

Asked for by the functions above and in `backend/app/log/` since 2026-12-25; no session has to change that folder. Calls written before still work as they did.

- **Given series** (renewable profiles, hydro inflow): `book.open_series(sheet, assets)`, then `book.apply(..., given={asset: [value per snapshot]})`. The effect reads `parameters["given"]`, an
  array with NaN for a blank: `lambda v, a, p: p["given"] * a`. The values are in the order of the rows of the sheet, one for each. The project keeps them with the entry.
- **Switches** (carrier capacity, LT capacities, maintenance, not cyclic): `kinds.register(..., switch=True)`; the amount 0 is written as `False`, 1 as `True`. Give it only the rows
  that the function changes. One kind for the nominal and one for its switch, as `switch` holds for the whole kind; the second entry has `with`.
- **Blanks** (placeholder bounds, shift without wrap): `kinds.register(..., blanks=True)`; the effect returns NaN where the cell becomes blank.
- **Snapshots** (weightings): the names of the cells are places, `#1` for the first: `book.names("snapshots")`. Not the labels.

Functions that share a file belong in one session: discount rate and placeholder bounds (`model/check`), weightings and not cyclic (`model/time/routes.py`), renewable profiles and
hydro inflow (`routes_profiles.py`).

## Not on this list

- Functions that change the shape of the model: retarget, clustering, sampling, slicing, merging.
- Functions that rewrite rows of their own and find them again: siting plants, composites, P2X, fuel prices, VOM, chain paths.
- Plugins (`backend/plugins/routes_plugins.py`): they can write anything, and each would have to use the log itself.

What these change under an entry counts as typed: the new value is the original from then on, and the first original can be taken back.
