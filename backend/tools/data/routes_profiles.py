"""``/api/transform/renewable-profiles`` and ``/api/transform/hydro-inflow``: profiles by coordinate from Open-Meteo
(``databases/openmeteo_renewable``), written into the session through the log (``on_log`` there).
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from .databases.openmeteo_renewable import on_log, turbine_gaps, weather_notes
from .databases.openmeteo_renewable.attach import (
    build_profile_rows,
    point_key,
    resolve_targets,
)

store = use("log_app.store")
model_store = use("session.model_store")
snap = use("upstream.snap")
fetch_point = use("upstream.fetch_point")
WIND_HEIGHT = use("upstream.WIND_HEIGHT")
AsyncClientWrapper = use("upstream.AsyncClientWrapper")

router = APIRouter(prefix="/api/transform", tags=["transform"])

#: What becomes of the snapshots of the model: the fetched period is added to them, or takes their place.
Snapshots = Literal["union", "window"]


def _picked(session_id: str, given: list[str] | None, technology: str) -> list[str]:
    """The carriers of a technology: those of the call, else the user's pick stored in the project (Forge), else none."""
    if given is not None:
        return given
    raw = (model_store.get_app_state(session_id) or {}).get(f"ui:forge:{technology}-carriers")
    try:
        stored = json.loads(raw) if raw else None
    except ValueError:
        return []
    return [str(c) for c in stored] if isinstance(stored, list) else []


def _refuse_gaps(what: str, tool: str, missing: list[str]) -> None:
    """Refuse the call when an input is not given: the message names each one and where to enter it."""
    if missing:
        raise HTTPException(status_code=400, detail=f"{what}: not given: {'; '.join(missing)}. Enter it in Tools > Forge, {what} (over MCP: {tool}).")


async def _write(session_id: str, kind: str, rows: list[dict[str, Any]], assets: list[str], parameters: dict[str, Any], snapshots: str) -> dict[str, Any]:
    """Write fetched series through the log. Returns the whole ``sheets`` and the entries as ``log``."""
    try:
        return await asyncio.to_thread(
            store.change, session_id, f"{on_log.SOURCE[kind]} for {len(assets)} assets", lambda book: on_log.attach(book, kind, rows, assets, parameters, snapshots),
            lambda book, found: {"sheets": {on_log.SHEET[kind]: found["rows"]}, "log": book.view(ids=found["ids"])})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _said(carriers: list[str]) -> str:
    return ", ".join(carriers) or "none picked"


class HydroInflowRequest(BaseModel):
    sessionId: str
    # The first three have no default: a call without one is refused by name.
    dateFrom: str | None = None
    dateTo: str | None = None
    # Window-mean inflow per unit = targetCapacityFactor × p_nom.
    targetCapacityFactor: float | None = None
    utcOffset: float = 0
    # The hydro carriers, exactly. Not given: the pick stored in the project.
    hydroCarriers: list[str] | None = None
    snapshots: Snapshots = "union"


@router.post("/hydro-inflow")
async def attach_hydro_inflow(req: HydroInflowRequest) -> dict[str, Any]:
    """Attach GloFAS river-discharge-shaped inflow to the session's hydro
    storage units by coordinate (I4 remainder). Fetches once per unique 0.1°
    cell (cached forever — reanalysis archive) and writes ``storage_units-inflow``
    through the log of storage: attached again it replaces the earlier inflow. The
    answer has the complete sheet."""
    from .databases.openmeteo_renewable.inflow import (
        build_inflow_rows,
        fetch_discharge,
        resolve_hydro_targets,
    )

    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    hydro = _picked(req.sessionId, req.hydroCarriers, "hydro")
    _refuse_gaps("Attach hydro inflow", "attach_hydro_inflow", [
        *(["the first day (dateFrom)"] if not req.dateFrom else []),
        *(["the last day (dateTo)"] if not req.dateTo else []),
        *(["the target capacity factor (targetCapacityFactor)"] if req.targetCapacityFactor is None else []),
        *(["the hydro carriers (hydroCarriers)"] if not hydro else []),
    ])
    targets, skipped = resolve_hydro_targets(model, hydro)
    if not targets:
        raise HTTPException(
            status_code=400,
            detail="No hydro storage units with a resolvable coordinate found "
            f"(need a hydro carrier, p_nom > 0, and x/y on the unit or its bus). Hydro carriers: {_said(hydro)}.",
        )

    uniq: dict[str, tuple[float, float]] = {}
    for _name, _p_nom, lat, lon in targets:
        uniq[point_key(lat, lon)] = (snap(lat), snap(lon))

    http = AsyncClientWrapper()
    try:
        keys = list(uniq)
        fetched = await asyncio.gather(
            *[
                fetch_discharge(http, lat, lon, req.dateFrom, req.dateTo)
                for lat, lon in uniq.values()
            ],
            return_exceptions=True,
        )
    finally:
        await http.aclose()

    discharge_by_key: dict[str, Any] = {}
    failed = 0
    for key, res in zip(keys, fetched):
        if isinstance(res, Exception):
            failed += 1
            continue
        discharge_by_key[key] = res
    if not discharge_by_key:
        raise HTTPException(
            status_code=502, detail="Discharge fetch failed for every point."
        )

    rows, snapshots, attached, notes = build_inflow_rows(
        targets,
        discharge_by_key,
        target_cf=req.targetCapacityFactor,
        utc_offset=req.utcOffset,
    )
    if not attached:
        raise HTTPException(status_code=502, detail=" ".join(["No inflow series could be built.", *notes]))

    written = await _write(
        req.sessionId, on_log.INFLOW, rows, attached,
        {"from": req.dateFrom, "to": req.dateTo, "target_capacity_factor": req.targetCapacityFactor, "utc_offset": req.utcOffset}, req.snapshots,
    )
    return {
        **written,
        "snapshots": snapshots,
        "attached": attached,
        "skipped": skipped,
        "sites": len(discharge_by_key),
        "failedSites": failed,
        "notes": notes,
    }


