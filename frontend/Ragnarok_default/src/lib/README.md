# `src/lib/` — pure-logic layer

Everything under this directory must be **independent of React, the DOM,
and any UI library**. Goals:

- Same logic can run in a Web Worker, a Node CLI, or a different frontend.
- Pure functions are easy to test in isolation (no need to mount React).
- Clean import boundary makes the codebase easier to reason about as it
  grows.

## Rule

Code under `src/lib/` and in the `logic/` folder of a feature
(`src/features/<group>/<feature>/logic/`) may **not** import from:

- `react`, `react-dom`, `react-leaflet`, `react-calendar`,
  `react-responsive-carousel`
- `features/*/*/*`, except another feature's `logic` or `api`
- `shell/*`
- `shared/components/*`, `shared/hooks/*`

Type-only imports from `leaflet` (e.g. `import type { LatLngBoundsExpression }`)
are allowed for geometry type names — they get stripped at compile time.

The rule is enforced by ESLint
(`no-restricted-imports`, see `package.json`'s `eslintConfig.overrides`).

If you find yourself wanting to import a UI module from lib, extract the
TYPE into a lib or `logic/` file and have the UI module re-export it. Two
existing examples:

- `lib/validation/issue.ts` defines `ModelIssue`; the hook
  `features/model/model_check/useModelIssues.ts` re-exports it.
- `features/core/settings/logic/types.ts` defines `DateFormat` /
  `SolverType` / `AppSettings`; `features/core/settings/useSettings.ts`
  re-exports them.

## What belongs here

Only pure code that several features use. Code of one feature goes to
`logic/` in its feature folder, its API client to `api.ts` (one file) or
`api/` (several files).

| dir | contents |
|---|---|
| `charts/` | shared chart options |
| `constants/` | static catalogues (PyPSA schema, standard line/transformer types, currencies, capabilities) |
| `export/` | chart & results exporters |
| `input/` | TSV / range parsers |
| `map/` | map helpers |
| `types/` | top-level shared types (WorkbookModel, GridRow, …) |
| `utils/` | small helpers + formatters |
| `validation/` | ModelIssue shape |
| `workbook/` | workbook construction, merging, CSV-folder I/O |

## Where the rest lives

| dir | contents |
|---|---|
| `features/<group>/<feature>/` | screen, API client and logic of one feature; groups and names as in `docs/module-map.md` |
| `features/training/`, `features/results/` | groups that are one feature: the course and tour, the results screen |
| `shell/` | app frame: menus of the top bar, resizable panels, welcome screen, tab registry |
| `shared/components/`, `shared/hooks/`, `shared/map/` | UI parts used by many features |
| `App.tsx`, `index.tsx`, `*.css` | entry + global styles |
