"""Country boundaries — ISO-A3 → shapely polygon, the country list for the
map search, and the raw GeoJSON the frontend renders.

Source: Natural Earth 50m Admin-0 (public domain), the same dataset the
browser importer used. Fetched once from a CORS-irrelevant raw GitHub
URL (this is server-side now) and cached: on disk under the cache dir
and in memory for the process. Bumping ``RAGNAROK_BOUNDARIES_URL`` or
deleting the cache file re-fetches.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from backend.app.hook_registry.table import use

from .protocol import Region

data_root = use("project_settings.data_root")


_DEFAULT_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector"
    "/master/geojson/ne_50m_admin_0_countries.geojson"
)

# ISO-3166 alpha-3 first: Natural Earth's ADM0_A3 is its own scheme and differs
# from ISO for a few countries (South Sudan SDS, Kosovo KOS, W. Sahara SAH), which
# would break every importer keyed on ISO codes. ADM0_A3 / SOV_A3 are the
# fallback for features with no ISO code (-99), mapped through _ADM0_TO_ISO3.
_ISO_KEYS = ("ISO_A3_EH", "ISO_A3", "ADM0_A3", "SOV_A3")
_ADM0_TO_ISO3 = {"SDS": "SSD", "KOS": "XKX", "SAH": "ESH"}
_NAME_KEYS = ("ADMIN", "NAME", "NAME_LONG", "SOVEREIGNT")


def _boundaries_url() -> str:
    return os.environ.get("RAGNAROK_BOUNDARIES_URL", _DEFAULT_URL)


def _cache_dir() -> Path:
    base = os.environ.get("RAGNAROK_CACHE_DIR")
    if base:
        return Path(base).expanduser()
    # Default under backend/data/cache/ (gitignored).
    return data_root() / "cache"


def _cache_path() -> Path:
    return _cache_dir() / "ne_50m_admin_0_countries.geojson"


async def ensure_boundaries(http: Any) -> bytes:
    """Return the boundaries GeoJSON bytes, fetching + caching on first use.

    ``http`` is the request's AsyncClientWrapper. Subsequent calls read
    the on-disk cache.
    """
    path = _cache_path()
    if path.exists() and path.stat().st_size > 0:
        return path.read_bytes()
    data = await http.get_bytes(_boundaries_url())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _load_geojson_from_disk() -> dict[str, Any]:
    path = _cache_path()
    if not (path.exists() and path.stat().st_size > 0):
        raise RuntimeError(
            "country boundaries not cached yet; the first importer fetch "
            "downloads them. (Set RAGNAROK_BOUNDARIES_URL or pre-warm the "
            "cache if running offline.)"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def _feature_iso(props: dict[str, Any]) -> str | None:
    for k in _ISO_KEYS:
        v = props.get(k)
        if isinstance(v, str) and v and v != "-99":
            return _ADM0_TO_ISO3.get(v.upper(), v.upper())
    return None


_ISO2_KEYS = ("ISO_A2_EH", "ISO_A2", "WB_A2", "POSTAL")


def _feature_iso2(props: dict[str, Any]) -> str | None:
    """ISO-3166 alpha-2 code (used by e.g. PyPSA-Earth), or None."""
    for k in _ISO2_KEYS:
        v = props.get(k)
        if isinstance(v, str) and len(v) == 2 and v != "-99":
            return v.upper()
    return None


def _feature_name(props: dict[str, Any]) -> str:
    for k in _NAME_KEYS:
        v = props.get(k)
        if isinstance(v, str) and v:
            return v
    return "(unknown)"


@lru_cache(maxsize=1)
def _country_index() -> dict[str, dict[str, Any]]:
    gj = _load_geojson_from_disk()
    out: dict[str, dict[str, Any]] = {}
    for feature in gj.get("features", []):
        props = feature.get("properties") or {}
        iso = _feature_iso(props)
        if not iso:
            continue
        geom = feature.get("geometry")
        if not geom:
            continue
        try:
            polygon: BaseGeometry = shape(geom)
        except Exception:  # noqa: BLE001
            continue
        out[iso] = {
            "name": _feature_name(props),
            "iso2": _feature_iso2(props),
            "polygon": polygon,
            "bbox": tuple(float(v) for v in polygon.bounds),
            "centroid": (float(polygon.centroid.x), float(polygon.centroid.y)),
        }
    if not out:
        raise RuntimeError("country boundaries produced an empty index")
    return out


def country_list() -> list[dict[str, Any]]:
    """``[{iso, name, bbox, centroid}]`` for the map search box."""
    idx = _country_index()
    return [
        {
            "iso": iso,
            "name": e["name"],
            "bbox": list(e["bbox"]),
            "centroid": list(e["centroid"]),
        }
        for iso, e in sorted(idx.items(), key=lambda kv: kv[1]["name"])
    ]


def iso2_for(country_iso3: str) -> str | None:
    """ISO alpha-2 code for an alpha-3 country code (e.g. DEU → DE), or None.

    Sourced from the same cached Natural Earth boundaries the map uses, so any
    country pickable in the Data view resolves.
    """
    entry = _country_index().get(country_iso3.strip().upper())
    return entry.get("iso2") if entry else None


def get_region(country_iso: str) -> Region:
    iso = country_iso.strip().upper()
    entry = _country_index().get(iso)
    if entry is None:
        raise KeyError(f"unknown country ISO-A3: {country_iso!r}")
    return Region(country_iso=iso, country_name=entry["name"], polygon=entry["polygon"])


def boundaries_geojson_bytes() -> bytes:
    """Raw GeoJSON bytes for the frontend basemap layer (cached on disk)."""
    return _cache_path().read_bytes()


def reset_cache() -> None:
    _country_index.cache_clear()
