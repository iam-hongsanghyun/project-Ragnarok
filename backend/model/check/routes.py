"""``/api/validate`` and ``/api/model-check``: the checks before a run, and the two repairs of what they report (fill the
discount rate, clean placeholder bounds), and the consistency check (P37) and network analysis (P38) of PyPSA. One router per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use
from backend.app.log.book import Book
from backend.app.session.payloads import RunPayload

from . import network_analysis as analysis
from . import on_log

missing = use("required_inputs.message_missing")
store = use("log_app.store")
validate_model = use("network_engine.validate_model")
model_store = use("session.model_store")
limits = use("project_settings.limits")
submit = use("queue.submit")

validate_router = APIRouter()
model_check_router = APIRouter()


@validate_router.post("/api/validate")
def validate_case(payload: RunPayload) -> dict[str, Any]:
    resolved = submit._resolve_payload_model(payload)
    unknown_choices = use("required_inputs.unknown_choices")
    if unknown := unknown_choices(resolved.options, resolved.scenario, words_only=True):
        report = validate_model(resolved.model_copy(update={"options": {}}))  # what a word stands for is not known, so the model alone is looked at
        said = [*(report.get("errors") or []), *unknown]
        return {**report, "valid": False, "errors": [*said, *submit.mode_problems(resolved.model, resolved.scenario, resolved.options, said)]}
    unread = unknown_choices(resolved.options, resolved.scenario)  # a number that cannot be read: the checks below name it with every other fault
    report = validate_model(resolved.model_copy(update={"options": {}}) if unread else resolved)
    # The same pre-run guards a run is refused for (WA4), so validating first
    # tells an MCP client what submit would reject.
    run_guards = use("options.guards")
    problems = run_guards.run_input_problems(resolved.model, resolved.scenario, resolved.options, after=report.get("errors") or [])
    run_modes = use("scenarios.run_modes")
    if experimental := use("options.experimental_problem")(resolved.model, resolved.options):
        problems.insert(0, experimental)
    problems += [p["reason"] for p in run_modes.problems(resolved.scenario, resolved.options or {}, resolved.model)]
    problems = [p for p in dict.fromkeys(problems) if p not in (report.get("errors") or [])]
    if problems:
        report = {**report, "valid": False, "errors": [*(report.get("errors") or []), *problems]}
    return report


@model_check_router.post("/api/model-check")
def model_check_case(payload: RunPayload) -> dict[str, Any]:
    """Back-brief + trap findings, read from the model. Changes nothing.

    Answers "did I build what I meant?" from the workbook rather than from anyone's
    account of it — see :mod:`backend.model.check.checks`.
    """
    from backend.model.check.checks import check_model

    # The resolved payload, not the payload itself: check_model reads the workbook's sheets.
    resolved = submit._resolve_payload_model(payload)
    model = resolved.model
    if not isinstance(model, dict):
        raise HTTPException(status_code=400, detail="The model to check is not a workbook of sheets.")
    app_state = use("project_settings.app_state")
    shown = use("scenarios.run_modes").without_hidden(resolved.options or {}, app_state.from_rows(model.get(app_state.SHEET) or []))
    report = check_model(model, resolved.scenario, shown)
    errors = validate_case(payload)["errors"]
    if errors:
        report["verdict"] = f"A run is refused for {len(errors)} thing(s), named in errors." + (f" {report['verdict']}" if report["warnCount"] else "")
    return {**report, "errors": errors}


repair_router = APIRouter(tags=["forge-build"])


def _repair(session_id: str, apply: bool, summary: str, run: Callable[[Book], dict[str, Any]]) -> dict[str, Any]:
    """Run a repair through the log of the model, or only on a copy of it for the preview."""
    try:
        return store.change(session_id, summary, run) if apply else run(store.opened(session_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class FillDiscountRateRequest(BaseModel):
    sessionId: str = "default"
    discountRate: float | None = Field(None, description="Fraction per year (0.05 = 5 %), from Settings -> Discount rate. Needed.")
    overwrite: bool = Field(False, description="Also replace a discount_rate a row already carries.")
    apply: bool = Field(False, description="Write the changed sheets into the session (preview when false).")


@repair_router.post("/api/forge/fill-discount-rate")
def fill_discount_rate(req: FillDiscountRateRequest) -> dict[str, Any]:
    """Write ``discount_rate`` into every row with an ``overnight_cost`` (PyPSA's own annuity column).

    The Settings -> Discount rate action. A preview (counts only) unless ``apply``. It is an entry in the log of the part that owns
    each row; filled again with another rate, it replaces the earlier fill of the rows it writes.
    """
    rate = req.discountRate
    if rate is None:
        raise HTTPException(status_code=400, detail=str(missing("The discount rate to fill in (discountRate)", "Settings > Discount rate")))
    return _repair(req.sessionId, req.apply, f"Fill the discount rate {rate:g}",
                   lambda book: on_log.fill_rate(book, rate, overwrite=req.overwrite, apply=req.apply))


class CleanPlaceholderBoundsRequest(BaseModel):
    sessionId: str = "default"
    apply: bool = Field(False, description="Write the changed sheets into the session (preview when false).")


@repair_router.post("/api/forge/clean-placeholder-bounds")
def clean_placeholder_bounds(req: CleanPlaceholderBoundsRequest) -> dict[str, Any]:
    """Blank every finite 1e9+ bound (1e12 standing for "no limit") so the row takes PyPSA's ``inf`` default.

    The run no longer snaps these itself; the model check flags them and this is the visible fix.
    A preview (the cells it would clear) unless ``apply``. The bounds are kept in the log of the part that owns each row.
    """
    sheets = [str(e["name"]) for e in (model_store.get_meta(req.sessionId) or {}).get("sheets") or [] if isinstance(e, dict)]
    static = [s for s in sheets if "-" not in s and not s.startswith("RAGNAROK_")]
    return _repair(req.sessionId, req.apply, "Clean placeholder bounds", lambda book: on_log.clean_bounds(book, static, apply=req.apply))


analysis_router = APIRouter(tags=["optimise"])


def _model(session_id: str) -> dict[str, list[dict[str, Any]]]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    return model


class _SessionBody(BaseModel):
    sessionId: str = "default"
    scenario: dict[str, Any] | None = None
    options: dict[str, Any] | None = None


class ConsistencyRequest(_SessionBody):
    strict: list[str] | None = None
    checkDtypes: bool = False


@analysis_router.post("/api/analysis/consistency")
def consistency(req: ConsistencyRequest) -> dict[str, Any]:
    """PyPSA ``n.consistency_check`` on the session model: errors and warnings, no solve."""
    return use("constraints.consistency_report")(
        _model(req.sessionId), req.scenario, req.options, strict=req.strict, check_dtypes=req.checkDtypes
    )


class NetworkAnalysisRequest(_SessionBody):
    include: list[str] | None = None
    cycleBasisMethod: str = "bfs-refined"
    maxBranches: int | None = None  # wins over Settings > Limits; both blank = no limit


@analysis_router.post("/api/analysis/network")
def network_analysis(req: NetworkAnalysisRequest) -> dict[str, Any]:
    """Sub-networks (slack), PTDF, BODF, cycle matrix, adjacency and incidence of the topology."""
    try:
        return analysis.network_analysis(
            _model(req.sessionId),
            scenario=req.scenario,
            options=req.options,
            include=req.include,
            cycle_basis_method=req.cycleBasisMethod,
            max_branches=req.maxBranches if req.maxBranches is not None else limits.of_session(req.sessionId, "limitMatrixBranches"),
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Network analysis failed: {exc}") from exc
