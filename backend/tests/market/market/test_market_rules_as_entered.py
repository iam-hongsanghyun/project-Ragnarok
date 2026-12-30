"""The market simulation uses what is entered and says what it does not use. Every number is worked out by hand."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
from fastapi import HTTPException

from backend.market.market.rules import hooks, settings
from backend.market.market.rules.auction import run_auction
from backend.market.market.rules.simulation import run_market_simulation


def network(load: list[float], units: dict[str, tuple[float, float]], step: str = "h") -> pypsa.Network:
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=len(load), freq=step))
    n.add("Carrier", ["AC", "H2", "x"])
    n.add("Bus", "b", carrier="AC")
    n.add("Load", "L", bus="b", p_set=load)
    for name, (mw, cost) in units.items():
        n.add("Generator", name, bus="b", carrier="x", p_nom=mw, marginal_cost=cost)
    return n


def model(n: pypsa.Network, **sheet: list[dict[str, Any]]) -> dict[str, Any]:
    return {"generators": [{"name": g} for g in n.generators.index], "buses": [{"name": b} for b in n.buses.index],
            "storage_units": [{"name": s} for s in n.storage_units.index], **sheet}


def auction(n: pypsa.Network, m: dict[str, Any] | None = None, **given: Any) -> dict[str, Any]:
    return run_auction(n, {"engine": "auction", "voll": 3000, "chargeQuantile": 0.25, "dischargeQuantile": 0.75, "auction": {"hours": 0, **given.pop("auction", {})}, **given}, m or model(n))


TWO = {"cheap": (100.0, 20.0), "dear": (200.0, 100.0)}


# ── storage under the price rule ─────────────────────────────────────────────

@pytest.mark.parametrize("engine", ["stack", "auction"])
def test_the_rule_reads_level_inflow_loss_and_both_efficiencies(engine: str) -> None:
    """Prices 20, 20, 100. 10 MW, 40 MWh, starts with 8 MWh, 10 % lost per hour, inflow 2 MW, in 0.5, out 0.8.

    Hour 1: 8*0.9 + 2 + 10*0.5 = 14.2. Hour 2: 14.2*0.9 + 2 + 5 = 19.78. Hour 3: 19.78*0.9 + 2 = 19.802 gives 10 MW and uses 12.5.
    """
    n = network([50.0, 50.0, 150.0], TWO)
    n.add("StorageUnit", "s", bus="b", p_nom=10, max_hours=4, state_of_charge_initial=8, standing_loss=0.1, inflow=2.0, efficiency_store=0.5, efficiency_dispatch=0.8)
    rule = {"chargeQuantile": 0.5, "dischargeQuantile": 1.0}
    row = (run_market_simulation(n, {"voll": 3000, "chargeQuantile": 0.25, "dischargeQuantile": 0.75, **rule}) if engine == "stack" else auction(n, **rule))["storage"][0]
    np.testing.assert_allclose([row["energyChargedMWh"], row["energyDischargedMWh"]], [20.0, 10.0], rtol=1e-9)


def test_what_the_unit_starts_with_is_sold_although_the_spread_pays_no_losses() -> None:
    """One price of 20 in every hour: it does not charge, and the 5 MWh it starts with are sold."""
    n = network([50.0] * 3, TWO)
    n.add("StorageUnit", "s", bus="b", p_nom=10, max_hours=4, state_of_charge_initial=5)
    row = run_market_simulation(n, {"voll": 3000, "chargeQuantile": 0.25, "dischargeQuantile": 0.75})["storage"][0]
    assert (row["energyChargedMWh"], row["energyDischargedMWh"]) == (0.0, 5.0)


def test_a_cyclic_unit_starts_with_what_it_ends_with() -> None:
    """Prices 100, 20, 20: it charges 2 x 10 MWh at the end, so it starts with 20 and sells 10 of them; then it is full at 10 + 20 = 30."""
    n = network([150.0, 50.0, 50.0], TWO)
    n.add("StorageUnit", "s", bus="b", p_nom=10, max_hours=3, cyclic_state_of_charge=True)
    row = run_market_simulation(n, {"voll": 3000, "chargeQuantile": 0.5, "dischargeQuantile": 1.0})["storage"][0]
    np.testing.assert_allclose([row["energyChargedMWh"], row["energyDischargedMWh"]], [10.0, 10.0], rtol=1e-9)


def test_spilled_inflow_missing_energy_and_zero_efficiency_are_said() -> None:
    n = network([50.0, 50.0, 150.0], TWO)
    n.add("StorageUnit", "hydro", bus="b", p_nom=1, max_hours=2, inflow=3.0, p_min_pu=0)
    n.add("StorageUnit", "cars", bus="b", p_nom=1, max_hours=2, inflow=-1.0, p_min_pu=0)
    n.add("StorageUnit", "zero", bus="b", p_nom=1, max_hours=2, efficiency_dispatch=0.0)
    notes = " ".join(run_market_simulation(n, {"voll": 3000, "chargeQuantile": 0.25, "dischargeQuantile": 1.0})["notes"])
    assert "Storage hydro: 6.0 MWh of inflow" in notes  # 9 in, 1 sold, 2 left
    assert "takes 3.0 MWh that the unit did not hold" in notes and "Storage zero: an efficiency of 0" in notes


def test_a_quantile_of_zero_is_zero_in_the_auction() -> None:
    """Prices 20, 30, 100, 100, 100: quantile 0 is 20, so it charges in one hour. Quantile 0.25 is 30, which would be two."""
    n = network([50.0, 150.0, 250.0, 250.0, 250.0], {"cheap": (100.0, 20.0), "mid": (100.0, 30.0), "dear": (200.0, 100.0)})
    n.add("StorageUnit", "s", bus="b", p_nom=10, max_hours=4)
    assert [auction(n, chargeQuantile=q)["storage"][0]["energyChargedMWh"] for q in (0, 0.25)] == pytest.approx([10.0, 20.0])


def test_the_auction_clears_with_the_efficiency_of_each_hour() -> None:
    """It charges in hour 2 (0.9), not in hour 1 (0.5): 10 MW give 9 MWh."""
    n = network([50.0, 50.0, 150.0], TWO)
    n.add("StorageUnit", "s", bus="b", p_nom=10, max_hours=0.9)
    n.storage_units_t.efficiency_store = pd.DataFrame({"s": [0.5, 0.9, 0.9]}, index=n.snapshots)
    row = auction(n, auction={"storage": "cleared"})["storage"][0]
    np.testing.assert_allclose([row["energyChargedMWh"], row["energyDischargedMWh"]], [10.0, 9.0], rtol=1e-6)


# ── settings ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("given", "said"), [
    ({"pricing": "pay_as_bid"}, "pricing 'pay_as_bid' is not one of uniform, payAsBid"), ({"engine": "auktion"}, "engine 'auktion'"),
    ({"clearingModel": "double"}, "clearingModel 'double'"), ({"voll": "high"}, "voll must be a number"), ({"chargeQuantile": 25}, "from 0 to 1"),
    ({"demandElasticFraction": -0.1}, "no share of the load below 0"),
])
def test_a_word_or_value_that_cannot_be_read_stops_the_run(given: dict[str, Any], said: str) -> None:
    with pytest.raises(HTTPException) as stop:
        hooks._guard_demand_steps(SimpleNamespace(options={"marketSimConfig": {"enabled": True, **given}}))
    assert stop.value.status_code == 400 and said in stop.value.detail


@pytest.mark.parametrize("engine", ["stack", "auction"])
def test_what_does_nothing_is_said(engine: str) -> None:
    n = network([50.0], TWO)
    n.generators["p_min_pu"] = 0.3
    given = {"bids": {"cheep": 1, "dear": 5}, "markups": {"dear": 7}, "withheldMw": {"cheap": 150}}
    r = run_market_simulation(n, given) if engine == "stack" else auction(n, **given | {"voll": None})
    notes = " ".join(r["notes"])
    for part in ("fixed bid of cheep is not used", "dear: a fixed bid and a markup are stated", "cheap: more is withheld", "inimum output"):
        assert part in notes
    assert r["summary"]["avgPrice"] == 107.0


@pytest.mark.parametrize("engine", ["stack", "auction"])
def test_demand_steps_above_the_load_buy_more_at_a_low_price(engine: str) -> None:
    """100 MW of load, steps of 0.8 at 150 and 0.7 at 50: 150 MW want power at 20, 100 are there; the step at 50 gets 20 of its 70."""
    n = network([100.0], {"cheap": (100.0, 20.0)})
    given = {"voll": 3000, "clearingModel": "twoSided", "demandElasticFraction": 0.8, "demandWtp": 150, "demandBids": [{"fraction": 0.7, "wtp": 50}]}
    s = (run_market_simulation(n, given) if engine == "stack" else auction(n, **given))["summary"]
    np.testing.assert_allclose([s["totalLoadMWh"], s["curtailedMWh"], s["unservedMWh"]], [150.0, 50.0, 0.0], atol=1e-6)


def test_only_the_buses_of_the_chosen_carriers_are_in_the_market() -> None:
    n = network([50.0], TWO)
    n.add("Bus", "h", carrier="H2")
    n.add("Load", "gas", bus="h", p_set=60)
    n.add("Link", "electrolyser", bus0="b", bus1="h", p_nom=10)
    whole, notes = settings.on_carriers(n, {})
    assert whole is n and "AC, H2" in notes[0]
    part, notes = settings.on_carriers(n, {"busCarriers": ["AC"]})
    assert list(part.loads.index) == ["L"] and not len(part.links) and len(n.links) == 1
    assert any("links electrolyser" in x for x in notes)
    assert run_market_simulation(part, {"voll": 3000, "chargeQuantile": 0.25, "dischargeQuantile": 0.75})["summary"]["totalLoadMWh"] == 50.0


# ── rows of the auction ──────────────────────────────────────────────────────

def test_an_offer_can_be_a_share_of_the_cost_and_a_block_can_repeat_weekly() -> None:
    n = network([150.0], TWO)
    r = auction(n, model(n, RAGNAROK_AuctionOffers=[{"generator": "dear", "price": 0.1, "quantity": 200, "basis": "cost_share"}]))
    assert r["summary"]["avgPrice"] == pytest.approx(110.0)  # 100 + 10 %
    n = network([50.0] * 24, TWO, step="14h")  # two weeks
    block = {"name": "k", "generator": "dear", "price": 1, "quantity": 5, "from": "2030-01-02 04:00", "to": "2030-01-02 18:00", "repeat": "weekly"}
    assert [b["name"] for b in auction(n, model(n, RAGNAROK_AuctionBlocks=[block]), auction={"hours": 24})["auction"]["blocks"]] == ["k 2030-01-02", "k 2030-01-09"]


def test_a_reserve_offer_below_zero_is_bought_in_full_and_a_cut_one_is_said() -> None:
    """30 MW are required. dear offers 40 at -2 and all are taken; cheap offers 500 and can give 100."""
    n = network([50.0], TWO)
    rows = [{"product": "Reserve", "unit": "dear", "price": -2, "quantity": 40}, {"product": "Reserve", "unit": "cheap", "price": 5, "quantity": 500}]
    reserve = {"enabled": True, "requirementType": "fixed", "requirementMw": 30, "providers": "all"}
    r = run_auction(n, {"engine": "auction", "voll": 3000, "auction": {"hours": 0}}, model(n, RAGNAROK_AuctionReserves=rows), reserve)
    held = r["auction"]["reserves"][0]
    assert held["heldMWh"] == pytest.approx(40.0) and held["avgPrice"] == pytest.approx(0.0, abs=1e-9)
    notes = " ".join(r["notes"])
    assert "below 0, so all of it is accepted" in notes and "cheap offers 500 MW of Reserve and can give 100 MW" in notes
