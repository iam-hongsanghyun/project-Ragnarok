"""Project-file tools: the project workbook, project.db, the template, model export and the bundled examples.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

Files land on / are read from the MCP server process's filesystem; ``RAGNAROK_MCP_FILE_DIR`` redirects the default directory.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import (
    _EXPORT_ANN,
    _MUT,
    _RO,
    _needs_confirm,
    _preview,
    _resolve_in,
    _resolve_out,
    get_client,
    mcp,
)

from ..run.live import fields_of_run, load_into_controls
from ..run.run_settings import project_setting


def has_components(model: dict[str, Any]) -> bool:
    """Whether a parsed file holds a model: rows on a sheet other than the time axis and Ragnarok's own."""
    return any(rows for name, rows in model.items() if name not in ("snapshots", "network") and not name.startswith("RAGNAROK_"))


def _notes(out: dict[str, Any]) -> dict[str, list[str]]:
    """What the reader of an imported file has to tell, for the answer of the tool."""
    return {"notes": notes} if (notes := out.get("notes")) else {}


def _left_out(client: Any) -> dict[str, list[str]]:
    """What the last exported file does not hold of the project, for the answer of the tool."""
    return {"leftOut": missing} if (missing := getattr(client, "last_left_out", None)) else {}


@mcp.tool(
    annotations=_EXPORT_ANN,
    description="Export the CURRENT working model to a file: format ∈ netcdf | hdf5 | project. netcdf/hdf5 write a PyPSA-native binary (shareable with any PyPSA tooling); project writes a re-importable Ragnarok Project .zip (pass the solved 'result' bundle to embed outputs, else inputs only). 'dest' overrides the path. netcdf/hdf5 hold the model as the workbook does: costs are not recalculated and the run settings are not in the file; 'options' takes exportStandardTypes, netcdfCompression and netcdfFloat32 (pypsa_io_capabilities). A project file also states a discount rate, carbon price and constraints: the project's own, unless discount_rate or carbon_price is given. Returns the written path and byte size, and leftOut: what of the project a netcdf/hdf5 file cannot hold (settings, Ragnarok sheets, columns PyPSA does not know). Does not change the model.",
)
async def export_model(
    format: str = "netcdf",
    dest: str | None = None,
    result: dict[str, Any] | None = None,
    discount_rate: float | None = None,
    carbon_price: float | None = None,
    options: dict[str, Any] | None = None,
) -> Any:
    aliases = {
        "nc": "netcdf", "netcdf": "netcdf", "cdf": "netcdf",
        "h5": "hdf5", "hdf5": "hdf5",
        "project": "project", "zip": "project",
    }
    fmt = aliases.get(format.lower())
    if fmt is None:
        return {"error": "format must be netcdf | hdf5 | project."}
    scenario: dict[str, Any] = {}
    if fmt == "project":
        stated = {"discountRate": discount_rate, "carbonPrice": carbon_price, "constraints": None}
        scenario = {key: await project_setting(key) if value is None else value for key, value in stated.items()}
        scenario = {key: value for key, value in scenario.items() if value is not None}
    client = get_client()
    data, suggested = await client.export_model_file(fmt, result=result, scenario=scenario, options=options)
    default = {
        "netcdf": "ragnarok_network.nc",
        "hdf5": "ragnarok_network.h5",
        "project": "ragnarok_project.zip",
    }[fmt]
    out = _resolve_out(dest, suggested or default)
    out.write_bytes(data)
    return {"status": "exported", "path": str(out), "bytes": len(data), "format": fmt, **_left_out(client)}


