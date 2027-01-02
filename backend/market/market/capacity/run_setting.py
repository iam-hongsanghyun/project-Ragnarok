"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
when = use("required_inputs.when")

_CAPACITY = "Market > Capacity > Capacity market"


def _requirement(*kinds: str) -> Callable[[dict[str, Any], dict[str, Any]], bool]:
    return lambda cfg, _model: cfg.get("mode") not in (None, "", "fixed") and cfg.get("requirement") in kinds


def _default() -> dict[str, Any]:
    # The numbers are blank: a run asks for them, because none of them has a usual value.
    return {"enabled": False, "mode": "clearing", "requirement": "peak", "marginPct": None, "requirementMw": None, "shortfallPrice": None, "payment": None, "credits": []}


SETTINGS = (
    RunSetting(
        "capacityMarketConfig", "capacityMarket", "the capacity market",
        default=_default,
        clone=lambda c: {**_default(), **c, "credits": [dict(r) for r in c.get("credits") or []]},
        text="Capacity market in the same solve: a requirement on credited capacity with its price (mode clearing), or a stated payment per credited MW and year (mode fixed): "
             "{enabled, mode, requirement: peak|mw|target, marginPct, requirementMw, shortfallPrice, payment, credits: [{carrier, credit}]}. ",
        meaning="Capacity market in the solve that chooses capacity. clearing: the credited capacity of all units, existing and new, meets a requirement; its dual is the "
                "price (currency per MW and year). fixed: a stated payment instead of a requirement, a transfer that is in no line of the cost breakdown. Result block "
                "capacityMarket: price, requirement, credited MW and income per unit, what consumers pay.",
        reader="backend/market/market/capacity/market.py",
        fields={
            "enabled": ("boolean", None, "Capacity market on. The column capacity_credit (0 to 1) of generators, storage_units, links and processes goes before the credit of the carrier."),
            "mode": ("string", None, "clearing = a requirement, whose dual is the price; fixed = a stated payment per credited MW and year.", ["clearing", "fixed"]),
            "requirement": ("string", None, "Mode clearing: peak = highest load of the electric buses x (1 + marginPct/100); mw = requirementMw; target = what the reliability target of the chain (adequacyLoop) asks for, with PASA's credits.", ["peak", "mw", "target"]),
            "marginPct": ("number", "% of the highest load", "Margin of requirement = peak. No starting value: a run asks for it."),
            "requirementMw": ("number", "MW of credited capacity", "Requirement of requirement = mw."),
            "shortfallPrice": ("number", "currency per MW and year", "Cost of missing credited capacity, above 0; the price never goes above it. null = none may be missing. Not with requirement = target."),
            "payment": ("number", "currency per credited MW and year", "Mode fixed: the payment."),
            "credits[]": ("object[]", None, "Capacity credit by carrier. A carrier without one has none, and the results list its units."),
            "credits[].carrier": ("string", None, "Carrier of the units; exact match."),
            "credits[].credit": ("number", "0-1", "Credited MW per MW of electric output at full load."),
        },
        beside=(
            {"path": "options.capacityMarketPeakMw", "type": "number", "meaning": "Filled in by the backend at submit time (highest load of the electric buses in the run window); do not send.", "default": None, "unit": "MW", "source": "api", "reader": "backend/market/market/capacity/hooks.py"},
        ),
        required=(
            Input("capacityMarketConfig", ("mode",), "The kind of the capacity market (clearing, fixed)", _CAPACITY),
            Input("capacityMarketConfig", ("requirement",), "What the requirement is stated as (peak, mw, target)", _CAPACITY, lambda c, _: c.get("mode") not in (None, "", "fixed")),
            Input("capacityMarketConfig", ("payment",), "The payment (currency per credited MW and year)", _CAPACITY, when.one_of("mode", "fixed")),
            Input("capacityMarketConfig", ("marginPct",), "The margin over the highest load (%)", _CAPACITY, _requirement("peak")),
            Input("capacityMarketConfig", ("requirementMw",), "The requirement (MW of credited capacity)", _CAPACITY, _requirement("mw")),
        ),
    ),
)
