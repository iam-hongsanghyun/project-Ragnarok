"""Forge's bulk adjust, its revert and rounding, as endpoints (WA8).

The pure code is :mod:`.helpers`, so the GUI and the MCP server run the same code. Each endpoint takes its data from the
body when given (``model``) and otherwise from the session, and mutates the session only when ``apply`` is true.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

from . import helpers as fh
from . import names, on_log

store = use("log_app.store")

router = APIRouter(tags=["forge-build"])


class AdjustFilterModel(BaseModel):
    column: str = ""
    value: str = ""


class AdjustmentModel(BaseModel):
    sheet: str
    attribute: str
    action: str = Field(pattern="^(multiply|add|set)$")
    amount: float
    filters: list[AdjustFilterModel] = []


class AdjustRequest(BaseModel):
    sessionId: str = "default"
    adjustments: list[AdjustmentModel]
    baseline: dict[str, Any] = {}
    model: dict[str, list[dict[str, Any]]] | None = Field(
        None, description="Inline model (UI); default = the session's static sheets."
    )
    apply: bool = Field(False, description="Write the changed sheets into the session.")
    mode: Literal["replace", "add"] = Field("replace", description="replace: takes the place of an earlier adjustment of the same kind on the same cells. add: both act. For the session's model.")


def _adjustments(req: AdjustRequest) -> list[dict[str, Any]]:
    return [a.model_dump() for a in req.adjustments]


def _run(req: AdjustRequest, what: str, on_session: Callable[[Book], dict[str, Any]], on_model: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """On an inline model: computed on it alone. On the session: through the log, and written with ``apply``."""
    if req.model is not None:
        if req.apply:
            raise HTTPException(status_code=400, detail="`apply` works on the session model, not an inline one.")
        try:
            return {**on_model(req.model), "applied": False}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        result = store.change(req.sessionId, what, on_session) if req.apply else on_session(store.opened(req.sessionId))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**result, "applied": req.apply and bool(result["sheets"])}


@router.post("/api/forge/adjust")
def adjust(req: AdjustRequest) -> dict[str, Any]:
    """Bulk-adjust one numeric attribute (multiply % / add / set) with filters.

    On the session every adjustment is an entry of the log, computed from the original values: the same kind of adjustment again
    replaces the first (``mode`` add: both act). Returns ``{sheets, changed, perAdjustment, baseline, log}`` — pass ``baseline`` to
    ``/api/forge/adjust/revert`` to restore the originals.
    """
    lines = _adjustments(req)

    def on_model(model: dict[str, Any]) -> dict[str, Any]:
        for line in lines:
            names.check_adjustment(line, model.get(line["sheet"]))
        return fh.apply_adjustments(model, lines, req.baseline)

    return _run(req, "Forge: adjust values", lambda book: on_log.adjust(book, lines, req.baseline, req.mode), on_model)


@router.post("/api/forge/adjust/revert")
def adjust_revert(req: AdjustRequest) -> dict[str, Any]:
    """Restore the cells the adjustments target to their original (baseline) value."""
    lines = _adjustments(req)
    return _run(req, "Forge: revert adjustments", lambda book: on_log.revert(book, lines, req.baseline), lambda model: fh.revert_adjustments(model, lines, req.baseline))


class RoundRequest(BaseModel):
    sessionId: str = "default"
    sheet: str
    decimals: int = Field(ge=0)
    op: Literal["round", "ceil", "floor"] = "round"
    columns: list[str] | None = Field(None, description="Default: every column whose filled cells are all numbers.")
    apply: bool = Field(False, description="Write it into the session; without it only what would change is said.")


@router.post("/api/forge/round")
def round_values(req: RoundRequest) -> dict[str, Any]:
    """Round the numbers of a sheet, static or series, as entries of the log: rounding the same cells again starts from the original values and replaces the first.

    Returns ``{sheet, op, decimals, columns, changed, examples, log, applied}``.
    """
    def run(book: Book) -> dict[str, Any]:
        return on_log.round_values(book, req.sheet, req.decimals, req.op, req.columns)

    try:
        result = store.change(req.sessionId, f"Forge: {req.op} {req.sheet} to {req.decimals} decimals", run) if req.apply else run(store.opened(req.sessionId))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**result, "applied": req.apply}
