"""Scale the capacity of a carrier, ``/api/transform/scale-carrier-capacity``. Returns a new workbook model for the caller to swap into the session."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from backend.app.session.loaded import loaded_model
from .carrier_capacity import scale_carrier_capacity

router = APIRouter(prefix="/api/transform", tags=["transform"])


class ScaleCarrierCapacityRequest(BaseModel):
    sessionId: str
    carrier: str
    targetMw: float
    method: str = "proportional"  # proportional | equal | custom
    mode: str = "cap"             # cap → p_nom_max (extendable) | fix → p_nom
    shares: dict[str, float] | None = None


@router.post("/scale-carrier-capacity")
async def scale_carrier_capacity_endpoint(req: ScaleCarrierCapacityRequest) -> dict[str, Any]:
    """Adjust a carrier's total capacity to a target and return the new model."""
    model = loaded_model(req.sessionId)
    return scale_carrier_capacity(
        model,
        carrier=req.carrier,
        target_mw=req.targetMw,
        method=req.method,
        mode=req.mode,
        shares=req.shares,
    )
