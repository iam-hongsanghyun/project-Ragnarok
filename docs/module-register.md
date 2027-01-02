# The register of the modules

One file says what every function of the program is and what it takes in: `backend/data/config/modules.json`. It is made by a script. Nobody edits it.

- The app reads it with `backend/module_register.py`.
- The screen reads it with `GET /api/module-register` (`?function=market/fuel` gives one function).
- An agent reads it with the MCP tool `get_module_register`.

**Why this place.** `backend/data/config/` holds the files that the app and the MCP server both read, like `experimental.json`, and its reader needs only the standard library, so the light MCP install can use it. JSON, because all three sides can read it. The path table (`table.py`) is a Python file because only the server uses it.

**Experimental functions** are left out by the endpoint and the tool while the switch of the project is off (Settings > Project defaults). A sheet that only they use is left out too.

## What is in it

| Field | Content | Where it is stated |
|---|---|---|
| `functions[].id`, `folder`, `label`, `hint`, `hintWithoutExperimental`, `action` | as in the menu | `menu.tsx` of the folder |
| `place` | the names in the menu bar: `["Market", "Policy", "Carbon"]` | the folder, with the names of `parts.ts` |
| `backend` | the folder of the server; `null` = it has none | the folder with the same place, else the one that states its inputs |
| `experimental` | of a page, and of a function when all its pages are | `experimental.json` |
| `items[].id`, `label` | the pages, in their order; a function without pages has an `action` | `menu.tsx` |
| `items[].solves` | what a run can solve of it: `{id, group, label}` | hooks `run_choice` |
| `items[].inputs` | what the page takes in; `null` = nothing (a result, an action) | hooks `inputs` and `run_setting` |
| `sheets` | every sheet that a page names: `key` = the columns that together name a row, `series` = one row for each snapshot, `of` = the component sheet whose names its columns are, `record` = written by the program, no input | hooks `inputs` |
| `withoutMenu` | folders of the server that no page belongs to | the folders |
| `scenarioBlocks` | the run settings that the project keeps with its run controls | hooks `run_setting` |
| `studies` | every block that a run can add to its result: `{backend, title, optionKey, resultKeys, hook, enable}`, `enable` in words | hooks `study_index` |

`inputs` has up to five parts:

| Part | Content |
|---|---|
| `sheets` | its own sheets, series included |
| `columns` | shared sheet -> its columns there |
| `series` | series of shared sheets, as `generators-p_max_pu` |
| `rows` | shared sheet -> which whole rows are its own, in words |
| `settings` | names of its run settings, limits and numbers |

Example, one page:

```json
{"id": "fuelContracts", "label": "Fuel contracts", "experimental": true,
 "solves": [{"id": "fuel-prices", "group": "model", "label": "Fuel prices"}],
 "inputs": {"sheets": ["RAGNAROK_FuelContracts", "RAGNAROK_VariableOM", "RAGNAROK_FuelPriceScenarios", "RAGNAROK_FuelPrices"],
            "columns": {"carriers": ["fuel_cost_thermal", "is_electricity", "fuel_unit", "fuel_unit_mwh"]},
            "settings": ["fuelCosts"]}}
```

Modules that a user installs (`GET /api/modules`) are not in it: the file is about the program as it is delivered.

## The address of an input

| Input | Form | Example |
|---|---|---|
| a cell | `sheet / name of the row / column` | `generators / Gas 1 / marginal_cost` |
| a cell, several columns name the row | the names in the order of `key`, with `\|` between | `RAGNAROK_BuyTariffs / T \| energy / price` |
| a series | `sheet / name` | `loads-p_set / Load A` |
| a setting | its name | `carbonPrice` |
| a sheet without a `key` | its name; it is addressed whole | `RAGNAROK_Rolling` |
| any of them in a case | ` @ case` after it | `generators / Gas 1 / marginal_cost @ dear gas` |

- **The case belongs to the address only.** No row, column or setting in a model ever gets a suffix.
- A `/`, `|`, `@` or `\` inside a name, and a space at its start or end, has a backslash before it: `a\/b`.
- An empty naming column stays empty: `RAGNAROK_FuelContracts / LNG |  / price`.
- A number in a naming column is written without a zero part: `2030`, not `2030.0`.
- A setting that is a block (`reserveConfig`) is one input.

`backend/module_register.py` has `Address`, `parse`, `address_of(sheet, row, column, case=)`, `row_at(address, rows)` and `kind_of(address)`, which refuses an address that does not fit its sheet and says the right form.

## How a module states its inputs

In the `hooks.py` of its own folder, once:

```python
Inputs = use("hook_registry.Inputs")

mh.register("inputs", "fuel", lambda: [
    Inputs("fuelContracts",                                   # the page where a user enters it
           sheets={"RAGNAROK_FuelContracts": ("name", "from_year")},
           series=("RAGNAROK_FuelPrices",),
           columns={"carriers": ("fuel_cost_thermal",)},
           settings=("fuelCosts",)),
], module="fuel")
```

A setting with defaults, fields and rules of its own is a `RunSetting`, hook kind `run_setting` (by custom in a file `run_setting.py` of the folder). Both classes, with every field: `backend/app/hook_registry/statements.py`.

A study states what it writes, so an agent finds it (`describe_studies`) without a list in the MCP server:

```python
Study = use("hook_registry.Study")

mh.register("study_index", "day-ahead", lambda: [
    Study("day-ahead", "Day-ahead and real time", ("dayAhead",), option="dayAheadConfig", enable="enabled=true"),
], module=MODULE)
```

The server reads the same statements, so these are no lists any more that somebody keeps by hand: which sheets are series, which rows belong to a component, which sheets the screen makes, which settings exist with their defaults and their reference, the limits of Settings > Limits, and the numbers of Settings > Calculation. A module whose folder is gone leaves nothing behind in any of them.

Then:

```powershell
& $py -X utf8 scripts/hook_tree/modules.py
```

Run it also after a change of a `menu.tsx`, of `experimental.json` or of a `run_choice` hook. When two branches conflict in the file, take either side and run it again.

`backend/tests/app/test_module_register.py` fails when the file is out of date, when a function folder is missing, when something is stated for a page that is not there, and when a sheet, a run setting or a run choice belongs to no page.

`RAGNAROK_Assumptions` is stated by the Flow. Nothing is left without an owner.
