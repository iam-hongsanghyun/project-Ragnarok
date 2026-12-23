"""Market simulation tools: the finance of candidate projects and what a policy does to it.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Finance of one candidate project of the market simulation (사업 금융, 필요단가, WACC): needed price (the price at which equity earns exactly its required return), expected price by the outlook the user chose, WACC after and before tax (a result, never an input), loan size and what limits it (share or DSCR), interest during building, public money behind the policy, the yearly cost that gives the needed price in a capacity optimisation (yearly_cost; an annuity at the WACC does not, see price_by_annuity), and with include_cash_flow the cash flow by year. Reads the sheets RAGNAROK_SimProjects, SimFinance, SimPolicies, SimContracts, SimOutlooks, SimOutlookValues, SimActors and SimMarket (get_sheet_page, edit_sheet; columns in docs/market-exchange.md). year = year of the decision. policy = a name in RAGNAROK_SimPolicies, blank for none. actor is needed when more than one may build it. tables={sheet: rows} replaces sheets for this call only, to try values without saving. A missing value is an error that names sheet, row and column: ask the user for it, do not fill it in.",
)
async def get_project_finance(
    project: str,
    year: int,
    policy: str = "",
    actor: str | None = None,
    mw: float | None = None,
    include_cash_flow: bool = False,
    tables: dict[str, list[dict[str, Any]]] | None = None,
) -> Any:
    out = await get_client().project_finance({"project": project, "year": year, "policy": policy, "actor": actor, "mw": mw, "tables": tables or {}})
    if not include_cash_flow and isinstance(out, dict):
        out.pop("cash_flow", None)
        out.pop("cash_flow_at_expected_price", None)
    return out


@mcp.tool(
    annotations=_RO,
    description="Compare policies (정책 비교: subsidy, interest support, policy loan, guarantee, long contract, base rate, carbon price) for one or more candidate projects against no policy, at the same required return of equity. For each policy the path of every instrument by itself (alone): which item it changed (net investment, loan rate, DSCR, contracted share, ...), by how much, and what that did to WACC, debt share, needed price and expected price; then the whole policy (together), what is left between the two (interaction), and the public money behind it, a guarantee both as mean loss and with the stated price of risk. A policy lowers the cost side; a long contract changes the loan terms there and what is paid in the expected price, each once. projects and policies blank = all. year = year of the decision. tables={sheet: rows} replaces sheets for this call only. not_used_here lists instruments that act elsewhere (grid, tariff).",
)
async def compare_project_policies(
    year: int,
    projects: list[str] | None = None,
    policies: list[str] | None = None,
    actor: str | None = None,
    tables: dict[str, list[dict[str, Any]]] | None = None,
) -> Any:
    return await get_client().compare_project_policies({"year": year, "projects": projects or [], "policies": policies or [], "actor": actor, "tables": tables or {}})


# Tool areas (see catalogue.py).
declare_areas({"get_project_finance": "studies", "compare_project_policies": "studies"})
