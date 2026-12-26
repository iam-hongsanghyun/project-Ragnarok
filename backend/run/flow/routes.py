"""``/api/flow`` — Flow definition, planning, execution, and Import / Export.

Stored in the session's ``_app_state`` (``ragnarok:flow:definition``) so it travels
inside ``project.db`` like every project setting (``docs/project-file.md``).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from . import engine, schema, store

router = APIRouter(prefix="/api/flow", tags=["flow"])


class SaveFlowBody(BaseModel):
    sessionId: str = "default"
    flow: dict[str, Any]


class PlanFlowBody(BaseModel):
    sessionId: str = "default"
    flow: dict[str, Any] | None = None
    targetNodeIds: list[str] | None = None
    force: bool = False


class RunFlowBody(BaseModel):
    sessionId: str = "default"
    targetNodeIds: list[str] | None = None
    force: bool = False
    dryRun: bool = False


class ExportFlowBody(BaseModel):
    sessionId: str = "default"
    includeModel: bool = False


class ImportFlowBody(BaseModel):
    sessionId: str = "default"
    package: dict[str, Any]
    loadModel: bool = False


@router.get("")
def get_flow(session_id: str = Query("default")) -> dict[str, Any]:
    """Return the session's Flow definition, saved flag, and current cache plan."""
    flow = store.load_flow(session_id)
    return {
        "saved": store.has_saved_flow(session_id),
        "flow": flow,
        "plan": engine.plan_flow(flow),
        "templates": [
            {"id": "default", "name": "Minimal starter"},
            {"id": "track-b", "name": "Cap → Common Carbon → WACC Loop"},
        ],
    }


@router.put("")
def put_flow(body: SaveFlowBody) -> dict[str, Any]:
    """Validate and save the Flow definition into the project's ``_app_state``."""
    try:
        saved = store.save_flow(body.sessionId, body.flow)
    except schema.FlowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"saved": True, "flow": saved, "plan": engine.plan_flow(saved)}


@router.post("/plan")
def post_plan_flow(body: PlanFlowBody) -> dict[str, Any]:
    """Preview resolved branches, representative deltas, loop iterations, and cache status."""
    try:
        flow = schema.normalize_flow(body.flow) if body.flow is not None else store.load_flow(body.sessionId)
    except schema.FlowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return engine.plan_flow(flow, target_node_ids=body.targetNodeIds, force=body.force)


@router.post("/run")
def post_run_flow(body: RunFlowBody) -> dict[str, Any]:
    """Execute stale steps of the saved Flow (or selected targets), persisting updated cache."""
    flow = store.load_flow(body.sessionId)
    outcome = engine.execute_flow(
        body.sessionId,
        flow,
        target_node_ids=body.targetNodeIds,
        force=body.force,
        dry_run=body.dryRun,
    )
    store.save_flow(body.sessionId, outcome["flow"])
    return outcome


@router.post("/export")
def post_export_flow(body: ExportFlowBody) -> dict[str, Any]:
    """Export the session's Flow as a ``.flow.json`` template or self-contained package."""
    return store.export_flow_package(body.sessionId, include_model=body.includeModel)


@router.post("/import")
def post_import_flow(body: ImportFlowBody) -> dict[str, Any]:
    """Import a ``.flow.json`` package into the session's project."""
    try:
        out = store.import_flow_package(body.sessionId, body.package, load_model=body.loadModel)
    except schema.FlowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**out, "plan": engine.plan_flow(out["flow"])}
