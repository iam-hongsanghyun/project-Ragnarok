# `src/app/` — what many functions use

It holds pure code, the UI parts and the app frame. Everything in `charts/`, `constants/`, `map/`, `types/`,
`utils/`, `validation/` and `workbook/` that is a `.ts` file, and every `logic/` folder of a function, must be **independent of React, the DOM,
and any UI library**. Goals:

- Same logic can run in a Web Worker, a Node CLI, or a different frontend.
- Pure functions are easy to test in isolation (no need to mount React).
- Clean import boundary makes the codebase easier to reason about as it
  grows.

## Rule

That code (`src/<part>/<function>/logic/` included) may **not** import from:

- `react`, `react-dom`, `react-leaflet`, `react-calendar`,
  `react-responsive-carousel`
- the folder of a function, except the `logic` or `api` of another one
- `app/shell/*`, `app/components/*`, `app/hooks/*`

Type-only imports from `leaflet` (e.g. `import type { LatLngBoundsExpression }`)
are allowed for geometry type names — they get stripped at compile time.

The rule is enforced by ESLint
(`no-restricted-imports`, see `package.json`'s `eslintConfig.overrides`).

If you find yourself wanting to import a UI module from pure code, extract the
TYPE into a file of `app/` or `logic/` and have the UI module re-export it. Two
existing examples:

- `app/validation/issue.ts` defines `ModelIssue`; the hook
  `model/check/useModelIssues.ts` re-exports it.
- `app/project_settings/logic/types.ts` defines `DateFormat` /
  `SolverType` / `AppSettings`; `settings/useSettings.ts`
  re-exports them.

## What belongs here

Only pure code that several features use. Code of one feature goes to
`logic/` in its feature folder, its API client to `api.ts` (one file) or
`api/` (several files).

| dir | contents |
|---|---|
| `charts/` | shared chart options |
| `constants/` | static catalogues (PyPSA schema, standard line/transformer types, currencies, capabilities) |
| `map/` | map helpers |
| `types/` | top-level shared types (WorkbookModel, GridRow, …) |
| `utils/` | small helpers + formatters |
| `validation/` | ModelIssue shape |
| `workbook/` | the workbook as a model: read, write, dates, CSV text |

## Where the rest lives

| dir | contents |
|---|---|
| `<part>/<function>/` | screen, API client and logic of one function; the names are in `docs/module-map.md` |
| `training/`, `plugins/`, `settings/` | parts that are one function |
| `app/shell/` | app frame: menus of the top bar, resizable panels, welcome screen, tab registry |
| `app/components/`, `app/hooks/`, `app/map/` | UI parts used by many features |
| `App.tsx`, `index.tsx`, `*.css` | entry + global styles |
