# Ragnarok Documentation

Ragnarok is a local browser-based GUI for building and solving PyPSA power-system
models (React + TypeScript frontend, FastAPI + PyPSA + linopy backend, HiGHS solver).

The manual is six documents:

| # | Document | For |
|---|---|---|
| 1 | [user-manual.md](./user-manual.md) | Using the app: install, launch, every view and feature, import/export, capabilities |
| 2 | [architecture.md](./architecture.md) | How the system is built: tech stack, repo layout, topology, data flow, process logic, design |
| 3 | [backend.md](./backend.md) | Backend details: HTTP API, solve pipeline, network build, results, modes, constraints, utils |
| 4 | [frontend.md](./frontend.md) | Frontend details: App state, views, features, the plugin host, shared utils and types |
| 5 | [plugin.md](./plugin.md) | Building a plugin (frontend JS or backend Python): manifest, GUI schema, hooks, own local server, constraint flow, examples |
| 6 | [module.md](./module.md) | The menu bar and how a function gets its entry; external modules: managing them in Plugins → External modules, and authoring one (a whole tab) |

Supporting material:

- [module-map.md](./module-map.md) — where every file goes, and where a new feature goes. A test checks it.
- [ALGORITHM.md](./ALGORITHM.md) — the equations behind a feature, with their assumptions (so far: the hydro cascade).
- [project-file.md](./project-file.md) — the SQLite project (`project.db`) and run (`<run>.db`) file format: what an input model holds, what a run stores, and how to build one by script.
- [SUPPORT_MATRIX.md](./SUPPORT_MATRIX.md) — generated PyPSA feature/attribute support matrix.
- [TODO.md](./TODO.md) — living project task log and roadmap.

New here? Start with [user-manual.md](./user-manual.md) (§1 launches the app in one command),
then [architecture.md](./architecture.md) for the big picture.
