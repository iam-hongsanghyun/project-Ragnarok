"""PyPSA-native file I/O and grid-model importers (P18, P41, P42, P43).

* ``POST /api/import/pypsa-excel``    -- PyPSA Excel workbook -> model (``import_from_excel``)
* ``POST /api/import/pypsa-csv``      -- zip of a PyPSA CSV folder -> model
* ``POST /api/import/matpower``       -- MATPOWER ``.m`` / ``.mat`` case -> model
* ``POST /api/import/pandapower``     -- pandapower JSON net -> model (optional dependency)
* ``POST /api/export/pypsa-excel``    -- working model -> PyPSA Excel (``export_to_excel``)
* ``POST /api/export/pypsa-csv``      -- working model -> zip of a CSV folder
* ``POST /api/export/netcdf``, ``/api/export/hdf5``, ``/api/import/netcdf``, ``/api/import/hdf5`` -- PyPSA's binary formats

Export bodies are a ``RunPayload``; the options
``exportStandardTypes`` / ``netcdfCompression`` / ``netcdfFloat32`` are read here
and by the netCDF/HDF5 exporters.
"""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

from . import pandapower_env, pypsa_io
from .network_files import _model_payload_to_network, _read_network_file, _store_network, file_headers, left_out

RunOption = use("options.RunOption")
register_options = use("options.register_options")
_content_hash = use("history._content_hash")

network_files_router = APIRouter()


@network_files_router.post("/api/export/netcdf")
async def export_netcdf(payload: RunPayload) -> Response:
    """Return the model as a PyPSA-native netCDF file."""
    try:
        network = _model_payload_to_network(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"netCDF build failed: {exc}") from exc
    with tempfile.NamedTemporaryFile(suffix=".nc", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        from .pypsa_io import netcdf_export_kwargs

        network.export_to_netcdf(str(path), **netcdf_export_kwargs(payload.options))
        data = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type="application/x-netcdf",
        headers=file_headers("ragnarok_network.nc", left_out(payload, network)),
    )


@network_files_router.post("/api/export/hdf5")
async def export_hdf5(payload: RunPayload) -> Response:
    """Return the model as a PyPSA-native HDF5 file."""
    try:
        network = _model_payload_to_network(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"HDF5 build failed: {exc}") from exc
    with tempfile.NamedTemporaryFile(suffix=".h5", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        network.export_to_hdf5(str(path), export_standard_types=bool((payload.options or {}).get("exportStandardTypes")))
        data = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type="application/x-hdf5",
        headers=file_headers("ragnarok_network.h5", left_out(payload, network)),
    )


def _model_of(network: Any) -> dict[str, Any]:
    """The workbook of an imported network. Raises ``ValueError`` for a network without a component: it would replace a model with nothing."""
    model = pypsa_io.model_from_network(network)
    if not any(rows for name, rows in model.items() if name not in ("snapshots", "network")):
        raise ValueError("the file holds no component rows.")
    return model


async def _import_network(file: UploadFile, kind: str) -> dict[str, Any]:
    raw = await file.read()
    filename = file.filename or f"imported_network.{kind}"

    def _load() -> tuple[dict[str, Any], dict[str, Any] | None]:
        network = _read_network_file(raw, filename)
        model = _model_of(network)
        # A network written after a solve carries its solution: store it as a run so
        # the results are served by the run routes (see `_store_bundle_as_run`).
        # One without a solution is an input-only case and stores nothing.
        try:
            meta = _store_network(network, filename, _content_hash(raw))
        except ValueError:
            meta = None
        return model, meta

    label = "netCDF" if kind == "nc" else "HDF5"
    try:
        model, meta = await asyncio.to_thread(_load)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"{label} import failed: {exc}") from exc
    return {"model": model, "runName": meta.get("name") if meta else None}


@network_files_router.post("/api/import/netcdf")
async def import_netcdf(file: UploadFile) -> dict[str, Any]:
    """Accept a PyPSA-native netCDF upload; return the model JSON (+ ``runName`` if solved).

    A file written after ``optimize`` carries its solution; that is stored as a run
    (``origin="netcdf_import"``) and ``runName`` names it - the browser reads the
    results from the run routes. An unsolved file returns ``runName: null``.
    """
    return await _import_network(file, "nc")


@network_files_router.post("/api/import/hdf5")
async def import_hdf5(file: UploadFile) -> dict[str, Any]:
    """Accept a PyPSA-native HDF5 upload; same contract as :func:`import_netcdf`."""
    return await _import_network(file, "h5")


router = APIRouter(tags=["pypsa-io"])


_EXPORT_READER = "backend/file/files/pypsa_io/pypsa_io.py (export options), backend/file/files/pypsa_io/routes.py (netCDF/HDF5 export)"
register_options(
    [
        RunOption(
            "options.exportStandardTypes", "boolean",
            "Write PyPSA's standard line/transformer types into the exported file (all four export formats).",
            False, reader=_EXPORT_READER, source="api", group="export",
        ),
        RunOption(
            "options.netcdfCompression", "boolean | integer | object",
            "netCDF compression: true = zlib level 4, an integer 1-9 = that zlib level, or an "
            "xarray encoding dict such as {\"zlib\": true, \"complevel\": 5}.",
            None, reader=_EXPORT_READER, source="api", group="export",
        ),
        RunOption(
            "options.netcdfFloat32", "boolean",
            "Store netCDF floats as float32 (smaller file, ~7 significant digits).",
            False, reader=_EXPORT_READER, source="api", group="export",
        ),
    ]
)


