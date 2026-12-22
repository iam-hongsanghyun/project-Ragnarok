"""Forge tools: query and edit, clustering, slice, merge, line rating, snapping, bulk adjust and conversions.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

The maths lives in ``backend/app/model/forge/helpers.py``, so the UI and these tools return the same numbers.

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

from mcp.types import ToolAnnotations

from ...catalogue import declare_areas
from ...server import (
    _MUT,
    _RO,
    _autonomy,
    _gated_preview,
    _needs_confirm,
    _preview,
    get_client,
    mcp,
)
from ..core.settings import project_setting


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
        "fom_cost, lifetime and discount_rate, capital_cost blank; discount_rate, default the project's). Without confirm=true "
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
    if discount_rate is None:
        discount_rate = await project_setting("discountRate")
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


def _outcome(effect: str, args: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    """The preview of a transform that was computed but not written: its counts, without the model."""
    return {**_preview(effect, args), "result": {k: v for k, v in resp.items() if k != "model" and v is not None}}


async def _apply(resp: dict[str, Any]) -> dict[str, Any]:
    await get_client().save_model(resp["model"])
    return {"status": "applied", "before": resp.get("before"), "after": resp.get("after")}


@mcp.tool(
    annotations=_MUT,
    description="Reduce the number of snapshots (representative days, resampling, downsampling) to speed up a run, with PyPSA's native temporal clustering and replace the working model. method: resample (offset like '3h' or '1D', optional drop_leap_day, aggregation_rules), downsample (stride >= 2) or segment (num_segments contiguous TSAM segments via tsam 4.1.1, installed in the backend; solver names the MIP solver tsam uses, default highs). Snapshot weightings keep annual energy and cost correct. This is the VISIBLE way to change the resolution (the run option snapshotWeight > 1 is refused): resample writes the reduced snapshots, the weightings and block-mean series into the workbook; downsample is PyPSA's point sampling (every stride-th snapshot, weight x stride). Without confirm=true it returns the snapshots, buses and weighted hours before and after; nothing is written.",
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
    resp = await get_client().temporal_cluster(**{k: v for k, v in args.items() if v is not None})
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome(f"Temporal clustering ({method}) of the working model.", args, resp)
    return await _apply(resp)


@mcp.tool(
    annotations=_MUT,
    description="Keep only part of the model, e.g. the first week of snapshots or a subset of buses. Snapshot window (start/end: integer positions, end exclusive, or ISO labels, inclusive) and/or a bus subset (buses) of the working model via n.slice_network. Without confirm=true it returns the counts before and after; nothing is written.",
)
async def slice_model(start: int | str | None = None, end: int | str | None = None, buses: list[str] | None = None, confirm: bool = False) -> Any:
    args = {"start": start, "end": end, "buses": buses}
    resp = await get_client().slice_network(**{k: v for k, v in args.items() if v is not None})
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome("Slice the working model to a window / bus subset.", args, resp)
    return await _apply(resp)


@mcp.tool(
    annotations=_MUT,
    description="Merge another model into the working model with n.merge: give other_run (a stored run name) OR other_session_id. Component names must be unique across the two. components_to_skip lists PyPSA component classes of the other model to leave out, e.g. ['Carrier', 'Load'], not single names. Without confirm=true it returns the counts before and after; nothing is written.",
)
async def merge_models(other_run: str | None = None, other_session_id: str | None = None, components_to_skip: list[str] | None = None, with_time: bool = True, confirm: bool = False) -> Any:
    args = {"otherRun": other_run, "otherSessionId": other_session_id, "componentsToSkip": components_to_skip, "withTime": with_time}
    resp = await get_client().merge_network(**{k: v for k, v in args.items() if v is not None})
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome("Merge another model into the working model.", args, resp)
    return await _apply(resp)


@mcp.tool(
    annotations=_MUT,
    description="Hierarchical agglomerative (HAC) spatial clustering to n_clusters buses on numeric bus columns (features, default ['x','y']), linkage ward|complete|average|single, affinity euclidean|l1|l2|manhattan|cosine (ward needs euclidean). aggregate_components, resolve_conflicts and conflict_strategy as in cluster_network. Returns the busmap and the line map back to the original grid. Without confirm=true it returns the result without writing it.",
)
async def cluster_network_hac(
    n_clusters: int,
    features: list[str] | None = None,
    linkage: str = "ward",
    affinity: str = "euclidean",
    aggregate_components: list[str] | None = None,
    confirm: bool = False,
    resolve_conflicts: bool | None = None,
    conflict_strategy: str | None = None,
) -> Any:
    client = get_client()
    args = {"method": "hac", "resolveConflicts": resolve_conflicts, "conflictStrategy": conflict_strategy, "hacFeatures": features, "hacLinkage": linkage, "hacAffinity": affinity,
            "aggregateComponents": aggregate_components}
    resp = await client.cluster_network(n_clusters, **args)
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome(f"HAC-cluster the network to {n_clusters} buses.", {"nClusters": n_clusters, **args}, resp)
    await client.save_model(resp["model"])
    return {"status": "applied", "method": resp.get("method"), "before": resp.get("before"),
            "after": resp.get("after"), "busmap": resp.get("busmap"), "linemap": resp.get("linemap")}


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Cluster/reduce the network to fewer buses (method: modularity|kmeans) or merge buses sharing a column value (group_by_column, e.g. 'country'). aggregate_components additionally merges one-port components by carrier per merged bus (any of Generator, StorageUnit, Store, Load, ShuntImpedance, Link). When buses/lines in a cluster disagree on an attribute, resolve_conflicts=true (default) merges them using conflict_strategy (mean|max|min|zero|default); set resolve_conflicts=false to fail instead and surface the disagreement. Without confirm=true it returns the counts before and after; nothing is written.",
)
async def cluster_network(
    n_clusters: int = 0,
    method: str = "modularity",
    group_by_column: str | None = None,
    aggregate_components: list[str] | None = None,
    resolve_conflicts: bool | None = None,
    conflict_strategy: str | None = None,
    confirm: bool = False,
) -> Any:
    client = get_client()
    args: dict[str, Any] = {
        "method": method,
        "groupByColumn": group_by_column,
        "aggregateComponents": aggregate_components,
        "resolveConflicts": resolve_conflicts,
        "conflictStrategy": conflict_strategy,
    }
    resp = await client.cluster_network(n_clusters, **args)
    if _needs_confirm(cheap=False) and not confirm:
        eff = (
            f"Cluster by column {group_by_column!r}."
            if group_by_column
            else f"Cluster network to {n_clusters} buses ({method})."
        )
        return _outcome(eff, {"nClusters": n_clusters, **args}, resp)
    await client.save_model(
        resp["model"]
    )  # cluster returns a full reduced model → replace
    return {
        "status": "applied",
        "method": resp.get("method"),
        "before": resp.get("before"),
        "after": resp.get("after"),
        "resolvedConflicts": resp.get("resolvedConflicts"),
    }


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description=(
        "Increase or decrease the total installed capacity of a carrier (e.g. all gas, wind or solar generators) to a target (MW), distributed across that "
        "carrier's generators. method: 'proportional' (keep current ratios) | 'equal' | "
        "'custom' (per-generator MW in `shares`, must sum to target_mw). mode: 'cap' "
        "writes p_nom_max and marks units extendable — built capacity is bounded AT the "
        "target; 'fix' writes p_nom and marks units non-extendable — installed capacity "
        "EQUALS the target. Without confirm=true it returns the change per generator; nothing is written."
    ),
)
async def adjust_carrier_capacity(
    carrier: str,
    target_mw: float,
    method: str = "proportional",
    mode: str = "cap",
    shares: dict[str, float] | None = None,
    confirm: bool = False,
) -> Any:
    client = get_client()
    args: dict[str, Any] = {
        "carrier": carrier,
        "targetMw": target_mw,
        "method": method,
        "mode": mode,
        "shares": shares,
    }
    resp = await client.scale_carrier_capacity(**args)
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome(f"Set {carrier!r} capacity to {target_mw:g} MW ({method}, mode={mode}).", args, resp)
    await client.save_model(resp["model"])  # transform returns a full model → replace
    return {
        "status": "applied",
        "carrier": carrier,
        "targetMw": target_mw,
        "method": resp.get("method"),
        "mode": resp.get("mode"),
        "before": resp.get("before"),
        "after": resp.get("after"),
        "perUnit": resp.get("perUnit"),
        "notes": resp.get("notes"),
    }


@mcp.tool(
    annotations=_MUT,
    description=(
        "Bulk conditional edit — Ragnarok's Forge Query & Edit. Select a component "
        "'target' sheet (e.g. 'generators') and an 'attribute' column; narrow rows "
        "with ANDed 'filters' (each {column, op in eq|ne|contains|in|gt|lt|ge|le, "
        "value, or values = a list for 'in', optional join {component, ref_column} for a one-hop link: "
        "{column: 'country', op: 'eq', value: 'DE', join: {component: 'buses', ref_column: 'bus'}} keeps the generators "
        "whose bus is in DE); then 'edit' {op, amount}: set (to amount) | add (amount) | multiply (amount is the factor: 1.2 = +20%) | "
        "derive (static only: coefficient * source_attr + constant, defaults 1 and 0). For op 'add' on a time series also "
        "unit: 'mw' (amount at every snapshot, default) | 'mwh' (energy over the whole window), scope: 'each' (every series gets the "
        "amount, default) | 'total' (the amount is the change of the group), split of a total: 'proportional' (to energy, default) | 'equal'. "
        "temporal=true edits the '{target}-{attribute}' time-series sheet instead. "
        "This is the ONLY way to do 'raise marginal_cost 20% on every coal generator' "
        "in one call. Without confirm=true it returns a real preview (match count + "
        "before/after sample + warnings); a non-empty 'warnings' means apply would fail. "
        "confirm=true applies it."
    ),
)
async def forge_query(
    target: str,
    attribute: str,
    edit: dict[str, Any],
    filters: list[dict[str, Any]] | None = None,
    temporal: bool = False,
    confirm: bool = False,
) -> Any:
    client = get_client()
    req = {"target": target, "attribute": attribute, "edit": edit,
           "filters": filters or [], "temporal": temporal}
    # The forge /preview endpoint IS the human-readable confirmation (real match
    # count + sample), so a gated call returns that instead of the generic stub.
    if _needs_confirm(cheap=False) and not confirm:
        preview = await client.forge_query(apply=False, req=req)
        return {"status": "preview", "autonomy": _autonomy(),
                "confirmHint": "Re-invoke with confirm=true to apply.", **preview}
    return await client.forge_query(apply=True, req=req)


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
    "cluster_network": "transforms",
    "adjust_carrier_capacity": "build",
    "forge_query": "build",
})
