"""``/api/transform/renewable-profiles`` and ``/api/transform/hydro-inflow``: profiles by coordinate from Open-Meteo
(``databases/openmeteo_renewable``).
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.session import model_store
from .databases.openmeteo_renewable.attach import (
    build_profile_rows,
    merge_profile_rows,
    point_key,
    resolve_targets,
)
from backend.app.upstream.weather_cache import snap
from backend.app.upstream.fetch import fetch_point
from backend.app.upstream.http import AsyncClientWrapper

router = APIRouter(prefix="/api/transform", tags=["transform"])


class HydroInflowRequest(BaseModel):
    sessionId: str
    dateFrom: str = "2019-01-01"
    dateTo: str = "2019-12-31"
    # Window-mean inflow per unit = targetCapacityFactor × p_nom.
    targetCapacityFactor: float = 0.35
    utcOffset: int = 0
    # Optional explicit hydro carriers; otherwise classified by name hint
    # (hydro/ror/reservoir/water; PHS/pumped excluded).
    hydroCarriers: list[str] | None = None


@router.post("/hydro-inflow")
async def attach_hydro_inflow(req: HydroInflowRequest) -> dict[str, Any]:
    """Attach GloFAS river-discharge-shaped inflow to the session's hydro
    storage units by coordinate (I4 remainder). Fetches once per unique 0.1°
    cell (cached forever — reanalysis archive), returns the COMPLETE merged
    ``storage_units-inflow`` sheet for a clean replace."""
    from .databases.openmeteo_renewable.inflow import (
        build_inflow_rows,
        fetch_discharge,
        resolve_hydro_targets,
    )

    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    targets, skipped = resolve_hydro_targets(model, req.hydroCarriers)
    if not targets:
        raise HTTPException(
            status_code=400,
            detail="No hydro storage units with a resolvable coordinate found "
            "(need a hydro-like carrier, p_nom > 0, and x/y on the unit or its bus).",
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

    existing = model.get("storage_units-inflow") or []
    merged = merge_profile_rows(existing, rows)
    return {
        "sheets": {"storage_units-inflow": merged},
        "snapshots": snapshots,
        "attached": attached,
        "skipped": skipped,
        "sites": len(discharge_by_key),
        "failedSites": failed,
        "notes": notes,
    }


class RenewableProfilesRequest(BaseModel):
    sessionId: str
    dateFrom: str = "2019-01-01"
    dateTo: str = "2019-01-31"
    performanceRatio: float = 0.9
    source: str = "open-meteo"
    # Shift snapshot labels from UTC to local time (e.g. 9 for UTC+9).
    utcOffset: int = 0
    # Optional explicit carrier→tech mapping; otherwise names are classified by hint.
    solarCarriers: list[str] | None = None
    windCarriers: list[str] | None = None


@router.post("/renewable-profiles")
async def attach_renewable_profiles(req: RenewableProfilesRequest) -> dict[str, Any]:
    """Attach Open-Meteo weather-derived profiles to the session's existing
    renewable fleet by coordinate (I4). Fetches once per unique 0.1° grid cell
    (cached), returns ``generators-p_max_pu`` + a summary for the frontend to
    merge into the working model.
    """
    model = model_store.load_full_model(req.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")

    targets, skipped = resolve_targets(model, req.solarCarriers, req.windCarriers)
    if not targets:
        raise HTTPException(
            status_code=400,
            detail="No renewable generators with a resolvable coordinate found "
            "(need a solar/wind carrier and x/y on the generator or its bus).",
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

    rows, snapshots, attached = build_profile_rows(
        targets, point_by_key, req.performanceRatio, req.utcOffset
    )
    if not attached:
        raise HTTPException(
            status_code=502, detail="No profiles could be built from the weather data."
        )

    # Return the COMPLETE merged sheet (existing server-side profiles + newly
    # attached columns) so the frontend can apply it with a clean replace.
    existing = model.get("generators-p_max_pu") or []
    merged = merge_profile_rows(existing, rows)

    return {
        "sheets": {"generators-p_max_pu": merged},
        "snapshots": snapshots,
        "attached": attached,
        "skipped": skipped,
        "sites": len(point_by_key),
        "failedSites": failed,
    }
