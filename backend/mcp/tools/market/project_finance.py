"""Market simulation tools: the finance of candidate projects and what a policy does to it.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Finance of one candidate project of the market simulation (project finance, WACC): needed price (the price at which equity earns exactly its required return), expected price by the outlook the user chose, WACC after and before tax (a result, never an input), loan size and what limits it (share or DSCR), interest during building, public money behind the policy, the yearly cost that gives the needed price in a capacity optimisation (yearly_cost; an annuity at the WACC does not, see price_by_annuity), and with include_cash_flow the cash flow by year. Loan terms are a choice per row of RAGNAROK_SimFinance: loan_terms = stated (spread and DSCR as typed) or from_risk (they follow from the volatility of CFADS); from_risk then holds the steps: volatility cv, real DSCR, chance of a shortfall in a year (no default probability), default rate = calibration x chance, spread, loan rate, by year too; The required return of equity is a choice too (equity_return_rule): stated (equity_return) or from_risk, r_e = risk_free_rate + equity_risk_price x volatility of the equity cash flow over equity_risk_years (operating, first or loan), found with the needed price in one search; risk_free_rate is a column of its own, not the base_rate of the loan, and neither is read for the other; equity_risk then holds equity_return, risk_free_rate, loan_base_rate (the other rate, to compare), equity_risk_price, equity_volatility and the years. from_risk_at_expected_price is the same for the loan that is really made. who_pays: outlays of others at payer_discount_rate. formulas: names for get_finance_formulas. Reads the sheets RAGNAROK_SimProjects, SimFinance, SimPolicies, SimContracts, SimOutlooks, SimOutlookValues, SimActors and SimMarket (get_sheet_page, edit_sheet; columns in docs/market-exchange.md). year = year of the decision. policy = a name in RAGNAROK_SimPolicies, blank for none. actor is needed when more than one may build it. tables={sheet: rows} replaces sheets for this call only, to try values without saving. A missing value is an error that names sheet, row and column: ask the user for it, do not fill it in.",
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
    description="Compare policies (subsidy, public connection cost, interest support, policy loan, guarantee and its fee, foreign capital, long contract, REC income, base rate, required return of equity, carbon price with floor and free allowances) for one or more candidate projects against no policy, or against the policy named in against. A policy may set the required return of equity (equity_return): it is then an item with from and to like the others, and a part of the difference in WACC and needed price comes from that stated return, not from money paid; equity_return of a project is that of the comparison case. Where the return follows from risk it is a result instead: results.equity_return and results.equity_volatility with from and to, and equity_risk (base_equity_risk) with the steps, risk_free_rate and loan_base_rate as two values. A policy that moves the base rate of the loan does not move risk_free_rate; one that states risk_free_rate does. For each policy the path of every instrument by itself (alone): which item it changed (net investment, loan rate, DSCR, contracted share, equity_return, ...), by how much, and what that did to WACC, debt share, needed price and expected price; then the whole policy (together), what is left between the two (interaction), and the public money behind it, a guarantee both as mean loss and with the stated price of risk. from_risk (base_from_risk for the comparison case) holds the steps from risk to the loan where loan_terms is from_risk; who_pays the outlays of others at the stated payer_discount_rate, with REC payments of the comparison policy booked as avoided. A policy lowers the cost side; a long contract changes the loan terms there and what is paid in the expected price, each once. projects and policies blank = all. year = year of the decision. tables={sheet: rows} replaces sheets for this call only. carbon (base_carbon for the comparison case): by year of operation the price, floor, emissions, free allowances and cost per MW, where the policy has more than carbon_price. not_used_here lists instruments that act elsewhere (grid, tariff).",
)
async def compare_project_policies(
    year: int,
    projects: list[str] | None = None,
    policies: list[str] | None = None,
    actor: str | None = None,
    against: str = "",
    tables: dict[str, list[dict[str, Any]]] | None = None,
) -> Any:
    return await get_client().compare_project_policies(
        {"year": year, "projects": projects or [], "policies": policies or [], "actor": actor, "against": against, "tables": tables or {}})


@mcp.tool(
    annotations=_RO,
    description="Formulas of project finance and their references: for each the formula, its meaning in one line, its kind (definition, practice, assumption), symbols with units, and references with authors, year, title, where, DOI or URL, what was seen (opened = the text was read; record = only the bibliographic record was confirmed, nothing is claimed about its content) and what exactly it supports. no_reference says why a formula is used where no source was found. ids = names from the field formulas of get_project_finance or compare_project_policies; blank = all. Quote what a reference supports as it is given here; do not claim more.",
)
async def get_finance_formulas(ids: list[str] | None = None) -> Any:
    return await get_client().finance_formulas(ids or [])


# Tool areas (see catalogue.py).
declare_areas({"get_project_finance": "studies", "compare_project_policies": "studies", "get_finance_formulas": "studies"})
