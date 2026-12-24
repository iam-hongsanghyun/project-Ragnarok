"""Flexible demand resources: read, set, removed and previewed (format: ``docs/flexible-demand.md``).

* ``GET  /api/flex-demand`` - the resources of the project, and the loads and buses one can name.
* ``POST /api/flex-demand/set`` - add a resource, or replace the one of the same name.
* ``POST /api/flex-demand/remove`` - remove one.
* ``POST /api/flex-demand/preview`` - the PyPSA components a run would add. Read-only.

A project whose sheets cannot be used answers with status 400 and the reason, except the list, which returns the reason as ``problem``
so that the screen can still show the rows.
"""
from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from . import flex, flex_network

build_components = use("network_engine.build_components")
model_store = use("session.model_store")

router = APIRouter(tags=["flex-demand"])

_ALL_ROWS = 10_000_000


def _model(session_id: str) -> dict[str, Any]:
    """The static sheets and the hourly sheets of the format."""
    model = model_store.load_full_model(session_id, static_only=True)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    for sheet in (flex.SHEET_MIN, flex.SHEET_MAX):
        page = model_store.get_sheet_page(session_id, sheet, 0, _ALL_ROWS)
        model[sheet] = [dict(r) for r in (page or {}).get("rows") or []]
    return model


def _names(model: dict[str, Any], sheet: str) -> list[str]:
    return [str(r["name"]) for r in model.get(sheet) or [] if not flex.blank(r.get("name"))]


def _listing(model: dict[str, Any]) -> dict[str, Any]:
    problem = None
    try:
        flex.check_places(flex.read(model), _names(model, "loads"), _names(model, "buses"))
    except ValueError as exc:
        problem = str(exc)
    lows, highs = (
        {str(c) for r in model.get(sheet) or [] for c, v in r.items() if c not in ("snapshot", "period") and not flex.blank(v)}
        for sheet in (flex.SHEET_MIN, flex.SHEET_MAX)
    )
    rows = [
        {**{c: (None if flex.blank(r.get(c)) else r[c]) for c in flex.COLUMNS},
         "hourlyMin": str(r.get("name")) in lows, "hourlyMax": str(r.get("name")) in highs}
        for r in model.get(flex.SHEET) or [] if any(not flex.blank(v) for v in r.values())
    ]
    return {"sheet": flex.SHEET, "resources": rows, "problem": problem}


def _write(session_id: str, sheets: dict[str, list[dict[str, Any]]]) -> None:
    model_store.merge_static_model(session_id, {flex.SHEET: sheets[flex.SHEET]})
    if series := {k: v for k, v in sheets.items() if k != flex.SHEET}:
        model_store.merge_series_sheets(session_id, series)


@router.get("/api/flex-demand")
def flex_demand_list(session_id: str = "default") -> dict[str, Any]:
    model = _model(session_id)
    return {**_listing(model), "kinds": list(flex.KINDS), "loads": _names(model, "loads"), "buses": _names(model, "buses")}


class FlexDemandSet(BaseModel):
    sessionId: str = "default"
    resource: dict[str, Any]                 # the columns of the sheet
    pMinSeries: list[float | None] | None = None  # MW, one per snapshot in order; [] removes it, null keeps it
    pMaxSeries: list[float | None] | None = None


@router.post("/api/flex-demand/set")
def flex_demand_set(body: FlexDemandSet) -> dict[str, Any]:
    model = _model(body.sessionId)
    try:
        sheets = flex.with_resource(model, body.resource, body.pMinSeries, body.pMaxSeries)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _write(body.sessionId, sheets)
    return _listing({**model, **sheets})


class FlexDemandRemove(BaseModel):
    sessionId: str = "default"
    name: str


@router.post("/api/flex-demand/remove")
def flex_demand_remove(body: FlexDemandRemove) -> dict[str, Any]:
    model = _model(body.sessionId)
    try:
        sheets = flex.without_resource(model, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _write(body.sessionId, sheets)
    return _listing({**model, **sheets})


class FlexDemandPreview(BaseModel):
    sessionId: str = "default"
    pathwayConfig: dict[str, Any] | None = None


def preview_components(model: dict[str, Any], pathway: dict[str, Any] | None = None) -> dict[str, Any]:
    """What a run over every snapshot of ``model`` would add for its resources. Raises ``ValueError`` like the run."""
    resources = flex.read(model)
    net, _ = build_components(model, {"pathwayConfig": pathway} if pathway else {})
    before = {c: set(net.components[c].static.index) for c in ("buses", "links", "stores", "generators")}
    notes: list[str] = []
    flex_network.apply(net, resources, notes)
    built = [{k: v for k, v in b.items() if k not in ("group", "stretch", "onAbove")} for b in net.meta.get(flex_network.META_KEY) or []]
    columns = {
        "buses": ("carrier",), "links": ("bus0", "bus1", "p_nom", "efficiency", "marginal_cost", "ramp_limit_up"), "stores": ("bus", "e_nom", "e_cyclic"),
        "generators": ("bus", "p_nom", "marginal_cost", "e_sum_max", "ramp_limit_up"),
    }
    components: dict[str, list[dict[str, Any]]] = {}
    for c, wanted in columns.items():
        static = net.components[c].static
        rows = [
            {"name": str(n), **{k: v for k in wanted if (v := _plain(static.at[n, k])) is not None}}
            for n in static.index if n not in before[c]
        ]
        if rows:
            components[c] = rows
    return {"resources": built, "components": components, "notes": notes}


def _plain(value: Any) -> Any:
    """A cell for JSON; ``None`` for a blank or endless value."""
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


@router.post("/api/flex-demand/preview")
def flex_demand_preview(body: FlexDemandPreview) -> dict[str, Any]:
    model = model_store.load_full_model(body.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {body.sessionId!r}.")
    try:
        return preview_components(model, body.pathwayConfig)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
