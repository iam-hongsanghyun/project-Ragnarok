"""Physical-risk module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")


def _uplift(data: dict[str, Any]) -> dict[str, Any]:
    """Opt-in physical-risk -> forced-outage-rate coupling: if ``options.outageMcConfig.physicalRiskUplift`` is
    set, inject ``options.outageMcConfig.forRateUplift`` from the referenced session's latest completed run
    before the snapshot is frozen. No-op unless the config opts in; never raises."""
    from backend.results.analysis.climate_risk import uplift as physical_risk_uplift

    data["options"] = physical_risk_uplift.apply_physical_risk_uplift(data.get("options"))
    return data


mh.register("submit", "physical-risk-uplift", _uplift, module="physical-risk", order=30)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "climate-risk", _routes, module="physical-risk")


def _stop() -> None:
    """Stop the executor of the runs without waiting for a CLIMADA job, so a shutdown during a run returns promptly."""
    from . import store

    store.shutdown_executor()


mh.register("shutdown", "climate-risk", _stop, module="physical-risk")
