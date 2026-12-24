"""The money of a market run: payments and the statement of each actor.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Statement of each actor and parent company of a market run for a year (profit and loss, ledger): received and paid by reason, net, cash and debt at the opening and the closing, and what is unexplained (0 when the books are right, null without a cash account). Payments inside a parent company are left out of its statement. year blank = the last year with payments; closed=false means its yearly costs are not booked yet. retired: the plants that closed in the year, with rule (economics, age, stated) and fixed_cost_ends (currency/year). actor: one actor or parent.",
)
async def get_market_statement(run: str, year: int | None = None, actor: str | None = None) -> Any:
    return await get_client().get_market_statement(run, year, actor)


@mcp.tool(
    annotations=_RO,
    description="A page of the ledger of a market run: every payment with time, payer, receiver, reason (energy, constrained_on, constrained_off, fuel, carbon, carbon_floor = charge up to the floor, carbon_surplus = allowances sold, commitment, tariff, ppa, cfd, capacity, reduction, certificates, move, shift, fixed_cost, building, loan, interest, principal, and retirement_economics | retirement_age | retirement_stated = a plant closed: amount 0, quantity = fixed cost per year that ends; the table retirements has MW and rule), subject, amount and the quantity behind it. 'outside' is whoever is not in the model. A carbon price without any other carbon instrument is part of fuel. What was free after all comes back at the end of the year under the same carbon reason with a quantity below 0. where={column: value} filters, such as {'payer': 'A', 'reason': 'fuel'}; since and until: first and last time ('2030-03').",
)
async def get_market_ledger(
    run: str, where: dict[str, Any] | None = None, since: str | None = None, until: str | None = None, offset: int = 0, limit: int | None = None
) -> Any:
    return await get_client().get_market_table(run, "ledger", where or {}, since, until, offset, limit)


# Tool areas (see catalogue.py).
declare_areas({"get_market_statement": "market", "get_market_ledger": "market"})
