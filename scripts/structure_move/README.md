# The bulk move

The script for checklist item 4 of [docs/structure-map.md](../../docs/structure-map.md). It reads `docs/structure-map.tsv`, moves every file with a
`move` row, and rewrites what refers to it. This folder can be deleted once the move is merged.

| File | What it does |
|---|---|
| `menu_move.py` | a later move, on its own: the backend folders below the folder of their menu |
| `screen_move.py` | the same for the screen: its folders below the folder of their menu |
| `move.py` | the command: checks, moves, writes, reports |
| `plan.py` | the table, the refusals, where every old path and module name goes |
| `rewrite.py` | the rules that give each file its new text |
| `own_tests.py` | the edits to four tests that describe the old folders |
| `checks.py` | lists of routes, tools and hooks before and after; imports |
| `test_move.py` | the rules on small made-up trees (6 s) |

## The real move

In a worktree of its own, at the root, on a branch with items 1 to 3 merged. Nothing else may be open. PowerShell; `$py` is the Python of the program.

```powershell
$py = "C:/Users/iamho/Documents/GitHub/project-Ragnarok/.venv-pypsa/Scripts/python.exe"
```

Set `OMP_NUM_THREADS=1` first. `$out` is any folder outside the repository.

1. Lists of today: `& $py -X utf8 scripts/structure_move/checks.py lists $out/before.json`
2. See what it would do: `& $py -X utf8 scripts/structure_move/move.py docs/structure-map.tsv --leave-split --dry-run --report $out/dry.txt`.
   Read "not resolved, in code or settings" in the report; those lines need a look. The hand edits below are the ones known.
3. Move: `& $py -X utf8 scripts/structure_move/move.py docs/structure-map.tsv --leave-split --report $out/run.txt`. Everything is staged, nothing is committed.
4. The light checks below, the hand edits, then **one** commit. After it the full test run, once.

**When it refuses**, nothing was changed; it prints every reason. A new file without a row is the usual one.
**When it stops half way**, go back with `git add -A; git reset --hard HEAD` and start again. This is safe because it only starts on a clean tree.
Files that Git ignores are not touched. A second run after the commit refuses: the table no longer fits the tree.

**Split rows.** 11 are left at b5c54225; items 5 to 8 cut them only after the move. Without a flag the script refuses and lists them. There are two flags:

| Flag | A split file | Result |
|---|---|---|
| `--leave-split` (the plan) | stays at its old address until its item cuts it; imports from and to it are rewritten | 11 files in old folders. `backend/app/market/project_finance/__init__.py` is written anew and loads the package that moved, or `assets.py` cannot be imported first |
| `--whole-split` | moves whole to its **first** target, to be cut there later | no old folder is left |

The cut of `assets.py` deletes that `__init__.py` with it. Every cut deletes the folder it empties.

## Checks after it

Light, before the commit. All of them take about five minutes.

| Check | Command | Good |
|---|---|---|
| The app imports | `& $py -X utf8 -c "import backend.app.main"` | nothing printed |
| Lists | `checks.py lists $out/after.json`, then `checks.py same $out/before.json $out/after.json` | "same" for routes, hooks, hook faults, tools and tool inputs; one tool text differs, `list_demand_db`, which names a file |
| Old addresses | `checks.py old`, and `checks.py left $out/run.txt` for paths in text | 0 and 0 |
| Syntax | `& $py -m compileall -q backend` | nothing printed |
| Screen types | in `frontend/Ragnarok_default`: `npx tsc --noEmit -p .` | nothing printed |
| Structure tests | first line below | passes after the hand edits; 18 fail before them |
| One small file for each part | second line below | 123 pass, 3 are skipped |

```powershell
& $py -X utf8 -m pytest -q -p no:cacheprovider backend/tests/app/test_module_hooks.py backend/tests/app/test_paths.py backend/tests/app/test_import_cycles.py backend/tests/app/test_module_map.py backend/tests/mcp/test_mcp_coverage.py backend/tests/run/test_engine_imports_no_part.py
```

```powershell
& $py -X utf8 -m pytest -q -p no:cacheprovider backend/tests/app/test_actor_context.py backend/tests/analysis/test_procurement.py backend/tests/results/test_reporting.py backend/tests/run/test_derived_series.py backend/tests/model/test_pandapower_import.py backend/tests/policy/test_constraint_dsl.py backend/tests/structure/test_chain_templates.py backend/tests/tools/test_climatewatch_policy.py backend/tests/network/test_contingency.py backend/tests/plugins/test_plugin_contract_v2.py backend/tests/demand/test_p2x_technologies.py backend/tests/market/test_simulation_hourly_cost.py backend/tests/mcp/test_mcp_fragment.py backend/tests/generation/test_plants_thermal.py backend/tests/renewables/test_screening_regions.py
```

`checks.py alone 1 2` and `alone 2 2` import every module as the first one, 3 minutes side by side. One fails, as before the move: `scripts.physical_risk_build_hazard` needs `climada`.

## The full test run, once, after the move

Seven parts of the backend tests. `checks.py tests I N WEIGHTS OUT` shares the files out by the seconds in `test_weights.json` of the shared notes, whose old names it
translates with `docs/structure-map.tsv`, so keep the table until the run is done. Each part has its own data and temporary folder. Three terminals at the root, one line in each
(set `$py`, `$out` and `OMP_NUM_THREADS` in each); `$w` is the path of `test_weights.json`:

