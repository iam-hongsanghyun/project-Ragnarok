"""Temporal clustering of the session model, ``/api/transform/temporal``. Returns a new workbook model for the caller to swap into the session."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.app.hook_registry.table import use
from backend.app.session.loaded import TransformBody

from . import temporal_cluster as clustering

loaded_model = use("session.loaded_model")

router = APIRouter(tags=["optimise"])


class TemporalRequest(TransformBody):
    method: str = "resample"
    offset: str | None = None
    dropLeapDay: bool = False
    stride: int | None = None
    numSegments: int | None = None
    solver: str = "highs"
    aggregationRules: dict[str, str] | None = None


@router.post("/api/transform/temporal")
def temporal_cluster(req: TemporalRequest) -> dict[str, Any]:
    """Native temporal clustering of the session model (weights stay energy-correct)."""
    return clustering.temporal_cluster(
        loaded_model(req.sessionId),
        method=req.method,
        scenario=req.scenario,
        options=req.options,
        offset=req.offset,
        drop_leap_day=req.dropLeapDay,
        stride=req.stride,
        num_segments=req.numSegments,
        solver=req.solver,
        aggregation_rules=req.aggregationRules,
    )
