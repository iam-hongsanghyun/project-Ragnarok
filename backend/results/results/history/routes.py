"""Stored runs: ``/api/runs``, their exports and ``/api/import/result``.

Every successful solve is persisted by the worker: the full bundle (model + result) is written to backend/data/runs via
run_store. The backend is the single source of truth for run history. These endpoints surface those runs in the History
tab: list lightweight metas, reopen a full bundle, download a human-readable xlsx on demand, or delete. Storing
server-side avoids the browser-tab OOM that a full-year xlsx export triggers client-side.

One router per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from starlette.background import BackgroundTask

from backend.app.hook_registry.table import use

from . import run_store
from .export_jobs import _EXPORT_PARTS, _discard_export_job, _export_jobs, _ExportJob, _run_export_job
from .import_results import _content_hash, _store_bundle_as_run
from .media_types import _XLSX_MEDIA_TYPE, _ZIP_MEDIA_TYPE

model_store = use("session.model_store")
_store_network_file = use("pypsa_io._store_network_file")
queue_files = use("queue.files")

router = APIRouter()
series_router = APIRouter()
manage_router = APIRouter()
files_router = APIRouter()
_export_tasks: set[asyncio.Task[Any]] = set()


@router.get("/api/runs")
def list_backend_runs() -> dict[str, Any]:
    """List every backend-stored run's lightweight meta, newest first."""
    return {"runs": run_store.list_runs()}


@router.get("/api/runs/{name}")
def get_backend_run(name: str) -> dict[str, Any]:
    """Return the full stored bundle for ``name`` (404 if missing).

    Heavy (model + every output series). Prefer the granular endpoints below —
    ``/analytics`` then ``/series/{sheet}`` on demand — to avoid freezing the tab.
    Kept for back-compat and as the lossless export source.
    """
    bundle = run_store.get_run(name)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    return bundle


