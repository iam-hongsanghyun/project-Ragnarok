"""``POST /api/session/market``: the project's market for the mago engine."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/session", tags=["session"])


class MarketPayload(BaseModel):
    """Body for ``POST /api/session/market``."""

    sessionId: str = "default"


@router.post("/market")
def ensure_market(payload: MarketPayload) -> dict:
    """The project's market for the mago engine; a market sheet it lacks is written with assumed values first."""
    from backend.mago import market_sheets

    sheets = market_sheets.ensure(payload.sessionId)
    if sheets is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    return {"sheets": sheets}
