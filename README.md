# Ragnarok

**Local React + FastAPI GUI for building, solving, and analysing [PyPSA 1.4.0](https://pypsa.org) power-system models — with single-file SQLite projects, market & financial simulation, and an MCP server for AI agents.**

[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](./LICENSE)
[![PyPSA 1.4.0](https://img.shields.io/badge/PyPSA-1.4.0-2ea44f.svg)](https://docs.pypsa.org/)
[![CI](https://github.com/iam-hongsanghyun/project-Ragnarok/actions/workflows/ci.yml/badge.svg)](https://github.com/iam-hongsanghyun/project-Ragnarok/actions/workflows/ci.yml)

---

## Why Ragnarok?

- **Local PyPSA 1.4.0 GUI + HiGHS**: Edit buses, generators, storage, links, lines, piecewise curves, and constraints in a browser UI backed by a schema read directly from your installed PyPSA package — no cloud lock-in, HiGHS built in, other linopy solvers selectable.
- **Single SQLite `project.db` round-trip**: Inputs, `RAGNAROK_*` module sheets, and every app setting persist in one portable `project.db` (format v2), while every solved run is archived in `<run>.db` for instant reload without re-solving. Excel, CSV folder, netCDF, HDF5, and MATPOWER import/export included.
- **Project finance, market simulation & Flow**: Go beyond single-shot LP with multi-investment pathways, rolling horizon, two-stage stochastic, SCLOPF, scheduled maintenance, LT–PASA–MT–ST chains, company-level financials, flexible demand, and the graphical **Flow** scenario tree (`Experimental`).
- **Bifrost MCP unified `call` gateway**: Ships with a 381-tool MCP server (`backend/mcp/`) running in compact `unified` mode by default — a single read/write `call` tool with runtime tool exposure switching — so Claude, Codex, Gemini, Goose, LibreChat, or local models can drive Ragnarok directly over stdio or HTTP.

---

## UI Preview

Screenshot and demo recording slots live in [`docs/assets/`](./docs/assets/README.md) (no broken embeds until assets are captured).

| Slot | Planned View | Target Spec |
|---|---|---|
| `hero-overview.png` | Network map, component editor, and top menu bar with a bundled example | `1600 × 900` PNG |
| `analytics-dashboard.png` | Solved dispatch stack, KPI cards, emissions, and period selector | `1600 × 900` PNG |
| `flow-scenario-tree.png` | **Flow** graphical scenario tree (`Experimental`) and node inspector | `1600 × 900` PNG |
| `market-sim.png` | Market simulation and company financial results | `1600 × 900` PNG |
| `quick-demo.gif` | Load example → solve → inspect results walkthrough | `1280 × 720` GIF |

See [`docs/assets/README.md`](./docs/assets/README.md) for capture guidelines and how to enable embeds once images are committed.

---

## 30-Second Quick Start

Requires **Python 3.11+**. No Node.js is needed for `serve.*` — the production web build is committed at [`./build`](./build/).

### macOS / Linux

```bash
git clone https://github.com/iam-hongsanghyun/project-Ragnarok.git
cd project-Ragnarok
./serve.command local
```

### Windows (PowerShell / cmd)

```powershell
git clone https://github.com/iam-hongsanghyun/project-Ragnarok.git
cd project-Ragnarok
.\serve.bat local
```

Open **`http://127.0.0.1:8000`** once the launcher prints that it is ready.

| Mode | macOS / Linux | Windows | Binds | Frontend | Use it for |
|---|---|---|---|---|---|
| **local** | `./serve.command local` | `serve.bat local` | `127.0.0.1:8000` | committed `./build` | single-machine use |
| **server** (default) | `./serve.command` | `serve.bat` | `0.0.0.0:8000` | committed `./build` | sharing on a trusted LAN |
| **dev** | `./run.command` | `run.bat` | `127.0.0.1` | live-reload dev server (`:3000`) | development (requires Node.js) |

> **Security note:** Server mode has **no authentication enabled by default**. On shared networks, set `RAGNAROK_AUTH_TOKEN` (Bearer/header/cookie auth) and keep `RAGNAROK_ALLOW_PLUGIN_INSTALL` loopback-only (default). Never expose Ragnarok directly to the public internet; use a VPN overlay (e.g. Tailscale) or authenticated tunnel. Port override: `RAGNAROK_PORT`.

> **Optional Mago extension (default OFF):** Ragnarok runs completely on open-source **PyPSA 1.4.0 + HiGHS** alone. Integration with the private Mago extension is **OFF by default**, optional, and never required. When disabled or not installed, Ragnarok boots and solves normally while Mago-specific controls appear grayed out with safe disabled responses.

---

## Documentation

Full index: **[docs/README.md](./docs/README.md)**

### Core Manual

| Document | Read it for |
|---|---|
| [docs/user-manual.md](./docs/user-manual.md) | Using the app: install, launch, every view and feature, import/export |
| [docs/architecture.md](./docs/architecture.md) | Tech stack, repo layout, topology, data flow, design |
| [docs/backend.md](./docs/backend.md) | HTTP API, solve pipeline, network build, results, modes, constraints, piecewise curves |
| [docs/frontend.md](./docs/frontend.md) | React/TS app shell, views, features, plugin host, date handling |
| [docs/plugin.md](./docs/plugin.md) | Building frontend JS or backend Python plugins (manifest, hooks, examples) |
| [docs/module.md](./docs/module.md) | Menu bar structure, external modules, authoring a tab module |

### Reference & Specifications

| Document | Read it for |
|---|---|
| [docs/project-file.md](./docs/project-file.md) | SQLite `project.db` (v2) and `<run>.db` file format and scripting guide |
| [docs/bifrost-agent.md](./docs/bifrost-agent.md) | Bifrost MCP server (389 tools, default `unified` `call` mode, client setup) |
| [docs/mcp-coverage.md](./docs/mcp-coverage.md) | MCP tool reach audit mapped to screens, `/api` routes, and exclusions |
| [docs/ALGORITHM.md](./docs/ALGORITHM.md) | Mathematical equations behind Ragnarok features and assumptions |
| [docs/SUPPORT_MATRIX.md](./docs/SUPPORT_MATRIX.md) | Generated PyPSA feature/attribute support matrix |
| [docs/module-map.md](./docs/module-map.md) | File placement rules (enforced by tests) |
| [docs/structure-map.md](./docs/structure-map.md) | Feature-order folder layout across the repository |
| [docs/hook-tree.md](./docs/hook-tree.md) | Cross-unit import table and guards |
| [docs/screen-register.md](./docs/screen-register.md) | How the functions of the screen connect |
| [docs/reference-model.md](./docs/reference-model.md) | Reference model for regression and bug tests |
| [docs/assets/README.md](./docs/assets/README.md) | Screenshot/GIF slots and capture guidelines |

### Domain, Status & Roadmap

| Document | Read it for |
|---|---|
| [docs/optimisation-chain.md](./docs/optimisation-chain.md) | LT–PASA–MT–ST optimisation chain design |
| [docs/market-simulation-concept.md](./docs/market-simulation-concept.md) | Power market simulation concept |
| [docs/market-exchange.md](./docs/market-exchange.md) | Exchange table definitions between Ragnarok and market actors |
| [docs/flexible-demand.md](./docs/flexible-demand.md) | Common format for temporal/spatial flexible demand |
| [docs/physical-risk-worker.md](./docs/physical-risk-worker.md) | Physical-risk CLIMADA worker design |
| [docs/pypsa-earth-integration.md](./docs/pypsa-earth-integration.md) | PyPSA-Earth integration feasibility |
| [docs/mago-power-pack.md](./docs/mago-power-pack.md) | Historical note on the superseded embedded Mago pack |
| [docs/plexos-gap.md](./docs/plexos-gap.md) | Feature gap tracking against PLEXOS |
| [docs/chain-d-upgrade-plan.md](./docs/chain-d-upgrade-plan.md) | Multi-year (stage `d`) upgrade plan |
| [docs/STATUS.md](./docs/STATUS.md) | Current work status and recent merges |
| [docs/TODO.md](./docs/TODO.md) | Living task log and roadmap |
| [docs/plan-experimental.md](./docs/plan-experimental.md) | Experimental function registry and gating plan |
| [docs/plan-flow.md](./docs/plan-flow.md) | **Flow** graphical scenario tree design plan |
| [docs/plan-confirm.md](./docs/plan-confirm.md) | Pre-run project confirmation plan |
| [docs/function-log-todo.md](./docs/function-log-todo.md) | Functions pending change-log integration |

Runtime-generated references (served live by the backend, not duplicated in Markdown):

- `GET /api/run-options` (MCP `describe_run_options`) — every run-option key, type, default, unit, and reader.
- `GET /api/config` — component schema (derived from the installed PyPSA version), standard line/transformer types, and capabilities.

Authoritative PyPSA references: [Components](https://docs.pypsa.org/latest/user-guide/components/) · [Import & Export](https://docs.pypsa.org/latest/user-guide/import-export/) · [Optimization Overview](https://docs.pypsa.org/v1.0.2/user-guide/optimization/overview/) · [Multi-Investment / Pathway](https://docs.pypsa.org/latest/examples/multi-investment-optimisation/) · [Stochastic Optimization](https://docs.pypsa.org/latest/user-guide/optimization/stochastic/).

---

## AI Assistant (Bifrost MCP)

Ragnarok ships an MCP server ([`backend/mcp/`](./backend/mcp/)) exposing **389 tools** to any MCP-capable client (Claude Code/Desktop, Codex CLI, Gemini CLI, Goose, LibreChat, or local models via LM Studio).

By default, Bifrost runs in **`unified` mode**: a single unrestricted read/write `call` tool that keeps client context compact while supporting dry-run previews, batch pipelines, and dynamic runtime tool exposure switching (`capabilities.tools.listChanged`). Switch startup mode with `RAGNAROK_MCP_MODE` (`unified` | `both` | `full`) or CLI flags (`--unified`, `--both`, `--full`).

- **HTTP (automatic with `serve.*`)**: `http://<host>:8765/mcp` (disable with `RAGNAROK_MCP=off`, move with `RAGNAROK_MCP_PORT`). Point remote clients directly at the URL with nothing installed client-side.
- **Stdio (self-contained deps, no PyPSA required)**:
  ```bash
  .venv-pypsa/bin/python -m pip install -r backend/mcp/requirements-mcp.txt      # macOS/Linux
  .venv-pypsa\Scripts\python -m pip install -r backend\mcp\requirements-mcp.txt  # Windows
  ```

Full per-client configs, session watching (`?session=bifrost`), and runtime switching commands are in [`docs/bifrost-agent.md`](./docs/bifrost-agent.md).

---

## Architecture Overview

Ragnarok separates its **frontend** and **backend** so either side can evolve or be swapped independently:

- **`frontend/Ragnarok_default/`** — React 19 / TypeScript 5.8 UI built with Vite 6, ExcelJS workbook I/O, and Jest 29 tests. See [docs/frontend.md](./docs/frontend.md).
- **`backend/app/`** — Engine-agnostic FastAPI host: run queue, SQLite session/project store, security guards, settings, hook registry, and plugin/module host. See [docs/backend.md](./docs/backend.md).
- **`backend/run/engine/`** — Reference PyPSA 1.4.0 optimization adapter behind the pluggable `Backend` protocol (`options.backend`), schema builder, network builder, and result extraction.
- **`backend/run/flow/`** — Graphical project process, layered scenario tree, yearly feedback loops, and `.flow.json` import/export (`Experimental`).
- **`backend/mcp/`** — Bifrost MCP server (389 tools) bridging MCP clients to Ragnarok's REST API.
- **`backend/data/config/experimental.json`** — Central registry of experimental UI functions, options, studies, and MCP tools.

All dates are normalized to canonical **ISO 8601 (`YYYY-MM-DD`)** at import boundaries; details on locale input parsing, plugin contracts, and solve internals live in [docs/architecture.md](./docs/architecture.md), [docs/frontend.md](./docs/frontend.md), and [docs/backend.md](./docs/backend.md).

---

## Scope & Support Matrix

Ragnarok is not a wrapper around every PyPSA feature. Support varies across four layers: `Workbook I/O`, `Backend Run`, `Project Export/Import`, and `Analytics UI`.

Levels: `Full` (end-to-end), `Partial` (implemented with caveats), `Implicit` (generic schema/workbook plumbing without dedicated UI), `Not supported`.

### Optimization Capabilities

| PyPSA optimization capability | Status | Notes |
|---|---|---|
| Single-period optimization | `Full` | Primary solve workflow. |
| Economic dispatch with extendable assets | `Full` | Generators, storage units, stores, lines, and links. |
| Storage operation (perfect foresight) | `Full` | Within the modeled snapshot window. |
| Carbon pricing in objective | `Full` | Applied as a marginal-cost adder (plus schedules). |
| Force-LP dispatch mode | `Full` | Explicit run option. |
| Unit commitment / MIP | `Partial` | Supported via generator attributes; analytics remain dispatch-focused. |
| Custom / global system constraints | `Partial` | Subset implemented; custom constraint DSL available. |
| Multi-carrier optimization | `Partial` | Backend ingests multi-carrier networks; UX remains electricity-centric. |
| Rolling-horizon optimization | `Partial` | Backend stitching + UI controls; analytics are stitched-result-first. |
| Multi-investment / pathway planning | `Partial` | Multi-investment expansion + period-aware analytics; flat workbook authoring. |
| Stochastic optimization | `Partial` | Two-stage probability-weighted scenarios; CVaR (`options.riskPreference`) via API/MCP. Cannot combine with rolling, SCLOPF, power-flow, or contingency modes. |
| Security-constrained optimization (SCLOPF) | `Partial` | Branch-outage contingencies (subset supported); compatible with pathway. Cannot combine with rolling or stochastic modes. |
| Scheduled maintenance (PyPSA 1.3+) | `Partial` | `maintainable`, `maintenance_duration`, `maintenance_events`, `maintenance_pu`; Force-LP does not relax it. |
| Phase-shifting transformers | `Partial` | Optimized angles shown in analytics; ignored by power-flow study mode. |
| Iterative transmission expansion | `Partial` | `options.iterativeExpansion` via API/MCP only. |
| Solver choice | `Partial` | HiGHS default; `options.solverName` picks any installed linopy solver. Some follow-on studies re-solve on HiGHS. |
| Multi-period result analytics | `Partial` | Period summaries and selected-period charts supported. |

### Key PyPSA & Platform Features

| Capability | Status | Notes |
|---|---|---|
| Schema derived from installed PyPSA | `Full` | Generated at startup and served via `GET /api/config`. |
| Piecewise-linear cost & efficiency curves (1.3+) | `Full` | LP, incremental, and SOS2 formulations (`options.piecewiseOptions`). |
| Temporal clustering (`n.cluster.temporal`) | `Full` | Resample, downsample, segment (`tsam`). |
| Spatial clustering | `Full` | k-means, modularity, and HAC. |
| Network analysis (PTDF, BODF, cycles, incidence) | `Partial` | `POST /api/analysis/network` & MCP `network_analysis`; no GUI view. |
| CSV folder / netCDF / HDF5 I/O | `Full` | Frontend and backend converters. |
| Excel & MATPOWER import/export | `Full` / `Partial` | ExcelJS round-trip in GUI; native PyPSA Excel & MATPOWER via API/MCP. |
| pandapower import | `Partial` | Returns HTTP 501 unless optional pandapower env is installed. |
| Solved run retention | `Full` | Persisted automatically per run (`<run>.db`) for History reload. |
| Plugin system (frontend + backend) | `Full` | Shared hook contract; plugin analytics round-trip in workbook metadata. |
| Power-flow study (`lpf` / `pf`) | `Partial` | Runs PyPSA `lpf()` / `pf()` instead of an LP. |
| Pluggable backend protocol | `Partial` | PyPSA is the built-in adapter; seam ready for additional backends. |

### Components (Summary)

- **`Full` across I/O, Run, Export/Import, and Analytics**: `buses`, `generators`, `links`, `lines`, `transformers`, `storage_units`, `stores`.
- **`Full` I/O + Run, `Partial` Analytics**: `snapshots`, `carriers`, `loads`, `processes`.
- **`Full`/`Partial` I/O + Run, limited/no dedicated Analytics**: `network`, `shunt_impedances`, `global_constraints`, `line_types`, `transformer_types`, `shapes`, `sub_networks`.

See [docs/SUPPORT_MATRIX.md](./docs/SUPPORT_MATRIX.md) for the complete generated attribute matrix.

---

## Current User Flows

- **`Open`** — Loads an input workbook (and pathway/rolling/scenario metadata) without prior results.
- **`Save` / `Save As`** — Saves input-only workbook sheets and Ragnarok metadata, stripping output attributes.
- **`Export Project`** — Writes inputs, solved outputs, result metadata (`runMeta`, pathway summaries, `co2Shadow`, solver narrative, plugin analytics), and project state (settings, constraints, run window, provenance). Prior run-history entries and the live solved `pypsa.Network` object are not embedded.
- **`Import Project`** — Restores inputs, outputs, settings, metadata, and reconstructed analytics locally, creating a single `Import N` history entry.
- **`Export Result`** — Exports a reporting-focused workbook with `OUT_*` sheets.

---

## Known Limitations

1. **Workbook/DB-driven round-trip, not serialized `pypsa.Network`** — Solved runs persist full results/outputs in `<run>.db` rather than pickling live PyPSA objects.
2. **Pathway authoring** — Uses flat workbooks plus metadata sheets rather than native MultiIndex editing.
3. **Validation** — Schema-aware structural checks plus optional PyPSA `consistency_check`; not every semantic modeling rule is pre-validated in the UI.
4. **API/MCP-only extras** — CVaR risk aversion (`options.riskPreference`), iterative expansion (`options.iterativeExpansion`), and PTDF/BODF network analysis are currently API/MCP-only.

---

## Development

```bash
# Backend checks (pin OMP_NUM_THREADS=1)
OMP_NUM_THREADS=1 pytest
ruff check backend/ scripts/

# Frontend checks
cd frontend/Ragnarok_default
npx tsc --noEmit
npm test -- --watchAll=false
npm run build
```

After frontend changes, refresh the committed [`./build`](./build/) bundle with `scripts/refresh_build.sh` (macOS/Linux) or `scripts/refresh_build.ps1` (Windows).

Regenerate the PyPSA support matrix (reads schema from `.venv-pypsa` or `$RAGNAROK_PYTHON`):

```bash
cd frontend/Ragnarok_default
npm run generate:support-matrix
```

---

## Roadmap

Detailed task IDs (`B1`–`B3`, `F1`–`F2`, `R1`–`R2`, `D1`, `I1`–`I3`) live in [docs/TODO.md](./docs/TODO.md):

1. **Backend adapters** — Profit-focused merchant optimization, fixed-rule simulation, dedicated power-flow study mode.
2. **Financial model** — Expanded company/owner cashflow, debt service, IRR/NPV/DSCR/payback.
3. **Risk modules** — Physical-climate-risk hazard derating and transition-risk trajectories.
4. **Data platform & importers** — Persistent profile/weather layer, location-based model bootstrap, PyPSA-Earth importer, demand forecasting.

---

## Changelog, Citation & License

- **Changes**: [CHANGELOG.md](./CHANGELOG.md)
- **Citation**: [CITATION.cff](./CITATION.cff)
- **License**: [AGPL-3.0](./LICENSE)
