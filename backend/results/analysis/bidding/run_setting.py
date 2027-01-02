"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
limit = use("required_inputs.numbers")
when = use("required_inputs.when")

_BID = "Results > Bidding > Bid strategy (market power)"


def _clone_merchant(config: dict[str, Any]) -> dict[str, Any]:
    out = {**config, "priceSeries": list(config.get("priceSeries") or [])}
    return out if out["priceSeries"] else {k: v for k, v in out.items() if k != "priceSeries"}


SETTINGS = (
    RunSetting(
        "merchantConfig", "merchant", "merchant analysis",
        default=lambda: {"enabled": False, "owner": "", "priceSource": "", "flatPrice": None},
        clone=_clone_merchant,
        text="Profit of one owner at given prices: {enabled, owner, priceSource, ...}. ",
        meaning="Merchant / price-taker analysis: one owner's profit against a price signal.",
        reader="backend/results/analysis/bidding/merchant.py",
        fields={
            "enabled": ("boolean", None, "Run the merchant analysis."),
            "owner": ("string", None, "Owner value whose assets are analysed."),
            "priceSource": ("string", None, "Where the price comes from; required. lmp = the run's system marginal price; series = an exogenous price.", ["lmp", "series"]),
            "flatPrice": ("number", "currency/MWh", "Flat price when priceSource is series."),
            "priceSeries": ("number[]", "currency/MWh", "Optional hourly price overriding flatPrice (series mode)."),
        },
        optional=("priceSeries",),
        beside=(
            {"path": "options.merchantConfig.ownerColumn", "type": "string", "meaning": "Legacy home of ownerColumn for scenarios saved before options.ownerColumn existed.", "default": None, "source": "alias", "reader": "backend/run/engine/results/__init__.py (run_pypsa)"},
        ),
        required=(
            Input("merchantConfig", ("owner",), "The owner whose assets are analysed", "Results > Bidding > Merchant (price-taker)"),
            Input("merchantConfig", ("priceSource",), "Where the price comes from (lmp = the prices of the run, series = a price of your own)",
                  "Results > Bidding > Merchant (price-taker)"),
            Input("merchantConfig", ("flatPrice", "priceSeries"), "The price the assets sell at (currency/MWh)", "Results > Bidding > Merchant (price-taker)", when.one_of("priceSource", "series")),
        ),
        solves_again=True,
        after_solve=True,
        not_built=True,
    ),
    RunSetting(
        "bidStrategyConfig", "bidding", "bid-strategy simulation",
        default=lambda: {
            "enabled": False,
            "mode": "fixed",
            "owner": "",
            "markupType": "percent",
            "markup": None,
            "maxMarkup": None,
            "steps": 8,
        },
        text="Bids of one owner above cost: {enabled, mode, owner, ...}. ",
        meaning="Bid-strategy simulator (fixed markup) and optimal-bid sweep for one owner.",
        reader="backend/results/analysis/bidding/bid_strategy.py, optimal_bid.py",
        fields={
            "enabled": ("boolean", None, "Run the bid-strategy analysis."),
            "mode": ("string", None, "fixed simulates the given markup; optimal sweeps for the profit-maximising one.", ["fixed", "optimal"]),
            "owner": ("string", None, "Owner whose offers are marked up."),
            "markupType": ("string", None, "percent: offer = cost x (1 + markup); absolute: offer = cost + markup.", ["percent", "absolute"]),
            "markup": ("number", "fraction (percent) or currency/MWh (absolute)", "Fixed-mode markup."),
            "maxMarkup": ("number", "same unit as markup", "Upper bound of the optimal-mode sweep."),
            "steps": ("integer", "grid points", "Sweep steps (optimal mode)."),
        },
        required=(
            Input("bidStrategyConfig", ("owner",), "The owner whose offers are marked up", _BID),
            Input("bidStrategyConfig", ("markup",), "The markup", _BID, lambda c, _: c.get("mode") != "optimal"),
            Input("bidStrategyConfig", ("maxMarkup",), "The highest markup to try", _BID, when.one_of("mode", "optimal")),
        ),
        limits={"steps": limit.AT_LEAST_1},
        ends=(("minMarkup", "maxMarkup"),),
        solves_again=True,
        after_solve=True,
        not_built=True,
    ),
)
