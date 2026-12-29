"""Open-Meteo renewable capacity-factor importer (I4).

Fetches hourly ERA5 weather (global, keyless, cached) at one or more points in the
selected region and converts it to wind / solar **capacity-factor** profiles,
landing the ``generators-p_max_pu`` series per point, and with a capacity the user
states a bus and a solar and/or wind generator on it.

The general, any-coordinate complement to the curated per-country packs (KPG193).
Source: Open-Meteo Archive API — CC-BY, no key, global ERA5. Weather→CF maths in
:mod:`.conversion`; the cached fetch in :mod:`.fetch`. ``grid_points`` samples a
grid across the region (default 1 = centroid) so a large country gets spatial
variation. To attach profiles to an *existing* fleet by coordinate, use the
attach-to-fleet transform (``POST /api/transform/renewable-profiles``) instead.
"""
from __future__ import annotations

import asyncio
import json
import math
from datetime import UTC, datetime, timedelta
from typing import Any

from shapely.geometry import Point

from backend.app.hook_registry.table import use
from backend.tools.data.context import ImportContext
from backend.tools.data.entries import check, number, require, stated, text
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

WIND_HEIGHT = use("upstream.WIND_HEIGHT")
at_hub = use("upstream.at_hub")
mean_cf = use("upstream.mean_cf")
solar_cf = use("upstream.solar_cf")
wind_cf = use("upstream.wind_cf")
fetch_point = use("upstream.fetch_point")

_TECHS = [
    {"value": "solar", "label": "Solar PV"},
    {"value": "wind", "label": "Wind"},
]

# Grouped by PROVIDER: each weather provider is its own Data-view source, and a
# provider's datasets share one group. Open-Meteo's renewable-CF dataset shares
# the "open_meteo" source with the synthetic-demand dataset (see openmeteo_demand);
# PVGIS and NASA POWER are their own single-dataset sources.
_SOURCES: dict[str, dict[str, Any]] = {
    "open-meteo": {
        "id": "openmeteo_renewable",
        "source_id": "open_meteo",
        "source_label": "Open-Meteo (global ERA5, keyless)",
        "name": "Open-Meteo — renewable capacity factors (any location)",
        "short_name": "Open-Meteo CF",
        "license": "CC-BY 4.0 (Open-Meteo / ERA5)",
        "homepage": "https://open-meteo.com/en/docs/historical-weather-api",
        "version_hint": "Archive API (ERA5)",
        "description": (
            "Hourly wind & solar capacity factors for any coordinate on Earth, derived "
            "from Open-Meteo's keyless global ERA5 reanalysis (cached). Lands p_max_pu "
            "profiles, and with the capacity you state a bus + solar/wind generator(s)."
        ),
    },
    "pvgis": {
        "id": "pvgis_renewable",
        "source_id": "pvgis",
        "source_label": "PVGIS (EU JRC, keyless)",
        "name": "PVGIS — renewable capacity factors (EU JRC)",
        "short_name": "PVGIS CF",
        "license": "EU JRC PVGIS (free reuse)",
        "homepage": "https://joint-research-centre.ec.europa.eu/photovoltaic-geographical-information-system-pvgis_en",
        "version_hint": "PVGIS hourly (SARAH/ERA5, 2005–2020)",
        "description": (
            "Hourly wind & solar capacity factors from the EU JRC's keyless PVGIS "
            "hourly radiation service (data 2005–2020; later years are mapped onto the "
            "nearest available year). Strongest over Europe, Africa and Asia. Lands "
            "p_max_pu profiles, and with the capacity you state a bus + solar/wind generator(s)."
        ),
    },
    "nasa-power": {
        "id": "nasa_power_renewable",
        "source_id": "nasa_power",
        "source_label": "NASA POWER (global, keyless)",
        "name": "NASA POWER — renewable capacity factors (global)",
        "short_name": "NASA POWER CF",
        "license": "NASA POWER (public domain)",
        "homepage": "https://power.larc.nasa.gov/",
        "version_hint": "POWER Hourly (MERRA-2)",
        "description": (
            "Hourly wind & solar capacity factors from NASA's keyless POWER service "
            "(MERRA-2 reanalysis), global coverage. Lands p_max_pu profiles, "
            "and with the capacity you state a bus + solar/wind generator(s)."
        ),
    },
}


