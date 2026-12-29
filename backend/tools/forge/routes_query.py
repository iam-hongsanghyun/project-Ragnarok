"""``/api/forge/query/*`` — the Forge **Query & Edit** tool.

A database-query-like bulk edit: select a component + attribute (static or
temporal), narrow rows with ANDed filters (each on the target *or* a one-hop
linked component), and edit — set / add / multiply / derive-from-attribute.

``preview`` returns match counts + a before/after sample (no mutation); ``apply``
writes an entry of the log (:mod:`.on_log`), so an edit is computed from the original
values and the same edit again replaces the first. The rows and amounts come from the
pure resolver in :mod:`backend.tools.forge.resolver`.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from . import on_log
from . import resolver as fr

store = use("log_app.store")

router = APIRouter(prefix="/api/forge", tags=["forge"])


class JoinPathModel(BaseModel):
    component: str
    ref_column: str


class FilterModel(BaseModel):
    column: str
    op: Literal["eq", "ne", "contains", "in", "gt", "lt", "ge", "le"]
    value: Any | None = None
    values: list[Any] | None = None
    join: JoinPathModel | None = None


class EditModel(BaseModel):
    op: Literal["set", "add", "multiply", "derive"]
    amount: float | None = None
    source_attr: str | None = None
    coefficient: float = 1.0
    constant: float = 0.0
    # Temporal `add` semantics (ignored otherwise): MW-per-snapshot vs
    # MWh-over-period, applied to each matched series or split across them.
    # Needed for a temporal add; the split only with scope total.
    unit: Literal["mw", "mwh"] | None = None
    scope: Literal["each", "total"] | None = None
    split: Literal["proportional", "equal"] | None = None


class QueryEditRequest(BaseModel):
    sessionId: str = "default"
    target: str
    attribute: str
    temporal: bool = False
    filters: list[FilterModel] = []
    edit: EditModel
    #: replace: takes the place of an earlier edit of the same kind on the same cells. add: both act.
    mode: Literal["replace", "add"] = "replace"


def _to_query(req: QueryEditRequest) -> fr.Query:
    """Map the wire model onto the resolver's plain dataclasses."""
    filters = [
        fr.Filter(
            column=f.column,
            op=f.op,
            value=f.value,
            values=f.values,
            join=fr.JoinPath(component=f.join.component, ref_column=f.join.ref_column)
            if f.join
            else None,
        )
        for f in req.filters
    ]
    edit = fr.Edit(
        op=req.edit.op,
        amount=req.edit.amount,
        source_attr=req.edit.source_attr,
        coefficient=req.edit.coefficient,
        constant=req.edit.constant,
        unit=req.edit.unit,
        scope=req.edit.scope,
        split=req.edit.split,
    )
    return fr.Query(
        target=req.target,
        attribute=req.attribute,
        temporal=req.temporal,
        filters=filters,
        edit=edit,
    )


@router.post("/query/preview")
def query_preview(req: QueryEditRequest) -> dict[str, Any]:
    """Match count, before/after sample, and what is already applied to these cells. No mutation."""
    book = store.opened(req.sessionId)
    try:
        return on_log.preview(book, _to_query(req), req.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/query/apply")
def query_apply(req: QueryEditRequest) -> dict[str, Any]:
    """Resolve the query and apply it as an entry of the log, computed from the original values."""
    query = _to_query(req)
    try:
        return store.change(req.sessionId, on_log.summary(query), lambda book: on_log.apply(book, query, req.mode))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
