"""Synthetic hourly demand importer (I3-lite) — any region, keyless.

Fetches hourly temperature from Open-Meteo's global ERA5 archive at the region's
representative point, turns it into a demand shape (:mod:`.demand`) with the response the user states,
scales it to the annual demand the user states, and lands a bus + load + ``loads-p_set``. The any-region
complement to the measured hourly-demand importers (ENTSO-E / EIA / KPG193).
"""
from __future__ import annotations

import asyncio
import calendar
import json
from datetime import UTC, datetime
from typing import Any

from backend.app.hook_registry.table import use
from backend.tools.data.context import ImportContext
from backend.tools.data.entries import check, need, number, require, stated
from backend.tools.data.protocol import (
    ConvertOptions,
    Database,
    DatabaseMeta,
    FetchResult,
    Filter,
    PreviewSummary,
    Provenance,
    Region,
    WorkbookFragment,
)

from ..openmeteo_renewable import _sample_points, _shift_label
from .demand import mean_shape, scale_to_annual

cache_key = use("upstream.cache_key")
cache_get = use("upstream.get")
cache_put = use("upstream.put")
snap = use("upstream.snap")

_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

META = DatabaseMeta(
    id="openmeteo_demand",
    name="Open-Meteo — synthetic hourly demand (any location)",
    short_name="Open-Meteo demand",
    category="demand",
    subcategory="Hourly profiles",
    source_id="open_meteo",
    source_label="Open-Meteo (global ERA5, keyless)",
    license="CC-BY 4.0 (Open-Meteo / ERA5)",
    homepage="https://open-meteo.com/en/docs/historical-weather-api",
    version_hint="Archive API (ERA5)",
    description=(
        "A weather-consistent hourly demand profile for any coordinate, built from "
        "Open-Meteo temperature (base + heating/cooling response) and scaled to the "
        "annual demand you state. The source gives temperature only: the response and the energy are yours to state."
    ),
    targets=["carriers", "buses", "loads", "loads-p_set"],
    country_coverage="global",
    requires_secrets=[],
    filters=[
        Filter(id="date_from", label="From", kind="date", required=True,
               description="Weather window start (ERA5, with a lag of some days)."),
        Filter(id="date_to", label="To", kind="date", required=True,
               description="Weather window end."),
        Filter(id="utc_offset", label="Local UTC offset (hours)", kind="number",
               default=0, step=0.25, unit="h",
               description="Shift snapshots from UTC to local time so the daily demand "
                           "peak lands in local evening (e.g. 9 for UTC+9)."),
        Filter(id="annual_demand_gwh", label="Annual demand (GWh)", kind="number",
               min=0.0, step=1.0, unit="GWh", required=True,
               description="Total yearly energy the profile is scaled to."),
        Filter(id="base_fraction", label="Base load fraction", kind="number",
               min=0.0, max=1.0, step=0.05,
               description="Part of the shape that does not depend on the weather. Empty: 0, the temperature response alone."),
        Filter(id="t_comfort", label="Comfort temperature (°C)", kind="number",
               step=1.0,
               description="Below → heating demand; above → cooling demand. Needed with a cooling or heating response."),
        Filter(id="cool_coef", label="Cooling response (per °C)", kind="number", step=0.01,
               description="Added to the shape per degree above the comfort temperature. Empty: no response."),
        Filter(id="heat_coef", label="Heating response (per °C)", kind="number", step=0.01,
               description="Added to the shape per degree below the comfort temperature. Empty: no response."),
        Filter(id="grid_points", label="Weather points", kind="number", default=1, min=1, step=1,
               description="1 = region centroid; more samples a grid across the region, and the response is the mean over the points."),
    ],
)


def _iso(region: Region) -> str:
    return (region.country_iso or "REG").strip().upper() or "REG"


async def _fetch_temperature(http: Any, lat: float, lon: float, date_from: str, date_to: str) -> dict[str, Any]:
    glat, glon = snap(lat), snap(lon)
    key = cache_key(glat, glon, date_from, date_to, "temperature_2m")
    hit = cache_get(key)
    if hit is not None:
        return hit
    body = await http.get_json(_ARCHIVE_URL, params={
        "latitude": glat, "longitude": glon, "start_date": date_from, "end_date": date_to,
        "hourly": "temperature_2m", "timezone": "UTC",
    })
    h = (body or {}).get("hourly") or {}
    res = {
        "time": [f"{s}:00" if len(s) == 16 else s for t in (h.get("time") or []) for s in [str(t).strip().replace(" ", "T")]],
        "temp": [None if v is None else float(v) for v in (h.get("temperature_2m") or [])],
    }
    if res["time"]:
        cache_put(key, res)
    return res


