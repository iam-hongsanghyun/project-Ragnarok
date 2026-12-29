# Changelog

All notable changes to Ragnarok will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-29

Initial public release of Ragnarok.

### Added

- **PyPSA 1.4.0 Optimization Engine (HiGHS default)**:
  - Single-period economic dispatch and capacity expansion across generators, storage units, stores, lines, and links.
  - Multi-investment pathway planning, rolling-horizon optimization, two-stage stochastic optimization (with CVaR risk aversion via API/MCP), and security-constrained optimization (SCLOPF) with branch-outage contingencies.
  - Scheduled maintenance (PyPSA 1.3+), phase-shifting transformers, iterative transmission expansion (API/MCP), piecewise-linear cost and efficiency curves, Force-LP override, unit commitment, and selectable linopy solvers (`options.solverName`).
  - Temporal clustering (`tsam`: resample, downsample, segment) and spatial clustering (k-means, modularity, HAC).
- **Single-File SQLite Persistence (`project.db` v2 & `<run>.db`)**:
  - Format v2 `project.db` storing PyPSA component/time-series sheets, `RAGNAROK_*` module/app configuration sheets, and `_app_state` settings in one portable file.
  - Automatic server-side retention of solved runs in per-run SQLite archives (`<run>.db`) for instant reload via History without re-solving.
  - ExcelJS workbook round-trip (`Open`, `Save`, `Save As`, `Export Project`, `Import Project`, `Export Result`) and PyPSA-native CSV folder, netCDF, HDF5, Excel, and MATPOWER import/export.
  - W1 Guided Model Wizard and bundled starter/example projects.
- **Flow Graphical Scenario Tree (Experimental)**:
  - Layered graphical process groups, scenario tree authoring, yearly feedback loops, obstacle-avoiding SVG connectors, `.flow.json` import/export, and 6 MCP tools.
  - Gated behind the central Experimental registry (`backend/data/config/experimental.json`) and `showExperimental` project setting.
- **Market, Finance, Demand & Policy Modules**:
  - LT–PASA–MT–ST optimisation chain with multi-year handover, reliability targets, and period budgets.
  - Market simulation (`market_clock` / `market_ledger`) with company/owner dimension, contracts, price outlook, and financial metrics.
  - Flexible demand framework (temporal/spatial shifting, demand reduction, reserve participation, and procurement value), EV fleets, Power-to-X / RFNBO chains, and `pint`-typed hydro cascade builder.
  - Carbon price schedules, yearly budgets, pollutant accounting/abatement (SOx, NOx, dust), custom constraint DSL, and grouped control-panel switches.
- **Bifrost MCP Server (`backend/mcp/`)**:
  - 374 tools covering 367 `/api` operations with zero uncovered routes.
  - Default `unified` single-tool `call` gateway mode keeps AI client context compact while supporting full read/write, dry-run previews, batch pipelines, and dynamic runtime exposure switching (`notifications/tools/list_changed`).
  - Optional `both` and `full` startup modes over stdio or HTTP (`:8765/mcp`, started automatically by `serve.*`).
- **Extensibility & Pluggable Architecture**:
  - Shared frontend JS and backend Python plugin hook contract (`transform` / `contribute` / `analyze` / `options`) plus external tab modules.
  - Pluggable backend protocol (`backend/run/engine/engines/`) with PyPSA as the reference adapter.
  - Optional private Mago extension gate (default OFF; Ragnarok runs completely on PyPSA + HiGHS alone).
- **CI, E2E & Invariant Verification**:
  - Frontend built on React 19, TypeScript 5.8, Vite 6, and Jest 29 (migrated from CRA/TS 4.9 and `xlsx` to `exceljs`).
  - Repo-level `ruff.toml` with zero lint errors across `backend/` and `scripts/`.
  - Expanded GitHub Actions CI covering backend unit/integration tests, Ruff lint, Playwright UI E2E suite, edge-combination tests, and mathematical conservation invariant tests.

### Fixed

- Fixed SCLOPF `branchCount` reporting to reflect the selected `branchOutages` subset and prevented `include_objective_constant` from leaking into HiGHS solver options.
- Synchronized `make_examples.py` carrier `renewable` tags with bundled example databases.

### Security

- Added opt-in Bearer/header/cookie authentication (`RAGNAROK_AUTH_TOKEN`), loopback-default CORS (`RAGNAROK_CORS_ORIGINS`), and remote plugin/module install guard (`RAGNAROK_ALLOW_PLUGIN_INSTALL`) in `backend/app/security.py`.
- Removed tracked installer artifacts and kept secrets isolated from `project.db` and git.

[0.1.0]: https://github.com/iam-hongsanghyun/project-Ragnarok/releases/tag/v0.1.0
