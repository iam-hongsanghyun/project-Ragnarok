"""``/api/validate`` and ``/api/model-check``: the checks before a run. Two routers, one per place in the list of routes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ....pypsa.network import validate_model
from ...core.session.payloads import RunPayload
from ...run.queue import submit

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
