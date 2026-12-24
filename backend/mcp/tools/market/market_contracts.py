"""Contracts, PPAs that may be signed and the RPS of the market simulation: see, state and remove rows, find partners, add the contracts found.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. The backend turns a choice into edits of the sheet, the
same ones the card of the screen makes, and they are applied as ``edit_sheet`` applies its own.
"""
from __future__ import annotations

from typing import Any, Literal

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp

Sheet = Literal["contracts", "tariffs", "offers", "obligations", "certificates"]


async def _choose(kind: str, effect: str, choice: dict[str, Any], confirm: bool) -> Any:
    """Plan an edit, then show it or apply it."""
    client = get_client()
    plan = await client.plan_market_contract(kind, choice)
    if not plan["ops"]:
        return {"status": "unchanged", "sheet": plan["sheet"], "notes": plan["notes"]}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(effect, choice) | {"plan": plan}
    await client.patch_sheet(plan["sheet"], plan["ops"])
    return {"status": "applied", "sheet": plan["sheet"], "changes": plan["changes"], "notes": plan["notes"]}


@mcp.tool(
    annotations=_RO,
    description=(
        "Contracts, PPAs that may be signed and the renewable obligation of the market simulation (RPS, certificates). Five sheets: contracts (tariff, ppa, cfd, capacity, reduction, with the terms of a PPA: "
        "take-or-pay, minimum supply, settlement period, grid charge, on-site), tariffs (prices of a supply tariff by hour), offers (who may sign a PPA with whom), obligations (RPS: share, base, penalty), certificates (weight, "
        "and who has those of energy under a PPA or CfD). Each with fields (meaning, unit, limits, choices, when it is needed, unstated = what holds when blank) and rows (row = its number, wrong = what does not fit or is missing). "
        "rules: the market rules they need, changed with set_market_rule. sheet: only this one. year: obligations are checked for it; blank = first year of the run settings."
    ),
)
async def list_market_contracts(sheet: Sheet | None = None, year: int | None = None) -> Any:
    found = await get_client().get_market_contracts(year)
    if sheet:
        found["sheets"] = [s for s in found["sheets"] if s["id"] == sheet]
    return found


@mcp.tool(
    annotations=_EDIT,
    description=(
        "State cells of one row of the sheets of list_market_contracts (contracts, PPA terms, tariffs, RPS obligations, certificates). values = {column: value}, null clears a cell, what is not given stays. row: its number; blank = the row with the same "
        "key (contract, offer or obligation by its name), or a new one. notes say what the row still needs. Nothing has a default: ask the user for every number. Guarded when autonomy=manual."
    ),
)
async def set_market_contract(sheet: Sheet, values: dict[str, float | str | None], row: int | None = None, confirm: bool = False) -> Any:
    return await _choose("state", f"State {', '.join(values)} in {sheet}{f', row {row}' if row else ''}.", {"sheet": sheet, "row": row, "values": values}, confirm)


@mcp.tool(
    annotations=_EDIT,
    description="Take one row out of a sheet of list_market_contracts (delete a contract, an obligation or a certificate row). row: its number there; the rows after it move up by one. Guarded when autonomy=manual.",
)
async def remove_market_contract(sheet: Sheet, row: int, confirm: bool = False) -> Any:
    return await _choose("remove", f"Remove row {row} of {sheet}.", {"sheet": sheet, "row": row}, confirm)


@mcp.tool(
    annotations=_RO,
    description=(
        "Who would sign a PPA with whom in a year, and at which price (matching of partners, price range). For each pair of the offers: lowest = the price at which the seller earns as much as by its other way of selling, highest = the supply tariff "
        "the buyer avoids in the hours it uses the output, less charges, plus its value of renewable use; mw, mwh, gain (currency in the first year), why = why there is no range. signed: the contracts by largest gain first, each on "
        "what the ones before leave, priced by the market rule ppa_price_rule. missing: inputs that kept pairs from being judged. offers: only these. policy: the set the sellers decide under, blank = that of the run settings, "
        "'none' = no policy. Nothing is written; add_ppa_contracts does."
    ),
)
async def find_ppa_partners(year: int | None = None, offers: list[str] | None = None, policy: str | None = None) -> Any:
    return await get_client().find_ppa_partners({"year": year, "offers": offers or [], "policy": "" if policy == "none" else policy or None})


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Find the PPAs as find_ppa_partners does and add those that would be signed to the contracts of the project. contracts: only these names; blank = all that are signed. The rows are ordinary contracts "
        "after that. Guarded when autonomy=manual."
    ),
)
async def add_ppa_contracts(
    year: int | None = None, offers: list[str] | None = None, policy: str | None = None, contracts: list[str] | None = None, confirm: bool = False
) -> Any:
    found = await find_ppa_partners(year, offers, policy)
    rows = [s["contract"] for s in found["signed"] if not contracts or s["contract"]["contract"] in contracts]
    names = [r["contract"] for r in rows]
    if lost := [c for c in contracts or [] if c not in names]:
        return {"error": f"not signed in {found['year']}: {', '.join(lost)}; signed are {', '.join(s['contract']['contract'] for s in found['signed']) or 'none'}"}
    if not rows:
        return {"status": "unchanged", "notes": [w for w in [found["why_none"], *found["missing"]] if w] or [f"No pair fits in {found['year']}."]}
    return await _choose("sign", f"Add the contracts {', '.join(names)}.", {"contracts": rows}, confirm)


# Tool areas (see catalogue.py).
declare_areas(dict.fromkeys(("list_market_contracts", "set_market_contract", "remove_market_contract", "find_ppa_partners", "add_ppa_contracts"), "market"))
