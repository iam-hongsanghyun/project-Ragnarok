"""Carbon-pricing module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from functools import partial

from fastapi import APIRouter

from backend.app.hook_registry.table import use

Inputs = use("hook_registry.Inputs")
mh = use("hook_registry.module_hooks")
extra_functionality = use("emission_charges.extra_functionality")

# price x emissions, added to the objective after PyPSA built it; a no-op without a price. The carrier
# factors are the run's one shared map (RunContext.emissions_factors), not a read of the module's own.
mh.register(
    "constraints", "carbon-pricing",
    lambda ctx: partial(extra_functionality, carrier_factors=ctx.emissions_factors),
    module="carbon-pricing", order=10,
)


def _holds(_model: object, scenario: dict, options: dict) -> str:
    """The carbon price of a run in words."""
    rows = [r for r in options.get("carbonPriceSchedule") or [] if isinstance(r, dict) and r.get("price") is not None]
    flat = scenario.get("carbonPrice")
    return ", ".join(t for t in (f"{flat:g} per tCO2" if isinstance(flat, (int, float)) and flat else "", f"{len(rows)} price(s) by year" if rows else "") if t)


mh.register("run_choice", "carbon-pricing", lambda: [
    mh.RunChoice("carbon-price", "model", "Carbon price", place="Market > Policy > Carbon > Carbon price", item="carbon", holds=_holds),
], module="carbon-pricing", order=320)
mh.register("inputs", "carbon-pricing", lambda: [
    Inputs("carbon", sheets={"RAGNAROK_CarbonSchedules": ("id",)}, columns={"carriers": ("co2_emissions",)}, settings=("carbonPrice", "carbonPriceSchedule")),
], module="carbon-pricing")


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "carbon-pricing", _routes, module="carbon-pricing")
