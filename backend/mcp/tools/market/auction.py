"""Auction tools: the offers, blocks, zone limits and reserve offers of the market simulation's auction engine.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


@mcp.tool(annotations=_RO, description=(
    "Inputs of the auction clearing (day-ahead auction, block bids, zonal prices): the rows of the sheets RAGNAROK_AuctionOffers, RAGNAROK_AuctionBlocks, "
    "RAGNAROK_AuctionLimits and RAGNAROK_AuctionReserves (reserve offers), problem = what is wrong with them, zones = the values of zone_column on the buses, busesWithoutZone. The settings are marketSimConfig.engine and marketSimConfig.auction "
    "(get_run_settings). Results of a run: get_study_result(study='market-simulation')."))
async def get_auction_inputs(zone_column: str = "zone") -> Any:
    client = get_client()
    return await client._get("/api/market/auction-inputs", {"session_id": client.session_id, "zone_column": zone_column})


@mcp.tool(annotations=_EDIT, description=(
    "Set the offers, block offers, zone limits and reserve offers of the auction. A row changes the one with the same key (fields marked *) and keeps the fields it does not name, "
    "remove: true deletes it, replace=true makes each given list the whole sheet; a list left out stays as it is.\n"
    "offers: {generator*, from*, to* (first and last snapshot, leave out = always), price* (currency/MWh), quantity (MW), basis: 'cost' = price is added to the unit's cost of the hour, 'cost_share' = price is a share of that cost added to it (0.1 = cost + 10 %)}. Every row that "
    "covers an hour is one step. A unit without a row for an hour offers its free capacity at its cost (fuel and carbon included).\n"
    "blocks: {name*, generator, price (currency/MWh), quantity (MW in each hour), from, to (first and last snapshot), repeat: 'daily' or 'weekly', min_accept (0-1, leave out = all or nothing), "
    "parent (accepted only when that block is), group (at most one of a group)}.\n"
    "limits: {from_zone*, to_zone*, capacity (MW), capacity_back (MW, leave out = the same)}, used with auction.zoneLimits='sheet'. The zone of a bus is a column of the buses sheet (edit_columns, set_component).\n"
    "reserves: {product* (name of a reserve product of reserveConfig; the first is 'Reserve' unless it has a name), unit* (generator or storage unit), from*, to*, price* (currency per MW and hour; one below 0 is bought in full), "
    "quantity (MW, leave out = all it can hold)}. The auction clears the products of reserveConfig with energy. A unit without a row offers at the reserveCost of the product (0 when blank); do not add the "
    "energy margin it gives up to the price, the clearing adds it. Storage units hold reserve only with auction.storage='cleared'.\n"
    "Prices and quantities come from the user; never invent one. A wrong row is refused with the reason and nothing is written. Switch the auction on with "
    "set_run_settings({marketSimConfig: {enabled: true, engine: 'auction', busCarriers: [bus carriers that are in the market; leave out = every bus], auction: {network, hours, unitCommitment, ramps, storage, blockLoss, makeWhole}}})."))
async def set_auction_inputs(
    offers: list[dict[str, Any]] | None = None, blocks: list[dict[str, Any]] | None = None, limits: list[dict[str, Any]] | None = None,
    reserves: list[dict[str, Any]] | None = None,
    replace: bool = False, confirm: bool = False,
) -> Any:
    body: dict[str, Any] = {k: v for k, v in (("offers", offers), ("blocks", blocks), ("limits", limits), ("reserves", reserves)) if v is not None}
    if not body:
        return {"error": "give at least one of offers, blocks, limits, reserves."}
    names = ", ".join(body)
    body["replace"] = replace
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"{'Replace' if replace else 'Change rows of'} the auction {names}.", body)
    client = get_client()
    return await client._post("/api/market/auction-inputs/set", {"sessionId": client.session_id, **body})


# Tool areas (see catalogue.py).
declare_areas({"get_auction_inputs": "studies", "set_auction_inputs": "studies"})
