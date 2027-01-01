"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
limit = use("required_inputs.numbers")
when = use("required_inputs.when")

Block = dict[str, Any]

_ESS, _SWAP, _COMPANY = (f"Results > Company > {name}" for name in ("ESS business case", "Asset swap (repowering)", "Company / ownership"))


def _entered_costs(cfg: Block, model: dict[str, Any]) -> bool:
    """The replacement has no unit in the model to take its costs from, or the user wants the entered ones."""
    carrier = str(cfg.get("addCarrier") or "").strip()
    return bool(carrier) and (bool(cfg.get("useEnteredCosts")) or (bool(model) and carrier not in {str(g.get("carrier") or "") for g in model.get("generators") or []}))


SETTINGS = (
    RunSetting(
        "assetSwapConfig", "assetSwap", "asset swap",
        default=lambda: {
            "enabled": False,
            "removeFilters": [],
            "addCarrier": "",
            "addCapitalCost": None,
            "addMarginalCost": None,
            "replaceRatio": 1,
            "sizeReplacement": False,
            "addStorageMW": 0,
            "addStorageHours": None,
            "addStorageCapexPerMW": None,
        },
        clone=lambda c: {**deepcopy(c), "removeFilters": [{**f, "values": list(f.get("values") or [])} for f in c.get("removeFilters") or []]},
        text="Retire units and add a replacement, before and after: {enabled, removeFilters, addCarrier, replaceRatio, ...}. ",
        meaning="Asset-swap / repowering what-if: retire matched generators, add a replacement, compare before/after.",
        reader="backend/results/analysis/company/asset_swap.py",
        fields={
            "enabled": ("boolean", None, "Run the asset-swap what-if."),
            "removeFilters[]": ("object[]", None, "Which generators to retire: matched on ALL filters; values within one filter are OR."),
            "removeFilters[].field": ("string", None, "Generator column to match (carrier, owner, ...)."),
            "removeFilters[].values": ("string[]", None, "Accepted values of that column."),
            "addCarrier": ("string", None, "Carrier of the replacement."),
            "addCapitalCost": ("number", "currency per MW per year", "Replacement cost, yearly, when the carrier is not already in the model."),
            "addMarginalCost": ("number", "currency/MWh", "Replacement marginal cost."),
            "replaceRatio": ("number", "-", "Replacement MW = retired MW x ratio (a ceiling when sizeReplacement)."),
            "sizeReplacement": ("boolean", None, "Let the optimiser size the replacement instead of fixing it at retired MW x ratio."),
            "addStorageMW": ("number", "MW", "Paired battery power (0 = none)."),
            "addStorageHours": ("number", "hours", "Paired battery duration."),
            "addStorageCapexPerMW": ("number", "currency per MW per year", "Paired battery capital cost, yearly."),
        },
        beside=(
            {"path": "options.assetSwapConfig.removeCarrier", "type": "string", "meaning": "Legacy single-carrier spelling of removeFilters (kept as an alias).", "default": None, "source": "alias", "reader": "backend/results/analysis/company/asset_swap.py"},
        ),
        required=(
            Input("assetSwapConfig", ("removeFilters", "removeCarrier"), "What is to be retired (a column of the generators sheet and its values)", _SWAP),
            Input("assetSwapConfig", ("addCarrier",), "The carrier of the replacement", _SWAP),
            Input("assetSwapConfig", ("addCapitalCost",), "The capital cost of the replacement (currency/MW per year)", _SWAP, _entered_costs),
            Input("assetSwapConfig", ("addMarginalCost",), "The marginal cost of the replacement (currency/MWh)", _SWAP, _entered_costs),
            Input("assetSwapConfig", ("addStorageHours",), "The duration of the paired storage (h)", _SWAP, when.above_zero("addStorageMW")),
            Input("assetSwapConfig", ("addStorageCapexPerMW",), "The capital cost of the paired storage (currency/MW per year)", _SWAP, when.above_zero("addStorageMW")),
        ),
        limits={"addStorageHours": limit.ABOVE_0, "storageRoundTripEfficiency": limit.ABOVE_0, "lifetimeYears": limit.ABOVE_0, "replaceRatio": limit.NOT_BELOW_0, "addStorageMW": limit.NOT_BELOW_0},
        solves_again=True,
        after_solve=True,
        not_built=True,
    ),
    RunSetting(
        "essConfig", "ess", "storage business case",
        default=lambda: {
            "enabled": False,
            "bus": "",
            "maxHours": None,
            "capitalCostPerMW": None,
            "minSizeMW": None,
            "maxSizeMW": None,
            "steps": 6,
            "roundTripEfficiency": 1,
        },
        text="Storage business case after the run: {enabled, bus, maxHours, capitalCostPerMW, minSizeMW, maxSizeMW, steps, ...}. ",
        meaning="ESS business case: sweep battery sizes against arbitrage on the run's prices; NPV / IRR / payback per size.",
        reader="backend/results/analysis/company/ess.py",
        fields={
            "enabled": ("boolean", None, "Run the ESS business case."),
            "bus": ("string", None, "Bus to site the battery; '' = automatic (most price-volatile bus)."),
            "maxHours": ("number", "hours", "Storage duration at rated power. Needed."),
            "capitalCostPerMW": ("number", "currency per MW per year", "Annualised capital cost of power capacity. This or capitalCostPerMWh is needed."),
            "minSizeMW": ("number", "MW", "Smallest size in the sweep. Needed."),
            "maxSizeMW": ("number", "MW", "Largest size in the sweep. Needed."),
            "steps": ("integer", "sizes", "Sizes in the sweep."),
            "roundTripEfficiency": ("number", "fraction 0-1", "Round-trip efficiency. Blank = 1, no loss."),
            "capitalCostPerMWh": ("number", "currency per MWh per year", "Annualised capital cost of energy capacity. This or capitalCostPerMW is needed."),
            "fixedOmPerMWYear": ("number", "currency per MW per year", "Fixed O&M. Optional; blank = none."),
            "variableCostPerMWh": ("number", "currency/MWh discharged", "Variable cost. Optional; blank = none."),
            "lifetimeYears": ("number", "years", "Project life. Optional; blank = no end of life."),
            "standingLoss": ("number", "fraction/hour 0-1", "Stored energy lost per hour. Optional; blank = no loss."),
        },
        optional=("capitalCostPerMWh", "fixedOmPerMWYear", "lifetimeYears", "standingLoss", "variableCostPerMWh"),
        required=(
            Input("essConfig", ("maxHours",), "The storage duration (h)", _ESS),
            Input("essConfig", ("capitalCostPerMW", "capitalCostPerMWh"), "The capital cost of the storage (currency per MW and year, or per MWh and year)", _ESS),
            Input("essConfig", ("minSizeMW",), "The smallest size to try (MW)", _ESS),
            Input("essConfig", ("maxSizeMW",), "The largest size to try (MW)", _ESS),
        ),
        limits={"steps": limit.AT_LEAST_1, "maxHours": limit.ABOVE_0, "maxSizeMW": limit.ABOVE_0, "roundTripEfficiency": limit.ABOVE_0, "chargeEfficiency": limit.ABOVE_0, "dischargeEfficiency": limit.ABOVE_0, "lifetimeYears": limit.ABOVE_0, "minSizeMW": limit.NOT_BELOW_0, "standingLoss": ("between 0 and 1", lambda x: 0 <= x <= 1)},
        ends=(("minSizeMW", "maxSizeMW"),),
        after_solve=True,
        not_built=True,
    ),
    RunSetting(
        "financeConfig", "company", "company finance",
        default=lambda: {"gearing": 0, "interestRate": None, "tenorYears": None},
        text="Debt assumed in the company results: {gearing, interestRate, tenorYears}; no on/off. ",
        meaning="Optional debt assumptions for the company-finance DSCR. gearing 0 = all equity.",
        reader="backend/results/analysis/company/finance.py",
        fields={
            "gearing": ("number", "fraction 0-1", "Debt share of overnight capex; 0 = all equity (then DSCR is null)."),
            "interestRate": ("number", "fraction/year", "Debt interest rate."),
            "tenorYears": ("number", "years", "Debt tenor."),
        },
        beside=(
            {"path": "options.financeConfig.enabled", "type": "boolean", "meaning": "Not needed: company finance is in the results of every run. false leaves this block out of the checks before a run.", "default": None, "source": "api", "reader": "backend/app/required_inputs"},
        ),
        required=(
            Input("financeConfig", ("interestRate",), "The interest rate of the loan (share per year)", _COMPANY, when.above_zero("gearing"), switch=""),
            Input("financeConfig", ("tenorYears",), "The tenor of the loan (years)", _COMPANY, when.above_zero("gearing"), switch=""),
            Input("financeConfig", ("defaultLifetimeYears",), "The lifetime (years)", _COMPANY, None, "the column lifetime of its sheet", switch=""),
        ),
        limits={"hoursPerYear": limit.ABOVE_0, "defaultLifetimeYears": limit.ABOVE_0, "depreciationYears": limit.ABOVE_0, "tenorYears": limit.ABOVE_0, "gearing": limit.NOT_BELOW_0, "graceYears": limit.NOT_BELOW_0},
    ),
)
