"""Grid finance, tariffs that follow cost and refunds of the market simulation: see, state and remove rows.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. The edits are those the card of the screen makes.
"""
from __future__ import annotations

from typing import Any, Literal

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp

Sheet = Literal["lines", "line_plan", "grid_finance", "grid_assets", "debt_limits", "tariff_rules", "tariff_groups", "refunds"]


async def _choose(kind: str, effect: str, choice: dict[str, Any], confirm: bool) -> Any:
    """Plan an edit, then show it or apply it."""
    client = get_client()
    plan = await client.plan_market_tariff(kind, choice)
    if not plan["ops"]:
        return {"status": "unchanged", "sheet": plan["sheet"], "notes": plan["notes"]}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(effect, choice) | {"plan": plan}
    await client.patch_sheet(plan["sheet"], plan["ops"])
    return {"status": "applied", "sheet": plan["sheet"], "changes": plan["changes"], "notes": plan["notes"]}


@mcp.tool(
    annotations=_RO,
    description=(
        "Who finances the grid, supply tariffs that follow cost, and refunds to consumers in the market simulation. Sheets: lines and line_plan (what may be widened, cost per MW, lead time, the stated plan), grid_finance (loans and own "
        "money of a line owner: share, rate, term), grid_assets (what stands: value and years left), debt_limits (of any actor: plants and lines), tariff_rules (which costs, whose lines, margin, energy part, how fast it follows, deficit back over years, limit), tariff_groups "
        "(who shares the cost, by use, voltage, site), refunds (incomes by reason of the ledger, share or amount, per customer, site, MWh or bill, when). Each with fields (meaning, unit, limits, choices, when needed) and rows "
        "(row = its number, wrong = what does not fit). problems: what a run would miss. Public money for lines is in the policy sets: set_policy_values with grid_grant_* or grid_loan_*. Which lines are begun each year where the actors decide: set_market_rule(name=line_rule), plan or optimise (settings of the solve: edit_sheet on RAGNAROK_SimBaseline). What a run found is in the states "
        "state_grid, state_grid_years, state_tariff_years, state_tariff_prices and state_refunds. year, policy: checked for these; blank = the run settings."
    ),
)
async def list_market_tariffs(sheet: Sheet | None = None, year: int | None = None, policy: str | None = None) -> Any:
    found = await get_client().get_market_tariffs(year, "" if policy == "none" else policy or None)
    if sheet:
        found["sheets"] = [s for s in found["sheets"] if s["id"] == sheet]
    return found


@mcp.tool(
    annotations=_EDIT,
    description=(
        "State cells of one row of the sheets of list_market_tariffs. values = {column: value}, null clears a cell, what is not given stays. row: its number; blank = the row with the same key, "
        "or a new one. notes say what the row still needs. Nothing has a default: ask the user for every number. Guarded when autonomy=manual."
    ),
)
async def set_market_tariff(sheet: Sheet, values: dict[str, float | str | None], row: int | None = None, confirm: bool = False) -> Any:
    return await _choose("state", f"State {', '.join(values)} in {sheet}{f', row {row}' if row else ''}.", {"sheet": sheet, "row": row, "values": values}, confirm)


@mcp.tool(
    annotations=_EDIT,
    description="Take one row out of a sheet of list_market_tariffs. row: its number there; the rows after it move up by one. Guarded when autonomy=manual.",
)
async def remove_market_tariff(sheet: Sheet, row: int, confirm: bool = False) -> Any:
    return await _choose("remove", f"Remove row {row} of {sheet}.", {"sheet": sheet, "row": row}, confirm)


# Tool areas (see catalogue.py).
declare_areas(dict.fromkeys(("list_market_tariffs", "set_market_tariff", "remove_market_tariff"), "market"))
