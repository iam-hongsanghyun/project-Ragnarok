"""Siting tools: a renewable potential from a file, shared among the buses, cut into plants and added to the model.

Thin wrappers over ``/api/siting/*`` via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from contextlib import ExitStack
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _gated_preview, _needs_confirm, _preview, _resolve_in, get_client, mcp

_PLAN_HELP = (
    "Fields of the plan (blank or null = not stated; what is still needed is listed in `missing`, and numbers are the user's: ask, do not make them up): "
    "mapping {layer, crs, name, lat, lon, carrier | carrierValue, mw, availability, class, cost, built, region} = columns of the file (a raster takes only layer, crs and carrierValue); "
    "raster {band, holds: mw | mw_per_km2 | share | percent = what a cell holds, mwPerKm2 = MW per km2 of usable surface for share and percent, nodata, second: availability | availability_percent | class, "
    "secondLayer, secondBand} = only for a raster, shared by nearest bus; "
    "sharing {method: nearest | region, within: nearest | equal | load, regionColumn: column of the sheet buses, maxDistanceKm}; "
    "buses {names, carriers, minKv, maxKv} = which take part; "
    "cut {sizeMw: {carrier: MW}, byClass, bestClass: lowest | highest, wholeUnits}; "
    "availability {utcOffset, missing: leave_out | flat, flat: {carrier: 0-1}, fill: other_year | between | none = what snapshots without a value of the series take, needed when there are any}; "
    "weather {source: open-meteo | pvgis | nasa-power, dateFrom, dateTo, kinds: {carrier: solar | wind}, performanceRatio (needed for solar), cutIn, ratedSpeed, cutOut = wind speeds of the turbine in m/s (needed for wind), gridPoints}; "
    "standing {mode: none | column | model, take: best | share} = what is taken off for plants that stand; "
    "mix {on: true = only a stated total enters, and the best places are chosen for it (for existing and market; an expansion run chooses itself), by: all | region = the totals hold for all buses or for each region, "
    "regionColumn: column of the sheet buses, totalMw: {carrier: MW} | regionMw: {region: {carrier: MW}}, generationWeight and residualWeight = how much a high generation and a small residual load count (one alone "
    "works; each term is measured by its own range, so the weights are comparable), shape: squares | peak | above_zero = what counts of the residual load, scope: system | region, standingCarriers: [carriers of the "
    "plants in the model taken off the load first; [] = none], generationHours and residualHours = 12 months x 24 hours of weights, null = 1; for the peak a weight scales the MW of the hour}. It sees neither the "
    "grid nor costs. The answer's `mix` has generation and residual load of the mix and of each term alone, and the residual load before and after; "
    "entry {way: expansion | existing | market, years: [..], connectionCostPerMwKm, discountRate, terms: {carrier: {overnightCost (currency/MW), lifetime (years), fixedCost (currency/MW/year), "
    "marginalCost (currency/MWh), leadYears, finance, owner, buildingYears, debtEnergy, co2, priority}}}."
)


def _merged(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """``old`` with the fields of ``new``; ``None`` clears one."""
    out = dict(old)
    for k, v in new.items():
        if v is None:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merged(out[k], v)
        else:
            out[k] = v
    return out


def _short(preview: dict[str, Any], plants: bool) -> dict[str, Any]:
    """A preview for reading: the sums, and the plants and places only on request."""
    out = {k: v for k, v in preview.items() if k not in ("plants", "leftOut", "map")}
    return out | ({"plants": preview.get("plants"), "leftOut": preview.get("leftOut")} if plants else {})


@mcp.tool(annotations=_RO, description=(
    "The renewable potentials uploaded to Siting in this session (id, name, file), and `applied`: what is in the model from them (application id, way, MW, plants)."))
async def list_siting_potentials() -> Any:
    return await get_client().siting_potentials()


@mcp.tool(annotations=_RO, description=(
    "One potential: columns of its file, five sample rows, layers, coordinate system, a proposal which column means what, its hourly availability, and the plan the project holds for it. " + _PLAN_HELP))
async def get_siting_potential(potential_id: str) -> Any:
    return await get_client().siting_potential(potential_id)


def _parts(files: list[Any]) -> list[dict[str, Any]]:
    return [{"file": f.name, "bytes": f.stat().st_size} for f in files]


@mcp.tool(annotations=_MUT, description=(
    "Upload a renewable potential to Siting. Points: CSV or XLSX with latitude and longitude, or any map with points. Areas: GeoPackage, shapefile (a zip, or its .shp, .shx, .dbf and .prj in `paths`), "
    "GeoJSON, KML, KMZ, FlatGeobuf, GML, GeoParquet, TopoJSON, a zipped file geodatabase. Each place needs a carrier and a greatest capacity in MW. Raster: GeoTIFF (also cloud-optimised), ASCII grid, NetCDF, "
    "Erdas Imagine; what a cell holds is stated in the plan (raster). Ragnarok does not work out potentials itself. path = a file on this machine, paths = files that belong together, or text with a filename "
    "such as sites.csv or areas.geojson. A map that states no coordinate system needs mapping.crs in the plan: ask the user, do not assume one. Nothing goes into the model: set_siting_plan says how it is "
    "shared, preview_siting_potential shows the plants, apply_siting_potential adds them. Re-call with confirm=true to store it."))
async def upload_siting_potential(path: str | None = None, paths: list[str] | None = None, text: str | None = None, filename: str = "potential.csv", name: str = "", confirm: bool = False) -> Any:
    chosen = [_resolve_in(p) for p in [*([path] if path else []), *(paths or [])]]
    if not (chosen or text):
        return {"error": "give path or paths (files), or text with its filename."}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Store the files as a potential of this session.", {"files": _parts(chosen) or [{"file": filename, "bytes": len(text or "")}], "name": name})
    if not chosen:
        return await get_client().siting_upload([(filename, (text or "").encode("utf-8"))], name)
    with ExitStack() as stack:
        return await get_client().siting_upload([(f.name, stack.enter_context(f.open("rb"))) for f in chosen], name)


@mcp.tool(annotations=_MUT, description=(
    "Put more files to an uploaded potential, such as a second raster of the same place with the class or the mean availability (then state raster.second and raster.secondLayer in the plan). A file of the "
    "same name is replaced. Re-call with confirm=true."))
async def add_siting_files(potential_id: str, paths: list[str], confirm: bool = False) -> Any:
    chosen = [_resolve_in(p) for p in paths]
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Store these files with the potential.", {"potential_id": potential_id, "files": _parts(chosen)})
    with ExitStack() as stack:
        return await get_client().siting_add_files(potential_id, [(f.name, stack.enter_context(f.open("rb"))) for f in chosen])


@mcp.tool(annotations=_MUT, description=(
    "Add hourly availability (0-1) to an uploaded potential, from a CSV or XLSX: layout wide = a time column and one column for each place, named as the place (or place:carrier where one name has several "
    "carriers); long = columns site, timestamp, value. timezone = IANA zone, needed when the times carry no UTC offset; none is assumed. It replaces an earlier upload. clear = 'availability' or 'weather' takes the stored series away instead. "
    "Re-call with confirm=true."))
async def set_siting_availability(potential_id: str, path: str | None = None, text: str | None = None, layout: str = "wide", timezone: str | None = None, clear: str | None = None, confirm: bool = False) -> Any:
    if not (path or text or clear):
        return {"error": "give path or text, or clear."}
    file = _resolve_in(path) if path else None
    data, title = (file.read_bytes(), file.name) if file else ((text or "").encode("utf-8"), "availability.csv")
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Take the stored {clear} series away." if clear else "Store the hourly availability with the potential.", {"potential_id": potential_id, "file": title, "bytes": len(data), "layout": layout, "timezone": timezone})
    if clear:
        return await get_client().siting_forget_availability(potential_id, clear)
    return await get_client().siting_upload_availability(potential_id, data, title, {"layout": layout, **({"timezone": timezone} if timezone else {})})


@mcp.tool(annotations=_MUT, description=(
    "Get hourly availability from the weather for the places of a potential whose file has none (weather in the plan: source, days, solar or wind for each carrier, performance ratio, and a grid instead of "
    "every place). It fetches from a public weather service. The answer says which places were filled. Re-call with confirm=true."))
async def fill_siting_availability(potential_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        plan = (await get_client().siting_potential(potential_id)).get("plan") or {}
        return _preview("Fetch weather for the places without hourly availability and store it with the potential.", {"potential_id": potential_id, "weather": plan.get("weather")})
    return await get_client().siting_weather(potential_id)


@mcp.tool(annotations=_MUT, description=(
    "State or change the plan of a potential, and see what it gives: changes = only the fields to change, null clears one. The plan is a setting of the project; the model stays as it is. " + _PLAN_HELP +
    " The answer is the preview: totals (MW given, attached, left out), MW and plants by bus and carrier, why MW are left out, rows that cannot be used, notes, and what is missing."))
async def set_siting_plan(potential_id: str, changes: dict[str, Any], include_plants: bool = False) -> Any:
    client = get_client()
    plan = _merged((await client.siting_potential(potential_id)).get("plan") or {}, changes)
    await client.siting_set_plan(potential_id, plan)
    return _short(await client.siting_preview(potential_id), include_plants)


@mcp.tool(annotations=_RO, description=(
    "What the plan of a potential would add to the model: totals, MW and plants by bus and carrier, MW left out with the reason, rows that cannot be used, limits for the market simulation, notes, what is "
    "missing, and whether the same potential is in the model already. include_plants = every plant and every place left out. Changes nothing."))
async def preview_siting_potential(potential_id: str, include_plants: bool = False) -> Any:
    return _short(await get_client().siting_preview(potential_id), include_plants)


@mcp.tool(annotations=_MUT, description=(
    "Add the plants of a potential to the model as its plan says: extendable generators, existing generators, or projects of the market simulation with a total limit for each bus and carrier. "
    "if_applied = replace | add, needed where the same potential is in the model already; without it that is refused, so nothing is doubled unseen. One edit, undone with undo_journal_entry. "
    "Without confirm=true it returns the preview."))
async def apply_siting_potential(potential_id: str, if_applied: str = "", confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _gated_preview(_short(await get_client().siting_preview(potential_id, if_applied), False))
    return await get_client().siting_apply(potential_id, if_applied)


@mcp.tool(annotations=_MUT, description=(
    "Take plants out of the model that Siting added: applications = ids from `applied` in list_siting_potentials. Generators with their series, projects, and their part of the total limits go; everything "
    "else stays. One edit, undone with undo_journal_entry. Re-call with confirm=true."))
async def remove_siting_plants(applications: list[str], confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        there = (await get_client().siting_potentials()).get("applied") or []
        return _preview("Take these plants out of the model.", {"applications": [a for a in there if a.get("application") in applications]})
    return await get_client().siting_remove(applications)


@mcp.tool(annotations=_MUT, description=(
    "Delete an uploaded potential with its hourly availability and its plan from this session. Plants that were added from it stay in the model. Re-call with confirm=true."))
async def delete_siting_potential(potential_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Delete the files and the plan of this potential.", {"potential_id": potential_id})
    return await get_client().siting_delete(potential_id)


# Tool areas (see catalogue.py).
declare_areas(dict.fromkeys((
    "list_siting_potentials", "get_siting_potential", "upload_siting_potential", "add_siting_files", "set_siting_availability", "fill_siting_availability", "set_siting_plan", "preview_siting_potential",
    "apply_siting_potential", "remove_siting_plants", "delete_siting_potential"), "siting"))
