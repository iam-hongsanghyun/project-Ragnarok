"""Forge's bulk adjust and its revert, as endpoints (WA8).

The pure code is :mod:`.helpers`, so the GUI and the MCP server run the same code. Each endpoint takes its data from the
body when given (``model``) and otherwise from the session, and mutates the session only when ``apply`` is true.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.session.loaded import loaded_model, write_sheets
from . import helpers as fh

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


def _adjustments(req: AdjustRequest) -> list[dict[str, Any]]:
    return [a.model_dump() for a in req.adjustments]


@router.post("/api/forge/adjust")
def adjust(req: AdjustRequest) -> dict[str, Any]:
    """Bulk-adjust one numeric attribute (multiply % / add / set) with filters.

    Returns ``{sheets, changed, perAdjustment, baseline}`` — pass ``baseline`` to
    ``/api/forge/adjust/revert`` to restore the originals.
    """
    model = req.model if req.model is not None else loaded_model(req.sessionId, static_only=True)
    result = fh.apply_adjustments(model, _adjustments(req), req.baseline)
    result["applied"] = False
    if req.apply and result["sheets"]:
        if req.model is not None:
            raise HTTPException(status_code=400, detail="`apply` works on the session model, not an inline one.")
        write_sheets(req.sessionId, model, result["sheets"])
        result["applied"] = True
    return result


@router.post("/api/forge/adjust/revert")
def adjust_revert(req: AdjustRequest) -> dict[str, Any]:
    """Restore the cells the adjustments target to their original (baseline) value."""
    model = req.model if req.model is not None else loaded_model(req.sessionId, static_only=True)
    result = fh.revert_adjustments(model, _adjustments(req), req.baseline)
    result["applied"] = False
    if req.apply and result["sheets"]:
        if req.model is not None:
            raise HTTPException(status_code=400, detail="`apply` works on the session model, not an inline one.")
        write_sheets(req.sessionId, model, result["sheets"])
        result["applied"] = True
    return result
