# AGENTS.md

Scientific modelling project (power systems / energy / finance / economic — PyPSA backend + React/TypeScript frontend + MCP server).
Architecture & conventions: `docs/architecture.md`, `docs/module-map.md`, `docs/ALGORITHM.md`.

## Commands

### Backend (Python 3.11+, virtual env `.venv-pypsa/`)

```bash
# Install runtime + dev tools
python -m pip install -r backend/requirements.txt -r backend/requirements-dev.txt

# Tests (always pin OMP_NUM_THREADS=1 to avoid OpenBLAS oversubscription)
OMP_NUM_THREADS=1 pytest
OMP_NUM_THREADS=1 pytest backend/tests/mcp/ backend/tests/app/test_module_map.py

# Lint / format
ruff check backend/
ruff format backend/
```

### Frontend (`frontend/Ragnarok_default/`)

```bash
cd frontend/Ragnarok_default
npm ci
npx tsc --noEmit
npm test -- --watchAll=false
npm run build
```

> **Committed `./build/`**: The repo-root `build/` directory (stamped with `build/.src_hash` via `scripts/frontend_src_hash.sh`) is intentionally committed so `serve.command` / `serve.ps1` / `serve.bat` can run Ragnarok on machines without Node/npm. Refresh `./build` whenever frontend sources change.

## Conventions

- **Python 3.11+**, type hints mandatory on public functions, Google-style docstrings.
- **Math docstrings**: include an `Algorithm:` section with LaTeX (`$$...$$`) primary and an ASCII fallback line. Define every symbol with units.
- **Variable names**: descriptive in general (`temperature_kelvin`), but **single letters are OK** when they mirror equations (`T`, `x`, `ε`, `dt`, `i`, `j`). Don't fight the math.
- **No hardcoded secrets**: load secrets/API keys via backend secret store or `.env` (never commit `.env`, `plugins.env`, or `backend/data/secrets.json`).
- **Reproducibility**: pin random seeds (`numpy.random.default_rng(seed)` over the legacy global API). Pin critical solver/PyPSA versions in `backend/requirements.txt`.
- **Units**: use `pint` where physical unit conversions cross module boundaries (e.g. hydro cascade builder). Don't pass ambiguous bare floats across boundaries when units matter.
- **Numerical correctness**: when changing math, add a test against an analytical solution OR a captured baseline (`np.testing.assert_allclose` with explicit `rtol`/`atol`).
- **Settings live in the project**: every app setting — Settings, each module's and plugin's options, run controls — is saved in the project (`project.db` `_app_state`) and restored exactly when it is opened. A new setting needs no extra code if it is a `localStorage` key under a project prefix; never keep one only in the browser or in a server-side sidecar. Spec: `docs/project-file.md`.
- **Module map & MCP coverage**: every new `/api/*` endpoint must have a corresponding MCP tool (or documented exclusion) and keep `backend/tests/app/test_module_map.py`, `test_module_hooks.py`, `backend/tests/mcp/test_mcp_coverage.py`, and `test_mcp_catalogue.py` green. Experimental features must be registered in `backend/data/config/experimental.json`.

## Logging

Use the module's logger (`logging.getLogger(__name__)`). Log shapes and dtypes, never full arrays. Never log secrets, PII, or raw data rows.

| level | use for |
|-------|---------|
| DEBUG | branch decisions, scalar values, shapes |
| INFO  | milestones (data loaded, fit complete) |
| WARNING | recoverable degradation |
| ERROR | failure that returns or skips |
| CRITICAL | abort |

## Tests

Pytest for backend (`backend/tests/`) and unit tests for frontend (`frontend/Ragnarok_default/src/**/*.test.ts(x)`). New features need tests. Aim for **meaningful** coverage of math correctness, not a line-coverage %.

## Git workflow

- Feature branch → PR → CI green (`.github/workflows/ci.yml`) → merge to `main` → delete branch.
- **Conventional commits**: `feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`.
- **Self-review before merge**: re-read the diff. For math changes, paste before/after equations into the PR description. CI passing ≠ math correct.
- Never `--force` push to `main`. Use `git revert` to undo merged commits.

## Project layout

```
backend/
  app/                FastAPI app, session/project store, settings, config bundle
  model/, component/, market/, policy/, run/, results/, analysis/, structure/, tools/
  mcp/                MCP server (server.py, client.py, experimental.py, tools/**)
  data/config/        Static registries (e.g. experimental.json)
  tests/              Pytest suite mirroring backend/
  requirements.txt    Runtime Python dependencies (requirements-dev.txt for pytest/ruff)
frontend/
  Ragnarok_default/   React + TypeScript web client (src/, public/, scripts/)
build/                Committed production web bundle + .src_hash for npm-less serve.*
connector/            Claude Desktop MCP connector
docs/                 architecture.md, module-map.md, project-file.md, ALGORITHM.md, plan-*.md
scripts/              Build/hash/setup helper scripts
run.* / serve.*       Cross-platform launchers (macOS .command, Windows .ps1/.bat)
```
