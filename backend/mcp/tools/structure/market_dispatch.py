"""Market simulation tool: one day of dispatch for a decided demand, with the market price.

A thin wrapper over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any, Literal

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description=(
        "Try one day of the market simulation on the loaded model (daily dispatch, SMP, limits of the grid, must-run, shortage); nothing is saved. Returns prices, shortage, costs and energy by asset for two dispatches: "
        "market = without the grid, actual = with the grid and the must-run rules. price_rule uniform: smp = price of the dearest unit that runs in the market schedule and could give less (set_by names it); zonal: price of each bus. "
        "day = a date of the snapshots. Sheets: RAGNAROK_SimMarket {name, value} with price_rule (uniform, zonal), offer_rule (cost, offer), payment_rule (market_price, as_offered; the dispatch is the same), price_cap and price_floor of an offer (currency/MWh), offer_above_cap (at_cost, refuse: a unit whose own cost is above the cap), lookahead_hours, shortage_value (currency/MWh), shortage_sets_price (yes, no), "
        "commitment_in_price (none, no_load, no_load_and_start: how start and no-load costs enter the smp), price_setters (carriers that may set it), reserve.<field>, reserve_in_market, mip_gap, outage_sample, price_setting (units, dearest, balance = what one MWh more would cost, storage and shortage included), market_schedule_limits (none, links), fuel_price_rule (dearest_used, cheapest_used, mean_used), missing_offer (full, none), missing_price (refuse, at_cost), offer_covers (all, energy: starts and no-load beside the offer); "
        "RAGNAROK_SimMustRun {rule, reason, owner, units, kind (min_units, min_mw, max_mw, max_share), value, miss_cost, months, hours, weight (a column of the generators that says how much each unit counts, such as inertia), include_links}. RAGNAROK_SimProjects.technical_like copies ramps, minimum output, on/off and outage rate of a generator. compare_rules=true also gives rule_cost, what those rules add to the day. "
        "tables={sheet: rows} replaces sheets for this call only; also decisions (kinds demand, offer, sell_reduction, outage; unit MW, kW or GW), state_assets, state_operation (output of the day before). Without state_assets every plant runs. "
        "policy = a name in RAGNAROK_SimPolicies, for its carbon price, floor and free allowances. rows = tables to return by hour: dispatch (with offer_price, offer_mw, carbon_cost and co2 where a plant has carbon instruments beside carbon_price, refused_price_mw = too dear, refused_grid_mw = held back by the grid), state_operation, flows. "
        "An error names table, row and column of a missing value: ask the user for it, do not fill it in."
    ),
)
async def try_market_day(
    day: str,
    policy: str = "",
    compare_rules: bool = False,
    tables: dict[str, list[dict[str, Any]]] | None = None,
    rows: list[Literal["prices", "shortage", "dispatch", "state_operation", "flows"]] | None = None,
) -> Any:
    out = await get_client().try_market_day({"day": day, "policy": policy, "compareRules": compare_rules, "tables": tables or {}})
    if isinstance(out, dict) and "tables" in out:
        wanted = {"prices", "shortage", *(rows or [])}
        out["tables"] = {k: v for k, v in out["tables"].items() if k in wanted}
        if "flows" not in wanted:
            out.pop("flows", None)
    return out


# Tool areas (see catalogue.py).
declare_areas({"try_market_day": "studies"})
