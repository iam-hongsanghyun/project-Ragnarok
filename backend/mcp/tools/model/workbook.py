"""Workbook tools: components and their attributes, sheet edits, the typed ``add_*`` constructors and fragment merge.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

A model built here is persisted, visible live in a GUI on the same session, and solvable via the real queue: one unified world.

* ``list_components`` / ``describe_component`` - read-only: every PyPSA component type and its full attribute schema.
* ``edit_sheet``      - WRITE (cheap): in-session edits of one sheet.
* ``add_bus`` / ``add_generator`` / ``add_load`` / ``add_line`` / ``add_storage`` - WRITE (cheap): typed constructors; a name the sheet already has is refused.
* ``add_component`` / ``set_component`` / ``remove_component`` - WRITE: any component, any attribute.
* ``merge_fragment``  - WRITE (gated): merge an importer / siting / PyPSA-Earth fragment into the working model.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.client import RagnarokAPIError
from backend.mcp.server import _BUILD_ANN, _EDIT, _MUT, _RO, _gated_preview, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_MUT,
    description=(
        "Merge a WorkbookFragment (one you wrote: {sheets: {sheet: rows}, snapshots: [labels]}) into the working model with the "
        "GUI's 'Add to workbook' rules: rows are appended with name dedupe (never a whole-sheet replace), carriers "
        "are unioned (existing values win; a fuel-price fragment overwrites and re-prices generators), snapshots are "
        "unioned and temporal sheets widened, provenance recorded. Without confirm=true returns the row counts the "
        "merge would produce."
    ),
)
async def merge_fragment(fragment: dict[str, Any], confirm: bool = False) -> Any:
    gated = _needs_confirm(cheap=False) and not confirm
    res = await get_client().merge_fragment(fragment, apply=not gated)
    res.pop("model", None)  # counts, not the merged model
    return _gated_preview(res) if gated else res


_OUTAGE_NOTES = {
    "forced_outage_rate": "Ragnarok column. Share of time the unit is out in full, 0 to below 1; blank = the default of the chain or the study.",
    "mean_time_to_repair": "Ragnarok column. Mean length of a full outage (h); blank = the default of the chain or the study.",
    "outage_unit_mw": "Ragnarok column. MW of one unit, for a row that stands for several.",
    "partial_outage_rate": "Ragnarok column. Share of time the unit is partly out, below 1 together with forced_outage_rate; blank or 0 = never (set_partial_outages).",
    "partial_outage_capacity_pu": "Ragnarok column. Share of the capacity left in a partial outage, above 0 and below 1.",
    "partial_outage_repair_hours": "Ragnarok column. Mean length of a partial outage (h); blank = mean_time_to_repair.",
}
_MAINTENANCE_NOTES = {
    "maintainable": "true: the solver places maintenance_events outages of maintenance_duration hours, each taking maintenance_pu of the capacity (binaries, a MILP).",
    "maintenance_source": "Ragnarok column. series | place | none: where the outages of this unit come from when maintenance is placed.",
}
_ANGLE_NOTES = {
    "v_ang_max": "Limit on the angle difference in both directions (degrees); inf = none.",
    "v_ang_min": "Ignored since PyPSA 1.4: use v_ang_max.",
}
#: What the workbook shows beside a column (frontend ``model/editor/logic/attributeHints.ts``).
_COLUMN_NOTES: dict[str, dict[str, str]] = {
    "generators": {**_OUTAGE_NOTES, **_MAINTENANCE_NOTES},
    "links": {**_OUTAGE_NOTES, **_MAINTENANCE_NOTES},
    "processes": _MAINTENANCE_NOTES,
    "lines": _ANGLE_NOTES,
    "transformers": {**_ANGLE_NOTES, "phase_shift": "Fixed angle; ignored when phase_shift_min is below phase_shift_max.",
                     "phase_shift_min": "With phase_shift_max above it, the shift is chosen for every snapshot (degrees)."},
    "carriers": {"max_growth": "New capacity per investment period (MW); binds only in a pathway run (set_carrier_growth_limit).",
                 "max_relative_growth": "The same as a ratio of the period before.",
                 "renewable": "Ragnarok column. true | false | blank (Not classified): whether this carrier counts as renewable. Never guessed from co2_emissions or carrier name.",
                 "electricity": "Ragnarok column. true | false | blank: whether buses of this carrier belong to the electric system in the results (dispatch mix, demand, prices). Blank = by name (AC, DC, electricity, elec, power, blank).",
                 "weather_driven": "Ragnarok column. true | false | blank: whether the output follows the weather (a profile, no random outages) in the reliability studies. Blank = by the name: solar, pv or wind."},
    "buses": {"load_shedding": "Ragnarok column. true | false | blank: whether load may be shed at this bus when load shedding is on. Blank = yes, but for a water bus (unit m3).",
              "load_shedding_cost": "Ragnarok column. Value of lost load at this bus (currency/MWh). Blank = the run's loadSheddingCost."},
}


@mcp.tool(
    annotations=_RO,
    description="List every PyPSA component type Ragnarok supports (Bus, Generator, Line, Link, Transformer, StorageUnit, Store, Carrier, GlobalConstraint, …) with its sheet name and attribute count — the full registry, not a curated subset.",
)
async def list_components() -> Any:
    comps = (await get_client().get_config()).get("schema", {}).get("components", {})
    return [
        {
            "component": spec.get("component_name") or sheet,
            "sheet": sheet,
            "label": spec.get("label"),
            "attributes": len(spec.get("attributes", []) or []),
        }
        for sheet, spec in comps.items()
    ]


@mcp.tool(
    annotations=_RO,
    description="Describe a PyPSA component's full attribute schema (name, type, unit, default, required, description). Accepts a component name or sheet name (e.g. 'Generator' or 'generators'). Use before add_component/set_component to know valid attributes. notes explains columns that Ragnarok adds to PyPSA (forced and partial outages, source of maintenance) or that need care.",
)
async def describe_component(component: str) -> Any:
    client = get_client()
    sheet = await client.resolve_sheet(component)
    spec = (await client.get_config())["schema"]["components"][sheet]
    return {
        "component": spec.get("component_name") or sheet,
        "sheet": sheet,
        "label": spec.get("label"),
        "attributes": spec.get("attributes", []),
        "notes": _COLUMN_NOTES.get(sheet, {}),
    }


@mcp.tool(
    annotations=_RO,
    description=(
        "The standard line and transformer types a model may name in the `type` column of its lines and transformers sheets: name, r, x and c per km, "
        "rated current (kA), voltage, cross section; for transformers s_nom (MVA), voltages, losses and tap range. PyPSA works out the impedance and the "
        "rating from the type, the length and num_parallel. kind = line | transformer; contains filters the names, e.g. '380'."
    ),
)
async def list_standard_types(kind: str = "line", contains: str | None = None) -> Any:
    if kind not in ("line", "transformer"):
        return {"error": "kind must be line | transformer."}
    types = (await get_client().get_config())["standard_types"][f"{kind}_types"]
    shown = [t for t in types if not contains or contains.lower() in str(t.get("name")).lower()]
    return {"kind": kind, "types": shown, "total": len(types)}


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=False,
    ),
    description="Edit a sheet in the working session, static or time-series. ops is a list applied in order: {op:'set',row,column,value}, {op:'addRow',values,index?}, {op:'deleteRows',rows:[...]}. row and index count from 0, as in get_sheet_page (offset + place in the page); 'set' on a row that does not exist does nothing. A sheet that does not exist is created by the first edit. Limits on the hourly output of a group of generators have no tool of their own: the sheets RAGNAROK_CarrierOutputCap (at most) and RAGNAROK_CarrierOutputFloor (at least) have a snapshot column and one column per group, in MW, blank = no limit; a column is named by a carrier (gas) or by column=value (fuel=coal&region=north, carrier=ccgt|ocgt). Limits on energy, CO2 or storage discharge over a month, a year or any range: RAGNAROK_PeriodBudgets, a row per limit {name, measure: energy | emissions | dispatch (MWh a storage unit discharges), carrier, generator, storage_unit, period: YYYY-MM or YYYY, or start and end, sense: <= | >= | ==, value, investment_period}. tool_catalogue(area='sheets') lists every RAGNAROK_ sheet with the tools for it. Stochastic scenarios are not a sheet: set_run_settings, stochasticConfig. Whole columns: edit_columns; all rows: clear_sheet; many cells by a condition: forge_query. Guarded when autonomy=manual.",
)
async def edit_sheet(
    name: str, ops: list[dict[str, Any]], confirm: bool = False
) -> Any:
    client = get_client()
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(
            f"Apply {len(ops)} edit op(s) to sheet {name!r}.",
            {"name": name, "ops": ops},
        )
    return await client.patch_sheet(name, ops)


def _row(fixed: dict[str, Any], extra: dict[str, Any] | None) -> dict[str, Any]:
    """Component row from the named fields (drop None) + any passthrough extras."""
    row = {k: v for k, v in fixed.items() if v is not None}
    if extra:
        row.update(extra)
    return row


async def _add(kind: str, sheet: str, row: dict[str, Any], effect: str, confirm: bool) -> Any:
    """Preview or append one component row. A name the sheet already has is refused either way: PyPSA keeps one row per name."""
    client = get_client()
    name = str(row.get("name") or "")
    if await client.has_component(sheet, name):
        return {
            "error": f"{sheet} already has a row named {name!r}; nothing was added. Change that row with set_component('{kind}', {name!r}, ...), or choose another name.",
        }
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(effect, {"sheet": sheet, "row": row})
    return await client.add_row(sheet, row)


@mcp.tool(
    annotations=_BUILD_ANN,
    description="Add a bus (node) to the working model. extra passes any other PyPSA bus attribute (e.g. v_mag_pu_set).",
)
async def add_bus(
    name: str,
    v_nom: float | None = None,
    x: float | None = None,
    y: float | None = None,
    carrier: str | None = None,
    extra: dict[str, Any] | None = None,
    confirm: bool = False,
) -> Any:
    row = _row(
        {"name": name, "v_nom": v_nom, "x": x, "y": y, "carrier": carrier}, extra
    )
    return await _add("Bus", "buses", row, f"Add bus {name!r}.", confirm)


@mcp.tool(
    annotations=_BUILD_ANN,
    description="Add a generator on a bus. Set p_nom_extendable=true for capacity expansion. capital_cost is PyPSA's periodised cost per MW for the MODELLED HORIZON, used as is; to give an upfront price that PyPSA annuitises, pass overnight_cost, lifetime and discount_rate in extra (leave capital_cost blank). extra passes any other PyPSA generator attribute.",
)
async def add_generator(
    name: str,
    bus: str,
    carrier: str | None = None,
    p_nom: float | None = None,
    marginal_cost: float | None = None,
    p_nom_extendable: bool | None = None,
    capital_cost: float | None = None,
    efficiency: float | None = None,
    extra: dict[str, Any] | None = None,
    confirm: bool = False,
) -> Any:
    row = _row(
        {
            "name": name,
            "bus": bus,
            "carrier": carrier,
            "p_nom": p_nom,
            "marginal_cost": marginal_cost,
            "p_nom_extendable": p_nom_extendable,
            "capital_cost": capital_cost,
            "efficiency": efficiency,
        },
        extra,
    )
    return await _add("Generator", "generators", row, f"Add generator {name!r} on bus {bus!r}.", confirm)


@mcp.tool(
    annotations=_BUILD_ANN,
    description="Add a load (electricity demand) on a bus. p_set is the static demand (MW); use a loads-p_set time series for time-varying demand.",
)
async def add_load(
    name: str,
    bus: str,
    p_set: float | None = None,
    carrier: str | None = None,
    extra: dict[str, Any] | None = None,
    confirm: bool = False,
) -> Any:
    row = _row({"name": name, "bus": bus, "p_set": p_set, "carrier": carrier}, extra)
    return await _add("Load", "loads", row, f"Add load {name!r} on bus {bus!r}.", confirm)


@mcp.tool(
    annotations=_BUILD_ANN,
    description="Add an AC transmission line between two buses (bus0, bus1). s_nom = rating (MVA); set s_nom_extendable=true to size it. State x and r (ohm), or a standard type: extra={'type': name from list_standard_types} with length (km). A run refuses a line without either. extra passes any other column.",
)
async def add_line(
    name: str,
    bus0: str,
    bus1: str,
    s_nom: float | None = None,
    x: float | None = None,
    r: float | None = None,
    s_nom_extendable: bool | None = None,
    capital_cost: float | None = None,
    length: float | None = None,
    extra: dict[str, Any] | None = None,
    confirm: bool = False,
) -> Any:
    row = _row(
        {
            "name": name,
            "bus0": bus0,
            "bus1": bus1,
            "s_nom": s_nom,
            "x": x,
            "r": r,
            "s_nom_extendable": s_nom_extendable,
            "capital_cost": capital_cost,
            "length": length,
        },
        extra,
    )
    return await _add("Line", "lines", row, f"Add line {name!r} ({bus0}–{bus1}).", confirm)


@mcp.tool(
    annotations=_BUILD_ANN,
    description="Add a battery (BESS), pumped hydro or other storage unit on a bus (basic StorageUnit row; for a battery with real characteristics see add_plant type bess). max_hours = energy/power ratio. capital_cost is PyPSA's per-horizon cost per MW of power, used as is; pass overnight_cost, lifetime and discount_rate in extra for PyPSA to annuitise. extra passes efficiency_store/dispatch, standing_loss, etc.",
)
async def add_storage(
    name: str,
    bus: str,
    carrier: str | None = None,
    p_nom: float | None = None,
    max_hours: float | None = None,
    efficiency_store: float | None = None,
    efficiency_dispatch: float | None = None,
    capital_cost: float | None = None,
    p_nom_extendable: bool | None = None,
    extra: dict[str, Any] | None = None,
    confirm: bool = False,
) -> Any:
    row = _row(
        {
            "name": name,
            "bus": bus,
            "carrier": carrier,
            "p_nom": p_nom,
            "max_hours": max_hours,
            "efficiency_store": efficiency_store,
            "efficiency_dispatch": efficiency_dispatch,
            "capital_cost": capital_cost,
            "p_nom_extendable": p_nom_extendable,
        },
        extra,
    )
    return await _add("StorageUnit", "storage_units", row, f"Add storage unit {name!r} on bus {bus!r}.", confirm)


@mcp.tool(
    annotations=_BUILD_ANN,
    description="Add ANY PyPSA component (generic constructor over the full registry). component = 'Generator'/'Link'/'Store'/'Transformer'/'Carrier'/… ; attributes = a dict of any valid attributes (see describe_component). For common types the typed add_* tools are handier.",
)
async def add_component(
    component: str,
    name: str,
    attributes: dict[str, Any] | None = None,
    confirm: bool = False,
) -> Any:
    sheet = await get_client().resolve_sheet(component)
    row = {"name": name, **(attributes or {})}
    return await _add(component, sheet, row, f"Add {component} {name!r}.", confirm)


@mcp.tool(
    annotations=_BUILD_ANN,
    description="Set attributes on an existing component (by name) — any component, any attributes. attributes = {attribute: value}.",
)
async def set_component(
    component: str, name: str, attributes: dict[str, Any], confirm: bool = False
) -> Any:
    client = get_client()
    sheet = await client.resolve_sheet(component)
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(
            f"Set {list(attributes)} on {component} {name!r}.",
            {"sheet": sheet, "name": name, "attributes": attributes},
        )
    return await client.set_component(sheet, name, attributes)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Remove components by name (any component type). names = list of names to delete.",
)
async def remove_component(
    component: str, names: list[str], confirm: bool = False
) -> Any:
    client = get_client()
    sheet = await client.resolve_sheet(component)
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Delete {len(names)} {component}(s): {names}.",
            {"sheet": sheet, "names": names},
        )
    return await client.delete_components(sheet, names)


_ASSUMPTIONS_SHEET = "RAGNAROK_Assumptions"
_ASSUMPTION_COLS = ("key", "value", "unit", "category", "status", "source", "notes")
_VALID_ASSUMPTION_STATUSES = ("verified", "uncalibrated", "placeholder")


def _summarize_assumptions(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = dict.fromkeys(_VALID_ASSUMPTION_STATUSES, 0)
    categories: set[str] = set()
    for row in rows:
        st = str(row.get("status") or "uncalibrated").strip().lower()
        if st in counts:
            counts[st] += 1
        cat = str(row.get("category") or "").strip()
        if cat:
            categories.add(cat)
    return {
        "total": len(rows),
        "verified": counts["verified"],
        "uncalibrated": counts["uncalibrated"],
        "placeholder": counts["placeholder"],
        "categories": sorted(categories),
    }


async def _read_assumption_rows(client: Any) -> list[dict[str, Any]]:
    try:
        page = await client.get_sheet_page(_ASSUMPTIONS_SHEET, offset=0, limit=10000)
    except RagnarokAPIError as exc:
        if exc.status == 404:
            return []
        raise
    rows = page.get("rows") if isinstance(page, dict) else []
    return [dict(r) for r in (rows or []) if isinstance(r, dict)]


@mcp.tool(
    annotations=_RO,
    description=(
        "Read universal project assumptions from the RAGNAROK_Assumptions sheet in project.db "
        "(key, value, unit, category, status: verified|uncalibrated|placeholder, source, notes). "
        "Optional category (case-insensitive) and status filters narrow the returned rows while "
        "summary always reflects the full sheet."
    ),
)
async def get_assumptions(
    category: str | None = None,
    status: str | None = None,
) -> Any:
    status_filter = status.strip().lower() if isinstance(status, str) and status.strip() else None
    if status_filter is not None and status_filter not in _VALID_ASSUMPTION_STATUSES:
        return {
            "error": (
                f"Invalid assumption status {status!r}. "
                f"Expected one of: {', '.join(_VALID_ASSUMPTION_STATUSES)}."
            )
        }
    cat_filter = category.strip().lower() if isinstance(category, str) and category.strip() else None
    all_rows = await _read_assumption_rows(get_client())
    filtered: list[dict[str, Any]] = []
    for row in all_rows:
        if cat_filter is not None and str(row.get("category") or "").strip().lower() != cat_filter:
            continue
        if status_filter is not None and str(row.get("status") or "uncalibrated").strip().lower() != status_filter:
            continue
        filtered.append(row)
    return {
        "sheet": _ASSUMPTIONS_SHEET,
        "rows": filtered,
        "summary": _summarize_assumptions(all_rows),
        "filteredCount": len(filtered),
    }


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Upsert, remove, or replace rows in RAGNAROK_Assumptions (stored inside project.db). "
        "Each row needs a non-empty 'key' and may set 'value', 'unit', 'category', "
        "'status' (verified|uncalibrated|placeholder; defaults to uncalibrated), 'source', and 'notes'. "
        "Updating an assumption invalidates cached Flow nodes that bind to that key. "
        "Set replace=true to overwrite the full sheet; remove_keys deletes named keys."
    ),
)
async def set_assumptions(
    rows: list[dict[str, Any]] | None = None,
    remove_keys: list[str] | None = None,
    replace: bool = False,
    confirm: bool = False,
) -> Any:
    incoming_raw = list(rows or [])
    normalized: list[dict[str, Any]] = []
    for idx, raw in enumerate(incoming_raw):
        if not isinstance(raw, dict):
            return {"error": f"rows[{idx}] must be an object."}
        key = str(raw.get("key") or "").strip()
        if not key:
            return {"error": f"rows[{idx}] is missing a non-empty 'key'."}
        raw_status = raw.get("status")
        st = str(raw_status).strip().lower() if raw_status is not None and str(raw_status).strip() else "uncalibrated"
        if st not in _VALID_ASSUMPTION_STATUSES:
            return {
                "error": (
                    f"rows[{idx}] ({key!r}) has invalid status {raw_status!r}. "
                    f"Expected one of: {', '.join(_VALID_ASSUMPTION_STATUSES)}."
                )
            }
        val = raw.get("value")
        norm_val: Any = val if isinstance(val, (bool, int, float, str)) else ("" if val is None else str(val))
        clean_row: dict[str, Any] = {
            "key": key,
            "value": norm_val,
            "unit": str(raw.get("unit") or "") if raw.get("unit") is not None else "",
            "category": str(raw.get("category") or "") if raw.get("category") is not None else "",
            "status": st,
            "source": str(raw.get("source") or "") if raw.get("source") is not None else "",
            "notes": str(raw.get("notes") or "") if raw.get("notes") is not None else "",
        }
        # Keep column order canonical.
        normalized.append({col: clean_row[col] for col in _ASSUMPTION_COLS})

    clean_remove = [str(k).strip() for k in (remove_keys or []) if str(k).strip()]
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(
            f"Update {_ASSUMPTIONS_SHEET} ({len(normalized)} upsert(s), {len(clean_remove)} removal(s), replace={replace}).",
            {
                "sheet": _ASSUMPTIONS_SHEET,
                "upsertCount": len(normalized),
                "removeKeys": clean_remove,
                "replace": replace,
            },
        )

    client = get_client()
    existing_rows = await _read_assumption_rows(client)
    base_rows = [] if replace else list(existing_rows)
    remove_set = set(clean_remove)
    final_rows: list[dict[str, Any]] = [
        r for r in base_rows if str(r.get("key") or "").strip() not in remove_set
    ]
    index_by_key = {str(r.get("key") or "").strip(): i for i, r in enumerate(final_rows)}
    for item in normalized:
        k = item["key"]
        if k in index_by_key:
            final_rows[index_by_key[k]] = item
        else:
            index_by_key[k] = len(final_rows)
            final_rows.append(item)

    if existing_rows or final_rows:
        ops: list[dict[str, Any]] = []
        if existing_rows:
            ops.append({"op": "deleteRows", "rows": list(range(len(existing_rows)))})
        ops.extend({"op": "addRow", "values": r} for r in final_rows)
        try:
            await client.patch_sheet(_ASSUMPTIONS_SHEET, ops)
        except RagnarokAPIError as exc:
            if exc.status != 404:
                raise
            model = await client.load_full_model()
            model[_ASSUMPTIONS_SHEET] = final_rows
            await client.save_model(model)

    return {
        "status": "saved",
        "sheet": _ASSUMPTIONS_SHEET,
        "count": len(final_rows),
        "summary": _summarize_assumptions(final_rows),
        "rows": final_rows,
    }


# Tool areas (see catalogue.py).
declare_areas({
    "list_standard_types": "inspect",
    "merge_fragment": "data",
    "list_components": "inspect",
    "describe_component": "inspect",
    "get_assumptions": "inspect",
    "set_assumptions": "build",
    "edit_sheet": "build",
    "add_bus": "build",
    "add_generator": "build",
    "add_load": "build",
    "add_line": "build",
    "add_storage": "build",
    "add_component": "build",
    "set_component": "build",
    "remove_component": "build",
})
