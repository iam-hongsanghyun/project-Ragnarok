"""Reduce the network of the session model: ``/api/transform/cluster`` and ``/slice``. Each returns a new workbook model for the caller to
swap into the session. Two routers, one per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use
from backend.app.session.loaded import TransformBody

from .cluster_model import cluster_model

model_store = use("session.model_store")
loaded_model = use("session.loaded_model")
module_configs = use("project_settings.module_configs")
slice_model = use("time.slice_model")

router = APIRouter(prefix="/api/transform", tags=["transform"])
slice_router = APIRouter(tags=["optimise"])


class ClusterRequest(BaseModel):
    sessionId: str
    nClusters: int | None = None  # needed unless groupByColumn is given or the method is single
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
        kmeans_seed=module_configs.of_session(req.sessionId, "networkConfig")["kmeansSeed"],
    )


class SliceRequest(TransformBody):
    start: int | str | None = None
    end: int | str | None = None
    buses: list[str] | None = None


@slice_router.post("/api/transform/slice")
def slice_network(req: SliceRequest) -> dict[str, Any]:
    """Keep a snapshot window and/or a bus subset of the session model."""
    return slice_model(
        loaded_model(req.sessionId), scenario=req.scenario, options=req.options,
        start=req.start, end=req.end, buses=req.buses,
    )
