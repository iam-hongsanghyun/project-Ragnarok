# Ragnarok Documentation

Ragnarok is a local browser-based GUI for building, solving, and analysing [PyPSA](https://pypsa.org) power-system models (React 19 + TypeScript 5.8 + Vite 6 frontend, FastAPI + PyPSA 1.4.0 + linopy backend, HiGHS solver).

New here? Start with [user-manual.md](./user-manual.md) (§1 launches the app in one command), then [architecture.md](./architecture.md) for the big picture.

## Core Manual

| # | Document | For |
|---|---|---|
| 1 | [user-manual.md](./user-manual.md) | Using the app: install, launch, every view and feature, import/export, capabilities |
| 2 | [architecture.md](./architecture.md) | Tech stack, repo layout, topology, data flow, process logic, design |
| 3 | [backend.md](./backend.md) | Backend details: HTTP API, solve pipeline, network build, results, modes, constraints, piecewise curves |
| 4 | [frontend.md](./frontend.md) | Frontend details: App state, views, features, plugin host, shared utils and types |
| 5 | [plugin.md](./plugin.md) | Building a plugin (frontend JS or backend Python): manifest, GUI schema, hooks, own server, examples |
| 6 | [module.md](./module.md) | Menu bar structure, external modules (Plugins → External modules), and authoring a tab module |

## Reference & Specifications

| Document | For |
|---|---|
| [project-file.md](./project-file.md) | SQLite project (`project.db` v2) and solved run (`<run>.db`) file format and scripting guide |
| [bifrost-agent.md](./bifrost-agent.md) | Bifrost MCP server: 389 tools, default unified `call` mode, runtime exposure switching, client setup |
| [mcp-coverage.md](./mcp-coverage.md) | MCP reach audit: features mapped to screens, `/api` routes, MCP tools, and documented exclusions |
| [ALGORITHM.md](./ALGORITHM.md) | Mathematical equations behind Ragnarok features and their assumptions |
| [SUPPORT_MATRIX.md](./SUPPORT_MATRIX.md) | Generated PyPSA feature/attribute support matrix (`npm run generate:support-matrix`) |
| [module-map.md](./module-map.md) | Where every file lives and where new features go (enforced by `test_module_map.py`) |
| [structure-map.md](./structure-map.md) | Feature-order folder layout across the repository |
| [module-register.md](./module-register.md) | Register of the modules (`backend/data/config/modules.json`): every function, its pages, what it takes in, and the address of an input |
| [plan-structure.md](./plan-structure.md) | **Plan of the structure**: base and log, scenarios, Apply, Run, Flow; engines and modules joined only through the project database |
| [hook-tree.md](./hook-tree.md) | Cross-unit import table (`backend/app/hook_registry/table.py`) and guards |
| [screen-register.md](./screen-register.md) | How the functions of the screen connect: generated register, names, kinds |
| [reference-model.md](./reference-model.md) | Reference model used for regression and bug tests |
| [assets/README.md](./assets/README.md) | Recommended screenshots, GIFs, and dimensions for the README UI Preview section |

## Domain & Design Notes

| Document | For |
|---|---|
| [optimisation-chain.md](./optimisation-chain.md) | LT–PASA–MT–ST optimisation chain design |
| [market-simulation-concept.md](./market-simulation-concept.md) | Concept for power market simulation with optimisation as baseline |
| [market-exchange.md](./market-exchange.md) | Exchange table definitions between Ragnarok and market decision actors |
| [flexible-demand.md](./flexible-demand.md) | Common format for temporal/spatial flexible demand and reduction |
| [physical-risk-worker.md](./physical-risk-worker.md) | Physical-risk CLIMADA worker design |
| [pypsa-earth-integration.md](./pypsa-earth-integration.md) | Feasibility and integration notes for PyPSA-Earth |
| [mago-power-pack.md](./mago-power-pack.md) | Historical note on the superseded embedded Mago pack (optional private extension, default OFF) |
| [plexos-gap.md](./plexos-gap.md) | Feature gap tracking against PLEXOS |
| [chain-d-upgrade-plan.md](./chain-d-upgrade-plan.md) | Multi-year (stage `d`) upgrade plan |

## Plans, Status & Roadmap

| Document | For |
|---|---|
| [STATUS.md](./STATUS.md) | Current work status, recent merges, and execution summary |
| [TODO.md](./TODO.md) | Living project task log and roadmap (`B1`–`B3`, `F1`–`F2`, `R1`–`R2`, `D1`, `I1`–`I3`) |
| [plan-experimental.md](./plan-experimental.md) | Design plan for Experimental function registry and UI/MCP gating |
| [plan-flow.md](./plan-flow.md) | Design plan for **Flow** graphical project process and layered scenario tree |
| [plan-confirm.md](./plan-confirm.md) | Design plan for pre-run project confirmation |
| [plan-procurement.md](./plan-procurement.md) | Design plan for **Procurement**: offers, tariffs, renewable target, own equipment and electrification of an energy buyer |
| [plan-run-choice.md](./plan-run-choice.md) | Design plan for the **choice before a run**: what a run solves, what goes together, and what belongs in a Flow |
| [plan-flow-cases.md](./plan-flow-cases.md) | Design plan for **modules and cases in Flow**: adding with +, cases that follow the project, popup and compare table |
| [plan-module-needs.md](./plan-module-needs.md) | Design plan for **what a module may need of another**: each function of use alone, asked for only when switched on, shared helpers, results as inputs |
| [function-log-todo.md](./function-log-todo.md) | Tracking list for functions pending change-log integration |
