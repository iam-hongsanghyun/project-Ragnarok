"""``/api/validate`` and ``/api/model-check``: the checks before a run, and the two repairs of what they report (fill the
discount rate, clean placeholder bounds). One router per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ....pypsa.network import validate_model
from ...core.session import model_store
from ...core.session.payloads import RunPayload
from ...run.queue import submit
from ..forge import helpers as fh

validate_router = APIRouter()
model_check_router = APIRouter()


@validate_router.post("/api/validate")
def validate_case(payload: RunPayload) -> dict[str, Any]:
    resolved = submit._resolve_payload_model(payload)
    report = validate_model(resolved)
    # The same pre-run guards a run is refused for (WA4), so validating first
    # tells an MCP client what submit would reject.
    from ...run.options import guards as run_guards
    problems = run_guards.run_input_problems(resolved.model, resolved.scenario, resolved.options)
    if problems:
        report = {**report, "valid": False, "errors": [*(report.get("errors") or []), *problems]}
    return report


@model_check_router.post("/api/model-check")
def model_check_case(payload: RunPayload) -> dict[str, Any]:
    """Back-brief + trap findings, read from the model. Changes nothing.

    Answers "did I build what I meant?" from the workbook rather than from anyone's
    account of it — see :mod:`backend.app.model.model_check.checks`.
    """
    from backend.app.model.model_check.checks import check_model

    # The resolved payload, not the payload itself: check_model reads the workbook's sheets.
    model = submit._resolve_payload_model(payload).model
    if not isinstance(model, dict):
        raise HTTPException(status_code=400, detail="The model to check is not a workbook of sheets.")
    return check_model(model)


repair_router = APIRouter(tags=["forge-build"])


def _session_model(session_id: str, *, static_only: bool = True) -> dict[str, list[dict[str, Any]]]:
    model = model_store.load_full_model(session_id, static_only=static_only)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    return model


def _write_sheets(session_id: str, model: dict[str, list[dict[str, Any]]], sheets: dict[str, list[dict[str, Any]]]) -> None:
    merged = {**model, **sheets}
    if model_store.merge_static_model(session_id, merged) is None:
        raise HTTPException(status_code=400, detail="No session to write into.")


class FillDiscountRateRequest(BaseModel):
    sessionId: str = "default"
    discountRate: float = Field(..., description="Fraction per year (0.05 = 5 %), from Settings -> Discount rate.")
    overwrite: bool = Field(False, description="Also replace a discount_rate a row already carries.")
    apply: bool = Field(False, description="Write the changed sheets into the session (preview when false).")


@repair_router.post("/api/forge/fill-discount-rate")
def fill_discount_rate(req: FillDiscountRateRequest) -> dict[str, Any]:
    """Write ``discount_rate`` into every row with an ``overnight_cost`` (PyPSA's own annuity column).

    The Settings -> Discount rate action. A preview (counts only) unless ``apply``.
    """
    model = _session_model(req.sessionId)
    try:
        result = fh.fill_discount_rate(model, req.discountRate, overwrite=req.overwrite)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result["applied"] = False
    if req.apply and result["sheets"]:
        _write_sheets(req.sessionId, model, result["sheets"])
        result["applied"] = True
    result["sheets"] = {s: len(rows) for s, rows in result["sheets"].items()}
    return result


class CleanPlaceholderBoundsRequest(BaseModel):
    sessionId: str = "default"
    apply: bool = Field(False, description="Write the changed sheets into the session (preview when false).")


@repair_router.post("/api/forge/clean-placeholder-bounds")
def clean_placeholder_bounds(req: CleanPlaceholderBoundsRequest) -> dict[str, Any]:
    """Blank every finite 1e9+ bound (1e12 standing for "no limit") so the row takes PyPSA's ``inf`` default.

    The run no longer snaps these itself; the model check flags them and this is the visible fix.
    A preview (the cells it would clear) unless ``apply``.
    """
    model = _session_model(req.sessionId)
    result = fh.clean_placeholder_bounds(model)
    result["applied"] = False
    if req.apply and result["sheets"]:
        _write_sheets(req.sessionId, model, result["sheets"])
        result["applied"] = True
    result["sheets"] = {s: len(rows) for s, rows in result["sheets"].items()}
    return result
