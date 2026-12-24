"""Seasonal line rating of the session model, ``/api/transform/seasonal-rating``. Returns the new series for the caller to swap into the session."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.model.files.pypsa_io import pypsa_io
from backend.app.session.loaded import loaded_model

router = APIRouter(tags=["pypsa-io"])


class SeasonalRatingRequest(BaseModel):
    sessionId: str
    # {line: {"summer": MVA, "winter": MVA}}
    ratings: dict[str, dict[str, float]]
    summerMonths: list[int] | None = None  # default NH 4..9; SH e.g. [10,11,12,1,2,3]
    compose: bool = True


@router.post("/api/transform/seasonal-rating")
async def seasonal_rating(req: SeasonalRatingRequest) -> dict[str, Any]:
    """Write ``lines-s_max_pu`` from per-line summer/winter ratings (PyPSA ``apply_seasonal_rating``)."""
    model = loaded_model(req.sessionId)
    try:
        return await asyncio.to_thread(
            pypsa_io.seasonal_rating_transform,
            model, req.ratings, req.summerMonths, req.compose,
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc).strip("'\"")) from exc
