"""Time units, weightings, sampling and the companion step of rolling: the visible workbook steps and their
previews.

Core hands PyPSA what the workbook holds. What PyPSA lacks is a module that WRITES visible inputs; these are the
endpoints of those modules (each one changes the session workbook and says what it changed, except the previews).

* ``GET  /api/time-units`` / ``POST /api/time-units/set`` - the ``RAGNAROK_TimeUnits`` rows: ramps and UC times in hours /
  per hour (``backend/run/engine/network/time_units.py``).
* ``POST /api/time-units/preview`` - what a run with the given options would write for PyPSA, per snapshot. Read-only.
* ``POST /api/model/set-weightings-from-spacing`` - fill the snapshots sheet's objective / stores / generators from the
  timestamps (irregular spacing and investment periods handled).
* ``POST /api/transform/sample`` - test-run sampling written into the workbook (sampled snapshots, weightings, series).
* ``POST /api/model/make-noncyclic`` - the rolling-horizon step: every cyclic storage flag False.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.run.engine import sampling as sampling_module
from backend.run.engine.network import time_units
from backend.run.engine.rolling import make_noncyclic
from backend.app.utils.weightings import set_weightings_from_spacing
from backend.app.session import model_store
from backend.app.session.loaded import SessionBody, loaded_model
from backend.run.queue.options.reference import RunOption, register_options

router = APIRouter(tags=["operations-modules"])

register_options([
    RunOption("options.rollingConfig.horizonHours", "number", "Rolling window in hours (converted to snapshots with the run's weights).", None, "hours",
              None, "backend/run/engine/rolling.py (resolve_rolling)", "api", "rolling"),
    RunOption("options.rollingConfig.overlapHours", "number", "Rolling overlap in hours.", None, "hours",
              None, "backend/run/engine/rolling.py (resolve_rolling)", "api", "rolling"),
    RunOption("options.rollingConfig.window", "string", "Rolling windows: 'hours' (fixed length, horizonHours / overlapHours) or 'month' "
              "(one window per calendar month of the snapshots; each solves lookaheadDays of the next month and commits its own month only; "
              "period budgets of a month inside its window apply in full).", "hours", None, ["hours", "month"],
              "backend/run/engine/rolling.py (month_windows, optimize_windows)", "api", "rolling"),
    RunOption("options.rollingConfig.lookaheadDays", "number", "Calendar-month windows: days of the next month each window also solves "
              "(not committed; re-solved by the next window).", 0, "days", None, "backend/run/engine/rolling.py (resolve_rolling)", "api", "rolling"),
    RunOption("options.samplingConfig.scaleStartUpCosts", "boolean", "Test-run sampling: multiply start_up_cost / shut_down_cost of committable units by the "
              "representation factor (PyPSA charges them per event, unweighted).", True, None, None, "backend/run/engine/sampling.py (apply_test_run_sampling)", "api", "sampling"),
])


@router.get("/api/time-units")
def time_units_get(session_id: str = "default") -> dict[str, Any]:
    model = loaded_model(session_id, name_session=True)
    try:
        rows = time_units.read_rows(model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"sheet": time_units.SHEET, "rows": [{**r.__dict__} for r in rows],
            "components": list(time_units.COMPONENTS),
            "attributes": {"ramps": list(time_units.RAMP_ATTRS), "times": list(time_units.TIME_ATTRS)},
            "units": {"ramps": list(time_units.RATE_UNITS), "times": list(time_units.TIME_UNITS)}}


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
    model = loaded_model(body.sessionId, name_session=True)
    try:
        out, report = set_weightings_from_spacing(model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    model_store.merge_static_model(body.sessionId, {"snapshots": out["snapshots"]})
    return report


class SampleBody(SessionBody):
    options: dict[str, Any] | None = None


@router.post("/api/transform/sample")
def sample_workbook(body: SampleBody) -> dict[str, Any]:
    """Test-run sampling as a visible transform: returns the reduced workbook (the client applies it, like temporal)."""
    model = loaded_model(body.sessionId, name_session=True)
    try:
        return sampling_module.sample_model(model, body.options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/model/make-noncyclic")
def make_noncyclic_step(body: SessionBody) -> dict[str, Any]:
    model = loaded_model(body.sessionId, name_session=True)
    out, changed = make_noncyclic(model)
    sheets = {sheet: out[sheet] for sheet in {c["sheet"] for c in changed}}
    if sheets:
        model_store.merge_static_model(body.sessionId, sheets)
    return {"changed": changed, "sheetsWritten": sorted(sheets)}
