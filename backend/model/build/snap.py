"""Connect components to their nearest bus. Pure, no I/O; shared by the GUI and MCP.

Python port of ``model/build/logic/snap.ts``, kept behaviour-identical (parity tests in ``backend/tests/model/test_forge_build_helpers.py``).

Algorithm (haversine, snap):
    $$a = \\sin^2(\\Delta\\varphi/2) + \\cos\\varphi_1\\cos\\varphi_2\\sin^2(\\Delta\\lambda/2),
    \\quad d = 2R\\,\\arcsin(\\min(1,\\sqrt a))$$
    ASCII: a = sin(dlat/2)^2 + cos(lat1)*cos(lat2)*sin(dlon/2)^2; d = 2R*asin(min(1, sqrt(a)))
    with phi = latitude, lambda = longitude (radians), R = 6371.0088 km (IUGG mean radius).
"""

from __future__ import annotations

import math
from typing import Any

from backend.app.hook_registry.table import use
from backend.tools.forge.helpers import Row

cell_number = use("forge.cell_number")
cell_text = use("forge.cell_text")

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    """Great-circle distance between two lat/lon points, km."""
    d_lat = math.radians(lat_b - lat_a)
    d_lon = math.radians(lon_b - lon_a)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat_a)) * math.cos(math.radians(lat_b)) * math.sin(d_lon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


SNAP_ANCHORS: tuple[tuple[str, str, str], ...] = (
    ("x", "y", "bus"),
    ("x0", "y0", "bus0"),
    ("x1", "y1", "bus1"),
)


def anchor_coord(row: Row, x_key: str, y_key: str) -> tuple[float, float] | None:
    """``(lat, lon)`` of a row's coordinate anchor, or None when absent/non-finite."""
    x = row.get(x_key)
    y = row.get(y_key)
    if x is None or x == "" or y is None or y == "":
        return None
    lon, lat = cell_number(x), cell_number(y)
    # numberValue maps junk to 0, exactly as the TS does; only finite values pass.
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    return lat, lon


def build_targets(rows: list[Row]) -> list[dict[str, Any]]:
    """Rows with a finite x/y and a name, as snap targets (x = lon, y = lat)."""
    out = []
    for row in rows:
        c = anchor_coord(row, "x", "y")
        name = cell_text(row.get("name")).strip()
        if c and name:
            out.append({"name": name, "lat": c[0], "lon": c[1]})
    return out


def _nearest(targets: list[dict[str, Any]], lat: float, lon: float) -> tuple[dict[str, Any], float] | None:
    best: dict[str, Any] | None = None
    best_km = math.inf
    for t in targets:
        km = haversine_km(lat, lon, t["lat"], t["lon"])
        if km < best_km:
            best_km, best = km, t
    return (best, best_km) if best is not None else None


def snap_sheet(rows: list[Row], targets: list[dict[str, Any]], buffer_km: float) -> dict[str, Any]:
    """Snap each row's bus / bus0 / bus1 to the nearest target within ``buffer_km``.

    Returns ``{rows, assigned, outside, noCoords, anchors}``; out-of-buffer
    anchors are listed in ``outside`` and left unchanged. Input rows are not mutated.
    """
    outside: list[dict[str, Any]] = []
    anchors_used: list[str] = []
    assigned = 0
    no_coords = 0
    out_rows: list[Row] = []
    for i, row in enumerate(rows):
        nxt: Row | None = None
        had_anchor = False
        for x_key, y_key, bus_key in SNAP_ANCHORS:
            c = anchor_coord(row, x_key, y_key)
            if not c:
                continue
            had_anchor = True
            near = _nearest(targets, c[0], c[1])
            if not near:
                continue
            target, km = near
            label = cell_text(row.get("name")).strip() or f"row {i + 1}"
            if km <= buffer_km:
                if cell_text(row.get(bus_key)).strip() != target["name"]:
                    if nxt is None:
                        nxt = dict(row)
                    nxt[bus_key] = target["name"]
                assigned += 1
                if bus_key not in anchors_used:
                    anchors_used.append(bus_key)
            else:
                outside.append({"name": label, "field": bus_key, "km": km, "nearest": target["name"]})
        if not had_anchor:
            no_coords += 1
        out_rows.append(nxt if nxt is not None else row)
    return {
        "rows": out_rows,
        "assigned": assigned,
        "outside": outside,
        "noCoords": no_coords,
        "anchors": anchors_used,
    }


def sheet_snappable(rows: list[Row]) -> bool:
    return any(anchor_coord(r, a[0], a[1]) is not None for r in rows for a in SNAP_ANCHORS)
