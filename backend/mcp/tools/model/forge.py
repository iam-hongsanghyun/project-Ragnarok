"""Forge tools: query and edit, clustering, slice, merge, line rating, snapping, bulk adjust and conversions.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

The maths lives in ``backend/app/forge_helpers.py``, so the UI and these tools return the same numbers.

* ``forge_query``            - WRITE/GATE: select rows by a query and edit them.
* ``cluster_network`` / ``cluster_network_hac`` / ``temporal_cluster`` - WRITE/GATE: fewer buses or fewer snapshots.
* ``slice_model`` / ``merge_models`` - WRITE/GATE: keep a window or a bus subset; merge another model in.
* ``adjust_carrier_capacity`` - WRITE/GATE: scale the capacity of a carrier.
* ``apply_seasonal_rating``  - WRITE/GATE: ``Lines.apply_seasonal_rating`` -> ``lines-s_max_pu``.
* ``snap_to_buses``          - WRITE/GATE: connect components with x/y to their nearest bus.
* ``adjust_values``          - WRITE/GATE: bulk multiply / add / set one attribute; returns a baseline for revert.
* ``revert_adjustments``     - WRITE/GATE: restore the originals from that baseline.
* ``list_conversions``       - read-only: the sector-coupling conversion templates.
* ``add_conversion``         - WRITE/GATE: add a conversion technology (Link + carrier bus + carriers + fuel supply).
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import (
    _MUT,
    _RO,
    _gated_preview,
    _needs_confirm,
    _preview,
    get_client,
    mcp,
)


@mcp.tool(
    annotations=_RO,
    description=(
        "The sector-coupling conversion templates (CCGT, OCGT, CHP, electrolyser, fuel cell, heat pump, resistive "
        "heater, gas boiler, methanation) with efficiency, capital cost and fuel assumptions, plus the default "
        "anchor bus of the working model. Use with add_conversion."
    ),
)
async def list_conversions() -> Any:
    return await get_client().list_conversions()


@mcp.tool(
    annotations=_MUT,
    description=(
        "Forge spatial snap: set bus / bus0 / bus1 of every row on 'sheet' that carries x/y (x0/y0, x1/y1 for "
        "branches) to its nearest bus within 'buffer_km' (great-circle). Components beyond the buffer are left "
        "unchanged and listed under 'outside'. Without confirm=true returns the dry-run result (assigned, "
        "outside, noCoords) without writing; confirm=true writes the sheet."
    ),
)
async def snap_to_buses(sheet: str, buffer_km: float = 50.0, confirm: bool = False) -> Any:
    client = get_client()
    gated = _needs_confirm(cheap=False) and not confirm
    res = await client.forge_snap(sheet=sheet, bufferKm=buffer_km, apply=not gated)
    if gated:
        res.pop("rows", None)  # the preview is the counts, not the whole sheet
        return _gated_preview(res)
    res.pop("rows", None)
    return res


_ADJUSTMENT_DOC = (
    "'adjustments' is a list of {sheet, attribute, action: multiply|add|set, amount, filters: [{column, value}]} "
    "(filters are ANDed equality matches; multiply amount is a percent, 100 = unchanged)."
)


@mcp.tool(
    annotations=_MUT,
    description=(
        "Increase, decrease or set values in bulk, e.g. scale all gas generator capacity or costs by a percentage (Forge bulk adjust): " + _ADJUSTMENT_DOC + " Later adjustments see earlier ones. multiply/add skip rows "
        "whose attribute is not numeric; set always writes. Returns {changed, perAdjustment, baseline}; keep "
        "'baseline' to undo with revert_adjustments (it holds the ORIGINAL values, first touch wins). Without "
        "confirm=true returns the dry-run counts only."
    ),
)
async def adjust_values(
    adjustments: list[dict[str, Any]], baseline: dict[str, Any] | None = None, confirm: bool = False,
) -> Any:
    gated = _needs_confirm(cheap=False) and not confirm
    res = await get_client().forge_adjust(
        {"adjustments": adjustments, "baseline": baseline or {}, "apply": not gated}
    )
    res["sheets"] = {name: len(rows) for name, rows in (res.get("sheets") or {}).items()}  # counts, not rows
    return _gated_preview(res) if gated else res


@mcp.tool(
    annotations=_MUT,
    description=(
        "Undo adjust_values: restore the cells targeted by 'adjustments' to their ORIGINAL value from 'baseline' "
        "(a cell that was absent originally is removed). " + _ADJUSTMENT_DOC + " Idempotent. Without confirm=true "
        "returns the dry-run count."
    ),
)
async def revert_adjustments(
    adjustments: list[dict[str, Any]], baseline: dict[str, Any], confirm: bool = False,
) -> Any:
    gated = _needs_confirm(cheap=False) and not confirm
    res = await get_client().forge_adjust(
        {"adjustments": adjustments, "baseline": baseline, "apply": not gated}, revert=True
    )
    res["sheets"] = {name: len(rows) for name, rows in (res.get("sheets") or {}).items()}
    return _gated_preview(res) if gated else res


@mcp.tool(
    annotations=_MUT,
    description=(
        "Add a heat pump, electric boiler, CHP, fuel cell, methanation or simple gas turbine conversion link to the working model - the Link plus any missing carrier bus, carriers "
        "and (for gas-fed templates) a fuel-supply generator, reusing existing ones. 'template_id' from "
        "list_conversions; 'anchor_bus' is the electricity bus (default: first electricity bus); p_nom is MW of "
        "input capacity unless extendable=true (the solver sizes it: the row carries PyPSA's overnight_cost, "
        "fom_cost, lifetime and discount_rate, capital_cost blank; pass discount_rate, e.g. 0.07). Without confirm=true "
        "returns the fragment that would be merged."
    ),
)
async def add_conversion(
    template_id: str,
    anchor_bus: str | None = None,
    name: str | None = None,
    p_nom: float = 100.0,
    extendable: bool = False,
    discount_rate: float | None = None,
    confirm: bool = False,
) -> Any:
    gated = _needs_confirm(cheap=False) and not confirm
    res = await get_client().build_conversion(
        templateId=template_id, anchorBus=anchor_bus, name=name, pNom=p_nom,
        extendable=extendable, discountRate=discount_rate, apply=not gated,
    )
    return _gated_preview(res) if gated else res


_SEASONAL_DOC = (
    "Write per-snapshot line limits (lines-s_max_pu) from summer/winter MVA ratings, via PyPSA's "
    "Lines.apply_seasonal_rating. ratings = {line: {summer: MVA, winter: MVA}}; s_nom is unchanged "
    "(the limit is rating / s_nom). summer_months defaults to the northern hemisphere 4-9; pass "
    "[10,11,12,1,2,3] for the southern. compose=true multiplies into an existing s_max_pu (keeps N-1 "
    "margins); false overwrites. Needs datetime snapshots. Replaces the working model on confirm."
)


@mcp.tool(annotations=_MUT, description=_SEASONAL_DOC)
async def apply_seasonal_rating(
    ratings: dict[str, dict[str, float]],
    summer_months: list[int] | None = None,
    compose: bool = True,
    confirm: bool = False,
) -> Any:
    client = get_client()
    args = {"ratings": ratings, "summerMonths": summer_months, "compose": compose}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Apply seasonal ratings to {len(ratings)} line(s).", args)
    resp = await client.seasonal_rating(**args)
    await client.save_model(resp["model"])
    return {
        "status": "applied",
        "lines": resp.get("lines"),
        "summerMonths": resp.get("summerMonths"),
        "compose": resp.get("compose"),
        "snapshots": resp.get("snapshots"),
    }


async def _apply(resp: dict[str, Any]) -> dict[str, Any]:
    await get_client().save_model(resp["model"])
    return {"status": "applied", "before": resp.get("before"), "after": resp.get("after")}


@mcp.tool(
    annotations=_MUT,
    description="Reduce the number of snapshots (representative days, resampling, downsampling) to speed up a run, with PyPSA's native temporal clustering and replace the working model. method: resample (offset like '3h' or '1D', optional drop_leap_day, aggregation_rules), downsample (stride >= 2) or segment (num_segments contiguous TSAM segments via tsam 4.1.1, installed in the backend; solver names the MIP solver tsam uses, default highs). Snapshot weightings keep annual energy and cost correct. This is the VISIBLE way to change the resolution (the run option snapshotWeight > 1 is refused): resample writes the reduced snapshots, the weightings and block-mean series into the workbook; downsample is PyPSA's point sampling (every stride-th snapshot, weight x stride). Applied on confirm.",
)
async def temporal_cluster(
    method: str = "resample",
    offset: str | None = None,
    stride: int | None = None,
    num_segments: int | None = None,
    drop_leap_day: bool = False,
    aggregation_rules: dict[str, str] | None = None,
    solver: str | None = None,
    confirm: bool = False,
) -> Any:
    args = {"method": method, "offset": offset, "stride": stride, "numSegments": num_segments,
            "dropLeapDay": drop_leap_day, "aggregationRules": aggregation_rules, "solver": solver}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Temporal clustering ({method}) of the working model.", args)
    return await _apply(await get_client().temporal_cluster(**{k: v for k, v in args.items() if v is not None}))


@mcp.tool(
    annotations=_MUT,
    description="Keep only part of the model, e.g. the first week of snapshots or a subset of buses. Snapshot window (start/end: integer positions, end exclusive, or ISO labels, inclusive) and/or a bus subset (buses) of the working model via n.slice_network. Applied on confirm.",
)
async def slice_model(start: int | str | None = None, end: int | str | None = None, buses: list[str] | None = None, confirm: bool = False) -> Any:
    args = {"start": start, "end": end, "buses": buses}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Slice the working model to a window / bus subset.", args)
    return await _apply(await get_client().slice_network(**{k: v for k, v in args.items() if v is not None}))


@mcp.tool(
    annotations=_MUT,
    description="Merge another model into the working model with n.merge: give other_run (a stored run name) OR other_session_id. Component names must be unique across the two. components_to_skip lists components to leave out. Applied on confirm.",
)
async def merge_models(other_run: str | None = None, other_session_id: str | None = None, components_to_skip: list[str] | None = None, with_time: bool = True, confirm: bool = False) -> Any:
    args = {"otherRun": other_run, "otherSessionId": other_session_id, "componentsToSkip": components_to_skip, "withTime": with_time}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Merge another model into the working model.", args)
    return await _apply(await get_client().merge_network(**{k: v for k, v in args.items() if v is not None}))


@mcp.tool(
    annotations=_MUT,
    description="Hierarchical agglomerative (HAC) spatial clustering to n_clusters buses on numeric bus columns (features, default ['x','y']), linkage ward|complete|average|single, affinity euclidean|l1|l2|manhattan|cosine (ward needs euclidean). Returns the busmap and the line map back to the original grid. Applied on confirm.",
)
async def cluster_network_hac(
    n_clusters: int,
    features: list[str] | None = None,
    linkage: str = "ward",
    affinity: str = "euclidean",
    aggregate_components: list[str] | None = None,
    confirm: bool = False,
) -> Any:
    client = get_client()
    args = {"method": "hac", "hacFeatures": features, "hacLinkage": linkage, "hacAffinity": affinity,
            "aggregateComponents": aggregate_components}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"HAC-cluster the network to {n_clusters} buses.", {"nClusters": n_clusters, **args})
    resp = await client.cluster_network(n_clusters, **args)
    await client.save_model(resp["model"])
    return {"status": "applied", "method": resp.get("method"), "before": resp.get("before"),
            "after": resp.get("after"), "busmap": resp.get("busmap"), "linemap": resp.get("linemap")}


# Tool areas (see catalogue.py).
declare_areas({
    "list_conversions": "composites",
    "snap_to_buses": "build",
    "adjust_values": "build",
    "revert_adjustments": "build",
    "add_conversion": "composites",
    "apply_seasonal_rating": "build",
    "temporal_cluster": "transforms",
    "slice_model": "transforms",
    "merge_models": "transforms",
    "cluster_network_hac": "transforms",
})