@series_router.get("/api/runs/{name}/series/{sheet}")
def get_backend_run_series(
    name: str,
    sheet: str,
    start: int = 0,
    end: int | None = None,
    columns: str | None = None,
    max_points: int | None = Query(None, alias="maxPoints", ge=1),
    agg: str = "mean",
) -> dict[str, Any]:
    """Windowed + downsampled slice of a stored run's output time-series sheet."""
    cols = [c.strip() for c in columns.split(",") if c.strip()] if columns else None
    try:
        window = run_store.run_series_window(
            name, sheet, start=start, end=end, columns=cols, max_points=max_points, agg=agg
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if window is None:
        raise HTTPException(status_code=404, detail="Run series not found.")
    return window


@manage_router.get("/api/runs/{name}/model/sheet/{sheet}")
def get_backend_run_model_sheet(
    name: str, sheet: str, offset: int = 0, limit: int = 200
) -> dict[str, Any]:
    """One page of a stored run's INPUT model sheet (re-edit / import-project)."""
    page = run_store.run_model_sheet_page(name, sheet, offset=offset, limit=limit)
    if page is None:
        raise HTTPException(status_code=404, detail="Run model sheet not found.")
    return page


@manage_router.delete("/api/runs/{name}")
def delete_backend_run(name: str) -> dict[str, Any]:
    """Delete the bundle + meta sidecar for ``name``."""
    return {"deleted": run_store.delete_run(name)}


class RenameRunRequest(BaseModel):
    """Body for ``POST /api/runs/{name}/rename``."""

    newName: str = ""


@manage_router.post("/api/runs/{name}/rename")
def rename_backend_run(name: str, body: RenameRunRequest) -> dict[str, Any]:
    """Rename a stored run (file, identity, and display labels together).

    Guarded: unsafe names → 400, missing run → 404, name collision → 409.
    Returns the updated meta so the client can patch its list in place.
    """
    meta, err = run_store.rename_run(name, body.newName)
    if err == "unsafe":
        raise HTTPException(status_code=400, detail="Invalid run name.")
    if err == "not_found":
        raise HTTPException(status_code=404, detail="Stored run not found.")
    if err == "exists":
        raise HTTPException(status_code=409, detail="A run with that name already exists.")
    if err or meta is None:
        raise HTTPException(status_code=500, detail="Rename failed — see server logs.")
    return meta


class PromoteRunRequest(BaseModel):
    """Body for ``POST /api/runs/{name}/promote``."""

    sessionId: str = "default"


@manage_router.post("/api/runs/{name}/promote")
def promote_run_to_session(name: str, body: PromoteRunRequest) -> dict[str, Any]:
    """Make a stored run the editable working model — SERVER-SIDE.

    The History "Import project" fast path. Copies the run's input model
    (static sheets + input time-series) straight from the run db into the
    session, so a full year of series never travels DB → browser → session (the
    old path fetched the whole bundle, cloned it, then re-pushed it — doubled).
    The editor rehydrates static-only and pages the series on demand. Returns
    the session meta plus the run's scenario / window so the client can restore
    constraints + run controls without a second heavy fetch.
    """
    data = run_store.get_run_model(name)
    if data is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    model = data.get("model") or {}
    scenario = data.get("scenario") or {}
    options = data.get("options") or {}
    filename = str(options.get("filename") or data.get("filename") or f"{name}.xlsx")
    build_version_of = use("network_engine.build_version_of")

    try:
        # A run stored before the cost basis was stamped holds an OVERNIGHT capital_cost: migrate it once, at
        # the run's own discount rate, as it becomes the editable working model (the notice is in meta).
        raw_rate = scenario.get("discountRate")
        meta = model_store.save_model(
            body.sessionId, model, filename=filename, scenario_name=str(scenario.get("label") or ""),
            legacy_origin=build_version_of(model, options) is None,
            discount_rate=float(raw_rate) if isinstance(raw_rate, (int, float)) else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "meta": meta,
        "scenario": scenario,
        "snapshotStart": data.get("snapshotStart") if data.get("snapshotStart") is not None else options.get("snapshotStart"),
        "snapshotEnd": data.get("snapshotEnd") if data.get("snapshotEnd") is not None else options.get("snapshotEnd"),
        "snapshotWeight": data.get("snapshotWeight") if data.get("snapshotWeight") is not None else options.get("snapshotWeight"),
        "filename": filename,
    }


@manage_router.post("/api/exports")
async def create_export_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Start a background export build; returns ``{jobId}`` for status polling.

    Body: ``{name, kind: 'xlsx'|'package', parts?: [...]}``. ``parts`` (a subset
    of metadata/model/result) applies to xlsx; the package always ships all
    three artefacts.
    """
    name = str(payload.get("name") or "")
    kind = str(payload.get("kind") or "xlsx").lower()
    if kind not in ("xlsx", "package"):
        raise HTTPException(status_code=400, detail="kind must be 'xlsx' or 'package'.")
    if not run_store.run_exists(name):
        raise HTTPException(status_code=404, detail="Stored run not found.")

    if kind == "package":
        parts: tuple[str, ...] = _EXPORT_PARTS
        filename = f"{name}.zip"
    else:
        raw = payload.get("parts")
        chosen = (
            {str(p).strip().lower() for p in raw if str(p).strip()}
            if isinstance(raw, list) and raw
            else set(_EXPORT_PARTS)
        )
        if not chosen <= set(_EXPORT_PARTS):
            raise HTTPException(status_code=400, detail=f"parts must be a subset of {list(_EXPORT_PARTS)}.")
        parts = tuple(p for p in _EXPORT_PARTS if p in chosen)
        filename = f"{name}.xlsx"

    job = _ExportJob(
        id=str(uuid.uuid4()),
        run_name=name,
        kind=kind,
        parts=parts,
        filename=filename,
        created_at=queue_files._now_iso(),
        created_mono=time.monotonic(),
    )
    _export_jobs[job.id] = job
    task = asyncio.create_task(_run_export_job(job))
    _export_tasks.add(task)
    task.add_done_callback(_export_tasks.discard)
    return {"jobId": job.id, **job.to_dict()}


@manage_router.get("/api/exports/{job_id}")
def get_export_job(job_id: str) -> dict[str, Any]:
    """Poll an export job's status (pending / running / ready / error)."""
    job = _export_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Export job not found (it may have expired).")
    return job.to_dict()


@manage_router.get("/api/exports/{job_id}/download")
def download_export_job(job_id: str) -> Response:
    """Stream a ready export, then delete its artefact + registry entry."""
    job = _export_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Export job not found (it may have expired).")
    if job.status == "error":
        raise HTTPException(status_code=500, detail=job.error or "Export failed.")
    if job.status != "ready" or job.file_path is None or not job.file_path.exists():
        raise HTTPException(status_code=409, detail="Export is not ready yet.")
    media_type = _ZIP_MEDIA_TYPE if job.kind == "package" else _XLSX_MEDIA_TYPE
    return FileResponse(
        path=job.file_path,
        media_type=media_type,
        filename=job.filename,
        # Delete the artefact (and forget the job) only after the bytes are
        # flushed to the client.
        background=BackgroundTask(_discard_export_job, job_id),
    )


@files_router.post("/api/import/result")
async def import_result(file: UploadFile) -> dict[str, Any]:
    """Import a RESULT-bearing file as a persistent History entry (model + results).

    Accepts:

    * a **Ragnarok project ``.zip``** (or an ``.xlsx`` carrying the embedded
      bundle) — the full model **and** its solved results round-trip verbatim
      from the canonical bundle, so summary / carrier mix / dispatch are
      preserved exactly as they were exported (no re-derivation);
    * a **solved PyPSA network** (``.nc`` / ``.h5``): the model and the stored solution
      (``p_nom_opt``, ``generators_t.p``, prices ...) become a run, single- or
      multi-period;
    * a **bare results ``.xlsx``** (third-party model, plugin output,
      hand-assembled table) — sheets are mapped to the canonical result schema
      (``outputs.static`` / ``outputs.series``) and the analytics the Result
      view renders are DERIVED from the stored outputs (network rebuilt + the
      outputs injected + the same extraction helpers a solve uses).

    Either way it persists via ``run_store.store_run(origin="xlsx_import")`` —
    so the result lands in History, opens with full analytics, is comparable
    like any solved run, and survives refresh / restart. Returns the new run's
    name. Distinct from :func:`import_project_load`, which only loads a project
    into the editor without persisting.
    """
    project_workbook = use("project_file.workbook")

    raw = await file.read()
    filename = file.filename or "imported_result.xlsx"
    if not filename.lower().endswith((".xlsx", ".xls", ".zip", ".nc", ".h5", ".hdf5")):
        raise HTTPException(
            status_code=400, detail="Result import expects an .xlsx / .xls / .zip / .nc / .h5 file."
        )

    def _parse_and_store() -> dict[str, Any] | None:
        digest = _content_hash(raw)
        existing = run_store.find_run_by_content_hash(digest)
        if existing is not None:  # same file again: return its run, store nothing
            return existing
        if filename.lower().endswith((".nc", ".h5", ".hdf5")):
            return _store_network_file(raw, filename)
        # Handles both a project package (.zip / embedded-bundle .xlsx -> full
        # model+results verbatim) and a bare workbook (reconstruct outputs).
        return _store_bundle_as_run(
            project_workbook.import_bundle_from_upload(raw, filename), filename, content_hash=digest
        )

    try:
        meta = await asyncio.to_thread(_parse_and_store)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Result import failed: {exc}") from exc
    if meta is None:
        raise HTTPException(status_code=500, detail="Imported result could not be stored.")
    return {"meta": meta, "name": meta.get("name")}


@files_router.get("/api/runs/{name}/xlsx")
def download_backend_run_xlsx(name: str, parts: str = "metadata,model,result") -> Response:
    """Build and return the export xlsx for stored run ``name`` (explicit export).

    Excel is never auto-written — this endpoint derives the workbook from the
    canonical bundle ON each download. ``parts`` selects the sheet groups
    (comma-separated subset of ``metadata``/``model``/``result``; default all),
    mirroring the Export dialog's checkboxes. The full default selection stays
    PyPSA-import-ready.
    """
    chosen = {p.strip().lower() for p in parts.split(",") if p.strip()}
    valid = {"metadata", "model", "result"}
    if not chosen or not chosen <= valid:
        raise HTTPException(status_code=400, detail=f"parts must be a subset of {sorted(valid)}.")
    data = run_store.run_to_xlsx(
        name,
        include_meta="metadata" in chosen,
        include_model="model" in chosen,
        include_result="result" in chosen,
    )
    if data is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    return Response(
        content=data,
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'},
    )


@files_router.get("/api/runs/{name}/package")
def download_backend_run_package(name: str) -> Response:
    """Return a Ragnarok Project ``.zip`` for stored run ``name``.

    Packs ALL THREE artefacts — ``<name>.json`` (canonical bundle),
    ``<name>.meta.json`` (sidecar), ``<name>.xlsx`` (readable workbook) — from
    the files on disk. This is the export to share / re-import; the bare
    ``/xlsx`` endpoint is only for quick viewing in Excel.
    """
    data = run_store.run_to_package(name)
    if data is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    return Response(
        content=data,
        media_type=_ZIP_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{name}.zip"'},
    )
