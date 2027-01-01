"""Carbon pricing: ``POST /api/carbon-price/preview``, per emitting generator the adder the module's objective term charges
(price x co2_emissions / efficiency), for a scalar or scheduled price. Read-only.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

build_components = use("network_engine.build_components")
model_store = use("session.model_store")
RunOption = use("options.RunOption")
register_options = use("options.register_options")
emission_charges = use("emission_charges.package")

router = APIRouter(tags=["policy-modules"])


def _model(session_id: str) -> dict[str, Any]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    return model


register_options([
    RunOption("options.carbonPricing", "object", "Carbon-pricing module switch. The price itself is scenario.carbonPrice / options.carbonPriceSchedule.", None,
              None, None, "backend/market/policy/carbon/carbon_pricing", "api", "carbonPricing"),
    RunOption("options.carbonPricing.enabled", "boolean", "false keeps the price inputs but sends PyPSA no carbon term (compare a run with and without the price).", True,
              None, None, "backend/run/engine/emission_charges/price.py (config_from_run)", "api", "carbonPricing"),
])


class CarbonPreview(BaseModel):
    sessionId: str = "default"
    carbonPrice: float = 0.0
    carbonPriceSchedule: list[dict[str, Any]] | None = None


@router.post("/api/carbon-price/preview")
def carbon_preview(body: CarbonPreview) -> dict[str, Any]:
    model = _model(body.sessionId)
    if problems := emission_charges.schedule_problems(body.carbonPriceSchedule):
        raise HTTPException(status_code=400, detail="Carbon price schedule, " + " ".join(problems))
    cfg = emission_charges.parse_carbon_price_config(body.carbonPrice, body.carbonPriceSchedule)
    net, _ = build_components(model, {})
    emission_charges.set_plan(net, cfg)
    adder = emission_charges.adder_frame(net)
    ef = emission_charges.emission_factors(net)
    rows = []
    for col in adder.columns:
        name = str(col[-1] if isinstance(col, tuple) else col)
        rows.append({"generator": name, "carrier": str(net.generators.at[name, "carrier"]), "co2PerMWhFuel": float(ef[name]),
                     "adderMean": float(adder[col].mean()), "adderMax": float(adder[col].max())})
    prices = emission_charges.price_series(cfg, net.snapshots)
    return {"active": cfg.is_active, "priceMin": float(prices.min()) if len(prices) else 0.0,
            "priceMax": float(prices.max()) if len(prices) else 0.0, "generators": rows,
            "basis": "objective += price x co2_emissions / efficiency x output; marginal_cost is not changed"}
