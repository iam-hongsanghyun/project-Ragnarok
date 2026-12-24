# Functions that still overwrite values without a log

State of 2026-12-25, read from the code, not run. How the log works: [backend.md](./backend.md), section `app/log/`. On the log already: Forge adjust and query, demand forecast,
driver forecast, EV reshape, EV fleets, demand response.

## How a function writes through the log

1. `store.change(session_id, summary, lambda book: ...)` (`backend/app/log/store.py`) in the route, and in it `book.before(kind, sheet, column, names, mode)` for the values to start from and
   `book.apply(function, kind, sheet, column, {name: amount}, parameters=..., target=..., source=..., mode=..., **store.now())` once per sheet, column and owner.
2. A new operation is registered with `kinds.register(kind, effect, words)` in an `on_log.py` in the function's own folder, which the `hooks.py` of that folder (or `<part>/log/hooks.py`) imports.
   Example: `backend/demand/ev/on_log.py`, called by `backend/demand/ev/routes_demand.py`.

So nobody has to edit `backend/app/log/` for a function without a letter in the column "Needs". To remember:

- `function` is the part that owns the rows: `parts.owner_of(book.rows)(sheet, row)`. Rows of several parts give one entry each (`_file` in `backend/tools/forge/on_log.py` shows it).
- The column of a series sheet is `""`; the names are its assets. `apply` refuses an asset that has no column yet: first `book.put(sheet, rows)` with the column blank.
- An effect gets the parameters with `name` and `stamps` (snapshot labels) added for a series. An entry replaces only entries of the same `kind`, sheet and column.
- Several entries of one operation belong together when the later ones have the parameter `with` = number of the first: they are taken out together.
- The answer of a route keeps its keys. A route that returns a whole workbook for the caller to save must return it with the five `RAGNAROK_Log...` sheets, or saving it deletes the log.
- Each function keeps to its own files, except `<part>/log/hooks.py`: import the `on_log.py` from the function's own `hooks.py` where it has one.

## The functions

"By owner" = the part of each row. "Own kind" names are proposals; they must differ from each other. All of them are registered in the function's `on_log.py`, not in `kinds.py`.

