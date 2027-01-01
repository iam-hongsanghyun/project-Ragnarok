"""PyPSA-native I/O tools: netCDF, HDF5, PyPSA Excel and CSV, MATPOWER and pandapower (P41-P43).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``import_network``         - WRITE/GATE: a netCDF or HDF5 network file.
* ``import_pypsa_native``    - WRITE/GATE: PyPSA Excel, CSV-folder zip, MATPOWER or pandapower file.
* ``export_pypsa_native``    - read-only export: PyPSA Excel or CSV-folder zip.
* ``pypsa_io_capabilities``  - read-only: which paths exist (is pandapower installed?).

netCDF / HDF5 export options go through the existing ``export_model`` tool's
``options`` argument: ``exportStandardTypes`` (bool), ``netcdfCompression``
(true | 1-9 | {"zlib": true, "complevel": n}), ``netcdfFloat32`` (bool).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.client import RagnarokSettingUp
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

from .project_file import _left_out, has_components

_KIND_BY_SUFFIX = {".xlsx": "pypsa-excel", ".xls": "pypsa-excel", ".zip": "pypsa-csv",
                   ".m": "matpower", ".mat": "matpower", ".json": "pandapower"}


@mcp.tool(
    annotations=_MUT,
    description=(
        "Import a PyPSA-native or grid-model file INTO the working model through PyPSA's own importers. "
        "kind (inferred from the extension when omitted): 'pypsa-excel' (.xlsx, Network.import_from_excel), "
        "'pypsa-csv' (.zip of a PyPSA CSV folder), 'matpower' (.m or .mat case via import_from_pypower_ppc; "
        "overwrite_zero_s_nom replaces zero branch ratings), 'pandapower' (.json net from pandapower.to_json; read by "
        "pandapower in an isolated venv - see pypsa_io_capabilities.pandapowerInstalled; extra_line_data and "
        "use_pandapower_index map to PyPSA's import_from_pandapower_net). replace=true swaps the working model, false merges sheets over it. "
        "pandapower is set up automatically on first use (one-time, about a minute): while that runs the call returns "
        "status='setting_up' with retry_after_seconds and the working model is NOT changed - wait that many seconds and "
        "call again with the same arguments (confirm=true included). status='applied' means the import is in the model. "
        "Gates like a model swap - re-call with confirm=true."
    ),
)
async def import_pypsa_native(
    path: str,
    kind: str | None = None,
    replace: bool = True,
    overwrite_zero_s_nom: float | None = None,
    skip_time: bool = False,
    extra_line_data: bool = False,
    use_pandapower_index: bool = False,
    confirm: bool = False,
) -> Any:
    src: Path = _resolve_in(path)
    kind = kind or _KIND_BY_SUFFIX.get(src.suffix.lower())
    if kind not in ("pypsa-excel", "pypsa-csv", "matpower", "pandapower"):
        return {"error": "kind must be pypsa-excel | pypsa-csv | matpower | pandapower (or use a .xlsx/.zip/.m/.mat/.json file)."}
    if not src.exists():
        return {"error": f"file not found: {src}"}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Import {src.name} as {kind} ({'replace' if replace else 'merge'}).",
            {"path": str(src), "kind": kind, "replace": replace},
        )
    client = get_client()
    params: dict[str, Any] = {}
    if kind in ("pypsa-excel", "pypsa-csv") and skip_time:
        params["skipTime"] = "true"
    if kind == "matpower" and overwrite_zero_s_nom is not None:
        params["overwriteZeroSNom"] = overwrite_zero_s_nom
    if kind == "pandapower":
        if extra_line_data:
            params["extraLineData"] = "true"
        if use_pandapower_index:
            params["usePandapowerIndex"] = "true"
    try:
        model = await client.import_pypsa_file(kind, src.read_bytes(), src.name, params)
    except RagnarokSettingUp as exc:
        return {"status": "setting_up", "kind": kind, "source": src.name, "model_changed": False,
                "retry_after_seconds": exc.retry_after_s, "message": exc.message, "setup": exc.setup}
    if replace and not has_components(model):
        return {"error": f"{src.name} holds no component rows, so the working model was not replaced."}
    if replace:
        await client.save_model(model, filename=src.name)
    else:
        await client.merge_sheets(model)
    notes = getattr(client, "last_import_notes", None)
    return {"status": "applied", "mode": "replace" if replace else "merge", "kind": kind, **({"notes": notes} if notes else {}),
            "sheets": sorted(model), "rowsPerSheet": {name: len(rows) for name, rows in model.items()}, "source": src.name}


@mcp.tool(
    annotations=_EXPORT_ANN,
    description=(
        "Export the CURRENT working model as a PyPSA-native Excel workbook (kind='excel', "
        "Network.export_to_excel) or a zip of a PyPSA CSV folder (kind='csv', export_to_csv_folder). "
        "export_standard_types=true also writes the line/transformer type catalogues so the file is self-contained. "
        "For netCDF/HDF5 use export_model (options exportStandardTypes, netcdfCompression, netcdfFloat32). "
        "Costs are written as the workbook holds them; the run settings (window, carbon price, constraints) are not part of a PyPSA file, and leftOut names what else of the project is not in it. Does not change the model."
    ),
)
async def export_pypsa_native(
    kind: str = "excel",
    dest: str | None = None,
    export_standard_types: bool = False,
) -> Any:
    ep = {"excel": "pypsa-excel", "xlsx": "pypsa-excel", "csv": "pypsa-csv", "zip": "pypsa-csv"}.get(kind.lower())
    if ep is None:
        return {"error": "kind must be excel | csv."}
    client = get_client()
    data, suggested = await client.export_pypsa_native(ep, options={"exportStandardTypes": export_standard_types})
    out = _resolve_out(dest, suggested or ("ragnarok_pypsa_network.xlsx" if ep == "pypsa-excel" else "ragnarok_pypsa_csv.zip"))
    out.write_bytes(data)
    return {"status": "exported", "path": str(out), "bytes": len(data), "kind": kind, **_left_out(client)}


@mcp.tool(
    annotations=_RO,
    description=(
        "Which PyPSA-native import/export paths the backend offers, the netCDF export option keys, and the state of the "
        "isolated pandapower environment (.venv-pandapower): pandapowerSetup.state is ready | setting_up | absent | failed | disabled. "
        "setting_up means the first pandapower import is building it (about a minute) - wait retry_after_seconds, then retry the import; "
        "failed means read pandapowerSetup.error and pandapowerSetup.log."
    ),
)
async def pypsa_io_capabilities() -> Any:
    return await get_client().pypsa_io_capabilities()


@mcp.tool(
    annotations=_MUT,
    description="Import a PyPSA-native netCDF (.nc) or HDF5 (.h5) file from disk INTO the working model (format inferred from the extension). replace=true swaps the whole working model; replace=false merges the imported sheets over it. The results of a solved file are stored as a History run, named in `run`. This overwrites session state, so it gates like a model swap — re-call with confirm=true to apply.",
)
async def import_network(path: str, replace: bool = True, confirm: bool = False) -> Any:
    src = _resolve_in(path)
    suffix = src.suffix.lower()
    fmt = (
        "netcdf" if suffix in (".nc", ".netcdf", ".cdf")
        else "hdf5" if suffix in (".h5", ".hdf5", ".he5")
        else None
    )
    if fmt is None:
        return {"error": f"unrecognised extension {suffix!r}; expected .nc/.netcdf or .h5/.hdf5."}
    if not src.exists():
        return {"error": f"file not found: {src}"}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Import {src.name} into the working model ({'replace' if replace else 'merge'}).",
            {"path": str(src), "format": fmt, "replace": replace},
        )
    client = get_client()
    out = await client.import_network_file(fmt, src.read_bytes(), src.name)
    model = out.get("model") or {}
    if replace and not has_components(model):
        return {"error": f"{src.name} holds no component rows, so the working model was not replaced.", "run": out.get("runName")}
    if replace:
        await client.save_model(model, filename=src.name)
    else:
        await client.merge_sheets(model)
    return {
        "status": "applied",
        "mode": "replace" if replace else "merge",
        "sheets": sorted(model),
        "source": src.name,
        "run": out.get("runName"),
    }


# Tool areas (see catalogue.py).
declare_areas({
    "import_pypsa_native": "files",
    "export_pypsa_native": "files",
    "pypsa_io_capabilities": "files",
    "import_network": "files",
})
