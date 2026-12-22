"""Transforms of the network, ``/api/transform/*``: the endpoints. They return a new workbook model or sheet for the caller to
swap into the session.
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ....pypsa import network_ops
from ....pypsa.network import pypsa_io
from ...core.session import model_store
from ...run.store import run_store

seasonal_router = APIRouter(tags=["pypsa-io"])


class SeasonalRatingRequest(BaseModel):
    sessionId: str
    # {line: {"summer": MVA, "winter": MVA}}
    ratings: dict[str, dict[str, float]]
    summerMonths: list[int] | None = None  # default NH 4..9; SH e.g. [10,11,12,1,2,3]
    compose: bool = True


@seasonal_router.post("/api/transform/seasonal-rating")
async def seasonal_rating(req: SeasonalRatingRequest) -> dict[str, Any]:
    """Write ``lines-s_max_pu`` from per-line summer/winter ratings (PyPSA ``apply_seasonal_rating``)."""
    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    try:
        return await asyncio.to_thread(
            pypsa_io.seasonal_rating_transform,
            model, req.ratings, req.summerMonths, req.compose,
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc).strip("'\"")) from exc


network_router = APIRouter(tags=["optimise"])


def _model(session_id: str) -> dict[str, list[dict[str, Any]]]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    return model


class _SessionBody(BaseModel):
    sessionId: str = "default"
    scenario: dict[str, Any] | None = None
    options: dict[str, Any] | None = None


class TemporalRequest(_SessionBody):
    method: str = "resample"
    offset: str | None = None
    dropLeapDay: bool = False
    stride: int | None = None
    numSegments: int | None = None
    solver: str = "highs"
    aggregationRules: dict[str, str] | None = None


@network_router.post("/api/transform/temporal")
def temporal_cluster(req: TemporalRequest) -> dict[str, Any]:
    """Native temporal clustering of the session model (weights stay energy-correct)."""
    return network_ops.temporal_cluster(
        _model(req.sessionId),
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


class SliceRequest(_SessionBody):
    start: int | str | None = None
    end: int | str | None = None
    buses: list[str] | None = None


@network_router.post("/api/transform/slice")
def slice_network(req: SliceRequest) -> dict[str, Any]:
    """Keep a snapshot window and/or a bus subset of the session model."""
    return network_ops.slice_model(
        _model(req.sessionId), scenario=req.scenario, options=req.options,
        start=req.start, end=req.end, buses=req.buses,
    )


class MergeRequest(_SessionBody):
    otherRun: str | None = None
    otherSessionId: str | None = None
    componentsToSkip: list[str] | None = None
    withTime: bool = True


@network_router.post("/api/transform/merge")
def merge_network(req: MergeRequest) -> dict[str, Any]:
    """Merge a stored run's model (``otherRun``) or another session's model into this one."""
    if bool(req.otherRun) == bool(req.otherSessionId):
        raise HTTPException(status_code=400, detail="Give exactly one of otherRun or otherSessionId.")
    if req.otherRun:
        run = run_store.get_run_model(req.otherRun)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run {req.otherRun!r} not found.")
        other = run.get("model") or {}
    else:
        other = _model(req.otherSessionId or "")
    return network_ops.merge_models(
        _model(req.sessionId), other, scenario=req.scenario, options=req.options,
        components_to_skip=req.componentsToSkip, with_time=req.withTime,
    )
