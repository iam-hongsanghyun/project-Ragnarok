"""Weather sources for renewable capacity factors (I4).

Each adapter fetches one point and returns a normalised
``{"time": [...], "ghi": [W/m²], "wind_ms": [m/s @100m]}`` dict so the rest of
the pipeline (conversion, importer, attach transform) is source-agnostic. Wind is
extrapolated to a 100 m hub height with the 1/7 power law when the source reports
a lower measurement height. Timestamps are normalised to ``"YYYY-MM-DD HH:MM"``.

Sources:
  • open-meteo — global ERA5, keyless (the default).
  • pvgis      — EU JRC SARAH/ERA5, keyless; GHI = Gb(i)+Gd(i)+Gr(i), wind @10 m.
  • nasa-power — NASA POWER, keyless; ALLSKY_SFC_SW_DWN (Wh/m² ≡ W/m² hourly),
                 wind @50 m.
"""
from __future__ import annotations

from typing import Any

from .conversion import HUB_HEIGHT as _HUB_HEIGHT
from .conversion import WIND_SHEAR as _WIND_ALPHA
from .conversion import combined_ghi


def _missing(ghi: list[Any], wind: list[Any]) -> dict[str, int]:
    """Hours for which the source has no value; they count as 0."""
    def gone(v: Any) -> bool:
        try:
            return v is None or float(v) <= -900  # NASA uses -999
        except (TypeError, ValueError):
            return True

    return {"ghi": sum(map(gone, ghi)), "wind": sum(map(gone, wind))}


def _extrapolate_wind(speeds: list[Any], from_height: float) -> list[float]:
    """Scale wind speeds from ``from_height`` to the 100 m hub height."""
    factor = (_HUB_HEIGHT / from_height) ** _WIND_ALPHA
    out: list[float] = []
    for v in speeds:
        try:
            f = float(v)
        except (TypeError, ValueError):
            out.append(0.0)
            continue
        out.append(0.0 if f <= -900 else f * factor)  # NASA uses -999 for missing
    return out


# ── Open-Meteo (default, keyless, global ERA5) ────────────────────────────────
_OM_URL = "https://archive-api.open-meteo.com/v1/archive"
_OM_VARS = "shortwave_radiation,direct_radiation,diffuse_radiation,wind_speed_100m"


async def open_meteo(http: Any, lat: float, lon: float, date_from: str, date_to: str, secret: str | None) -> dict[str, Any]:
    body = await http.get_json(_OM_URL, params={
        "latitude": lat, "longitude": lon, "start_date": date_from, "end_date": date_to,
        "hourly": _OM_VARS, "wind_speed_unit": "ms", "timezone": "UTC",
    })
    h = (body or {}).get("hourly") or {}
    parts = [h.get(k) or [] for k in ("shortwave_radiation", "direct_radiation", "diffuse_radiation")]
    sun = [next((v for p in parts[:2] if i < len(p) and (v := p[i]) is not None), None) for i in range(max(map(len, parts)))]
    return {
        "time": [f"{s}:00" if len(s) == 16 else s for t in (h.get("time") or []) for s in [str(t).strip().replace(" ", "T")]],
        "ghi": combined_ghi(h.get("shortwave_radiation"), h.get("direct_radiation"), h.get("diffuse_radiation")),
        "wind_ms": [None if v is None else float(v) for v in (h.get("wind_speed_100m") or [])],
        "missing": _missing(sun, h.get("wind_speed_100m") or []),
    }


# ── PVGIS (EU JRC, keyless) ───────────────────────────────────────────────────
_PVGIS_URL = "https://re.jrc.ec.europa.eu/api/v5_2/seriescalc"
# PVGIS hourly radiation is only served for these years; a later request year is
# mapped onto the nearest available year (the profile shape is the point, not the
# calendar), then re-stamped so the snapshots match what the user asked for.
_PVGIS_MIN_YEAR, _PVGIS_MAX_YEAR = 2005, 2020


def _pvgis_time(t: str) -> str:
    # "20200101:1210" → "2020-01-01T12:00:00" (snap the satellite :10 to the hour)
    s = str(t)
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}T{s[9:11]}:00:00"


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _restamp_year(label: str, shift: int) -> str | None:
    """Shift a ``"YYYY-MM-DD HH:00"`` label's year by ``shift``; drop 29 Feb when
    the target year isn't a leap year (returns None)."""
    if not shift:
        return label
    new_year = int(label[:4]) + shift
    if label[5:10] == "02-29" and not _is_leap(new_year):
        return None
    return f"{new_year}{label[4:]}"


