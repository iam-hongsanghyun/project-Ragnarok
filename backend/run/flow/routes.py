"""``/api/flow`` — Flow definition, planning, execution, and Import / Export.

Stored in the session's ``_app_state`` (``ragnarok:flow:definition``) so it travels
inside ``project.db`` like every project setting (``docs/project-file.md``).
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from backend.app.hook_registry.table import use
from backend.experimental import switch_is_on

from . import engine, schema, store

model_store = use("session.model_store")

router = APIRouter(prefix="/api/flow", tags=["flow"])


class _Body(BaseModel):
    """A request: a field it has not got is refused, as a misspelt one would be passed over."""

    model_config = ConfigDict(extra="forbid")


@contextmanager
def _said() -> Iterator[None]:
    """What is wrong with a Flow is the answer of the request."""
    try:
        yield
    except schema.FlowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class SaveFlowBody(_Body):
    sessionId: str = "default"
    flow: dict[str, Any]


class PlanFlowBody(_Body):
    sessionId: str = "default"
    flow: dict[str, Any] | None = None
    targetNodeIds: list[str] | None = None
    force: bool = False


class RunFlowBody(_Body):
    sessionId: str = "default"
    targetNodeIds: list[str] | None = None
    force: bool = False
    dryRun: bool = False


class ExportFlowBody(_Body):
    sessionId: str = "default"
    includeModel: bool = False


class ImportFlowBody(_Body):
    sessionId: str = "default"
    package: dict[str, Any]
    loadModel: bool = False


@router.get("")
@_said()
def get_flow(session_id: str = Query("default")) -> dict[str, Any]:
    """Return the session's Flow definition, saved flag, assumptions table, and current cache plan."""
    flow = engine.refresh_results(store.load_flow(session_id))
    assumption_rows = engine.load_session_assumption_rows(session_id)
    amap = schema.load_assumptions_map(assumption_rows)
    return {
        "saved": store.has_saved_flow(session_id),
        "flow": flow,
        "plan": engine.plan_flow(flow, assumptions=amap, session_id=session_id),
        "assumptions": assumption_rows,
        "assumptionsSummary": schema.summarize_assumptions(assumption_rows),
        "templates": [
            {"id": "default", "name": "Minimal starter"},
        ],
    }


@router.put("")
@_said()
def put_flow(body: SaveFlowBody) -> dict[str, Any]:
    """Validate and save the Flow definition into the project's ``_app_state``."""
    saved = store.save_flow(body.sessionId, body.flow)
    amap = engine.load_session_assumptions(body.sessionId)
    return {"saved": True, "flow": saved, "plan": engine.plan_flow(saved, assumptions=amap, session_id=body.sessionId)}


@router.post("/plan")
@_said()
def post_plan_flow(body: PlanFlowBody) -> dict[str, Any]:
    """Preview resolved branches, representative deltas, loop iterations, and cache status."""
    flow = schema.normalize_flow(body.flow) if body.flow is not None else engine.refresh_results(store.load_flow(body.sessionId))
    amap = engine.load_session_assumptions(body.sessionId)
    return engine.plan_flow(flow, target_node_ids=body.targetNodeIds, force=body.force, assumptions=amap, session_id=body.sessionId)


@router.post("/run")
@_said()
def post_run_flow(body: RunFlowBody) -> dict[str, Any]:
    """Execute stale steps of the saved Flow (or selected targets), persisting updated cache. ``waiting`` names the boxes that need a solve
    still in the queue: call again when it is done."""
    if not switch_is_on(model_store.get_app_state(body.sessionId)):
        raise HTTPException(400, "The Flow was not run: Flow is an experimental function, and these are off in this project. Turn on Settings > Project defaults > Experimental functions.")
    flow = store.load_flow(body.sessionId)
    amap = engine.load_session_assumptions(body.sessionId)
    outcome = engine.execute_flow(
        body.sessionId,
        flow,
        target_node_ids=body.targetNodeIds,
        force=body.force,
        dry_run=body.dryRun,
        assumptions=amap,
    )
    store.save_flow(body.sessionId, outcome["flow"])
    return outcome


@router.post("/export")
@_said()
def post_export_flow(body: ExportFlowBody) -> dict[str, Any]:
    """Export the session's Flow as a ``.flow.json`` template or self-contained package."""
    return store.export_flow_package(body.sessionId, include_model=body.includeModel)


@router.post("/import")
@_said()
def post_import_flow(body: ImportFlowBody) -> dict[str, Any]:
    """Import a ``.flow.json`` package into the session's project."""
    out = store.import_flow_package(body.sessionId, body.package, load_model=body.loadModel)
    amap = engine.load_session_assumptions(body.sessionId)
    return {**out, "plan": engine.plan_flow(out["flow"], assumptions=amap, session_id=body.sessionId)}
