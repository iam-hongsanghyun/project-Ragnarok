"""Attach Open-Meteo renewable profiles to an EXISTING fleet by coordinate (I4).

The importer *creates* renewable generators; this attaches profiles to the
generators a user already has. It resolves each renewable generator's query point
(its own ``x``/``y``, else its bus's ``x``/``y``), and lands
``generators-p_max_pu`` per generator from that point's capacity factor. A
session-model transform (needs the working model), not an importer — the async
weather fetch + dedup-by-grid-cell orchestration lives in the transforms router.

Pure functions here (no I/O) so the resolution + assembly are unit-testable; the
endpoint supplies the fetched weather.
"""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

from . import _shift_label, turbine_cf

snap = use("upstream.snap")
solar_cf = use("upstream.solar_cf")


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # reject NaN


def _coord(gen: dict[str, Any], buses: dict[str, dict[str, Any]]) -> tuple[float | None, float | None]:
    """Resolve a generator's (lat, lon): its own x/y, else its bus's x/y."""
    x, y = _num(gen.get("x")), _num(gen.get("y"))
    if x is not None and y is not None:
        return y, x
    bus = buses.get(str(gen.get("bus")))
    if bus:
        bx, by = _num(bus.get("x")), _num(bus.get("y"))
        if bx is not None and by is not None:
            return by, bx
    return None, None


def point_key(lat: float, lon: float) -> str:
    """Grid-cell key for deduplicating fetches (matches the cache grid)."""
    return f"{snap(lat)},{snap(lon)}"


def carrier_kind(carrier: str, solar_carriers: list[str], wind_carriers: list[str]) -> str | None:
    """``solar`` or ``wind`` when the carrier is in the list of that technology, else ``None``."""
    for kind, carriers in (("solar", solar_carriers), ("wind", wind_carriers)):
        if carrier.lower() in {str(c).lower() for c in carriers}:
            return kind
    return None


def resolve_targets(
    model: dict[str, list[dict[str, Any]]],
    solar_carriers: list[str],
    wind_carriers: list[str],
) -> tuple[list[tuple[str, str, float, float]], list[str]]:
    """Renewable generators to attach + those skipped for want of a coordinate.

    Returns ``([(gen_name, kind, lat, lon)], [skipped_gen_name])``. The lists are exactly the carriers of each
    technology (an empty one: none).
    """
    gens = model.get("generators") or []
    buses = {str(b.get("name")): b for b in (model.get("buses") or [])}
    targets: list[tuple[str, str, float, float]] = []
    skipped: list[str] = []
    for g in gens:
        name = str(g.get("name") or "")
        if not name:
            continue
        kind = carrier_kind(str(g.get("carrier") or ""), solar_carriers, wind_carriers)
        if kind is None:
            continue
        lat, lon = _coord(g, buses)
        if lat is None or lon is None:
            skipped.append(name)
            continue
        targets.append((name, kind, lat, lon))
    return targets, skipped


def build_profile_rows(
    targets: list[tuple[str, str, float, float]],
    point_by_key: dict[str, dict[str, Any]],
    performance_ratio: float = 1.0,
    utc_offset: float = 0,
    source: str = "open-meteo",
    turbine: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Assemble ``generators-p_max_pu`` rows attaching each target to its point.

    ``point_by_key`` maps :func:`point_key` → ``{"time", "ghi", "wind_ms"}``.
    ``utc_offset`` shifts snapshot labels from UTC to local time so the diurnal
    profile lines up with local demand. ``turbine``: see :func:`.turbine_cf`. Returns ``(rows, snapshots, attached)``.
    """
    series: dict[str, list[float]] = {}
    times: list[str] = []
    for name, kind, lat, lon in targets:
        pt = point_by_key.get(point_key(lat, lon))
        if not pt:
            continue
        if not times and pt.get("time"):
            times = list(pt["time"])
        cf = solar_cf(pt.get("ghi") or [], performance_ratio) if kind == "solar" else turbine_cf(pt.get("wind_ms") or [], source, turbine or {})
        if cf:
            series[name] = cf

    snapshots = [_shift_label(str(t).replace("T", " "), utc_offset) for t in times]
    rows: list[dict[str, Any]] = []
    for i, snap_label in enumerate(snapshots):
        row: dict[str, Any] = {"snapshot": snap_label}
        for name, cf in series.items():
            if i < len(cf):
                row[name] = round(cf[i], 4)
        rows.append(row)
    return rows, snapshots, list(series)