#: The turbine: the breaks of the power curve, and how the wind is brought to the hub.
TURBINE_FILTERS = [
    Filter(id="hub_height", label="Hub height", kind="number", min=0.0, step=10.0, unit="m",
           description="The wind of the source is brought to this height with the shear exponent. Empty: the height of the source."),
    Filter(id="wind_shear", label="Wind shear exponent", kind="number", step=0.01,
           description="Exponent of the power law of the wind over height. Needed when the hub is not at the height of the source."),
    Filter(id="cut_in", label="Cut-in wind speed", kind="number", min=0.0, step=0.5, unit="m/s",
           description="Below it the turbine stands still. Needed for wind."),
    Filter(id="rated_speed", label="Rated wind speed", kind="number", min=0.0, step=0.5, unit="m/s",
           description="From here on the turbine gives its full capacity. Needed for wind."),
    Filter(id="cut_out", label="Cut-out wind speed", kind="number", min=0.0, step=0.5, unit="m/s",
           description="Above it the turbine is switched off. Needed for wind."),
]


def turbine_gaps(turbine: dict[str, Any], source: str) -> list[str]:
    """What is not stated of a turbine (ids of :data:`TURBINE_FILTERS`) and its capacity factor cannot do without."""
    hub = stated(turbine, "hub_height")
    needed = ["cut_in", "rated_speed", "cut_out", *(["wind_shear"] if hub is not None and hub != WIND_HEIGHT[source] else [])]
    return [k for k in needed if stated(turbine, k) is None]


def turbine_cf(speeds: list[Any], source: str, turbine: dict[str, Any]) -> list[float]:
    """Capacity factors of the turbine that ``turbine`` states (the ids of :data:`TURBINE_FILTERS`).

    Raises:
        ValueError: a value the power curve needs is not stated.
    """
    if gaps := turbine_gaps(turbine, source):
        raise ValueError(f"The wind turbine is not given: {', '.join(gaps)}.")
    measured = WIND_HEIGHT[source]
    # At the height of the source the shear has no effect.
    hub = at_hub(speeds, measured, number(turbine, "hub_height", measured), number(turbine, "wind_shear", 0.0))
    return wind_cf(hub, number(turbine, "cut_in", 0.0), number(turbine, "rated_speed", 0.0), number(turbine, "cut_out", 0.0))


#: Said when a weather importer has no plant size to write.
NO_CAPACITY = "No capacity is given: only the profiles are written. A run uses a profile when a generator with the name of its column is in the model."


def weather_notes(points: list[dict[str, Any]]) -> list[str]:
    """What the source said about its weather, and the hours it had no value for."""
    notes = list(dict.fromkeys(n for p in points for n in p.get("notes") or []))
    for key, word in (("ghi", "irradiance"), ("wind", "wind")):
        if gone := sum((p.get("missing") or {}).get(key, 0) for p in points):
            notes.append(f"The source has no {word} for {gone} hourly value(s); they count as 0.")
    return notes


def _meta_for(source_key: str) -> DatabaseMeta:
    cfg = _SOURCES[source_key]
    return DatabaseMeta(
        id=cfg["id"],
        name=cfg["name"],
        short_name=cfg["short_name"],
        category="generation",
        subcategory="Hourly profiles",
        source_id=cfg["source_id"],
        source_label=cfg["source_label"],
        license=cfg["license"],
        homepage=cfg["homepage"],
        version_hint=cfg["version_hint"],
        description=cfg["description"],
        targets=["carriers", "buses", "generators", "generators-p_max_pu"],
        country_coverage="global",
        requires_secrets=[],  # keyless
        filters=[
            Filter(id="date_from", label="From", kind="date", required=True,
                   description="Weather window start. Reanalyses have a multi-day lag and "
                               "recent dates can miss irradiance; PVGIS covers 2005–2020."),
            Filter(id="date_to", label="To", kind="date", required=True,
                   description="Weather window end."),
            Filter(id="utc_offset", label="Local UTC offset (hours)", kind="number",
                   default=0, step=0.25, unit="h",
                   description="Shift snapshots from UTC to local time so the diurnal "
                               "profile lines up with local demand (e.g. 9 for UTC+9, 5.5 for UTC+5:30). "
                               "Weather is always fetched in UTC."),
            Filter(id="technologies", label="Technologies", kind="multiselect",
                   options=_TECHS, description="None picked: both."),
            Filter(id="grid_points", label="Sample points", kind="number",
                   default=1, min=1, step=1,
                   description="1 = region centroid; >1 samples a grid across the region "
                               "for spatial variation (one renewable site per point)."),
            Filter(id="capacity_mw", label="Capacity per generator (MW)", kind="number",
                   min=0.0, step=10.0, unit="MW",
                   description="Needed to add plants. Empty: only the profiles are written, no bus and no generator."),
            Filter(id="performance_ratio", label="Solar performance ratio", kind="number",
                   min=0.0, step=0.05, description="Losses of the installation. Empty: 1, no loss."),
            *TURBINE_FILTERS,
            Filter(id="solar_carrier", label="Solar carrier", kind="text", default="solar",
                   description="Carrier name of the solar generators, and the start of their names."),
            Filter(id="wind_carrier", label="Wind carrier", kind="text", default="wind",
                   description="Carrier name of the wind generators, and the start of their names."),
            Filter(id="site_name", label="Site name", kind="text", default="",
                   description="Used in the names of buses and generators. Empty: the country code."),
        ],
    )


