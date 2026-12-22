"""``/api/export/netcdf``, ``/api/export/hdf5``, ``/api/import/netcdf`` and ``/api/import/hdf5``."""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import Response

from ....pypsa.network.serialize import network_to_model as _network_to_model_json
from ...core.session.payloads import RunPayload
from ...run.store.import_results import _content_hash
from .network_files import _model_payload_to_network, _read_network_file, _store_network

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
        from ....pypsa.network.pypsa_io import netcdf_export_kwargs

        network.export_to_netcdf(str(path), **netcdf_export_kwargs(payload.options))
        data = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type="application/x-netcdf",
        headers={"Content-Disposition": 'attachment; filename="ragnarok_network.nc"'},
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
        headers={"Content-Disposition": 'attachment; filename="ragnarok_network.h5"'},
    )


async def _import_network(file: UploadFile, kind: str) -> dict[str, Any]:
    raw = await file.read()
    filename = file.filename or f"imported_network.{kind}"

    def _load() -> tuple[dict[str, Any], dict[str, Any] | None]:
        network = _read_network_file(raw, filename)
        model = _network_to_model_json(network)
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
