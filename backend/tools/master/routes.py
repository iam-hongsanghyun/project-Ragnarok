"""``/api/session/master`` — the stored master model + the derive-by-filter step.

The *master* is a full (typically multi-year) model imported once from an Excel
project and kept in its own store slot beside the working model. The working
model on the Model page stays exactly what it is today; the master is a source
you **derive** working models from:

    POST   /api/session/master/import    -> {meta, years}   (upload .xlsx/.zip)
    GET    /api/session/master/meta      -> meta + years | {}
    GET    /api/session/master/distinct  -> unique values of one column
    POST   /api/session/master/derive    -> filter master -> replace working model
    POST   /api/session/master/clear     -> {cleared}

Storage costs nothing new: both store backends are fully ``session_id``-keyed,
so the master simply lives under ``<session>__master`` (one extra ``project.db``
next to the session's own). Filtering itself is pure —
:mod:`backend.tools.master.derive`.
"""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, UploadFile
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from . import derive as model_derive

sqlite_store = use("session.sqlite_store")
model_store = use("session.model_store")
dates = use("project_settings.dates")

router = APIRouter(prefix="/api/session/master", tags=["master"])

MASTER_SUFFIX = "__master"


def master_id(session_id: str) -> str:
    """Store slot of the master model belonging to ``session_id``."""
    return f"{session_id}{MASTER_SUFFIX}"


def _master_summary(session_id: str, first_month: int = 1) -> dict[str, Any]:
    """Master meta + the year list the derive dialog needs (cheap: snapshots only)."""
    meta = model_store.get_meta(master_id(session_id))
    if not meta:
        return {}
    page = model_store.get_sheet_page(master_id(session_id), "snapshots", offset=0, limit=10_000_000)
    years = model_derive.snapshot_years({"snapshots": page.get("rows", [])}, first_month) if page else []
    return {**meta, "years": years}


@router.post("/import")
async def import_master(file: UploadFile, session_id: str = Query("default", alias="session_id")) -> dict:
    """Parse an uploaded project (.db / .zip / .xlsx) and store it as the master.

    The working model is NOT touched — importing a master only fills the slot
    the derive step reads from. Replaces any previous master.
    """
    project_workbook = use("project_file.workbook")

    raw = await file.read()
    filename = file.filename or "master.xlsx"

    def _parse_and_store() -> dict[str, Any]:
        if raw.startswith(b"SQLite format 3\x00"):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "master.db"
                path.write_bytes(raw)
                model = sqlite_store.read_file(path)
        else:
            model = project_workbook.import_bundle_from_upload(raw, filename).get("model") or {}
        if not model_derive.component_sheets(model):
            raise ValueError(
                f"{filename}: no component sheets found. Expected sheets like "
                '"buses", "generators", "loads".'
            )
        model = dates.read_model(model, model_store.get_app_state(session_id))
        return model_store.save_model(master_id(session_id), model, filename=filename)

    # Parsing + storing a multi-year workbook is heavy synchronous CPU work —
    # keep it off the event loop (same rationale as /api/import/project/load).
    try:
        await asyncio.to_thread(_parse_and_store)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Master import failed: {exc}") from exc
    return _master_summary(session_id)


@router.get("/meta")
def get_master_meta(session_id: str = Query("default", alias="session_id"), first_month: int = Query(1, ge=1, le=12)) -> dict:
    """Master meta (+ ``years``, which start in ``first_month``), or ``{}`` when no master is stored."""
    return _master_summary(session_id, first_month)


@router.get("/distinct")
def get_master_distinct(
    sheet: str = Query(...),
    column: str = Query(...),
    session_id: str = Query("default", alias="session_id"),
) -> dict:
    """Sorted distinct non-empty values of one master-sheet column (filter picker)."""
    values = model_store.distinct_values(master_id(session_id), sheet, column)
    if values is None:
        raise HTTPException(status_code=404, detail=f"Sheet {sheet!r} not found in the master model.")
    if not values and column not in next((s["columns"] for s in (model_store.get_meta(master_id(session_id)) or {}).get("sheets", []) if s["name"] == sheet), []):
        raise HTTPException(status_code=404, detail=f"Sheet {sheet!r} of the master model has no column {column!r}.")
    return {"sheet": sheet, "column": column, "values": values}


class DeriveRequest(BaseModel):
    """Body for ``POST /api/session/master/derive``.

    ``years`` — calendar years to keep (empty/omitted = all years).
    ``filters`` — ``[{sheet, column, values}]`` attribute filters.
    ``mode`` — required. ``deactivate`` marks excluded components
    ``active = False`` (PyPSA skips them in the solve, rows stay);
    ``remove`` hard-deletes them. Components outside their
    ``build_year``/``lifetime`` window for every selected year are always
    excluded (see :func:`backend.tools.master.derive.derive_model`).
    """

    years: list[int] | None = None
    filters: list[dict[str, Any]] | None = None
    mode: str | None = None
    #: Month (1-12) in which a year starts: 4 keeps April to March for a selected year.
    firstMonth: int = 1
    sessionId: str = "default"


@router.post("/derive")
async def derive_working_model(payload: DeriveRequest) -> dict:
    """Filter the master and REPLACE the session's working model with the result."""

    if payload.mode not in ("deactivate", "remove"):
        raise HTTPException(status_code=400, detail=(
            f"Working model from the master: {'not given: mode' if payload.mode is None else f'unknown mode {payload.mode!r}'}. Choose deactivate (the rows stay, "
            "inactive) or remove, in Tools > Master model (over MCP: derive_from_master)."))

    def _derive() -> dict[str, Any]:
        master = model_store.load_full_model(master_id(payload.sessionId))
        if not master:
            raise ValueError("No master model stored — import one first.")
        derived, report = model_derive.derive_model(
            master, years=payload.years, filters=payload.filters, mode=payload.mode, first_month=payload.firstMonth
        )
        master_meta = model_store.get_meta(master_id(payload.sessionId)) or {}
        meta = model_store.save_model(
            payload.sessionId, derived, filename=master_meta.get("filename", "")
        )
        return {"meta": meta, "report": report}

    try:
        return await asyncio.to_thread(_derive)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/clear")
def clear_master(session_id: str = Query("default", alias="session_id")) -> dict:
    """Remove the stored master model (the working model is untouched)."""
    return {"cleared": model_store.clear(master_id(session_id))}