#: What an input of the turbine is called in the message that asks for it.
_TURBINE = {
    "wind_shear": "the wind shear exponent (windShear), as the hub is not at the height of the source",
    "cut_in": "the cut-in wind speed (cutIn, m/s)",
    "rated_speed": "the rated wind speed (ratedSpeed, m/s)",
    "cut_out": "the cut-out wind speed (cutOut, m/s)",
}


class RenewableProfilesRequest(BaseModel):
    sessionId: str
    # The window, the source and, for wind, the turbine have no default: a call without one is refused by name.
    dateFrom: str | None = None
    dateTo: str | None = None
    source: str | None = None
    # Losses of the solar installation; not given: 1, no loss.
    performanceRatio: float = 1.0
    # Shift snapshot labels from UTC to local time (e.g. 9 for UTC+9).
    utcOffset: float = 0
    # The turbine: hub height (m; not given: the height of the source), shear exponent (-; needed at another height),
    # and the breaks of the power curve (m/s).
    hubHeight: float | None = None
    windShear: float | None = None
    cutIn: float | None = None
    ratedSpeed: float | None = None
    cutOut: float | None = None
    # The carriers of each technology, exactly. Not given: the pick stored in the project.
    solarCarriers: list[str] | None = None
    windCarriers: list[str] | None = None
    snapshots: Snapshots = "union"


@router.post("/renewable-profiles")
async def attach_renewable_profiles(req: RenewableProfilesRequest) -> dict[str, Any]:
    """Attach Open-Meteo weather-derived profiles to the session's existing
    renewable fleet by coordinate (I4). Fetches once per unique 0.1° grid cell
    (cached) and writes ``generators-p_max_pu`` through the log of renewables:
    attached again it replaces the earlier profiles. The answer has the complete
    sheet and a summary.
    """
    if req.source and req.source not in WIND_HEIGHT:
        raise HTTPException(status_code=400, detail=f"The weather source {req.source!r} is not known. Choose from: {', '.join(WIND_HEIGHT)}.")
    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")

    solar, wind = _picked(req.sessionId, req.solarCarriers, "solar"), _picked(req.sessionId, req.windCarriers, "wind")
    _refuse_gaps("Attach renewable profiles", "attach_renewable_profiles", [
        *([f"the weather source (source: {', '.join(WIND_HEIGHT)})"] if not req.source else []),
        *(["the first day (dateFrom)"] if not req.dateFrom else []),
        *(["the last day (dateTo)"] if not req.dateTo else []),
        *(["the solar or the wind carriers (solarCarriers, windCarriers)"] if not solar and not wind else []),
    ])
    targets, skipped = resolve_targets(model, solar, wind)
    if not targets:
        raise HTTPException(
            status_code=400,
            detail="No renewable generators with a resolvable coordinate found "
            f"(need a solar/wind carrier and x/y on the generator or its bus). Solar carriers: {_said(solar)}; wind carriers: {_said(wind)}.",
        )

    turbine = {"hub_height": req.hubHeight, "wind_shear": req.windShear, "cut_in": req.cutIn, "rated_speed": req.ratedSpeed, "cut_out": req.cutOut}
    if any(kind == "wind" for _name, kind, _lat, _lon in targets):
        _refuse_gaps("Attach renewable profiles", "attach_renewable_profiles", [_TURBINE[k] for k in turbine_gaps(turbine, req.source)])

    # Dedup fetches by grid cell — many generators can share one weather point.
    uniq: dict[str, tuple[float, float]] = {}
    for _name, _kind, lat, lon in targets:
        uniq[point_key(lat, lon)] = (snap(lat), snap(lon))

    http = AsyncClientWrapper()
    try:
        keys = list(uniq)
        fetched = await asyncio.gather(
            *[
                fetch_point(http, lat, lon, req.dateFrom, req.dateTo, req.source)
                for lat, lon in uniq.values()
            ],
            return_exceptions=True,
        )
    finally:
        await http.aclose()

    point_by_key: dict[str, dict[str, Any]] = {}
    failed = 0
    for key, res in zip(keys, fetched):
        if isinstance(res, Exception):
            failed += 1
            continue
        point_by_key[key] = res
    if not point_by_key:
        raise HTTPException(
            status_code=502, detail="Weather fetch failed for every point."
        )

    try:
        rows, snapshots, attached = build_profile_rows(targets, point_by_key, req.performanceRatio, req.utcOffset, req.source, turbine)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not attached:
        raise HTTPException(
            status_code=502, detail="No profiles could be built from the weather data."
        )

    written = await _write(
        req.sessionId, on_log.WEATHER, rows, attached,
        {"from": req.dateFrom, "to": req.dateTo, "source": req.source, "performance_ratio": req.performanceRatio, "utc_offset": req.utcOffset, **{k: v for k, v in turbine.items() if v is not None}}, req.snapshots,
    )
    return {
        **written,
        "snapshots": snapshots,
        "attached": attached,
        "skipped": skipped,
        "sites": len(point_by_key),
        "failedSites": failed,
        "notes": weather_notes(list(point_by_key.values())),
    }
