"""Scale the capacity of a carrier, ``/api/transform/scale-carrier-capacity``. Returns a new workbook model, with the sheets of the log, for the caller to swap into the session."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from . import on_log

store = use("log_app.store")
loaded_model = use("session.loaded_model")

router = APIRouter(prefix="/api/transform", tags=["transform"])


class ScaleCarrierCapacityRequest(BaseModel):
    sessionId: str
    carrier: str
    targetMw: float
    method: str = "proportional"  # proportional | equal | custom
    mode: str = "cap"             # cap → p_nom_max (extendable) | fix → p_nom
    shares: dict[str, float] | None = None
    component: str = "generators"  # or storage_units, links, stores, lines, transformers


@router.post("/scale-carrier-capacity")
async def scale_carrier_capacity_endpoint(req: ScaleCarrierCapacityRequest) -> dict[str, Any]:
    """Adjust a carrier's total capacity to a target and return the new model. The target is an entry of the log: another one for the carrier takes its place."""
    model = loaded_model(req.sessionId)
    book = store.opened(req.sessionId)
    try:
        result = on_log.capacity(book, carrier=req.carrier, target_mw=req.targetMw, method=req.method, mode=req.mode, shares=req.shares, component=req.component)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"model": {**model, **book.changes()}, **result}
