"""Transform a series of the session model, ``/api/session/series/{name}/transform``."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from . import on_log

store = use("log_app.store")
SHEETS = use("log_app.SHEETS")
model_store = use("session.model_store")

router = APIRouter(prefix="/api/session", tags=["session"])


class SeriesTransform(BaseModel):
    """Body for ``POST /api/session/series/{name}/transform``.

    ``op``: set | scale | offset | shift | interpolate | clip | grow. Params: ``value`` (set), ``factor`` (scale), ``delta`` (offset), ``shift`` +
    ``wrap`` (shift), ``minValue`` / ``maxValue`` (clip), ``growthPct`` (grow), and optional ``columns`` to restrict to some assets.
    """

    op: str
    columns: list[str] | None = None
    value: float = 0.0
    factor: float = 1.0
    delta: float = 0.0
    shift: int = 0
    wrap: bool = True
    minValue: float | None = None
    maxValue: float | None = None
    growthPct: float = 0.0
    mode: Literal["replace", "add"] = "replace"  # of an earlier transform of the same kind; add: on top of it
    sessionId: str = "default"


@router.post("/series/{name}/transform")
def transform_series(name: str, payload: SeriesTransform) -> dict[str, Any]:
    """Transform a series sheet, computed from the original values. The answer has the entries of the log as ``log``."""
    if payload.op not in on_log.OPS:
        raise HTTPException(status_code=400, detail=f"unknown transform op {payload.op!r}")
    if name in SHEETS:
        raise HTTPException(status_code=400, detail=f"{name!r} belongs to the log and cannot be transformed.")
    if not model_store.is_series_sheet(name) or model_store.get_sheet_page(payload.sessionId, name, 0, 1) is None:
        raise HTTPException(status_code=404, detail=f"Time-series sheet {name!r} not found in session.")
    if (field := on_log.OPS[payload.op][1]) and field not in payload.model_fields_set:
        raise HTTPException(status_code=400, detail=f"Transform of a series: {payload.op} needs {field}. Enter it in Model > Tables, Transform (over MCP: transform_series).")
    some = f" on {len(payload.columns)} column(s)" if payload.columns else ""
    try:
        return store.change(
            payload.sessionId, f"transform {name}: {payload.op}{some}",
            lambda book: on_log.transform(book, name, payload.op, payload.model_dump(), payload.columns, payload.mode),
            lambda book, found: {**{k: v for k, v in found.items() if k != "ids"}, "log": book.view(ids=found["ids"])},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
