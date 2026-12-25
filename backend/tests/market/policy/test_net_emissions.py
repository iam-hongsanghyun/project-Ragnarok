"""A carrier with a CO2 factor below 0 lowers the total: caps, the carbon price and the results count the net.

One bus, 100 MW over 4 h (400 MWh). Coal: 0.4 t per MWh of fuel, efficiency 0.5, so 0.8 t/MWh, 10 per MWh. Biomass with
capture: -0.2 t per MWh of fuel, efficiency 0.5, so -0.4 t/MWh, 60 per MWh.

A cap of 80 t binds on the net: 0.8 x - 0.4 (400 - x) = 80, x = 200 MWh of coal and 200 MWh of capture, cost 14 000.
Without the capture in the sum the cap would allow 100 MWh of coal only.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from backend.app.session.payloads import RunPayload
from backend.market.policy.carbon.emissions import limits
from backend.market.policy.limits import investment_periods
from backend.run.engine import emission_charges
from backend.run.engine.emission_charges.accounting import carrier_emission_factors
from backend.run.engine.network import build_network
from backend.run.engine.network.validators import validate_model
from backend.tests.market.policy.test_native_constraint_routing import _solve

FACTORS = {"coal": 0.4, "beccs": -0.2}


def two() -> dict[str, list[dict[str, Any]]]:
    hours = [f"2030-01-01T{h:02d}:00:00" for h in range(4)]
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "coal", "co2_emissions": 0.4}, {"name": "beccs", "co2_emissions": -0.2}],
        "snapshots": [{"snapshot": s} for s in hours],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [
            {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0, "efficiency": 0.5},
            {"name": "beccs", "bus": "b", "carrier": "beccs", "p_nom": 100.0, "marginal_cost": 60.0, "efficiency": 0.5},
        ],
    }


OPTIONS = {"snapshotStart": 0, "snapshotCount": 4, "snapshotWeight": 1.0}


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("rule", [
    {"dsl": "emissions <= 80"},
    {"constraints": [{"enabled": True, "metric": "co2_cap", "value": 0.2, "label": "intensity"}]},  # 0.2 t/MWh x 400 MWh
])
def test_a_cap_binds_on_the_net(rule: dict[str, Any], native: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    n, _ = _solve(two(), native=native, monkeypatch=monkeypatch, options=OPTIONS, **rule)
    energy = n.generators_t.p.sum()
    np.testing.assert_allclose([energy["coal"], energy["beccs"]], [200.0, 200.0], rtol=1e-6)
    np.testing.assert_allclose(0.8 * energy["coal"] - 0.4 * energy["beccs"], 80.0, rtol=1e-6)
    np.testing.assert_allclose(float(n.objective), 14_000.0, rtol=1e-6)
    counted = emission_charges.primary_energy_emissions(n, carrier_emission_factors(n))
    np.testing.assert_allclose(counted.total, 80.0, rtol=1e-6)


def test_the_carbon_price_is_earned_for_what_is_removed() -> None:
    """Price 50: coal 10 + 0.8 x 50 = 50, capture 60 - 0.4 x 50 = 40 per MWh, so the capture runs."""
    n, notes = build_network(two(), {"discountRate": 0.0, "carbonPrice": 50.0}, OPTIONS)
    adder = emission_charges.adder_frame(n)
    np.testing.assert_allclose(adder[["coal", "beccs"]].to_numpy(), np.tile([40.0, -20.0], (4, 1)), rtol=1e-12)
    n.optimize(solver_name="highs", extra_functionality=emission_charges.extra_functionality)
    np.testing.assert_allclose(n.generators_t.p["beccs"].to_numpy(), 100.0, rtol=1e-6)
    np.testing.assert_allclose(float(n.objective), 400 * 40.0, rtol=1e-6)
    assert any("1 generator(s) have a carrier with co2_emissions below 0" in t for t in notes)


def test_a_cap_over_periods_counts_the_net() -> None:
    n, _ = build_network(two(), {"discountRate": 0.0, "carbonPrice": 0.0}, OPTIONS)
    rule = investment_periods.custom({"customDsl": "emissions <= 80"})[0]
    np.testing.assert_allclose(investment_periods._factors(n, rule, FACTORS)[["coal", "beccs"]], [0.8, -0.4], rtol=1e-12)


@pytest.mark.parametrize(("used", "binding"), [(-100.0, True), (-120.0, False)])
def test_a_limit_below_zero_binds_when_it_is_used_up(used: float, binding: bool) -> None:
    assert limits.row("net", None, -100.0, used, [])["binding"] is binding


def test_a_negative_value_is_a_note_and_a_negative_size_an_error() -> None:
    model = two()
    model["generators"][0]["marginal_cost"] = -5.0
    said = validate_model(RunPayload(model=model, scenario={}, options=OPTIONS))
    assert not [t for t in (*said["errors"], *said["warnings"]) if "negative" in t]
    assert any("negative 'co2_emissions' (-0.2)" in t for t in said["notes"]) and any("negative 'marginal_cost' (-5.0)" in t for t in said["notes"])
    model["generators"][0]["p_nom"] = -1.0
    assert any("negative 'p_nom'" in t for t in validate_model(RunPayload(model=model, scenario={}, options=OPTIONS))["errors"])
