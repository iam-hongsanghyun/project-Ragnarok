"""Time units, weightings, sampling and the companion step of rolling: the visible workbook steps and their
previews.

Core hands PyPSA what the workbook holds. What PyPSA lacks is a module that WRITES visible inputs; these are the
endpoints of those modules (each one changes the session workbook and says what it changed, except the previews).

* ``GET  /api/time-units`` / ``POST /api/time-units/set`` - the ``RAGNAROK_TimeUnits`` rows: ramps and UC times in hours /
  per hour (``backend/run/engine/network/time_units.py``).
* ``POST /api/time-units/preview`` - what a run with the given options would write for PyPSA, per snapshot. Read-only.
* ``POST /api/model/set-weightings-from-spacing`` - fill the snapshots sheet's objective / stores / generators from the
  timestamps (irregular spacing and investment periods handled), as entries of the log (:mod:`.on_log`).
* ``POST /api/transform/sample`` - test-run sampling written into the workbook (sampled snapshots, weightings, series).
* ``POST /api/model/make-noncyclic`` - the rolling-horizon step: every cyclic storage flag False, as entries of the log.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry.table import use
from backend.app.session.loaded import SessionBody

from . import on_log

sampling_module = use("engine.sampling")
time_units = use("network_engine.time_units")
store = use("log_app.store")
model_store = use("session.model_store")
loaded_model = use("session.loaded_model")

router = APIRouter(tags=["operations-modules"])


@router.get("/api/time-units")
def time_units_get(session_id: str = "default") -> dict[str, Any]:
    model = loaded_model(session_id, name_session=True)
    try:
        rows = time_units.read_rows(model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"sheet": time_units.SHEET, "rows": time_units.as_dicts(rows),
            "components": list(time_units.COMPONENTS),
            "attributes": {"ramps": list(time_units.RAMP_ATTRS), "times": list(time_units.TIME_ATTRS)},
            "units": {"ramps": [*time_units.RATE_UNITS, time_units.UNLIMITED], "times": list(time_units.TIME_UNITS)}}


class TimeUnitsSet(SessionBody):
    rows: list[dict[str, Any]]
    replace: bool = False


@router.post("/api/time-units/set")
def time_units_set(body: TimeUnitsSet) -> dict[str, Any]:
    model = loaded_model(body.sessionId, name_session=True)
    try:
        out = time_units.set_rows(model, body.rows) if body.replace else time_units.merge_rows(model, body.rows)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rows = out.get(time_units.SHEET) or []
    model_store.merge_static_model(body.sessionId, {time_units.SHEET: rows})
    return {"rows": rows}


class TimeUnitsPreview(SessionBody):
    scenario: dict[str, Any] | None = None
    options: dict[str, Any] | None = None


@router.post("/api/time-units/preview")
def time_units_preview(body: TimeUnitsPreview) -> dict[str, Any]:
    model = loaded_model(body.sessionId, name_session=True)
    options = body.options or {}
    try:
        table = time_units.preview(model, body.scenario, options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"table": table, "stepHours": table[0]["stepHours"] if table else None}


@router.post("/api/model/set-weightings-from-spacing")
def weightings_from_spacing(body: SessionBody) -> dict[str, Any]:
    """Entries in the log of the model; applied again they replace those of before."""
    try:
        return store.change(body.sessionId, "Weightings from the spacing", on_log.write_weightings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class SampleBody(SessionBody):
    options: dict[str, Any] | None = None


@router.post("/api/transform/sample")
def sample_workbook(body: SampleBody) -> dict[str, Any]:
    """Test-run sampling as a visible transform: returns the reduced workbook (the client applies it, like temporal)."""
    model = loaded_model(body.sessionId, name_session=True)
    try:
        sampling_module.check_stated((body.options or {}).get("samplingConfig"))
        return sampling_module.sample_model(model, body.options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/model/make-noncyclic")
def make_noncyclic_step(body: SessionBody) -> dict[str, Any]:
    """Entries in the logs of the parts that own the storage; applied again they replace those of before."""
    return store.change(body.sessionId, "Storage not cyclic, for rolling", on_log.write_not_cyclic)
