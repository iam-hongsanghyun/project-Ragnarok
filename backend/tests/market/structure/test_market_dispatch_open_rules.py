"""Rules of a market day that the user chooses in the place of the fixed one, each against an answer by hand."""

from __future__ import annotations

from typing import Any

import pandas as pd
import pytest

from backend.app.exchange import ExchangeError
from backend.market.structure.stages import market_dispatch
from backend.market.structure.stages.market_dispatch import run, solve_day
from backend.market.structure.stages.market_dispatch.demand import in_mw, mw_quantity
from backend.market.structure.stages.market_dispatch.supply import _technical, unheld
from backend.market.structure.stages.market_dispatch.units import _parts
from backend.tests._market_dispatch_case import by, case, smp, step_of

BASE, PEAK = {"name": "base", "p_nom": 100, "marginal_cost": 10}, {"name": "peak", "p_nom": 100, "marginal_cost": 50}


def _day(tables: dict[str, Any], hours: int) -> dict[str, Any]:
    return run(tables, step_of(0, hours=hours))


def test_the_balance_gives_the_price_of_a_shortage_and_of_a_storage() -> None:
    """Load 130: peak at 50. Load 250: 50 MW are missing at 500. A battery that gives back 80 % sells what it took at 10 for 10 / 0.8 = 12.5."""
    rules = {"price_setting": "balance", "shortage_value": 500}
    assert smp(_day(case({"A": [130.0, 250.0]}, [BASE, PEAK], rules), 2)) == pytest.approx([50, 500])
    battery = {"name": "bat", "bus": "A", "p_nom": 40, "max_hours": 4, "efficiency_store": 1, "efficiency_dispatch": 0.8, "state_of_charge_initial": 0}
    assert smp(_day(case({"A": [50.0, 110.0]}, [BASE, PEAK], rules, storage_units=[battery]), 2)) == pytest.approx([10, 12.5])


def test_the_dearest_unit_sets_the_price_also_at_its_minimum() -> None:
    """slow must give 50 MW at 20 although cheap at 10 could give all: it is held up, so it sets the price only under ``dearest``."""
    units = [{"name": "cheap", "p_nom": 90, "marginal_cost": 10},
             {"name": "slow", "p_nom": 100, "marginal_cost": 20, "committable": True, "p_min_pu": 0.5, "up_time_before": 1, "min_up_time": 9}]
    load = {"A": [80.0] * 2}
    assert smp(_day(case(load, units), 2)) == [10, 10]
    assert smp(_day(case(load, units, {"price_setting": "dearest"}), 2)) == [20, 20]


@pytest.mark.parametrize(("rule", "want"), [("dearest_used", [30, 10]), ("cheapest_used", [10, 10]), ("mean_used", [15, 10])])
def test_the_fuel_price_of_two_supplies(rule: str, want: list[float]) -> None:
    """Supplies at 10 and 30 give 90 and 30 MW: mean (90*10 + 30*30) / 120 = 15. In the second hour none is used: the cheapest one."""
    price, use = pd.DataFrame({"a": [10.0, 10], "b": [30.0, 30]}), pd.DataFrame({"a": [90.0, 0], "b": [30.0, 0]})
    assert (_parts(price, use, rule) * price.to_numpy()).sum(axis=1) == pytest.approx(want)


def test_a_project_copies_the_technical_values_of_a_generator() -> None:
    """A start of the 100 MW unit costs 1,000, so one of 50 MW costs 500. What is about the plant and not its kind is not copied."""
    old = {"name": "old", "bus": "A", "p_nom": 100, "marginal_cost": 20, "owner": "G", "build_year": 1990, "committable": True, "p_min_pu": 0.4, "ramp_limit_up": 0.3, "start_up_cost": 1000}
    model = {"generators": [old], "generators-p_min_pu": [{"snapshot": "t", "old": 0.6}], "generators-p_max_pu": [{"snapshot": "t", "old": 0.9}]}
    row = _technical("new", {"technical_like": "old", "_mw": 50}, model, "here")
    assert row == {"committable": True, "p_min_pu": 0.4, "ramp_limit_up": 0.3, "start_up_cost": 500}
    assert model["generators-p_min_pu"] == [{"snapshot": "t", "old": 0.6, "new": 0.6}] and "new" not in model["generators-p_max_pu"][0]
    with pytest.raises(ExchangeError, match="technical_like names other"):
        _technical("new", {"technical_like": "other", "_mw": 50}, model, "here")


