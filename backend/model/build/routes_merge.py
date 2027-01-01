"""Merge another network into the session model, ``/api/transform/merge``. Returns a new workbook model for the caller to swap into the session."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry.table import use
from backend.app.session.loaded import TransformBody
from .merge_models import merge_models

loaded_model = use("session.loaded_model")
run_store = use("history.run_store")

router = APIRouter(tags=["optimise"])


class MergeRequest(TransformBody):
    otherRun: str | None = None
    otherSessionId: str | None = None
    componentsToSkip: list[str] | None = None
    withTime: bool = True


@router.post("/api/transform/merge")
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
        try:
            other = loaded_model(req.otherSessionId or "")
        except HTTPException as exc:
            raise HTTPException(status_code=exc.status_code, detail=f"The other project (otherSessionId {req.otherSessionId!r}) holds no model.") from exc
    return merge_models(
        loaded_model(req.sessionId), other, scenario=req.scenario, options=req.options,
        components_to_skip=req.componentsToSkip, with_time=req.withTime,
    )
