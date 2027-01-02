"""The settings of the company studies beyond those of the presets: each entry says what a blank one means.

They are fields of ``options.financeConfig``, ``essConfig`` and ``assetSwapConfig``, so they are saved with the project and set by
the MCP tool ``set_run_settings`` like the rest of those blocks.
"""
from __future__ import annotations

from typing import Any

from backend.results.analysis.company.cashflow import LOSSES, REPAYMENTS

_FINANCE, _ESS, _SWAP = (f"backend/results/analysis/company/{f}.py" for f in ("cashflow", "ess", "asset_swap"))

def _o(path: str, kind: str, meaning: str, unit: str | None = None, allowed: list[str] | None = None) -> dict[str, Any]:
    block = path.split(".")[0]
    reader = {"financeConfig": _FINANCE, "essConfig": _ESS}.get(block, _SWAP)
    return {"path": f"options.{path}", "type": kind, "meaning": meaning, "unit": unit, "allowed": allowed, "reader": reader, "group": block}

#: Fields of ``RunOption``; the hook ``option_choices`` adds them to the reference of the run options.
OPTIONS: list[dict[str, Any]] = [
    _o("financeConfig.hoursPerYear", "number", "Hours a window total is made yearly with: x hoursPerYear / hours of the window. Absent = 8760; 8784 for a leap year; the hours of the "
       "window itself for a window that is the whole period. An amount per year (fixed cost, investment, other income) counts hoursPerYear / 8760, as the solve charges a window. Read by company finance, company statement, ESS business case and asset swap.", "hours"),
    _o("financeConfig.defaultLifetimeYears", "number", "Lifetime of an asset whose lifetime is blank or infinite. Absent = none: a company with such an asset has no cash flow, and the notes name the asset.", "years"),
    _o("financeConfig.taxRate", "number", "Tax on the yearly margin less depreciation, in company finance and the ESS business case. Absent = 0, before tax.", "fraction"),
    _o("financeConfig.depreciationYears", "number", "Years of straight-line depreciation. Absent = the asset's lifetime.", "years"),
    _o("financeConfig.taxLosses", "string", "A year with a loss: carry = set against later years; refund = tax comes back; lost = nothing. Absent = carry.", allowed=list(LOSSES)),
    _o("financeConfig.marginGrowth", "number", "Yearly change of the margin after the first year; below 0 = degradation. Absent = 0.", "fraction/year"),
    _o("financeConfig.salvageShare", "number", "Share of the investment that comes back in the last year of the lifetime. Absent = 0.", "fraction"),
    _o("financeConfig.byBuildYear", "boolean", "Invest each asset in its build_year, counted from the earliest one. Absent = false: everything in year 0."),
    _o("financeConfig.repayment", "string", "How the loan is repaid: annuity = equal payments, equal = equal repayments, bullet = all at the end, sculpted = the same cover ratio every year. "
       "Absent = annuity.", allowed=list(REPAYMENTS)),
    _o("financeConfig.graceYears", "integer", "First years of the loan with interest only. Absent = 0.", "years"),
    _o("financeConfig.balloonShare", "number", "Share of the loan due with the last payment. Absent = 0.", "fraction"),
    _o("financeConfig.priceColumn", "string", "Column of the generators sheet with a contract price that replaces the nodal price for the revenue of that unit (blank cell = nodal price). "
       "Absent = the nodal price for every unit."),
    _o("financeConfig.incomeColumn", "string", "Column of the unit sheets with another yearly income of a unit (tariff, subsidy, service). Absent = none.", "currency/year"),
    _o("essConfig.chargeEfficiency", "number", "Efficiency of charging. With dischargeEfficiency it replaces roundTripEfficiency; absent = the square root of the round trip.", "fraction"),
    _o("essConfig.dischargeEfficiency", "number", "Efficiency of discharging. Absent = the square root of the round trip.", "fraction"),
    _o("essConfig.buyAdder", "number", "Added to the price on energy bought for charging (grid fee, levy). Absent = 0.", "currency/MWh"),
    _o("essConfig.sellDeduction", "number", "Taken off the price on energy sold. Absent = 0.", "currency/MWh"),
    _o("essConfig.cyclic", "boolean", "The state of charge at the end equals the one at the start. Absent = true; false starts empty."),
    _o("assetSwapConfig.useEnteredCosts", "boolean", "Use addCapitalCost and addMarginalCost also when the carrier is already in the model. Absent = false: the replacement takes the cost of "
       "the existing unit of that carrier, and the result notes say so."),
    _o("assetSwapConfig.storageCarrier", "string", "Carrier of the paired storage. Absent = battery."),
    _o("assetSwapConfig.storageRoundTripEfficiency", "number", "Round-trip efficiency of the paired storage. Absent = 1, no losses.", "fraction"),
    _o("assetSwapConfig.storageCyclic", "boolean", "The paired storage ends as full as it starts. Absent = true."),
    _o("assetSwapConfig.lifetimeYears", "number", "Lifetime of the replacement where the model states none, also used to turn its yearly cost into an investment. Absent = infinite, and no payback time.", "years"),
    _o("assetSwapConfig.paybackBasis", "string", "What pays the investment back: operating = the operating cost saved; margin = the change of revenue at nodal prices less operating cost of the "
       "retired and added units. Absent = operating.", allowed=["operating", "margin"]),
]
