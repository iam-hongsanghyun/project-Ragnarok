"""Source health checks (D1) — is each upstream reachable right now?

One cheap probe URL per source (an API root or a stable endpoint that answers
without heavy work). A source is **reachable** when the probe answers with a
status below 500 other than 404 — 401/403 mean "up, needs a key", which is healthy for a BYOK
source. Timeouts / connection errors / 5xx mean unreachable.

A source that is read as files also names those files (:data:`REQUIRED_FILES`). It is
ok only when every one of them is there, so a file that was renamed or removed shows
here before a build fails. A probe address that answers 404 is not ok either: that
address is gone.

``GET /api/import/health`` runs every probe concurrently (bounded timeout) and
returns per-source ``{ok, status, latencyMs, checkedAt}`` — the Data view can
grey out sources whose upstream is down instead of failing on fetch.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import httpx

from .databases import wri_gppd
from .databases.kpg193.family import BPESD11, KPG193

_TIMEOUT_S = 6.0

# source_id → cheap probe URL. Roots/docs endpoints chosen to answer fast
# without auth-side effects; BYOK APIs return 401/403 (= reachable).
HEALTH_PROBES: dict[str, str] = {
    "osm": "https://overpass-api.de/api/status",
    "worldbank": "https://api.worldbank.org/v2/country/WLD?format=json",
    "eia": "https://api.eia.gov/v2/",
    "entsoe": "https://web-api.tp.entsoe.eu/api",
    "openelectricity": "https://api.openelectricity.org.au/v4/networks",
    "elexon": "https://data.elexon.co.uk/bmrs/api/v1/health",
    "renewables_ninja": "https://www.renewables.ninja/api/",
    "climatewatch": "https://www.climatewatchdata.org/api/v1/data/historical_emissions?page=1",
    "open_meteo": "https://archive-api.open-meteo.com/v1/archive",
    "pvgis": "https://re.jrc.ec.europa.eu/api/v5_2/seriescalc",
    "nasa_power": "https://power.larc.nasa.gov/api/temporal/hourly/point",
    "ember": "https://api.ember-energy.org/v1/electricity-generation/monthly",
}


# source_id → the files its importers read (one of each kind).
REQUIRED_FILES: dict[str, Callable[[], list[str]]] = {
    "kpg193": KPG193.required_file_urls,
    "kpg193_bpesd11": BPESD11.required_file_urls,
    "wri_gppd": lambda: [wri_gppd._csv_url()],
}


async def _probe_files(client: httpx.AsyncClient, source_id: str, urls: list[str]) -> tuple[str, dict[str, Any]]:
    """Ask for the headers of every file; the first problem is the answer."""
    started = time.perf_counter()
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    async def head(url: str) -> tuple[int | None, str | None]:
        try:
            status = (await client.head(url, follow_redirects=True)).status_code
        except Exception as exc:  # noqa: BLE001 — every failure mode = unreachable
            return None, type(exc).__name__
        if status in (404, 410):
            return status, f"file not found at the source: {url}"
        return status, None if status < 400 else f"HTTP {status} for {url}"

    answers = await asyncio.gather(*(head(u) for u in urls))
    status, error = next((a for a in answers if a[1]), (200, None))
    out: dict[str, Any] = {
        "ok": error is None,
        "status": status,
        "latencyMs": round((time.perf_counter() - started) * 1000.0, 1),
        "checkedAt": checked_at,
    }
    if error:
        out["error"] = error
    return source_id, out


async def _probe(client: httpx.AsyncClient, source_id: str, url: str) -> tuple[str, dict[str, Any]]:
    started = time.perf_counter()
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        resp = await client.get(url, follow_redirects=True)
        latency = round((time.perf_counter() - started) * 1000.0, 1)
        return source_id, {
            "ok": resp.status_code < 500 and resp.status_code != 404,
            "status": resp.status_code,
            "latencyMs": latency,
            "checkedAt": checked_at,
        }
    except Exception as exc:  # noqa: BLE001 — every failure mode = unreachable
        latency = round((time.perf_counter() - started) * 1000.0, 1)
        return source_id, {
            "ok": False,
            "status": None,
            "error": type(exc).__name__,
            "latencyMs": latency,
            "checkedAt": checked_at,
        }


async def check_sources(source_ids: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Probe the given sources (default: all known) concurrently."""
    targets = {
        sid: url for sid, url in HEALTH_PROBES.items()
        if source_ids is None or sid in source_ids
    }
    files = {
        sid: urls() for sid, urls in REQUIRED_FILES.items()
        if source_ids is None or sid in source_ids
    }
    if not targets and not files:
        return {}
    async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
        results = await asyncio.gather(
            *(_probe(client, sid, url) for sid, url in targets.items()),
            *(_probe_files(client, sid, urls) for sid, urls in files.items()),
        )
    return dict(results)
