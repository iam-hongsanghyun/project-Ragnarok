"""Siting tools: location optimisation (score a region, propose sites, add them to the model).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from ...catalogue import declare_areas
from ...server import _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    description=(
        "Siting scan: sample candidate solar/wind sites in a bbox [minLon, minLat, maxLon, maxLat], fetch their weather "
        "(open-meteo | pvgis | nasa-power, keyless) and build extendable candidate generators + grid-connection links "
        "to the nearest existing buses (capital_cost_per_mw {technology: price} / connection_cost_per_mw_km are OVERNIGHT prices, a technology that is not stated costs 0, so state every one; they are written as PyPSA's "
        "overnight_cost with lifetime and the discount_rate you pass, e.g. 0.07 - required); the capacity-expansion solve then picks the winners. Buses and target snapshots "
        "default to the working model's, so CF series land on its window. apply=false (default) only returns the "
        "candidates; apply=true merges them into the model like the GUI's 'Add candidates to model' (needs confirm=true). "
        "It scans again; to add exactly the candidates you were shown, scan with include_fragment=true and pass that fragment to "
        "merge_fragment. The project's own discount rate is discountRate in get_run_settings."
    ),
)
async def siting_scan(
    bbox: list[float],
    technologies: list[str] | None = None,
    grid_points: int = 25,
    date_from: str = "2019-01-01",
    date_to: str = "2019-01-31",
    utc_offset: int = 0,
    weather_source: str = "open-meteo",
    site_capacity_mw: float = 100.0,
    capital_cost_per_mw: dict[str, float] | None = None,
    connection_cost_per_mw_km: float = 0.0,
    discount_rate: float | None = None,
    marginal_cost: float = 0.0,
    performance_ratio: float = 0.9,
    use_model_snapshots: bool = True,
    apply: bool = False,
    confirm: bool = False,
    include_fragment: bool = False,
) -> Any:
    client = get_client()
    model = await client.load_full_model(static_only=True)
    buses = [
        {"name": str(b["name"]), "x": float(b["x"]), "y": float(b["y"])}
        for b in (model.get("buses") or [])
        if b.get("name") and _is_number(b.get("x")) and _is_number(b.get("y"))
    ]
    if not buses:
        return {"error": "the working model has no buses with x/y coordinates to connect candidates to."}
    req: dict[str, Any] = {
        "bbox": bbox,
        "technologies": technologies or ["solar", "wind"],
        "gridPoints": grid_points,
        "dateFrom": date_from,
        "dateTo": date_to,
        "utcOffset": utc_offset,
        "weatherSource": weather_source,
        "performanceRatio": performance_ratio,
        "buses": buses,
        "siteCapacityMw": site_capacity_mw,
        "capitalCostPerMw": capital_cost_per_mw or {},
        "connectionCostPerMwKm": connection_cost_per_mw_km,
        "discountRate": discount_rate,
        "marginalCost": marginal_cost,
    }
    if use_model_snapshots:
        page = await client.get_sheet_page("snapshots", 0, 10_000_000)
        snaps = [r.get("snapshot") for r in (page or {}).get("rows", []) if r.get("snapshot")]
        if snaps:
            req["targetSnapshots"] = snaps
    if apply and _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Scan {grid_points} candidate sites (fetches live weather) and add them to the model.",
            {k: v for k, v in req.items() if k not in ("buses", "targetSnapshots")},
        )
    resp = await client.siting_scan(req)
    out = {"candidates": resp.get("candidates"), "preview": resp.get("preview")}
    if include_fragment:
        out["fragment"] = resp.get("fragment")
    if apply:
        await client.apply_fragment(resp.get("fragment") or {})
        out["status"] = "applied"
    else:
        out["status"] = "scanned"
        out["hint"] = "Re-run with apply=true (and confirm=true) to add these candidates to the model."
    return out


def _is_number(v: Any) -> bool:
    try:
        float(v)
        return v is not None and v != ""
    except (TypeError, ValueError):
        return False


# Tool areas (see catalogue.py).
declare_areas({
    "siting_scan": "siting",
})
