"""Limits on new capacity of the market simulation (RAGNAROK_SimBuildLimits): see the room used and left, state and remove a limit.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any, Literal

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description=(
        "Limits on new capacity in the market simulation (capacity limits: totals by bus, region and technology, and what may be built in a year) with the room used and left. rows: kind=total is the greatest total MW of a carrier or all at a bus, in a region or everywhere; "
        "building (carrier) and connection (bus) limit the MW that may begin in one year. Of each total in year: standing, building, waiting, left (MW that may still stand from then on; tightest_year decides), at the start of a run. "
        "wrong: why a run would refuse the row. carriers, buses, regions: names a new row can use. year: blank = first year of the run settings."
    ),
)
async def get_capacity_limits(year: int | None = None) -> Any:
    return await get_client().get_capacity_limits(year)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "State, change or remove (mw=null) a limit on new capacity in RAGNAROK_SimBuildLimits. kind is needed. kind=total: greatest total MW that may stand, be built and wait together, for applies_to (a carrier or all) at a bus, "
        "in region (list or commas, counted together) or everywhere (neither). kind=building: MW of a carrier, kind=connection: MW at a bus (in applies_to) that may begin in one year. All rows that fit are kept at once. "
        "kind, applies_to, bus, region and from_year name the row; to_year, source and queue stay when not given, '' clears. queue (building, connection): what happens behind a plant that does not fit in the year: in_order = nobody passes it, next_that_fits = the next that fits begins; a run stops where it matters and is blank; check_market_inputs says beforehand where that can happen. Nothing has a default: ask the user for the MW. Names and room: get_capacity_limits. Guarded when autonomy=manual."
    ),
)
async def set_capacity_limit(
    mw: float | None, applies_to: str = "all", bus: str | None = None, region: list[str] | str | None = None, from_year: int | None = None, to_year: int | str | None = None,
    source: str | None = None, kind: Literal["total", "building", "connection"] | None = None, confirm: bool = False,
    queue: Literal["in_order", "next_that_fits", ""] | None = None
) -> Any:
    client = get_client()
    choice = {k: v for k, v in {"kind": kind, "applies_to": applies_to, "bus": bus, "region": region, "from_year": from_year, "to_year": to_year, "source": source, "queue": queue}.items() if v is not None}
    plan = await client.plan_capacity_limit(choice | {"mw": mw})
    if not plan["ops"]:
        return {"status": "unchanged", "sheet": plan["sheet"], "notes": plan["notes"]}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"{'Remove' if mw is None else 'State'} a limit on new capacity.", choice | {"mw": mw}) | {"plan": plan}
    await client.patch_sheet(plan["sheet"], plan["ops"])
    return {"status": "applied", "sheet": plan["sheet"], "changes": plan["changes"], "notes": plan["notes"]}


# Tool areas (see catalogue.py).
declare_areas(dict.fromkeys(("get_capacity_limits", "set_capacity_limit"), "market"))