async def _import(builder, data: bytes, label: str) -> Any:
    try:
        network = await asyncio.to_thread(builder, data)
        model = await asyncio.to_thread(_model_of, network)
    except pandapower_env.PandapowerSettingUp as exc:
        # 202, not an error: the isolated pandapower env is being built (first use, ~1 min).
        # The model is untouched; the client retries the same request.
        return JSONResponse(
            status_code=202,
            content={
                "detail": str(exc),
                "status": "setting_up",
                "retryAfterSeconds": exc.retry_after_s,
                "pandapowerSetup": exc.status,
            },
            headers={"Retry-After": str(exc.retry_after_s)},
        )
    except pandapower_env.PandapowerUnavailable as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"{label} import failed: {exc}") from exc
    notes = (getattr(network, "meta", None) or {}).get("ragnarok_import_notes") or []
    return {"model": model, **({"notes": notes} if notes else {})}


@router.post("/api/import/pypsa-excel")
async def import_pypsa_excel(file: UploadFile, skipTime: bool = Query(False)) -> dict[str, Any]:
    """Import a PyPSA-native Excel workbook through ``Network.import_from_excel``."""
    data = await file.read()
    return await _import(lambda d: pypsa_io.network_from_excel(d, skip_time=skipTime), data, "PyPSA Excel")


@router.post("/api/import/pypsa-csv")
async def import_pypsa_csv(file: UploadFile, skipTime: bool = Query(False)) -> dict[str, Any]:
    """Import a zip of a PyPSA CSV folder through ``Network.import_from_csv_folder``."""
    data = await file.read()
    return await _import(lambda d: pypsa_io.network_from_csv_zip(d, skip_time=skipTime), data, "PyPSA CSV")


@router.post("/api/import/matpower")
async def import_matpower(
    file: UploadFile, overwriteZeroSNom: float | None = Query(None)
) -> dict[str, Any]:
    """Import a MATPOWER ``.m``/``.mat`` case via ``Network.import_from_pypower_ppc``."""
    data = await file.read()
    name = file.filename or "case.m"
    return await _import(
        lambda d: pypsa_io.network_from_matpower(d, name, overwrite_zero_s_nom=overwriteZeroSNom),
        data,
        "MATPOWER",
    )


@router.post("/api/import/pandapower")
async def import_pandapower(
    file: UploadFile,
    extraLineData: bool = Query(False),
    usePandapowerIndex: bool = Query(False),
) -> dict[str, Any]:
    """Import a pandapower JSON net via ``Network.import_from_pandapower_net``.

    The first call builds the isolated pandapower environment in the background and
    answers 202 ``{"status": "setting_up", "retryAfterSeconds": N}``; retry the same
    request after N seconds. 501 means setup failed or is disabled (``detail`` says
    why and names the log).
    """
    data = await file.read()
    return await _import(
        lambda d: pypsa_io.network_from_pandapower_json(
            d.decode("utf-8", errors="replace"),
            extra_line_data=extraLineData,
            use_pandapower_index=usePandapowerIndex,
        ),
        data,
        "pandapower",
    )


@router.get("/api/import/pypsa-io/capabilities")
async def pypsa_io_capabilities() -> dict[str, Any]:
    """Which PyPSA-native import/export paths this backend offers."""
    return {
        "import": ["pypsa-excel", "pypsa-csv", "matpower", "pandapower"],
        "export": ["netcdf", "hdf5", "pypsa-excel", "pypsa-csv"],
        "pandapowerInstalled": pypsa_io.pandapower_available(),
        "pandapowerSetup": pandapower_env.status(),
        "exportOptions": ["exportStandardTypes", "netcdfCompression", "netcdfFloat32"],
    }


async def _export(payload: RunPayload, fmt: str) -> Response:
    from . import network_files

    try:
        network = await asyncio.to_thread(network_files._model_payload_to_network, payload)
        data, media, filename = await asyncio.to_thread(
            pypsa_io.export_network_bytes, network, fmt, payload.options or {}
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"{fmt} export failed: {exc}") from exc
    return Response(
        content=data,
        media_type=media,
        headers=file_headers(filename, network_files.left_out(payload, network)),
    )


@router.post("/api/export/pypsa-excel")
async def export_pypsa_excel(payload: RunPayload) -> Response:
    """Return the model as a PyPSA-native Excel workbook (``Network.export_to_excel``)."""
    return await _export(payload, "excel")


@router.post("/api/export/pypsa-csv")
async def export_pypsa_csv(payload: RunPayload) -> Response:
    """Return the model as a zip of a PyPSA CSV folder (``Network.export_to_csv_folder``)."""
    return await _export(payload, "csv")
