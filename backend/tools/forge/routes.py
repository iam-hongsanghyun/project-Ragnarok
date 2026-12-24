"""Forge's bulk adjust and its revert, as endpoints (WA8).

The pure code is :mod:`.helpers`, so the GUI and the MCP server run the same code. Each endpoint takes its data from the
body when given (``model``) and otherwise from the session, and mutates the session only when ``apply`` is true.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.log import store
from backend.app.log.book import Book
from . import helpers as fh
from . import on_log

router = APIRouter(tags=["forge-build"])


class AdjustFilterModel(BaseModel):
    column: str = ""
    value: str = ""


class AdjustmentModel(BaseModel):
    sheet: str
    attribute: str
    action: str = Field("multiply", pattern="^(multiply|add|set)$")
    amount: float = 100.0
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
        return {**on_model(req.model), "applied": False}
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
    return _run(req, "Forge: adjust values", lambda book: on_log.adjust(book, lines, req.baseline, req.mode), lambda model: fh.apply_adjustments(model, lines, req.baseline))


@router.post("/api/forge/adjust/revert")
def adjust_revert(req: AdjustRequest) -> dict[str, Any]:
    """Restore the cells the adjustments target to their original (baseline) value."""
    lines = _adjustments(req)
    return _run(req, "Forge: revert adjustments", lambda book: on_log.revert(book, lines, req.baseline), lambda model: fh.revert_adjustments(model, lines, req.baseline))
