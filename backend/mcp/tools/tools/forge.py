"""Forge tools: query and edit, bulk adjust, capacity of a carrier.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

The maths lives in ``backend/tools/forge/helpers.py``, so the UI and these tools return the same numbers.

* ``forge_query``             - WRITE/GATE: select rows by a query and edit them.
* ``adjust_carrier_capacity`` - WRITE/GATE: scale the capacity of a carrier.
* ``adjust_values``           - WRITE/GATE: bulk multiply / add / set one attribute; returns a baseline for revert.
* ``revert_adjustments``      - WRITE/GATE: restore the originals from that baseline.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _autonomy, _gated_preview, _needs_confirm, _outcome, get_client, mcp

_ADJUSTMENT_DOC = (
    "'adjustments' is a list of {sheet, attribute, action: multiply|add|set, amount, filters: [{column, value}]} "
    "(filters are ANDed equality matches; multiply amount is a percent, 100 = unchanged)."
)

_MODE_DOC = (
    "Each edit is an entry in the log of the function that owns the rows, computed from the kept ORIGINAL values: mode 'replace' (default) takes the place of the "
    "earlier entry of the same kind on the same cells, so x2 and then x4 gives x4; 'add' leaves it, so both act. See get_function_log, remove_log_entry, go_back_in_log."
)


@mcp.tool(
    annotations=_MUT,
    description=(
        "Increase, decrease or set values in bulk, e.g. scale all gas generator capacity or costs by a percentage (Forge bulk adjust): " + _ADJUSTMENT_DOC + " The lines of one call all act, in order. multiply/add skip rows "
        "whose attribute is not numeric; set always writes. A sheet, column or filter column that is not in the model, and a filter without a value, is refused. " + _MODE_DOC + " Returns {changed, perAdjustment, baseline, log, notes}: notes names the lines whose filters match no row; log has the entries "
        "with original and new values; baseline holds the originals for revert_adjustments. Without "
        "confirm=true returns the dry run."
    ),
)
async def adjust_values(
    adjustments: list[dict[str, Any]], baseline: dict[str, Any] | None = None, confirm: bool = False, mode: str = "replace",
) -> Any:
    gated = _needs_confirm(cheap=False) and not confirm
    res = await get_client().forge_adjust(
        {"adjustments": adjustments, "baseline": baseline or {}, "apply": not gated, "mode": mode}
    )
    res["sheets"] = {name: len(rows) for name, rows in (res.get("sheets") or {}).items()}  # counts, not rows
    return _gated_preview(res) if gated else res


@mcp.tool(
    annotations=_MUT,
    description=(
        "Undo adjust_values: restore the cells targeted by 'adjustments' to their ORIGINAL value from 'baseline' "
        "(a cell that was absent originally is removed), and take these cells out of the log. " + _ADJUSTMENT_DOC + " Idempotent. Without confirm=true "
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
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description=(
        "Increase or decrease the total installed capacity of a carrier (e.g. all gas, wind or solar generators) to a target (MW), distributed across that "
        "carrier's units of one component: component (required): generators, storage_units, links, stores (MWh), lines or transformers (MVA). method (required): 'proportional' (keep current ratios) | 'equal' | "
        "'custom' (per-generator MW in `shares`, must sum to target_mw). mode (required): 'cap' "
        "writes p_nom_max and marks units extendable — built capacity is bounded AT the "
        "target; 'fix' writes p_nom and marks units non-extendable — installed capacity "
        "EQUALS the target. The original values are kept in the log of the function that owns the generators: another target for the carrier, of either mode, replaces "
        "this one and takes its shares from the originals. See get_function_log, remove_log_entry, go_back_in_log. "
        "Without confirm=true it returns the change per generator; nothing is written."
    ),
)
async def adjust_carrier_capacity(
    carrier: str,
    target_mw: float,
    method: str | None = None,
    mode: str | None = None,
    shares: dict[str, float] | None = None,
    confirm: bool = False,
    component: str | None = None,
) -> Any:
    client = get_client()
    args: dict[str, Any] = {
        "carrier": carrier,
        "targetMw": target_mw,
        "method": method,
        "mode": mode,
        "shares": shares,
        "component": component,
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
        "log": resp.get("log"),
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
        "unit (required): 'mw' (amount at every snapshot) | 'mwh' (energy over the whole window), scope (required): 'each' (every series gets the "
        "amount) | 'total' (the amount is the change of the group), split, required for a total: 'proportional' (to energy) | 'equal'. "
        "temporal=true edits the '{target}-{attribute}' time-series sheet instead. "
        "This is the ONLY way to do 'raise marginal_cost 20% on every coal generator' "
        "in one call. Without confirm=true it returns a real preview (match count + "
        "before/after sample + warnings); a non-empty 'warnings' means apply would fail. "
        "confirm=true applies it. " + _MODE_DOC + " The preview lists the entries already applied to these cells (applied) and those it would replace (replaces)."
    ),
)
async def forge_query(
    target: str,
    attribute: str,
    edit: dict[str, Any],
    filters: list[dict[str, Any]] | None = None,
    temporal: bool = False,
    confirm: bool = False,
    mode: str = "replace",
) -> Any:
    client = get_client()
    req = {"target": target, "attribute": attribute, "edit": edit,
           "filters": filters or [], "temporal": temporal, "mode": mode}
    # The forge /preview endpoint IS the human-readable confirmation (real match
    # count + sample), so a gated call returns that instead of the generic stub.
    if _needs_confirm(cheap=False) and not confirm:
        preview = await client.forge_query(apply=False, req=req)
        return {"status": "preview", "autonomy": _autonomy(),
                "confirmHint": "Re-invoke with confirm=true to apply.", **preview}
    return await client.forge_query(apply=True, req=req)


# Tool areas (see catalogue.py).
declare_areas({
    "adjust_values": "build",
    "revert_adjustments": "build",
    "adjust_carrier_capacity": "build",
    "forge_query": "build",
})
