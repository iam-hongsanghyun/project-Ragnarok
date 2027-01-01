"""``/api/session/merge-fragment``: the single fragment merge (:mod:`.fragment_merge`), for the GUI and the MCP server."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use

from . import fragment_merge, model_store

dates = use("project_settings.dates")

router = APIRouter(tags=["forge-build"])


class MergeFragmentRequest(BaseModel):
    sessionId: str = "default"
    fragment: dict[str, Any]
    model: dict[str, list[dict[str, Any]]] | None = Field(
        None, description="Inline model to merge into (UI); default = the session's full model."
    )
    apply: bool = Field(False, description="Replace the session model with the merged result.")


@router.post("/api/session/merge-fragment")
def merge_fragment_endpoint(req: MergeFragmentRequest) -> dict[str, Any]:
    """Merge a ``WorkbookFragment`` (importer / PyPSA-Earth / conversion).

    Stateless when ``model`` is given (returns the merged ``model``); otherwise
    merges into the session's full model and, with ``apply``, saves it and
    returns the session meta instead of the model.
    """
    if req.model is not None and req.apply:
        raise HTTPException(status_code=400, detail="`apply` works on the session model, not an inline one.")
    sheets = req.fragment.get("sheets")
    if not (isinstance(sheets, dict) and all(isinstance(rows, list) and all(isinstance(r, dict) for r in rows) for rows in sheets.values())) and not (sheets is None and req.fragment.get("snapshots")):
        raise HTTPException(status_code=400, detail="A fragment is {sheets: {sheet: [rows]}, snapshots: [labels]}: this one has no sheets of rows, so nothing was merged.")
    # An empty session is a valid target (first import into a fresh working model).
    base = req.model if req.model is not None else (model_store.load_full_model(req.sessionId) or {})
    base = dates.with_t(base)
    merged = fragment_merge.merge_fragment(base, dates.read_fragment(req.fragment, model_store.get_app_state(req.sessionId)))
    out: dict[str, Any] = {
        "sheets": {name: len(rows) for name, rows in merged.items() if rows is not base.get(name)},
        "applied": False,
    }
    if req.apply:
        out["meta"] = model_store.resave_model(req.sessionId, merged)
        out["applied"] = True
    else:
        out["model"] = merged
    return out