# Back-compat: the Open-Meteo meta is importable as ``META``.
META = _meta_for("open-meteo")


def _iso(region: Region) -> str:
    return (region.country_iso or "REG").strip().upper() or "REG"


def _shift_label(label: str, offset_hours: float) -> str:
    """Shift an ISO snapshot label (with ``T`` or space) from UTC to local time, formatted with ``T``."""
    dt: datetime | None = None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(label.strip(), fmt)
            break
        except ValueError:
            continue
    if dt is None:
        return label
    return (dt + timedelta(hours=offset_hours)).strftime("%Y-%m-%dT%H:%M:%S")


def _techs(filters: dict[str, Any]) -> list[str]:
    raw = filters.get("technologies")
    if isinstance(raw, str):
        raw = [raw]
    unknown = [t for t in raw or [] if t not in ("solar", "wind")]
    if unknown:
        raise ValueError(f"This source gives solar and wind, not {', '.join(map(str, unknown))}.")
    return list(raw or ["solar", "wind"])  # none picked reads "All" on the screen


def _sample_points(polygon: Any, n: int) -> list[tuple[float, float]]:
    """Up to ``n`` (lat, lon) sample points inside the region.

    ``n == 1`` returns the centroid; otherwise a roughly-square grid over the
    bounding box, kept to points inside the polygon (falling back to the centroid
    if the grid misses entirely — e.g. a thin/curved country).
    """
    n = max(1, int(n or 1))
    if n == 1:
        c = polygon.centroid
        return [(round(float(c.y), 4), round(float(c.x), 4))]
    minx, miny, maxx, maxy = polygon.bounds
    side = math.ceil(math.sqrt(n))
    pts: list[tuple[float, float]] = []
    for i in range(side):
        for j in range(side):
            x = minx + (i + 0.5) / side * (maxx - minx)
            y = miny + (j + 0.5) / side * (maxy - miny)
            if polygon.contains(Point(x, y)):
                pts.append((round(y, 4), round(x, 4)))
    if not pts:
        c = polygon.centroid
        return [(round(float(c.y), 4), round(float(c.x), 4))]
    return pts[:n]