def test_a_must_run_rule_counts_units_by_a_column() -> None:
    """At least 5 of inertia in B: gas2 has 5 and gas1 only 2, so the dearer gas2 gives its minimum of 30 MW."""
    fleet = [{"name": "coal", "bus": "A", "p_nom": 200, "marginal_cost": 40},
             {"name": "gas1", "bus": "B", "p_nom": 100, "marginal_cost": 80, "committable": True, "p_min_pu": 0.3, "inertia": 2},
             {"name": "gas2", "bus": "B", "p_nom": 100, "marginal_cost": 90, "committable": True, "p_min_pu": 0.3, "inertia": 5}]
    rule = {"rule": "inertia", "reason": "inertia", "owner": "T", "units": "bus=B", "kind": "min_units", "value": 5, "weight": "inertia"}
    wire = [{"name": "ab", "bus0": "A", "bus1": "B", "s_nom": 1000, "x": 0.1}]
    load = {"A": [60.0] * 2, "B": [80.0] * 2}
    mw = by(_day(case(load, fleet, lines=wire, RAGNAROK_SimMustRun=[rule]), 2)["dispatch"], "mw")
    assert mw == {"coal": pytest.approx([110] * 2), "gas1": pytest.approx([0] * 2), "gas2": pytest.approx([30] * 2)}
    with pytest.raises(ExchangeError, match="weight is the column mass, which is blank for gas1"):
        _day(case(load, fleet, lines=wire, RAGNAROK_SimMustRun=[{**rule, "weight": "mass"}]), 2)


def test_the_market_schedule_can_keep_the_limits_and_losses_of_links() -> None:
    """A uses 100, B 160 MW. Without the grid north sells all 260. Over a link of 100 MW that loses 10 %, 90 arrive: north 200, south 70, price 80."""
    units = [{"name": "north", "bus": "A", "p_nom": 300, "marginal_cost": 40}, {"name": "south", "bus": "B", "p_nom": 200, "marginal_cost": 80}]
    link = [{"name": "ab", "bus0": "A", "bus1": "B", "p_nom": 100, "efficiency": 0.9}]
    load = {"A": [100.0] * 2, "B": [160.0] * 2}
    free, kept = (_day(case(load, units, rules, links=link), 2) for rules in ({}, {"market_schedule_limits": "links"}))
    assert by(free["dispatch"], "market_mw") == {"north": pytest.approx([260] * 2), "south": pytest.approx([0] * 2)} and smp(free) == [40, 40]
    assert by(kept["dispatch"], "market_mw") == {"north": pytest.approx([200] * 2), "south": pytest.approx([70] * 2)} and smp(kept) == [80, 80]
    with pytest.raises(ExchangeError, match="do not go together"):
        _day(case(load, units, {"market_schedule_limits": "links", "price_setting": "balance"}, links=link), 2)


def _offer(unit: str, price: float, mw: float = 100, unit_of: str = "MW") -> dict[str, Any]:
    return {"step": 1, "actor": "Gen", "kind": "offer", "subject": unit, "quantity": mw, "unit": unit_of, "price": price}


def test_a_generator_without_an_offer() -> None:
    """130 MW, only base offers. Today the day stops; ``at_cost`` lets peak offer its 50; with ``missing_offer = none`` it gives nothing and 30 MW are missing."""
    load, offers = {"A": [130.0]}, [_offer("base", 12)]
    rules = {"offer_rule": "offer", "shortage_value": 500}
    with pytest.raises(ExchangeError, match=r"peak has no offer.*missing_price = at_cost"):
        _day({**case(load, [BASE, PEAK], rules), "decisions": offers}, 1)
    cost = _day({**case(load, [BASE, PEAK], rules | {"missing_price": "at_cost"}), "decisions": offers}, 1)
    assert by(cost["dispatch"], "mw") == {"base": pytest.approx([100]), "peak": pytest.approx([30])} and smp(cost) == [50]
    none = _day({**case(load, [BASE, PEAK], rules | {"missing_price": "at_cost", "missing_offer": "none"}), "decisions": offers}, 1)
    assert by(none["dispatch"], "mw")["peak"] == pytest.approx([0]) and sum(r["actual"] for r in none["shortage"]) == pytest.approx(30)


