"""Merchant / price-taker optimisation (B1) — most-profitable for one owner.

A one-bus system: two gas tiers set the price, plus a zero-marginal-cost wind
farm and a battery, both tagged to owner "Acme". Against the stage-1 system
price the wind is a pure price-taker (runs whenever price > 0) and the battery
arbitrages. We assert the owner's economics come back coherent.
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

from backend.run.engine.results import run_pypsa

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def _model() -> dict[str, list[dict[str, Any]]]:
    snaps = [f"2030-01-01T0{h}:00:00" for h in range(6)]
    load = [80, 140, 200, 120, 90, 160]
    pmax = [0.5, 0.3, 0.6, 0.4, 0.7, 0.2]
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas", "co2_emissions": 0.4}, {"name": "wind"}, {"name": "batt"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": 100}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(snaps, load)],
        "generators": [
            {"name": "gas1", "bus": "b", "carrier": "gas", "p_nom": 120, "marginal_cost": 40},
            {"name": "gas2", "bus": "b", "carrier": "gas", "p_nom": 120, "marginal_cost": 90},
            {"name": "wind1", "bus": "b", "carrier": "wind", "p_nom": 80, "marginal_cost": 0, "owner": "Acme"},
        ],
        "generators-p_max_pu": [{"snapshot": s, "wind1": w} for s, w in zip(snaps, pmax)],
        "storage_units": [
            {"name": "batt1", "bus": "b", "carrier": "batt", "p_nom": 50, "max_hours": 4,
             "efficiency_store": 0.95, "efficiency_dispatch": 0.95, "owner": "Acme"},
        ],
    }


def test_merchant_owner_economics() -> None:
    res = run_pypsa(_model(), SCENARIO, {"merchantConfig": {"enabled": True, "owner": "Acme", "priceSource": "lmp"}})
    m = res["merchant"]
    assert m is not None
    assert m["owner"] == "Acme"
    assert m["priceSource"] == "lmp"
    names = {a["name"] for a in m["assets"]}
    assert names == {"wind1", "batt1"}
    wind = next(a for a in m["assets"] if a["name"] == "wind1")
    # Zero-marginal-cost price-taker: positive energy, revenue and profit, and a
    # capture price equal to the time-weighted price it sold at.
    assert wind["energyMWh"] > 0
    assert wind["revenue"] > 0
    assert wind["operatingCost"] == 0
    assert wind["profit"] == pytest.approx(wind["revenue"], rel=1e-6)
    assert wind["capturePrice"] is not None and wind["capturePrice"] > 0
    # Totals are internally consistent.
    tot = m["totals"]
    assert tot["profit"] == pytest.approx(tot["revenue"] - tot["operatingCost"] - tot["capex"], rel=1e-6)
    assert m["priceStats"]["max"] >= m["priceStats"]["mean"] >= m["priceStats"]["min"]


def test_merchant_series_price_source() -> None:
    # Flat exogenous price of 75/MWh — owner wind runs full whenever 75 > 0.
    res = run_pypsa(
        _model(), SCENARIO,
        {"merchantConfig": {"enabled": True, "owner": "Acme", "priceSource": "series", "flatPrice": 75}},
    )
    m = res["merchant"]
    assert m is not None
    assert m["priceSource"] == "series"
    assert m["priceStats"]["mean"] == pytest.approx(75.0)
    wind = next(a for a in m["assets"] if a["name"] == "wind1")
    assert wind["capturePrice"] == pytest.approx(75.0, rel=1e-6)


def test_merchant_custom_owner_column() -> None:
    # Tag assets under a "Company" column instead of "owner".
    model = _model()
    for g in model["generators"]:
        if g["name"] == "wind1":
            g.pop("owner", None)
            g["Company"] = "Globex"
    for s in model["storage_units"]:
        s.pop("owner", None)
        s["Company"] = "Globex"
    res = run_pypsa(
        model, SCENARIO,
        {"merchantConfig": {"enabled": True, "owner": "Globex", "priceSource": "lmp", "ownerColumn": "Company"}},
    )
    m = res["merchant"]
    assert m is not None
    assert m["ownerColumn"] == "Company"
    assert {a["name"] for a in m["assets"]} == {"wind1", "batt1"}


def test_merchant_absent_when_disabled() -> None:
    assert run_pypsa(_model(), SCENARIO, {})["merchant"] is None


def test_merchant_unknown_owner_is_refused() -> None:
    with pytest.raises(HTTPException) as stop:
        run_pypsa(_model(), SCENARIO, {"merchantConfig": {"enabled": True, "owner": "Nobody", "priceSource": "lmp"}})
    assert "The owner 'Nobody' is in no row of the column owner" in str(stop.value.detail)


def test_merchant_rejects_incompatible_mode() -> None:
    with pytest.raises(HTTPException) as exc:
        run_pypsa(
            _model(), SCENARIO,
            {"merchantConfig": {"enabled": True, "owner": "Acme", "priceSource": "lmp"}, "contingencyConfig": {"enabled": True}},
        )
    assert exc.value.status_code == 400


# ── The owner's assets are the ones the system actually has ─────────────────


def _extendable_model() -> dict[str, list[Any]]:
    """The Acme fleet, but with the wind farm offered to the optimiser."""
    model = _model()
    for gen in model["generators"]:
        if gen["name"] == "wind1":
            gen["p_nom_extendable"] = True
            gen["p_nom_max"] = 400.0
            # Overnight cost. PyPSA annuitises it (20 y, r = 0 -> 5000/20 = 250 per
            # MW-year) and scales it by n.nyears (6/8760), so the LP charges 0.171 per
            # MW for the window.
            gen.update({"overnight_cost": 5000.0, "discount_rate": 0.0, "lifetime": 20.0})
    return model


def test_merchant_reports_the_capacity_the_system_built() -> None:
    """The study copies the solved network and re-solves it. Left extendable, that
    re-solve re-made the INVESTMENT decision — an unconstrained price-taker builds
    to break-even, so it reported a capacity the fleet does not have and a profit
    that was zero by construction.

    Capacity is an input to this question, not an output: it must equal what the
    system solve built. (Energy need not — where the owner's asset is marginal,
    the price-taker LP is indifferent about volume and may pick a different point
    on the same flat optimum.)
    """
    res = run_pypsa(_extendable_model(), SCENARIO,
                    {"merchantConfig": {"enabled": True, "owner": "Acme", "priceSource": "lmp"}})
    merchant = res["merchant"]
    assert merchant is not None
    wind = next(a for a in merchant["assets"] if a["name"] == "wind1")
    built = {e["name"]: e["p_nom_opt_mw"] for e in res["expansionResults"]}
    assert wind["capacityMW"] == pytest.approx(built["wind1"], rel=1e-6)
    assert wind["capacityMW"] > 80.0, "the system expanded it beyond its brownfield 80 MW"
    # Volume has to sit inside what that capacity could physically produce.
    assert 0.0 < wind["energyMWh"] <= built["wind1"] * len(res["dispatchSeries"]) + 1e-6


def test_merchant_still_charges_capital_for_a_built_asset() -> None:
    """Freezing the assets clears p_nom_extendable, which is the flag the capital
    charge keyed off — so the charge is read from the system network first."""
    res = run_pypsa(_extendable_model(), SCENARIO,
                    {"merchantConfig": {"enabled": True, "owner": "Acme", "priceSource": "lmp"}})
    wind = next(a for a in res["merchant"]["assets"] if a["name"] == "wind1")
    assert wind["capex"] > 0.0
    # Analytical window capex: (5000 / 20) x (6 / 8760) x 400 MW built = 68.49,
    # charged once (the LP cost is already window-scaled; no second pro-rating).
    assert wind["capex"] == pytest.approx(250.0 * 6.0 / 8760.0 * 400.0, rel=1e-3)