@mcp.tool(
    annotations=_MUT,
    description="Import a Ragnarok project from disk: a project file .db (model + every app setting; opens as the working project), a Project .zip or a workbook .xlsx. persist=false loads it as the working model (like File→Open: overwrites the current model, and the run controls the file states become the live ones); when the file holds results they are also stored as a History run, named in `run`. notes names the sheets that were not read because no sheet of a model has that name. costBasisMigration tells what was converted in a file with overnight costs of the older kind. persist=true stores it as a History run instead (leaves the working model untouched, openable with full analytics). Gates like a model swap — re-call with confirm=true to apply.",
)
async def import_project(path: str, persist: bool = False, confirm: bool = False) -> Any:
    src = _resolve_in(path)
    if not src.exists():
        return {"error": f"file not found: {src}"}
    if _needs_confirm(cheap=False) and not confirm:
        effect = (
            f"Store {src.name} as a History run."
            if persist
            else f"Load {src.name} as the working model (overwrites the current model)."
        )
        return _preview(effect, {"path": str(src), "persist": persist})
    client = get_client()
    if src.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
        if persist:
            return {"error": "a project.db opens as the working project; persist=true (History) takes a .zip or .xlsx."}
        out = await client.open_project_file(src.read_bytes(), src.name)
        meta = out.get("meta") or {}
        return {
            "status": "loaded", "sheets": [s.get("name") for s in meta.get("sheets", [])],
            "filename": meta.get("filename"), "settings": len(out.get("appState") or {}),
        }
    out = await client.import_project_file(src.read_bytes(), src.name, persist=persist)
    if persist:
        return {"status": "stored", "run": out.get("name"), "meta": out.get("meta"), **_notes(out)}
    model = out.get("model") or {}
    if not has_components(model) and not any(name.startswith("RAGNAROK_") for name in model):
        return {"error": f"{src.name} holds no component rows, so the working model was not replaced.", "sheets": sorted(model), "run": out.get("runName")}
    await client.save_model(model, filename=str(out.get("filename") or src.name))
    result = {"status": "loaded", "sheets": sorted(model), "filename": out.get("filename"), "run": out.get("runName"), **_notes(out)}
    if out.get("costBasisMigration"):
        result["costBasisMigration"] = out["costBasisMigration"]
    # A file with its own settings sheet has them applied by the server on save.
    controls = fields_of_run(out.get("scenario"), out.get("options"))
    if controls and "RAGNAROK_RunSettings" not in model:
        result["runWindow"] = await load_into_controls(controls)
    return result


@mcp.tool(
    annotations=_RO,
    description="How to make a Ragnarok project file (project.db) — read this before building one for Ragnarok from another tool or MCP server (VOID, a script, a data pipeline). Returns the format specification (docs/project-file.md: SQLite layout, sheet names and kinds, PyPSA units, the RAGNAROK_* sheets, the app-state settings, the run file) and the steps: assemble {sheet: rows}, then build_project_file to write the .db, import_project to open it.",
)
async def describe_project_file() -> Any:
    guide = await get_client().project_file_guide()
    return {
        **guide,
        "steps": [
            "1. Assemble the model as {sheet: rows}: 'snapshots' [{snapshot}], component sheets ('buses', 'generators', 'loads', ...) one row per component with PyPSA attribute names and units, series '<component>-<attr>' one row per snapshot {snapshot, <component name>: value}.",
            "2. Optional: module sheets (RAGNAROK_FuelPrices, RAGNAROK_CarrierOutputCap, ...) and settings as app_state {key: value} (copy the keys from get_app_state of a project set up in the GUI).",
            "3. build_project_file(model, dest, app_state) writes the .db with Ragnarok's own writer (schema stamped, catalog and sections filled).",
            "4. import_project(dest) opens it as the working project; export_project_file saves the working project back to a .db.",
        ],
        "tools": ["build_project_file", "import_project", "export_project_file", "get_app_state", "set_app_state"],
    }