async def pvgis(http: Any, lat: float, lon: float, date_from: str, date_to: str, secret: str | None) -> dict[str, Any]:
    req_y0, req_y1 = int(date_from[:4]), int(date_to[:4])
    f_y0 = min(max(req_y0, _PVGIS_MIN_YEAR), _PVGIS_MAX_YEAR)
    f_y1 = min(max(req_y1, _PVGIS_MIN_YEAR), _PVGIS_MAX_YEAR)
    shift = req_y0 - f_y0  # re-stamp the fetched year back to the requested one
    body = await http.get_json(_PVGIS_URL, params={
        "lat": lat, "lon": lon, "startyear": f_y0, "endyear": f_y1,
        "outputformat": "json", "pvcalculation": 0, "components": 1,
        "angle": 0, "aspect": 0,  # horizontal plane → GHI
    })
    hourly = (((body or {}).get("outputs") or {}).get("hourly")) or []
    times: list[str] = []
    ghi: list[float] = []
    wind_raw: list[Any] = []
    for r in hourly:
        t = _restamp_year(_pvgis_time(r.get("time", "")), shift)
        if t is None:
            continue
        times.append(t)
        ghi.append(float(r.get("Gb(i)") or 0.0) + float(r.get("Gd(i)") or 0.0) + float(r.get("Gr(i)") or 0.0))
        wind_raw.append(r.get("WS10m"))
    wind = _extrapolate_wind(wind_raw, from_height=10.0)
    out = _clip_to_range(times, ghi, wind, date_from, date_to)
    if (f_y0, f_y1) != (req_y0, req_y1):
        out["notes"] = [f"PVGIS has the weather of {_PVGIS_MIN_YEAR} to {_PVGIS_MAX_YEAR}: {date_from[:4]} to {date_to[:4]} carries that of {f_y0} to {f_y1}."]
    return out


# ── NASA POWER (keyless, global) ──────────────────────────────────────────────
_NASA_URL = "https://power.larc.nasa.gov/api/temporal/hourly/point"


def _nasa_time(k: str) -> str:
    # "2020060110" → "2020-06-01T10:00:00"
    return f"{k[0:4]}-{k[4:6]}-{k[6:8]}T{k[8:10]}:00:00"


async def nasa_power(http: Any, lat: float, lon: float, date_from: str, date_to: str, secret: str | None) -> dict[str, Any]:
    body = await http.get_json(_NASA_URL, params={
        "parameters": "ALLSKY_SFC_SW_DWN,WS50M", "community": "RE",
        "latitude": lat, "longitude": lon,
        "start": date_from.replace("-", ""), "end": date_to.replace("-", ""),
        "format": "JSON",
        # POWER hourly defaults to LST (local solar time); the pipeline stamps
        # weather as UTC and applies ``utc_offset`` itself, so ask for UTC
        # explicitly (otherwise the longitude shift is applied twice).
        "time-standard": "UTC",
    })
    param = (((body or {}).get("properties") or {}).get("parameter")) or {}
    ghi_map = param.get("ALLSKY_SFC_SW_DWN") or {}
    ws_map = param.get("WS50M") or {}
    keys = sorted(ghi_map.keys())
    times = [_nasa_time(k) for k in keys]
    ghi = [max(0.0, float(ghi_map[k])) if float(ghi_map[k]) > -900 else 0.0 for k in keys]
    wind = _extrapolate_wind([ws_map.get(k) for k in keys], from_height=50.0)
    return {"time": times, "ghi": ghi, "wind_ms": wind, "missing": _missing([ghi_map[k] for k in keys], [ws_map.get(k) for k in keys])}


def _clip_to_range(times: list[str], ghi: list[float], wind: list[float], date_from: str, date_to: str) -> dict[str, Any]:
    """Keep only hours within [date_from, date_to] (PVGIS returns whole years)."""
    lo, hi = date_from[:10], date_to[:10]
    out_t: list[str] = []
    out_g: list[float] = []
    out_w: list[float] = []
    for t, g, w in zip(times, ghi, wind):
        if lo <= t[:10] <= hi:
            out_t.append(t)
            out_g.append(g)
            out_w.append(w)
    return {"time": out_t, "ghi": out_g, "wind_ms": out_w}


# Source registry. ``requires_secret`` names a BYOK key (none are keyless-only here).
SOURCES: dict[str, Any] = {
    "open-meteo": open_meteo,
    "pvgis": pvgis,
    "nasa-power": nasa_power,
}
SOURCE_SECRET: dict[str, str] = {}  # keyless sources only for now
DEFAULT_SOURCE = "open-meteo"
#: Height above ground at which each source has the wind (m).
WIND_HEIGHT: dict[str, float] = {"open-meteo": 100.0, "pvgis": 10.0, "nasa-power": 50.0}
