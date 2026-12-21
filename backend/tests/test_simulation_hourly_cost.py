"""Market simulation with a cost per snapshot: hand-worked cases.

Load 100 MW, two one-hour snapshots. Coal 70 MW, gas 70 MW. The dearer unit of the hour is
marginal with 30 MW, the cheaper one runs at 70 MW.

    hour      0     1
    coal     40    40   (static)
    gas      60    20   -> the merit order flips
    price    60    40
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest

from backend.app.modules import carbon_pricing as cp
from backend.app.modules import fuel_costs as fc
from backend.app.studies.market_studies.simulation import run_market_simulation
from backend.app.studies.market_studies.strategic import build_strategic_bidding
from backend.pypsa.results import run_pypsa

GAS = [60.0, 20.0]
MODEL = {"generators": [{"name": "coal", "owner": "C"}, {"name": "gas", "owner": "G"}]}


def _network(gas: list[float] | None = None, *, gas_static: float = 999.0) -> pypsa.Network:
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=2, freq="h"))
    n.add("Bus", "b")
    n.add("Carrier", "coal", co2_emissions=0.4)
    n.add("Carrier", "gas")
    n.add("Load", "L", bus="b", p_set=100.0)
    n.add("Generator", "coal", bus="b", carrier="coal", p_nom=70.0, marginal_cost=40.0, efficiency=0.4)
    n.add("Generator", "gas", bus="b", carrier="gas", p_nom=70.0, marginal_cost=gas_static)
    if gas is not None:
        n.generators_t.marginal_cost["gas"] = gas
    return n


def _prices(res: dict[str, Any]) -> list[float]:
    return [r["value"] for r in res["priceSeries"]]


def _units(res: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {u["name"]: u for u in res["units"]}


TWO_SIDED = {"clearingModel": "twoSided", "demandElasticFraction": 0.1, "demandWtp": 500.0}


@pytest.mark.parametrize("config", [{}, TWO_SIDED], ids=["single-sided", "two-sided"])
def test_merit_order_flips_between_hours(config: dict[str, Any]) -> None:
    res = run_market_simulation(_network(GAS), config)
    assert _prices(res) == [60.0, 40.0]
    assert res["dispatchSeries"][0]["values"] == {"coal": 70.0, "gas": 30.0}
    assert res["dispatchSeries"][1]["values"] == {"coal": 30.0, "gas": 70.0}
    u = _units(res)
    assert (u["coal"]["priceSettingHours"], u["gas"]["priceSettingHours"]) == (1, 1)
    # coal: 70 x (60 - 40) + 30 x 0; gas: 30 x 0 + 70 x (40 - 20)
    np.testing.assert_allclose([u["coal"]["profit"], u["gas"]["profit"]], [1400.0, 1400.0], rtol=1e-12)
    np.testing.assert_allclose(u["gas"]["cost"], 30 * 60 + 70 * 20, rtol=1e-12)
    assert u["gas"]["marginalCost"] == 40.0  # time mean
    # The book is that of the dearest hour (0), in that hour's order and at its bids.
    assert [(o["name"], o["bid"], o["marginal"]) for o in res["auctionBook"]["offers"]] == [
        ("coal", 40.0, False), ("gas", 60.0, True)]


def test_pay_as_bid_pays_the_bid_of_the_hour() -> None:
    u = _units(run_market_simulation(_network(GAS), {"pricing": "payAsBid"}))
    np.testing.assert_allclose(u["gas"]["revenue"], 30 * 60 + 70 * 20, rtol=1e-12)
    np.testing.assert_allclose([u["coal"]["profit"], u["gas"]["profit"]], 0.0, atol=1e-9)


def test_bid_override_is_one_number_and_profit_keeps_the_hourly_cost() -> None:
    res = run_market_simulation(_network(GAS), {"bids": {"gas": 50.0}})
    assert _prices(res) == [50.0, 50.0]  # gas marginal with 30 MW in both hours
    u = _units(res)["gas"]
    assert u["bid"] == 50.0
    np.testing.assert_allclose(u["profit"], 30 * (50 - 60) + 30 * (50 - 20), rtol=1e-12)


def test_constant_series_gives_the_static_result() -> None:
    expected = run_market_simulation(_network(gas_static=60.0))
    assert run_market_simulation(_network([60.0, 60.0])) == expected
    # What the static-only engine gave: price 60 in both hours, gas marginal at zero profit.
    assert _prices(expected) == [60.0, 60.0]
    assert _units(expected)["coal"]["profit"] == 2 * 70 * 20.0
    assert _units(expected)["gas"]["profit"] == 0.0


def test_carbon_adder_is_that_of_the_snapshot() -> None:
    n = _network(gas_static=60.0)
    n.set_snapshots(pd.DatetimeIndex(["2029-12-31 23:00", "2030-01-01 00:00"]))
    cp.set_plan(n, cp.parse_carbon_price_config(0.0, [{"year": 2029, "price": 10.0}, {"year": 2030, "price": 50.0}]))
    adder = cp.adder_frame(n)["coal"].to_numpy()
    np.testing.assert_allclose(adder, [10.0, 50.0], rtol=1e-12)  # 0.4 / 0.4 x price
    # coal 50 then 90 against gas 60: the order flips on the carbon price alone.
    res = run_market_simulation(n)
    assert _prices(res) == [60.0, 90.0]
    np.testing.assert_allclose(
        [_units(res)["coal"]["profit"], _units(res)["gas"]["profit"]], [70 * 10.0, 70 * 30.0], rtol=1e-12)


def _strategic(n: pypsa.Network) -> dict[str, Any]:
    res = build_strategic_bidding(
        n, MODEL, config={"owner": "G", "strategy": "markup", "maxAdder": 10.0, "steps": 2},
        sim_config={}, owner_column="owner", currency="EUR")
    assert res is not None
    return res


def test_strategic_markup_rides_on_the_hourly_cost() -> None:
    res = _strategic(_network(GAS))
    # Adder a <= 10 keeps the order: hour 0 price 60 + a (gas marginal, 30 MW), hour 1 price 40.
    assert res["baseline"]["profit"] == 1400.0
    assert [(r["level"], r["ownerProfit"]) for r in res["curve"]] == [(0.0, 1400.0), (5.0, 1550.0), (10.0, 1700.0)]


def test_strategic_markup_includes_the_carbon_adder() -> None:
    n = _network(gas_static=60.0)
    n.carriers.loc["gas", "co2_emissions"] = 1.0
    cp.set_plan(n, cp.parse_carbon_price_config(50.0, None))
    res = _strategic(n)
    # Coal 40 + 50 = 90, gas 60 + 50 = 110: gas is marginal with 30 MW in both hours and earns its
    # adder. A bid without its carbon (60) would undercut coal and run at a loss.
    assert [r["ownerProfit"] for r in res["curve"]] == [0.0, 2 * 30 * 5.0, 2 * 30 * 10.0]


def test_run_with_a_fuel_price_in_the_model() -> None:
    stamps = ["2030-01-01T00:00:00", "2030-01-01T01:00:00"]
    model = {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "coal"}, {"name": "gas"}],
        "snapshots": [{"snapshot": s} for s in stamps],
        "generators": [
            {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 70.0, "marginal_cost": 40.0},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 70.0, "marginal_cost": 999.0, "efficiency": 0.5},
        ],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        # 29 / 0.5 + 2 = 60 and 9 / 0.5 + 2 = 20
        fc.SHEET_PRICES: [{"snapshot": s, "gas": p} for s, p in zip(stamps, [29.0, 9.0])],
        fc.SHEET_VOM: [{"component": "Generator", "name": "gas", "vom": 2.0}],
    }
    res = run_pypsa(model, {"discountRate": 0.0, "carbonPrice": 0.0}, {"marketSimConfig": {"enabled": True}})
    assert [r["value"] for r in res["systemPriceSeries"]] == [60.0, 40.0]
    profit = {u["name"]: u["profit"] for u in res["marketSimulation"]["units"]}
    np.testing.assert_allclose([profit["coal"], profit["gas"]], [1400.0, 1400.0], rtol=1e-9)