@mcp.tool(
    annotations=_EXPORT_ANN,
    description="Write a Ragnarok project file (.db) from a model WITHOUT touching the working project — how another tool or MCP server (VOID, a pipeline) authors a project for Ragnarok. model = {sheet: rows} in PyPSA names and units (describe_project_file has the format); app_state = settings {key: value} to carry; example = {label, description, order} to list it as a bundled example. 'dest' is the output path (default ragnarok_project.db). Returns the path, byte size and the sheets with their sections.",
)
async def build_project_file(
    model: dict[str, list[dict[str, Any]]],
    dest: str | None = None,
    app_state: dict[str, str] | None = None,
    filename: str = "",
    scenario_name: str = "",
    example: dict[str, Any] | None = None,
) -> Any:
    body = {"model": model, "appState": app_state, "filename": filename, "scenarioName": scenario_name, "example": example}
    data, suggested = await get_client().build_project_file(body)
    out = _resolve_out(dest, suggested or "ragnarok_project.db")
    out.write_bytes(data)
    return {"status": "built", "path": str(out), "bytes": len(data), "sheets": sorted(model)}


@mcp.tool(
    annotations=_EXPORT_ANN,
    description="Save the CURRENT working project as one project file (.db): the model plus every app setting (each module's options, run controls, plugin settings), the file the GUI saves and opens. 'dest' overrides the path. Does not change the project.",
)
async def export_project_file(dest: str | None = None) -> Any:
    data, suggested = await get_client().export_project_file()
    out = _resolve_out(dest, suggested or "ragnarok_project.db")
    out.write_bytes(data)
    return {"status": "exported", "path": str(out), "bytes": len(data)}


@mcp.tool(
    annotations=_EXPORT_ANN,
    description="Write the Ragnarok project TEMPLATE to disk: every input sheet a person or agent fills in, with its columns and without values - the model sheets, RAGNAROK_RunSettings (window, carbon price, discount rate, load shedding, rolling horizon, solver, currency, modules; a blank value = the project Settings) and RAGNAROK_PeriodBudgets (monthly / yearly energy or CO2 limits). format = xlsx (fill in Excel) or db (a project file). Fill in the data and settings, then import_project and submit_solve: it runs with the settings the file states. A bundled example that runs as it is: list_examples, load_example.",
)
async def get_project_template(dest: str | None = None, format: str = "xlsx") -> Any:  # noqa: A002
    fmt = format.lower().strip()
    if fmt not in ("xlsx", "db"):
        return {"error": "format must be xlsx or db."}
    data, suggested = await get_client().project_template(fmt)
    out = _resolve_out(dest, suggested or f"ragnarok_template.{fmt}")
    out.write_bytes(data)
    return {"status": "written", "path": str(out), "bytes": len(data), "format": fmt}


@mcp.tool(
    annotations=_EXPORT_ANN,
    description="Save / export the CURRENT working model to an Excel workbook (.xlsx), input-only — the GUI's Save / Save As: every input sheet incl. time series plus the Ragnarok config sheets, no result sheets. 'dest' overrides the path. Does not change the model.",
)
async def export_workbook(dest: str | None = None) -> Any:
    data, suggested = await get_client().export_workbook()
    out = _resolve_out(dest, suggested or "ragnarok_case.xlsx")
    out.write_bytes(data)
    return {"status": "exported", "path": str(out), "bytes": len(data)}


@mcp.tool(annotations=_RO, description="List the bundled example models (id, label, description). Load one with load_example.")
async def list_examples() -> Any:
    return await get_client().list_examples()


@mcp.tool(
    annotations=_MUT,
    description="Load an example model (sample network) as the working model (replaces the current model). Ids from list_examples. Re-call with confirm=true to apply.",
)
async def load_example(example_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Load example {example_id!r} (replaces the working model).", {"example_id": example_id})
    return {"status": "loaded", "meta": await get_client().load_example(example_id)}


# Tool areas (see catalogue.py).
declare_areas({
    "export_model": "files",
    "import_project": "files",
    "describe_project_file": "files",
    "build_project_file": "files",
    "export_project_file": "files",
    "get_project_template": "files",
    "export_workbook": "files",
    "list_examples": "files",
    "load_example": "files",
})