def test_an_offer_may_cover_the_energy_only() -> None:
    """slow offers 20 and its start costs 9,000. 50 MW for 2 h: 2,000 against 10,000 from peak at 100. With the start beside the offer it is 11,000, so peak runs."""
    units = [{"name": "cheap", "p_nom": 90, "marginal_cost": 10}, {"name": "slow", "p_nom": 100, "marginal_cost": 20, "committable": True, "start_up_cost": 9000, "up_time_before": 0},
             {"name": "peak", "p_nom": 100, "marginal_cost": 100}]
    offers = [_offer("cheap", 10), _offer("slow", 20), _offer("peak", 100)]
    for covers, runs in (("all", "slow"), ("energy", "peak")):
        out = _day({**case({"A": [140.0] * 2}, units, {"offer_rule": "offer", "offer_covers": covers, "commitment_in_price": "none"}), "decisions": offers}, 2)
        assert by(out["dispatch"], "mw")[runs] == pytest.approx([50, 50])


def test_a_trial_day_has_the_link_plants_too() -> None:
    from backend.market.structure.stages.market_dispatch.routes import first_assets

    links = [{"name": "ccgt", "bus0": "gas", "bus1": "A", "p_nom": 200, "owner": "G"}, {"name": "wire", "bus0": "A", "bus1": "B", "p_nom": 50}]
    tables = {"buses": [{"name": "A", "carrier": "AC"}, {"name": "B", "carrier": "AC"}, {"name": "gas", "carrier": "gas"}], "links": links}
    assert first_assets(tables) == [{"asset": "ccgt", "component": "links", "actor": "G", "status": "running", "mw": 200}]


def test_quantities_in_other_units_of_power_and_energy() -> None:
    assert mw_quantity({"quantity": 2, "unit": "GW"}, "x") == 2000 and mw_quantity({"quantity": 500, "unit": "kW"}, "x") == 0.5
    assert in_mw({"quantity": 3, "unit": "GWh"}) == {"quantity": 3000, "unit": "MWh"}
    with pytest.raises(ExchangeError, match="unit must be a power"):
        mw_quantity({"quantity": 2, "unit": "t"}, "x")
    out = _day({**case({"A": [130.0]}, [BASE, PEAK], {"offer_rule": "offer"}), "decisions": [_offer("base", 10, 0.06, "GW"), _offer("peak", 50)]}, 1)
    assert by(out["dispatch"], "mw") == {"base": pytest.approx([60]), "peak": pytest.approx([70])}


def test_what_was_applied_in_the_place_of_what_is_stated_is_said() -> None:
    battery = {"name": "bat", "bus": "A", "p_nom": 20, "max_hours": 1, "efficiency_store": 1, "efficiency_dispatch": 1}
    tables = case({"A": [50.0] * 2}, [BASE], storage_units=[battery])
    tables["state_operation"] = [{"asset": "bat", "mwh": 70}]
    assert any("bat held 70 MWh" in n and "20 MWh" in n for n in solve_day(tables, step_of(0, hours=2)).applied)
    assert market_dispatch.run.with_notes(tables, step_of(0, hours=2))[0]["dispatch"] == run(tables, step_of(0, hours=2))["dispatch"]
    tables = case({"A": [50.0] * 2}, [BASE], {"shortage_valeu": 500})
    tables["loads-p_set"][1]["use A"] = None
    said = " ".join(unheld(tables))
    assert "no part of the market reads shortage_valeu" in said and "no length is stated for 2 of 2 rows" in said and "no load is stated for use A in 1 of 2 rows" in said
