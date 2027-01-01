"""Demand response: the ``dr_*`` rows as a visible workbook step with a preview.

* ``POST /api/demand-response/preview`` - the ``dr_*`` rows the demand-response module would write. Read-only.
* ``POST /api/demand-response/apply`` - write them (buses / links / stores / loads / generators / carriers);
  a disabled config removes the module's rows.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from .. import flexible as demand_response
from . import on_log

store = use("log_app.store")
model_store = use("session.model_store")

router = APIRouter(tags=["operations-modules"])


def _model(session_id: str) -> dict[str, Any]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    return model


_SETTINGS = {"enabled", "loads", "shiftFraction", "maxShiftHours", "elasticEnabled", "elasticFraction", "wtpMax", "elasticTiers"}


class SessionBody(BaseModel):
    sessionId: str = "default"


class DemandResponseBody(SessionBody):
    config: dict[str, Any] | None = None
    pathwayConfig: dict[str, Any] | None = None


def _known_config(body: DemandResponseBody) -> None:
    """Refuse a setting this step does not have: a misspelt one would be left out without a word."""
    if unknown := sorted(set(body.config or {}) - _SETTINGS):
        raise HTTPException(status_code=400, detail=f"Demand response: {', '.join(unknown)} is not a setting (demandResponseConfig). It takes {', '.join(sorted(_SETTINGS))}.")


def _dr_rows(body: DemandResponseBody) -> tuple[dict[str, Any], dict[str, Any]]:
    model = _model(body.sessionId)
    options = {"pathwayConfig": body.pathwayConfig} if body.pathwayConfig else None
    try:
        return model, demand_response.compute_rows(model, body.config, options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/demand-response/preview")
def demand_response_preview(body: DemandResponseBody) -> dict[str, Any]:
    """The rows the module would write for ``config``, the rows it already wrote, and the sheets that would change."""
    _known_config(body)
    model, out = _dr_rows(body)
    return {"existing": demand_response.workbook_rows(model), "rows": out["rows"], "removed": out["removed"],
            "sheets": out["sheets"], "notes": out["notes"]}


@router.post("/api/demand-response/apply")
def demand_response_apply(body: DemandResponseBody) -> dict[str, Any]:
    """Write the module's rows into the session workbook (previous ``dr_*`` rows replaced)."""
    _known_config(body)
    options = {"pathwayConfig": body.pathwayConfig} if body.pathwayConfig else None
    out = store.changed(body.sessionId, "Demand response", lambda book: on_log.write(book, body.config, options))
    return {"rows": out["rows"], "removed": out["removed"], "sheetsWritten": sorted(out["sheets"]), "notes": out["notes"], "log": out["log"]}