| Function | Route / MCP tool | File that overwrites | Log of | Compounds today | Kind | Needs |
|---|---|---|---|---|---|---|
| Transform a series | `POST /api/session/series/{name}/transform` / `transform_series` | `backend/app/session/sqlite_store.py` `transform_series`, `backend/app/session/timeseries.py` `transform_rows` | by owner of the asset | **Yes**: scale, offset, grow, shift. Set, clip and interpolate lose the original | existing `multiply` (scale) and `set`; own kinds `offset`, `grow_in_window`, `shift`, `clip`, `interpolate`. One kind each, or a shift would replace a clip. Not the existing `add`: it refuses values below zero | C for shift without wrap; the others nothing |
| Seasonal line rating | `POST /api/transform/seasonal-rating` / `apply_seasonal_rating` | `backend/model/files/pypsa_io/pypsa_io.py` `seasonal_rating_transform` (route `backend/network/line_rating/routes.py`; the caller saves the answer) | network | **Yes** with `compose` (preset): multiplies into the present `lines-s_max_pu` | own `seasonal_rating`: factor by month from `stamps`; parameters: ratings / `s_nom` per line, summer months, compose, static `s_max_pu` where there is no series | nothing |
| Capacity of a carrier to a target | `POST /api/transform/scale-carrier-capacity` / `adjust_carrier_capacity` | `backend/tools/forge/carrier_capacity.py` (the caller saves the answer) | by owner of the generator | No, but "proportional" uses the present shares, so "equal" before it changes its result | own `capacity_target` on `p_nom` or `p_nom_max`, and on `p_nom_extendable`. Entries of the other mode (cap, fix) have to be removed by the function | B |
| Round | no route: the tool and the screen rewrite the sheet / `round_values` | `backend/mcp/tools/model/sheets.py` `round_values`, `frontend/Ragnarok_default/src/tools/forge/logic/transforms.ts` `applyRounding` | by owner | No; digits are lost | own `round`: parameters decimals and op (round, ceil, floor). Needs a new route that both call | nothing (D when it rounds `snapshots`) |
| Capacities chosen by LT | `POST /api/chain/capacities/apply` / `apply_chain_capacities` | `backend/structure/stages/chain/capacities.py` `fix`, `backend/structure/stages/chain/routes.py` | by owner | No; the original is lost | own `lt_capacity` on the nominal column and its `_extendable` | B |
| Renewable profiles | `POST /api/transform/renewable-profiles` / `attach_renewable_profiles` | `backend/tools/data/routes_profiles.py` (the caller merges the answer) | renewables (by owner) | No; the original is lost | own `weather_profile`: the values of the series are the operation | A |
| Hydro inflow | `POST /api/transform/hydro-inflow` / `attach_hydro_inflow` | `backend/tools/data/routes_profiles.py` (the caller merges the answer) | storage (by owner) | No; the original is lost | own `hydro_inflow`: as above | A |
| Fill the discount rate | `POST /api/forge/fill-discount-rate` / `fill_discount_rate` | `backend/model/check/repairs.py` `fill_discount_rate`, `backend/model/check/routes.py` | by owner | No; with `overwrite` the original is lost | own `fill_rate`: = amount, as `set`, so that it does not replace a `set` of the Forge | nothing |
| Clean placeholder bounds | `POST /api/forge/clean-placeholder-bounds` / `clean_placeholder_bounds` | `backend/model/check/repairs.py` `clean_placeholder_bounds`, `backend/model/check/routes.py` | by owner | No; the bound is lost | own `blank`: the cell becomes blank | C |
| Apply annual budgets | `POST /api/annual-budgets/apply` / `apply_annual_budgets` | `backend/policy/limits/annual_budgets/__init__.py` `apply_to_workbook`, `routes.py` beside it | by owner of the unit | No: computed from `RAGNAROK_AnnualBudgets`; the original of the column is lost | own `annual_budget`: = amount per unit; one entry per column | nothing |
| Weightings from the spacing | `POST /api/model/set-weightings-from-spacing` / `set_weightings_from_spacing` | `backend/app/utils/weightings.py` `set_weightings_from_spacing`, `backend/model/time/routes.py` | model | No; the original is lost | own `spacing_weight`: = hours per snapshot, on `objective`, `stores`, `generators` | D |
| Relax maintenance | `POST /api/model/relax-maintenance` / `relax_maintenance` | `backend/run/engine/network/force_lp.py` `relax_maintenance`, `backend/generation/outages/routes.py` | by owner | No; which units had it is lost | own `switch_off` on `maintainable` | B |
| Storage not cyclic, for rolling | `POST /api/model/make-noncyclic` / `make_noncyclic_for_rolling` | `backend/run/engine/rolling.py` `make_noncyclic`, `backend/model/time/routes.py` | by owner | No; which units were cyclic is lost | own `not_cyclic` on the cyclic columns | B |

## Changes needed in `backend/app/log/` itself

To be made once, by one session, before the functions that need them.

- **A. An entry with given series.** An amount is one number per cell, so a series that comes from outside has no place. `book.py`: `apply` takes the values per asset and the project keeps them, one
  column per entry and asset beside the originals; the effect gets them. As `parameters` they would work in `project.db`, but a year of hours does not fit into one cell of an exported workbook.
- **B. True and false.** `Book._played` returns numbers, so a switch would be written as 0 or 1 instead of `False` or `True` (the originals come back as they were). `kinds.py`: a kind says that it writes switches;
  `book.py`: `_played` writes them as such.
- **C. A blank as the result.** `Book._played` keeps the value of before where the effect gives no number, so an effect cannot blank a cell. `kinds.py`: a kind says that it may blank; `book.py`: `_played` then does.
- **D. Cells of `snapshots`.** `Book.names` calls them by their label. A forecast changes the labels, so an entry on `snapshots` would be dropped with its originals, and a trend forecast crops the sheet without
  its originals. `book.py`: name them by place, and let `crop` and `insert` take them along.

Functions that share a file belong in one session: discount rate and placeholder bounds (`model/check`), weightings and not cyclic (`model/time/routes.py`), renewable profiles and
hydro inflow (`routes_profiles.py`). A, B and C all change `Book._played`, so they do not go in parallel.

## Not on this list

- Functions that change the shape of the model: retarget, clustering, sampling, slicing, merging.
- Functions that rewrite rows of their own and find them again: siting plants, composites, P2X, fuel prices, VOM, chain paths.
- Plugins (`backend/plugins/routes_plugins.py`): they can write anything, and each would have to use the log itself.

What these change under an entry counts as typed: the new value is the original from then on, and the first original can be taken back.
