# The hook tree

One table names everything that one unit of the backend takes from another: `backend/app/hook_registry/table.py`. When a folder moves, lines of the table change, not the files that use it.

## The rule

A unit reaches another unit of Ragnarok only by a name of the table, `use("siting.routes")`. Files of one unit import each other directly. There is one table and no table below it. Only the table file keeps its place; the core moves like anything else.

| In | Out: stays a normal import |
|---|---|
| function folders `backend/<part>/<function>/` | packages of others (pandas, pypsa, fastapi, ...) |
| units of the core `backend/app/<unit>/` and of the engine `backend/run/engine/<unit>/` | the MCP server `backend/mcp/`: it runs in a light install |
| `backend/paths.py` and `backend/env_file.py`, when a unit uses them | the connector folders `backend/pypsa/`, `backend/mago/`; the tests |

`backend/tests/app/test_hook_table.py` holds the rule. `backend/tests/fixtures/direct_imports.txt` lists every direct import that is left, sorted by the file that imports, and only shrinks. `test_import_cycles.py` counts a name of the table like the import it replaces, so its lists do not change by a rewrite.

## Names

`<unit>.<what>`, each name and each place once.

- `<unit>` is the folder that holds the code: `project_finance.Case`. If two folders have that name, the folder above it is added: `outages_app`, `outages_generation`, `log_app`. For a root file it is the file: `paths.REPO_ROOT`.
- `<what>` is the object, the module (`siting.routes`) or `package` for a whole folder. If a folder has it twice, the object takes its module too: `contracts_market.tariff_rules_RULES`.
- A name stays when its place changes.

## The form of a rewritten line

At the top of a file these lines stand together after the last import, so a linter finds no import below code; elsewhere, also inside a function, each stands where its import stood. So a file loads its own unit first and then what it takes from others. `use` is imported once at the top (`as from_table` in a file that has a `use` of its own).

| Kind | Form |
|---|---|
| function, constant, logger | `discount_factors = use("discounting.discount_factors")` |
| whole module | `fuel_edit = use("fuel.edit")` |
| class or pydantic model that is only called, caught or tested (`isinstance`) | `ExchangeError = use("exchange.ExchangeError")` |
| router, decorator, anything used while the file is imported | the same: `_siting_router = use("siting.routes")`, then `app.include_router(_siting_router.router)` |
| `paths.py`, `env_file.py` | `REPO_ROOT = use("paths.REPO_ROOT")` |
| import inside a function | the same line, inside the function |
| class, pydantic model, type alias or module used in an annotation, as a base class or in a type alias | stays an import, see the last section |

`use` returns `Any`, so a type checker no longer checks calls to these functions.

## When the other function may be missing

A function folder can be removed. A name of the table that leads into it then fails, and who used it at the top of its file does not load. If your function works without the other one, ask for it like this:

```python
products = None
with mh.part_may_be_absent():
    products = use("reserves.products")
```

and test `products is not None` where it is used. Only a whole missing folder is passed over; a missing file in a folder that stands is still an error. If your function makes no sense without the other one, write the plain line: your module is then left out together with it, which `module_hooks.left_out()` reports, and the app and the runs go on.

What two functions both need belongs to neither of them: put it in `backend/app/utils/` or in the engine.

## The two scripts

`$py` is the Python of the program. Both can run again without a change; `--dry-run` prints the counts only.

```powershell
& $py -X utf8 scripts/hook_tree/generate.py --dry-run
& $py -X utf8 scripts/hook_tree/rewrite.py backend/market/policy backend/market/market/rules --dry-run
```

`generate.py` writes the lines of the table: one for every place that is taken by name or stands in the list. It keeps the names there are. `rewrite.py` changes the imports of the given folders or files and shrinks the list; `--used app/units` limits it to what is taken from one unit. The table has a line for every import that is left, so a rewrite does not touch it.

When two branches that ran `rewrite.py` are merged and the list conflicts, keep all lines of both sides, then run `& $py -X utf8 -m backend.tests._hook_tree shrink`.

## To move a unit

1. Move the folder.
2. In the table, change the place in its lines. The names stay.
3. In the moved files, correct relative imports that leave the folder.
4. By the move script (`scripts/structure_move/menu_move.py`, which does steps 1 to 5 from one list of folders): the direct imports still in `direct_imports.txt`, and the paths in the tests, in `backend/mcp/` and in the connector folders.
5. Write the fixture lists with the new paths.

## Tests

The connection only, once per step: the names resolve and the guard holds (`test_hook_table.py`, `test_import_cycles.py`), the routes and the MCP tools stand in the same order (`test_route_list.py`), the changed modules import. No test that builds or solves a model.

## Does not fit

The list holds 466 lines, and nothing else is left; the counts are from `rewrite.py backend --dry-run` on 2027-01-02. It grew by 24 and lost 12 when `plan_paths.py` moved from the chain to the engine and the cell types of Forge to `app/utils`: types in annotations that stood inside one unit, or had another address, before. This is decided: the type names stay plain imports, there is no `types.py`, and a folder move rewrites them with the move script, together with the paths in the tests.

| Kind | Names | Why | At a folder move |
|---|---:|---|---|
| type alias (214), class (161), pydantic model (11), constant (1) in an annotation | 387 | a type checker does not accept a variable as a type; the program itself would run | the move script |
| module whose classes are in annotations (`mh.RunContext`) | 54 | the same | the move script |
| base class: pydantic model (9), class (4) | 13 | the same | the move script |
| in a type alias of the caller: type alias (3), class (2), module (1) | 6 | the same | the move script |
| places written as text: three in `structure/stages/market_clock/parts.py`, `backend.app.main:app` in `app/server/running_backends.py` | 4 | `parts.py` also takes `module:function` from an environment variable; the second is an address for the server program | the move script. The address also stands in `.claude/launch.json`, `backend/mcp/autostart.py` and in tests |
| `backend/app/__init__.py` -> `_pandas_compat` | 1 | it runs before the table can be read | nothing: the two files move together |
| `file/files/pypsa_io/pandapower_env.py` -> `paths.py` (two names) | the setup script runs the file on a bare Python, and the table loads `backend.app`, which needs pandas | the move script |

The repository has no configured type checker and none is installed, so the first four rows follow from the rules of type checkers and were not run through one.
