"""The inputs that a switched-on run option needs and that have no usual value.

Ragnarok holds the formulas and empty inputs, not the values: a price, a cost, a size or a rate that a calculation needs is the user's.
A run that lacks one stops before anything is built and says which field is empty and where it is entered.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry.table import use

number = use("utils.number")

Block = dict[str, Any]


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


@dataclass(frozen=True)
class Needs:
    """Fields of one options block that a run needs.

    Attributes:
        block: the options block.
        place: title of its section on the screen.
        fields: field -> what it is, with its unit.
        when: ``(block, model)``: whether the run needs them; the block is on.
        always: the block has no on/off switch.
    """

    block: str
    place: str
    fields: dict[str, str]
    when: Callable[[Block, dict[str, Any]], bool] = lambda _cfg, _model: True
    always: bool = False


def _above_zero(cfg: Block, *keys: str) -> bool:
    return any(number(cfg.get(k)) > 0 for k in keys)


def _reserve_share(cfg: Block, _model: dict[str, Any]) -> bool:
    # Products and regions state their own, and are checked with the requirement they give.
    return str(cfg.get("requirementType") or "fraction") in ("fraction", "both") and not cfg.get("products") and not cfg.get("regions")


def _new_carrier(cfg: Block, model: dict[str, Any]) -> bool:
    """The replacement has no unit in the model to take its costs from, or the user wants the entered ones."""
    carrier = str(cfg.get("addCarrier") or "").strip()
    return bool(carrier) and (bool(cfg.get("useEnteredCosts")) or (bool(model) and carrier not in {str(g.get("carrier") or "") for g in model.get("generators") or []}))


NEEDS: tuple[Needs, ...] = (
    Needs("reserveConfig", "Operating reserve", {"fraction": "reserve as a share of the load"}, _reserve_share),
    Needs("correlatedSamplingConfig", "Correlated sampling", {
        "loadSensitivity": "change of demand per unit of the common factor (share)", "renewableSensitivity": "change of wind and solar output (share)",
        "inflowSensitivity": "change of the hydro inflow (share)", "loadStd": "own deviation of demand (share)",
        "renewableStd": "own deviation of wind and solar (share)", "inflowStd": "own deviation of the inflow (share)"}),
    Needs("convergenceConfig", "Convergence sampling", {"maintenanceWeeks": "weeks of maintenance of each unit per year"}, lambda c, _: bool(c.get("maintenanceEnabled"))),
    Needs("marketSimConfig", "Market simulation", {
        "demandElasticFraction": "share of the demand that follows the price", "demandWtp": "price that demand is willing to pay (currency/MWh)"},
        lambda c, _: c.get("clearingModel") == "twoSided" and not c.get("demandBids")),
    Needs("merchantConfig", "Merchant (price-taker)", {"flatPrice": "price (currency/MWh)"}, lambda c, _: c.get("priceSource") == "series" and not c.get("priceSeries")),
    Needs("bidStrategyConfig", "Bid strategy (market power)", {"markup": "markup on the cost"}, lambda c, _: c.get("mode") != "optimal"),
    Needs("bidStrategyConfig", "Bid strategy (market power)", {"maxMarkup": "highest markup that is tried"}, lambda c, _: c.get("mode") == "optimal"),
    Needs("assetSwapConfig", "Asset swap (repowering)", {
        "addCapitalCost": "capital cost of the replacement (currency/MW per year)", "addMarginalCost": "running cost of the replacement (currency/MWh)"}, _new_carrier),
    Needs("assetSwapConfig", "Asset swap (repowering)", {
        "addStorageHours": "hours of the added storage", "addStorageCapexPerMW": "capital cost of the added storage (currency/MW per year)"},
        lambda c, _: _above_zero(c, "addStorageMW")),
    Needs("essConfig", "ESS business case", {
        "maxHours": "hours at full output", "capitalCostPerMW": "capital cost (currency/MW per year)", "minSizeMW": "smallest size that is tried (MW)",
        "maxSizeMW": "largest size that is tried (MW)"}),
    Needs("ppaConfig", "PPA contract", {"strikePrice": "price of the contract (currency/MWh)"}),
    Needs("ppaConfig", "PPA contract", {"flatMW": "contracted power (MW)"}, lambda c, _: c.get("volumeType") == "flat"),
    Needs("financeConfig", "Company / ownership", {"interestRate": "interest on the debt (share per year)", "tenorYears": "years of the loan"},
          lambda c, _: _above_zero(c, "gearing"), always=True),
)


def missing_inputs(options: dict[str, Any], model: dict[str, Any] | None = None) -> list[str]:
    """One sentence for each part of the options that lacks what a run needs (empty = nothing is missing).

    Args:
        options: a run's options.
        model: the workbook rows; without them the checks that read the model are left out.
    """
    out = []
    for need in NEEDS:
        cfg = options.get(need.block)
        if not isinstance(cfg, dict) or not (need.always or cfg.get("enabled")) or not need.when(cfg, model or {}):
            continue
        empty = [f"{key} ({text})" for key, text in need.fields.items() if _blank(cfg.get(key))]
        if empty:
            out.append(f"{need.place}: enter {', '.join(empty)}. It is empty in {need.block}, and Ragnarok has no value of its own for it.")
    return out