class OpenMeteoDemand:
    meta = META

    async def fetch(self, region: Region, filters: dict[str, Any], ctx: ImportContext) -> FetchResult:
        check(META, filters)
        if not any(stated(filters, k) for k in ("base_fraction", "cool_coef", "heat_coef")):
            require(META, {}, "base_fraction", "cool_coef", "heat_coef", why="Temperature alone is no demand: state at least one of them.")
        if stated(filters, "cool_coef") or stated(filters, "heat_coef"):
            need(META, filters, "t_comfort", why="The response to the temperature is counted from it.")
        points = _sample_points(region.polygon, int(number(filters, "grid_points", 1)))
        date_from, date_to = str(filters["date_from"]), str(filters["date_to"])
        weather = await asyncio.gather(*[_fetch_temperature(ctx.http, lat, lon, date_from, date_to) for lat, lon in points])
        c = region.polygon.centroid
        return FetchResult(META.id, region, dict(filters), {
            "lat": round(float(c.y), 4), "lon": round(float(c.x), 4), **weather[0], "temps": [w["temp"] for w in weather],
        })

    def _pset(self, result: FetchResult) -> list[float]:
        f = result.filters
        shape = mean_shape(
            result.payload.get("temps") or [result.payload.get("temp") or []],
            base_fraction=number(f, "base_fraction", 0.0),
            cool_coef=number(f, "cool_coef", 0.0),
            heat_coef=number(f, "heat_coef", 0.0),
            t_comfort=number(f, "t_comfort", 0.0),
        )
        year = int(str(f["date_from"])[:4])
        return scale_to_annual(shape, need(META, f, "annual_demand_gwh") * 1000.0, 8784.0 if calendar.isleap(year) else 8760.0)

    def preview(self, result: FetchResult) -> PreviewSummary:
        times = result.payload.get("time") or []
        pset = self._pset(result)
        peak = max(pset) if pset else 0.0
        energy = sum(pset)  # MWh over the window (hourly weights)
        temps = result.payload.get("temps") or [result.payload.get("temp") or []]
        gone = sum(v is None for t in temps for v in t)
        return PreviewSummary(
            counts={"hours": len(times), "loads": 1},
            samples={"hours": [{"time": t} for t in times[:24]]},
            notes=[
                f"{len(times)} hourly points at ({result.payload['lat']:.2f}, {result.payload['lon']:.2f}).",
                f"Peak {peak:.0f} MW, {energy / 1000:.1f} GWh over the window.",
                *([f"The response is the mean over {len(temps)} weather points."] if len(temps) > 1 else []),
                *([f"No temperature for {gone} hourly value(s); they count as the comfort temperature."] if gone else []),
            ],
        )

    def to_sheets(self, result: FetchResult, options: ConvertOptions) -> WorkbookFragment:
        offset = number(result.filters, "utc_offset", 0.0)
        times = [_shift_label(str(t), offset) for t in (result.payload.get("time") or [])]
        pset = self._pset(result)
        frag = WorkbookFragment()
        if not times or not pset:
            return frag
        iso = _iso(result.region)
        bus, load = f"load_{iso}", f"demand_{iso}"
        frag.sheets["carriers"] = [{"name": "AC"}]
        frag.sheets["buses"] = [{"name": bus, "carrier": "AC", "x": result.payload["lon"], "y": result.payload["lat"]}]
        frag.sheets["loads"] = [{"name": load, "bus": bus}]
        frag.sheets["loads-p_set"] = [
            {"snapshot": t, load: round(pset[i], 3)} for i, t in enumerate(times) if i < len(pset)
        ]
        frag.snapshots = list(times)
        frag.provenance = Provenance(
            META.id, result.region.country_iso, result.region.country_name,
            json.dumps(result.filters, sort_keys=True, default=str),
            json.dumps(options.__dict__, sort_keys=True, default=str),
            datetime.now(UTC).isoformat(timespec="seconds"),
            json.dumps({s: len(r) for s, r in frag.sheets.items()}, sort_keys=True),
        )
        return frag


def build() -> Database:
    return OpenMeteoDemand()
