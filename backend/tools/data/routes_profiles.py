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

from .databases.openmeteo_renewable import on_log, weather_notes
from .databases.openmeteo_renewable.attach import (
    build_profile_rows,
    guessed_kinds,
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

#: What becomes of the snapshots of the model: the fetched period is added to them (the screen), or takes their place (MCP).
Snapshots = Literal["union", "window"]


def _picked(session_id: str, given: list[str] | None, technology: str) -> list[str] | None:
    """The carriers of a technology: those of the call, else the user's pick stored in the project (Forge), else ``None``."""
    if given is not None:
        return given
    raw = (model_store.get_app_state(session_id) or {}).get(f"ui:forge:{technology}-carriers")
    try:
        stored = json.loads(raw) if raw else None
    except ValueError:
        return None
    return [str(c) for c in stored] if isinstance(stored, list) else None


async def _write(session_id: str, kind: str, rows: list[dict[str, Any]], assets: list[str], parameters: dict[str, Any], snapshots: str) -> dict[str, Any]:
    """Write fetched series through the log. Returns the whole ``sheets`` and the entries as ``log``."""
    try:
        return await asyncio.to_thread(
            store.change, session_id, f"{on_log.SOURCE[kind]} for {len(assets)} assets", lambda book: on_log.attach(book, kind, rows, assets, parameters, snapshots),
            lambda book, found: {"sheets": {on_log.SHEET[kind]: found["rows"]}, "log": book.view(ids=found["ids"])})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


#: A turbine value is in the entry of the log only where it differs from these, so earlier entries read the same.
_TURBINE = {"hub_height": 100.0, "wind_shear": None, "cut_in": 3.0, "rated_speed": 12.0, "cut_out": 25.0}


def _said(carriers: list[str] | None) -> str:
    return "by name" if carriers is None else ", ".join(carriers) or "none picked"


class HydroInflowRequest(BaseModel):
    sessionId: str
    dateFrom: str = "2019-01-01"
    dateTo: str = "2019-12-31"
    # Window-mean inflow per unit = targetCapacityFactor × p_nom.
    targetCapacityFactor: float = 0.35
    utcOffset: float = 0
    # The hydro carriers, exactly. Not given: the pick stored in the project, else by name
    # (hydro/ror/reservoir/water; PHS/pumped excluded), and the answer names those.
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
        is_hydro_carrier,
        resolve_hydro_targets,
    )

    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    hydro = _picked(req.sessionId, req.hydroCarriers, "hydro")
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
        raise HTTPException(status_code=502, detail="No inflow series could be built.")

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
        "guessedCarriers": sorted({str(u.get("carrier") or "") for u in model.get("storage_units") or [] if is_hydro_carrier(str(u.get("carrier") or ""))}) if hydro is None else [],
        "notes": notes,
    }


class RenewableProfilesRequest(BaseModel):
    sessionId: str
    dateFrom: str = "2019-01-01"
    dateTo: str = "2019-01-31"
    performanceRatio: float = 0.9
    source: str = "open-meteo"
    # Shift snapshot labels from UTC to local time (e.g. 9 for UTC+9).
    utcOffset: float = 0
    # The turbine: hub height (m), shear exponent (-; None: 1/7), and the breaks of the power curve (m/s).
    hubHeight: float = 100.0
    windShear: float | None = None
    cutIn: float = 3.0
    ratedSpeed: float = 12.0
    cutOut: float = 25.0
    # The carriers of each technology, exactly. Not given: the pick stored in the project, else by name,
    # and the answer names those.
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
    if req.source not in WIND_HEIGHT:
        raise HTTPException(status_code=400, detail=f"The weather source {req.source!r} is not known. Choose from: {', '.join(WIND_HEIGHT)}.")
    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")

    solar, wind = _picked(req.sessionId, req.solarCarriers, "solar"), _picked(req.sessionId, req.windCarriers, "wind")
    targets, skipped = resolve_targets(model, solar, wind)
    if not targets:
        raise HTTPException(
            status_code=400,
            detail="No renewable generators with a resolvable coordinate found "
            f"(need a solar/wind carrier and x/y on the generator or its bus). Solar carriers: {_said(solar)}; wind carriers: {_said(wind)}.",
        )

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

    turbine = {"hub_height": req.hubHeight, "wind_shear": req.windShear, "cut_in": req.cutIn, "rated_speed": req.ratedSpeed, "cut_out": req.cutOut}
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
        {"from": req.dateFrom, "to": req.dateTo, "source": req.source, "performance_ratio": req.performanceRatio, "utc_offset": req.utcOffset, **{k: v for k, v in turbine.items() if v != _TURBINE[k]}}, req.snapshots,
    )
    return {
        **written,
        "snapshots": snapshots,
        "attached": attached,
        "guessedCarriers": guessed_kinds(model, solar, wind),
        "skipped": skipped,
        "sites": len(point_by_key),
        "failedSites": failed,
        "notes": weather_notes(list(point_by_key.values())),
    }
