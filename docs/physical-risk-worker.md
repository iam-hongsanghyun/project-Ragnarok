# Physical-risk CLIMADA worker

The Physical Risk tab's run kinds (physical, uncertainty, cost-benefit,
supply-chain, calibration, forecast) are computed by [CLIMADA](https://climada.ethz.ch/)
in its worker environment, and only there. A run CLIMADA cannot do ends with
status `error` and the reason, without numbers.
The worker package lives at `backend/physical_risk_worker/`, vendored from the
standalone `climaterisk` project (both projects are GPL-3.0, so vendoring is
license-clean); only the package name changed (`climaterisk_worker` →
`physical_risk_worker`).

## Why a separate conda env (dependency isolation, not licensing)

CLIMADA needs the conda-forge geospatial stack (GDAL / PROJ / rasterio /
geopandas) on **Python 3.11 with older numpy/pandas pins**. Ragnarok's backend
runs in `.venv-pypsa` (**Python 3.13, numpy 2.4, pandas 3.0**). The two
dependency sets cannot share an interpreter, and the geo stack is not
pip-installable — so the worker is a **project-local conda prefix env**
(`./.climada-env`, never a global/named env) invoked as a subprocess. The only
coupling is a JSON file contract per run:

```
backend (venv, camelCase API)                worker (conda, snake_case contract)
  build request  ── request.json ──▶  python -m physical_risk_worker.run_job <dir>
  parse result   ◀── result.json ──          runs CLIMADA, writes result
```

The backend **never imports climada** (and the worker never imports the backend).
The translation between our camelCase entities and the worker's snake_case
contract (climaterisk `engines/base.py` shapes) lives in
`backend/results/analysis/climate_risk/worker.py`.

## Build the env

Needs conda or mamba (miniforge recommended). Downloads ~2 GB on first build.
One installer per platform, all building the same prefix env:

```bash
# macOS / Linux (terminal)
scripts/setup_climada_worker.sh
# macOS (double-click in Finder)
scripts/setup_climada_worker.command
# equivalent to:
#   conda env create -f backend/physical_risk_worker/env_climada.yml --prefix ./.climada-env
#   ./.climada-env/bin/python -c "import climada; print('ok')"
```

```bat
:: Windows — double-click (bootstraps the .ps1 with ExecutionPolicy Bypass)
scripts\setup_climada_worker.bat
:: or directly from PowerShell:
powershell -ExecutionPolicy Bypass -File scripts\setup_climada_worker.ps1
```

On Windows the interpreter lives at `.climada-env\python.exe` (conda's prefix
layout has no `bin/`); `worker_python()` resolves both layouts, POSIX first.
All installers honour `RAGNAROK_CLIMADA_WORKER_ENV` to build somewhere else.

The env is looked for at every run, so runs work as soon as it exists. A
changed environment variable needs a backend restart.

## What a run returns

Every run kind goes through `backend/results/analysis/climate_risk/engine.py::run_kind`:

| situation | run `status` | `error` / `detail` |
|---|---|---|
| env exists, the worker finishes | `done` | `detail`: the worker's own note |
| no env | `error` | CLIMADA is not installed, and how to install it |
| `RAGNAROK_CLIMADA_WORKER=0` | `error` | CLIMADA runs are turned off on this server |
| the worker fails (start error, timeout, error status, a number missing from the result) | `error` | the worker's reason |
| forecast, ECMWF has published no track files for its latest run | `error` | no forecast available now |
| forecast, files published but no active storm | `done`, 0 tracks | `detail`: no active storm |
| physical, only some perils fail | `done` | the failed peril has `aaiAgg: null` and `detail: "failed: <reason>"` |
| physical, every peril fails | `error` | the reason of each peril |

A run with status `error` has `result: null`. The readers say what is missing
and never count it as zero: finance names the perils not modelled
(`perilsNotModelled`) and the assets that were not in the run, the report has
`errors` (reason per kind) and `financeDetail`, the outage uplift puts both in
its note, and the MCP `physical_risk_*` tools return the same status and reason.

Runs saved before 2026-12-17 may hold numbers from a removed stand-in engine
(their `detail` begins with "Deterministic stub result"; the oldest physical
ones have no note and are recognised by their return periods). They load with
status `error` and a line asking to run again. The saved files are not changed.

## Supply chain: the indirect loss

`backend/physical_risk_worker/supplychain.py` carries the expected yearly tropical-cyclone loss of the assets once
through a Multi-Regional Input-Output table:

```
dy[r, s] = expected yearly direct loss of the assets in country r and sector s   [currency / year]
dx       = L dy ,  L = inverse(I - A)                                            [currency / year]
indirect = dx - dy                                                               [currency / year]
```

`A` holds the input from sector i per unit of output of sector j, `L` the output of sector i per unit of final demand
of sector j (both without unit). For damage in one sector j the ratio indirect / direct is the column sum of `L` minus 1.

- **Assumption, not a finding:** one unit of physical damage is taken as one unit of lost final demand of the asset's own
  sector in its own country. The result states it (`assumption`).
- **Per year, in the portfolio's currency** (`unit`). `L` is money per money, so the table's own unit (million USD in
  WIOD16 and OECD23, million EUR in EXIOBASE3) cancels and no exchange rate is needed. Assets in different currencies
  are refused.
- **One solve.** The model is linear, so the yearly average gives the same result as every event weighted by its
  frequency. The setting `limitRiskEvents` is gone; a project that still holds it opens normally.
- **Several countries:** each country uses its own hazard set; yearly averages add up.
- **Sectors:** `supplychain_sectors.json` maps every portfolio sector to the sector names of `WIOD16`, `OECD23` and
  `EXIOBASE3`. Where a table has several sectors for one, the loss is split by their output in that country. Other table
  types are refused.
- **No silent guess:** a country that is not separate in the table uses its rest-of-world region and is named in `detail`.
  An asset without a country (at sea), without a mapped sector or in a sector without output is left out of the
  propagation and named; `directPropagated` is the part that was placed and `amplification` refers to it.

## Environment variables

| var | default | meaning |
|---|---|---|
| `RAGNAROK_CLIMADA_WORKER` | `auto` | `auto` (or `1`/`true`/`on`) = run on the worker; `0`/`false`/`off` = every run is refused with that reason |
| `RAGNAROK_CLIMADA_WORKER_ENV` | `<repo>/.climada-env` | conda prefix env dir holding `bin/python` |
| `RAGNAROK_CLIMADA_TIMEOUT` | `900` | wall-clock cap (seconds) per worker run; a run over it is stopped and ends with status `error` |
| `CLIMATERISK_HAZARD_DB` | `<repo>/data/hazard_db` | local hazard-catalog dir (passed through to the worker) |
| `CLIMATERISK_DEM_PATH` | unset | optional Copernicus DEM GeoTIFF for TC storm-surge (inherited by the worker) |
| `CLIMATERISK_EMDAT_PATH` | unset | optional EM-DAT loss CSV for impact-function calibration (inherited by the worker) |

The `CLIMATERISK_*` names are kept as-is because the vendored worker reads them;
renaming them would fork the vendored code.

## Seed hazard data (optional but recommended)

Without a local catalog the worker fetches hazards from the CLIMADA Data API on
every run (slow, network-bound). `scripts/physical_risk_build_hazard.py` (run in
the **worker** env) caches hazards into the local catalog at
`$CLIMATERISK_HAZARD_DB` (default `<repo>/data/hazard_db`, git-ignored):

```bash
# cache a Data-API hazard for offline / reproducible runs
./.climada-env/bin/python scripts/physical_risk_build_hazard.py cache \
    --data-type tropical_cyclone --peril tropical_cyclone \
    --scenario rcp45 --region KOR --year 2040 \
    --props '{"country_iso3alpha":"KOR","climate_scenario":"rcp45","ref_year":"2040","event_type":"synthetic","model_name":"random_walk","spatial_coverage":"country"}'

# ingest WRI Aqueduct flood layers around your assets (river_flood / coastal_flood)
./.climada-env/bin/python scripts/physical_risk_build_hazard.py ingest \
    --source aqueduct --peril river_flood --scenario rcp45 --year 2050 --point 37.5,127.0

# list what the catalog holds
./.climada-env/bin/python scripts/physical_risk_build_hazard.py list
```

The worker resolves hazards catalog-first and falls back to the live Data API.

## Testing without conda

`backend/tests/results/analysis/test_physical_risk_worker.py` exercises the full subprocess seam
with a fake worker (a shim `bin/python` that reads `request.json` and writes a
fixed `result.json`) — request field translation, result parsing, and the error
a timeout, a failure or a missing env ends with. It runs in `.venv-pypsa`, no
conda needed. The real CLIMADA regression lives upstream in the climaterisk
project and is not vendored.
