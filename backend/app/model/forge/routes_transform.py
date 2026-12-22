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
from .carrier_capacity import scale_carrier_capacity
from .clustering.cluster_model import cluster_model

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


router = APIRouter(prefix="/api/transform", tags=["transform"])


class ClusterRequest(BaseModel):
    sessionId: str
    nClusters: int
    method: str = "modularity"
    # When set, buses are grouped by this workbook column (e.g. "province",
    # "country") instead of by nClusters/method. Buses sharing a value merge;
    # blank-valued buses stay on their own. Read from the raw model — custom
    # columns are dropped by build_network.
    groupByColumn: str | None = None
    # PyPSA one-port components to additionally aggregate by carrier per merged
    # bus (e.g. ["Generator", "StorageUnit", "Store", "Load", "ShuntImpedance"]).
    # Empty/None ⇒ components are only reassigned to their new bus (legacy).
    aggregateComponents: list[str] | None = None
    # When true (default), buses/lines whose attributes disagree within a cluster
    # are merged instead of failing. Turn off to enforce strict agreement.
    resolveConflicts: bool = True
    # How to merge a NUMERIC conflicting attribute (e.g. v_mag_pu_set): the
    # cluster's mean / max / min, zero, or the attribute's schema default. Text
    # attributes (carrier, unit) always merge to the most common value.
    conflictStrategy: str = "mean"
    # method="hac" (hierarchical agglomerative clustering, P36): the numeric bus
    # columns used as the feature matrix (default ["x", "y"]), the distance
    # metric and the linkage criterion (ward requires euclidean).
    hacFeatures: list[str] | None = None
    hacAffinity: str = "euclidean"
    hacLinkage: str = "ward"
    scenario: dict[str, Any] | None = None
    options: dict[str, Any] | None = None


# Two features have a ClusterRequest, so FastAPI puts the module path into the OpenAPI schema names. These lines keep
# the name from before the file moved; without them the schema is named after this file.
ClusterRequest.__module__ = "backend.app.routers.transforms"
ClusterRequest.model_rebuild(force=True, _types_namespace=dict(globals()))


@router.post("/cluster")
async def cluster_network(req: ClusterRequest) -> dict[str, Any]:
    """Cluster the session's working model and return the reduced model."""
    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(
            status_code=400, detail="No working model in this session to cluster."
        )
    return cluster_model(
        model,
        n_clusters=req.nClusters,
        method=req.method,
        group_by_column=req.groupByColumn,
        aggregate_components=req.aggregateComponents,
        resolve_conflicts=req.resolveConflicts,
        conflict_strategy=req.conflictStrategy,
        scenario=req.scenario,
        options=req.options,
        hac_features=req.hacFeatures,
        hac_affinity=req.hacAffinity,
        hac_linkage=req.hacLinkage,
    )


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
    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    return scale_carrier_capacity(
        model,
        carrier=req.carrier,
        target_mw=req.targetMw,
        method=req.method,
        mode=req.mode,
        shares=req.shares,
    )