```powershell
1 | % { & $py -X utf8 scripts/structure_move/checks.py tests $_ 7 $w $out/full *> $out/full$_.log }
```

```powershell
2,3,4 | % { & $py -X utf8 scripts/structure_move/checks.py tests $_ 7 $w $out/full *> $out/full$_.log }
```

```powershell
5,6,7 | % { & $py -X utf8 scripts/structure_move/checks.py tests $_ 7 $w $out/full *> $out/full$_.log }
```

Part 1 is `test_training_checkpoints.py` alone, about 43 minutes; the two others take about an hour each on a free machine. The failures: `Select-String "^FAILED|^ERROR| passed" $out/full?.log`.

Screen, in `frontend/Ragnarok_default`, about 70 s:

```powershell
$env:CI = "true"; npx react-scripts test --watchAll=false --testMatch '**/src/**/*.test.{ts,tsx}'
```

No test covers a real CLIMADA job. `backend/` is on the import path of its worker, so `model`, `tools`, `settings` are top-level names there. Start one by hand.

## What it rewrites

- **Python imports**, also inside functions. Relative with one or two dots inside a part, absolute (`backend.x.y`) between parts and wherever three dots were
  needed. An import of several modules that part is cut, **in the same order**: the tool files of MCP register in the order they are imported.
- **Screen imports**, `import()`, `require()`, `jest.mock()`. The alias of `tsconfig.json` (`baseUrl: src`) stays an alias; a relative import stays relative up to one
  folder up, else it becomes the alias. Style imports keep their order.
- **Names in text**: `backend.app.x.y`, `module:function`, `mock.patch` targets, `python -m`, `:mod:` references, also relative ones.
- **Paths in text**: from the root, from `backend/`, `src/`, `features/` and the old groups; links in documents; `ROOT / "backend" / "app" / "run"`.
- **Places counted from `__file__`** (`parents[2]`), `__dirname`, and names built from `__package__` when the module is not beside the file any more.
- **Settings that name the tree** (`SET` in `rewrite.py`): `PART_FOLDERS`, `tests/_layout.py`, `SET_ASIDE`, `--reload-dir`. They apply only where the old text is there.
- **Two import circles** (`CIRCLES` in `rewrite.py`): `project_finance` with `total_limits`, and with `formulas`. They were hidden while all three stood in one folder.
  When the text has changed since, the report says so.
- **Forwarding files** `backend/pypsa/__init__.py`, `network/__init__.py`, `network/serialize.py`, `results/__init__.py`. `docs/plugin.md` and `example_plugins/` keep these addresses.
  A name set on the old address from outside is not seen by the program.

## What it does not

- `docs/structure-map.*`, `docs/module-map.md` (by hand, item 12), `build/`, `package-lock.json`, `example_plugins/zips/`.
- A value in the environment of a user: `RAGNAROK_MARKET_PARTS=name=backend.app.market...` needs the new name.
- Line length and the order of imports. An import that is absolute now may be longer than its neighbours.
- Patterns such as `src/lib/**`, names of folders without a path (`core/settings`), and names that lead to nothing. They are in the report.

Git sees four engine files as new instead of moved, because the forwarding files stand at their old paths.

## Hand edits after it

Paths are those of the moved tree at b5c54225. All of them are tests or documents; the program starts and answers without any.

1. **`backend/tests/fixtures/import_cycles.txt`, `private_imports.txt`**: `checks.py fixtures` writes them. 225 lines become 243, 68 become 54.
   The two circles of units (48 and 10) are one of 55: the market folders are in the same circle as the rest now.
2. **`docs/module-map.md`, section 1** (line 31 on: the tree under `### Backend`, the three tables): the parts and their functions. 16 cases of `test_module_map.py` fail until then.
3. **`backend/tests/app/test_module_map.py:182-192`**: the examples name old groups.
4. **`backend/tests/app/test_structure_map.py`** compares the tree with the table, which lists the places before the move. Delete the test (and the table, when nobody needs it).
   It is also the one file that `test_paths.py` still refuses, for line 13.
5. **`frontend/Ragnarok_default/package.json:47-48, 65-78`**: patterns over folders that are gone. They do no harm; delete them. The rule was tried on the moved tree and holds.
6. **`frontend/Ragnarok_default/src/index.css:4`** and 66 places in comments and documents name a folder that went to several places. The report lists them.

Nothing else in "not resolved, in code or settings" needs a change: they are made-up names in `test_import_cycles.py` and `test_module_hooks.py`, `"app"` in `test_paths.py`,
and one comment that was wrong before (`structure/stages/chain/routes.py:64`).

## When the tree changes before the move

The numbers and the edits above were taken at b5c54225, with items 1 to 3 merged. After another merge:

- A new, renamed or deleted file needs its row in the table. The script refuses otherwise.
- `own_tests.py` and `CIRCLES` in `rewrite.py` hold edits for exact texts. If one is not found, the report says "the script knows an edit for this text"; do it by hand or mend the text.
- `SET` in `rewrite.py` says nothing when its text is gone. Look at `PART_FOLDERS` in `backend/paths.py`, and at `LAYOUT` in `tests/_layout.py`, after the move.
- `PART_FOLDERS` gets only folders that exist. `storage` comes with the first cut that makes it; `test_module_hooks.py` finds a forgotten one.

## Time

Measured on a busy machine: the script 75 to 135 s; `lists` 20 s; `old`, `left`, `fixtures` under a minute each; `tsc` 45 s; structure tests 60 s; one file for each part 40 s.