class OpenMeteoRenewable:
    """Weather→CF importer for one reanalysis source (``source_key``).

    One instance is registered per provider (Open-Meteo / PVGIS / NASA POWER) so
    each shows as its own Data-view source; the source is fixed per instance
    rather than chosen via a filter.
    """

    def __init__(self, source_key: str = "open-meteo") -> None:
        self._source = source_key
        self.meta = _meta_for(source_key)

    async def fetch(
        self, region: Region, filters: dict[str, Any], ctx: ImportContext
    ) -> FetchResult:
        check(self.meta, filters)
        if "wind" in _techs(filters):
            require(self.meta, filters, *turbine_gaps(filters, self._source), why="Wind needs the turbine; pick solar alone in Technologies to leave wind out.")
        pts = _sample_points(region.polygon, int(number(filters, "grid_points", 1)))
        date_from, date_to = str(filters["date_from"]), str(filters["date_to"])
        fetched = await asyncio.gather(
            *[fetch_point(ctx.http, lat, lon, date_from, date_to, self._source) for lat, lon in pts]
        )
        points = [{"lat": lat, "lon": lon, **res} for (lat, lon), res in zip(pts, fetched)]
        return FetchResult(self.meta.id, region, dict(filters), {"points": points})

    def preview(self, result: FetchResult) -> PreviewSummary:
        points = result.payload.get("points") or []
        times = points[0]["time"] if points else []
        techs = _techs(result.filters)
        pr = number(result.filters, "performance_ratio", 1.0)
        plants = stated(result.filters, "capacity_mw") is not None
        counts = {"hours": len(times), "sites": len(points), "generators" if plants else "profiles": len(points) * len(techs)}
        notes = [f"{len(points)} site(s), {len(times)} hourly points."]
        if "solar" in techs:
            allcf = [c for pt in points for c in solar_cf(pt.get("ghi") or [], pr)]
            if allcf:
                notes.append(f"Solar mean CF ≈ {mean_cf(allcf):.2f}.")
        if "wind" in techs:
            allcf = [c for pt in points for c in turbine_cf(pt.get("wind_ms") or [], self._source, result.filters)]
            if allcf:
                notes.append(f"Wind mean CF ≈ {mean_cf(allcf):.2f}.")
        notes += weather_notes(points)
        if not plants:
            notes.append(NO_CAPACITY)
        return PreviewSummary(
            counts=counts,
            samples={"sites": [{"lat": pt["lat"], "lon": pt["lon"]} for pt in points[:8]]},
            notes=notes,
        )

    def to_sheets(self, result: FetchResult, options: ConvertOptions) -> WorkbookFragment:
        points = result.payload.get("points") or []
        techs = _techs(result.filters)
        iso = text(result.filters, "site_name", _iso(result.region))
        solar, wind = text(result.filters, "solar_carrier", "solar"), text(result.filters, "wind_carrier", "wind")
        offset = number(result.filters, "utc_offset", 0.0)
        pr = number(result.filters, "performance_ratio", 1.0)
        capacity = stated(result.filters, "capacity_mw")
        multi = len(points) > 1

        times = points[0]["time"] if points else []
        snapshots = [_shift_label(str(t).replace("T", " "), offset) for t in times]

        carriers: list[dict[str, Any]] = [{"name": "AC"}]
        carrier_seen = {"AC"}
        bus_rows: list[dict[str, Any]] = []
        gen_rows: list[dict[str, Any]] = []
        series_by_gen: dict[str, list[float]] = {}

        for idx, pt in enumerate(points, start=1):
            suffix = f"_{idx}" if multi else ""
            bus = f"re_{iso}{suffix}"
            lat, lon = pt["lat"], pt["lon"]
            made = False
            if "solar" in techs and any(pt.get("ghi") or []):
                gen = f"{solar}_{iso}{suffix}"
                series_by_gen[gen] = solar_cf(pt["ghi"], pr)
                gen_rows.append({"name": gen, "bus": bus, "carrier": solar,
                                 "p_nom": capacity, "x": lon, "y": lat})
                made = True
            if "wind" in techs and (pt.get("wind_ms") or []):
                gen = f"{wind}_{iso}{suffix}" if wind != solar else f"{wind}_wind_{iso}{suffix}"
                series_by_gen[gen] = turbine_cf(pt["wind_ms"], self._source, result.filters)
                gen_rows.append({"name": gen, "bus": bus, "carrier": wind,
                                 "p_nom": capacity, "x": lon, "y": lat})
                made = True
            if made:
                bus_rows.append({"name": bus, "carrier": "AC", "x": lon, "y": lat})
                for c in (g["carrier"] for g in gen_rows if g["bus"] == bus):
                    if c not in carrier_seen:
                        carriers.append({"name": c})
                        carrier_seen.add(c)

        frag = WorkbookFragment()
        if not series_by_gen or not snapshots:
            return frag

        p_max_pu_rows: list[dict[str, Any]] = []
        for i, snap in enumerate(snapshots):
            row: dict[str, Any] = {"snapshot": snap}
            for gen, cf in series_by_gen.items():
                if i < len(cf):
                    row[gen] = round(cf[i], 4)
            p_max_pu_rows.append(row)

        if capacity is not None:
            frag.sheets["carriers"] = carriers
            frag.sheets["buses"] = bus_rows
            frag.sheets["generators"] = gen_rows
        frag.sheets["generators-p_max_pu"] = p_max_pu_rows
        frag.snapshots = snapshots

        frag.provenance = Provenance(
            self.meta.id, result.region.country_iso, result.region.country_name,
            json.dumps(result.filters, sort_keys=True, default=str),
            json.dumps(options.__dict__, sort_keys=True, default=str),
            datetime.now(UTC).isoformat(timespec="seconds"),
            json.dumps({s: len(r) for s, r in frag.sheets.items()}, sort_keys=True),
        )
        return frag


def build() -> Database:
    return OpenMeteoRenewable("open-meteo")


def build_pvgis() -> Database:
    return OpenMeteoRenewable("pvgis")


def build_nasa_power() -> Database:
    return OpenMeteoRenewable("nasa-power")
