"""One day of the market against answers made by hand."""

from __future__ import annotations

import json

import pytest

from backend.app.exchange import ExchangeError, Row, run_part
from backend.market.structure.stages.market_dispatch import run, solve_day
from backend.paths import REPO_ROOT
from backend.tests._market_dispatch_case import by, case, smp, step_of, with_words

EXAMPLE = json.loads((REPO_ROOT / "docs/market-exchange/two_regions.json").read_text(encoding="utf-8"))


def example(rule: str) -> dict:
    sheets = {k: [dict(r) for r in v] for k, v in EXAMPLE["sheets"].items()}
    next(r for r in sheets["RAGNAROK_SimMarket"] if r["name"] == "price_rule")["value"] = rule
    return with_words({**sheets, "state_assets": EXAMPLE["state"]["state_assets"]})


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_the_worked_example(rule) -> None:
    """Both days under both rules; under zonal prices the training job moves to N on the second day."""
    tables, answer, state = example(rule), EXAMPLE["answers"][rule], None
    for day in (0, 1):
        step = step_of(day, hours=24, step=12)
        decisions = []
        if answer["training_site"][f"day{day + 1}"] == "dc_n":
            decisions = [{"step": step["step"], "actor": "Compute", "kind": "demand", "subject": "training", "place": "dc_n", "quantity": 40, "unit": "MW"}]
        out = run_part("market_dispatch", run, {**tables, "decisions": decisions, **({"state_operation": state} if state else {})}, step)
        state = out["state_operation"]
        mw, market = by(out["dispatch"], "mw"), by(out["dispatch"], "market_mw")
        for at, block in enumerate(("night", "day")):
            for unit, value in answer["mw"][f"day{day + 1}"][block].items():
                assert mw[unit][at] == pytest.approx(value, abs=1e-6)
            for unit, value in answer.get("market_mw", {}).get(f"day{day + 1}", {}).get(block, {}).items():
                assert market[unit][at] == pytest.approx(value, abs=1e-6)
            for bus, value in answer["price"][f"day{day + 1}"][block].items():
                rows = [r for r in out["prices"] if r["snapshot"] == tables["snapshots"][2 * day + at]["snapshot"] and r.get("place") in (None, bus)]
                assert [r["value"] for r in rows] == pytest.approx([value])
        assert out["shortage"] == []


FLAT = [{"name": "base", "p_nom": 100, "marginal_cost": 10}, {"name": "peak", "p_nom": 100, "marginal_cost": 50}]
BATTERY = {"name": "bat", "bus": "A", "p_nom": 20, "max_hours": 4, "efficiency_store": 1, "efficiency_dispatch": 1, "state_of_charge_initial": 0}


def half(k: int) -> Row:
    """The first or the second half of a day of 24 hours: what one step leaves is where the next one starts."""
    return step_of(0, start=f"2030-01-01 {12 * k:02d}:00", hours=12)


def test_storage_keeps_energy_over_the_end_of_a_step_when_it_sees_the_next() -> None:
    """40 MWh are worth 50 in the next step and 10 in this one. Without a look-ahead nothing is stored; with 4 h the battery fills now and empties then."""
    load = {"A": [60.0] * 12 + [120.0] * 2 + [60.0] * 10}
    blind = case(load, FLAT, storage_units=[BATTERY])
    out = run(blind, half(0))
    assert next(r for r in out["state_operation"] if r["asset"] == "bat")["mwh"] == 0
    tables = case(load, FLAT, {"lookahead_hours": 4}, storage_units=[BATTERY])
    first = run(tables, half(0))
    assert next(r for r in first["state_operation"] if r["asset"] == "bat")["mwh"] == pytest.approx(40)
    second = run({**tables, "state_operation": first["state_operation"]}, half(1))
    assert by(second["dispatch"], "mw")["bat"][:2] == pytest.approx([20, 20])
    assert by(second["dispatch"], "mw")["peak"][:2] == pytest.approx([0, 0])
    assert smp(second)[:3] == [10, 10, 10]


SLOW = {"name": "slow", "p_nom": 100, "marginal_cost": 20, "committable": True, "p_min_pu": 0.5, "start_up_cost": 5000, "min_down_time": 4, "up_time_before": 5}


def test_a_unit_stays_on_over_night_when_a_new_start_costs_more() -> None:
    """Six night hours at the minimum load of 50 MW cost 6 x 50 x (20 - 10) = 3,000 more than the cheap unit. A start costs 5,000, so the unit stays on."""
    load = {"A": [150.0] * 9 + [80.0] * 6 + [150.0] * 9}
    units = [{"name": "cheap", "p_nom": 90, "marginal_cost": 10}, SLOW]
    tables = case(load, units, {"lookahead_hours": 12, "commitment_in_price": "none"})
    first = run(tables, half(0))
    assert by(first["dispatch"], "mw")["slow"] == pytest.approx([60] * 9 + [50] * 3)
    kept = next(r for r in first["state_operation"] if r["asset"] == "slow")
    assert (kept["on"], kept["hours"], kept["mw"]) == (1, 12 + 5, 50)
    # held up by its minimum load, it does not set the price
    assert smp(first) == [20] * 9 + [10] * 3
    second = run({**tables, "state_operation": first["state_operation"]}, half(1))
    assert by(second["dispatch"], "mw")["slow"][:4] == pytest.approx([50, 50, 50, 60])
    assert sum(by(second["dispatch"], "commitment_cost")["slow"]) == 0
    # with a cheaper start it goes off, and what it cost to come back is in the second half
    cheap = case(load, [units[0], {**SLOW, "start_up_cost": 1000}], {"lookahead_hours": 12, "commitment_in_price": "none"})
    off = run(cheap, half(0))
    assert by(off["dispatch"], "mw")["slow"][9:] == pytest.approx([0] * 3)
    held = next(r for r in off["state_operation"] if r["asset"] == "slow")
    assert (held["on"], held["hours"]) == (0, 3)
    back = run({**cheap, "state_operation": off["state_operation"]}, half(1))
    assert by(back["dispatch"], "commitment_cost")["slow"] == pytest.approx([0] * 3 + [1000] + [0] * 8)


TWO = {"A": [60.0] * 4, "B": [80.0] * 4}
WIRE = [{"name": "ab", "bus0": "A", "bus1": "B", "s_nom": 1000, "x": 0.1}]
FLEET = [
    {"name": "coal", "bus": "A", "p_nom": 200, "marginal_cost": 40},
    {"name": "gas1", "bus": "B", "p_nom": 100, "marginal_cost": 80, "committable": True, "p_min_pu": 0.3},
    {"name": "gas2", "bus": "B", "p_nom": 100, "marginal_cost": 90, "committable": True, "p_min_pu": 0.3},
]
VOLTAGE = {"rule": "voltage", "reason": "voltage", "owner": "Kepco", "units": "bus=B", "kind": "min_units", "value": 1}


def test_a_must_run_rule_changes_the_actual_day_only_and_has_its_cost() -> None:
    """One unit on in B: gas1 gives its minimum 30 MW instead of coal, 4 h x 30 MW x (80 - 40) = 4,800. The price does not move."""
    tables = case(TWO, FLEET, lines=WIRE, RAGNAROK_SimMustRun=[VOLTAGE])
    day = solve_day(tables, step_of(0, hours=4), compare_rules=True)
    mw, market, rule = (by(day.tables["dispatch"], c) for c in ("mw", "market_mw", "rule"))
    assert market["coal"] == pytest.approx([140] * 4) and mw["coal"] == pytest.approx([110] * 4)
    assert mw["gas1"] == pytest.approx([30] * 4) and mw["gas2"] == pytest.approx([0] * 4)
    assert rule == {"coal": [None] * 4, "gas1": ["voltage"] * 4, "gas2": [None] * 4}
    assert smp(day.tables) == [40] * 4
    assert day.rule_cost == pytest.approx(4800)
    assert day.costs["actual"]["total"] - day.costs["market"]["total"] == pytest.approx(4800)


def test_rules_by_time_and_kind_and_what_missing_one_costs() -> None:
    rules = [
        {**VOLTAGE, "hours": "1-2", "kind": "min_mw", "value": 50, "units": "gas"},
        {**VOLTAGE, "rule": "season", "units": "bus=A", "kind": "max_share", "value": 0.25, "months": "12,1-3", "hours": "3"},
        {**VOLTAGE, "rule": "summer", "units": "bus=A", "kind": "max_mw", "value": 0, "months": "6-8"},
        {**VOLTAGE, "rule": "too much", "units": "bus=B", "kind": "min_units", "value": 3, "miss_cost": 10, "hours": "0"},
    ]
    tables = case(TWO, FLEET, lines=WIRE, RAGNAROK_SimMustRun=rules)
    for g in tables["generators"]:
        g["carrier"] = "coal" if g["name"] == "coal" else "gas"
    out = run(tables, step_of(0, hours=4))
    mw = by(out["dispatch"], "mw")
    # hour 0: three units are never there and starting any is dearer than 10 per unit; 1-2: 50 MW of gas; 3: coal at 25 % of 200 MW
    assert mw["coal"] == pytest.approx([140, 90, 90, 50])
    assert mw["gas1"] == pytest.approx([0, 50, 50, 90])
    assert by(out["dispatch"], "rule")["coal"] == [None, None, None, "season"]
    assert out["shortage"] == [{"what": "rule", "name": "too much", "snapshot": "2030-01-01 00:00", "market": 0, "actual": 3, "unit": "units", "value": 10}]
    hard = case(TWO, FLEET, lines=WIRE, RAGNAROK_SimMustRun=[{**VOLTAGE, "value": 3}])
    with pytest.raises(ExchangeError, match=r"actual schedule has no solution.*voltage.*miss_cost"):
        run(hard, step_of(0, hours=4))


def offers(prices: dict[str, float], mw: dict[str, float] | None = None, **more) -> list[dict]:
    return [
        {"step": 1, "actor": "Gen", "kind": "offer", "subject": g, "quantity": (mw or {}).get(g, 100), "unit": "MW", "price": p, **more} for g, p in prices.items()
    ]


def test_an_offer_above_cost_sets_the_price_and_the_order() -> None:
    """base asks 60, above the 50 of peak: peak goes first, base fills the rest and sets 60. The evaluated costs stay 10 and 50."""
    tables = {**case({"A": [130.0] * 3}, FLAT, {"offer_rule": "offer"}), "decisions": offers({"base": 60, "peak": 50})}
    out = run(tables, step_of(0, hours=3))
    assert by(out["dispatch"], "mw") == {"base": pytest.approx([30] * 3), "peak": pytest.approx([100] * 3)}
    assert smp(out) == [60] * 3
    assert by(out["dispatch"], "cost") == {"base": [10] * 3, "peak": [50] * 3}
    # an offered quantity binds under both rules
    held = {**case({"A": [90.0] * 3}, FLAT), "decisions": offers({"base": 0}, {"base": 40})}
    out = run(held, step_of(0, hours=3))
    assert by(out["dispatch"], "mw")["base"] == pytest.approx([40] * 3) and by(out["dispatch"], "available_mw")["base"] == [40] * 3
    assert smp(out) == [50] * 3
    with pytest.raises(ExchangeError, match="peak has no offer with a price for 2030-01-01 00:00"):
        run({**tables, "decisions": offers({"base": 60})}, step_of(0, hours=3))


def test_a_shortage_has_the_stated_value_and_a_row() -> None:
    """250 MW of load and 200 MW of supply: 50 MW are lost at the stated value. Without one the day stops and says what to state."""
    load = {"A": [100.0, 250.0]}
    out = run(case(load, FLAT, {"shortage_value": 9000}), step_of(0, hours=2))
    assert out["shortage"] == [{"what": "load", "name": "A", "snapshot": "2030-01-01 01:00", "market": 50, "actual": 50, "unit": "MW", "value": 9000}]
    assert smp(out) == [10, 9000] and [r["set_by"] for r in out["prices"]] == ["base", "shortage"]
    assert smp(run(case(load, FLAT, {"shortage_value": 9000, "shortage_sets_price": "no"}), step_of(0, hours=2))) == [10, 50]
    with pytest.raises(ExchangeError, match="state shortage_value"):
        run(case(load, FLAT), step_of(0, hours=2))


def test_a_shortage_that_only_the_grid_causes() -> None:
    """B has no plant and a wire of 50 MW for 80 MW: the market sees no shortage, the actual day loses 30 MW in B."""
    tables = case(TWO, FLEET[:1], {"shortage_value": 5000}, lines=[{**WIRE[0], "s_nom": 50}])
    out = run(tables, step_of(0, hours=4))
    assert [(r["name"], r["market"], r["actual"]) for r in out["shortage"]] == [("B", 0, pytest.approx(30))] * 4
    assert smp(out) == [40] * 4
    zonal = with_words({**tables, "RAGNAROK_SimMarket": [{"name": "price_rule", "value": "zonal"}, {"name": "shortage_value", "value": 5000}]})
    price = by(run(zonal, step_of(0, hours=4))["prices"], "value", "place")
    assert price == {"A": pytest.approx([40] * 4), "B": pytest.approx([5000] * 4)}


def test_a_sold_reduction_is_supply_at_its_bus_and_may_set_the_price() -> None:
    tables = case({"A": [130.0] * 2}, FLAT)
    sold = {"step": 1, "actor": "Factory", "kind": "sell_reduction", "subject": "use A", "quantity": 20, "unit": "MW", "price": 45}
    out = run({**tables, "decisions": [sold]}, step_of(0, hours=2))
    assert by(out["dispatch"], "mw") == {"base": pytest.approx([100] * 2), "peak": pytest.approx([10] * 2), "use A": pytest.approx([20] * 2)}
    out = run({**tables, "decisions": [{**sold, "quantity": 40}]}, step_of(0, hours=2))
    assert smp(out) == [45] * 2 and out["prices"][0]["set_by"] == "use A"
    with pytest.raises(ExchangeError, match=r"decisions, row 1 .*sells 131 MW.*uses 130 MW"):
        run({**tables, "decisions": [{**sold, "quantity": 131}]}, step_of(0, hours=2))


def test_equal_costs_do_not_count_as_constrained() -> None:
    """Four units of the same cost at both ends of a wire: many schedules cost the same, and no difference between the two solves may come of that."""
    units = [{"name": f"u{i}", "bus": "AB"[i % 2], "p_nom": 60, "marginal_cost": 30} for i in range(4)]
    out = run(case(TWO, units, lines=WIRE), step_of(0, hours=4))
    assert by(out["dispatch"], "mw") == by(out["dispatch"], "market_mw")
    # the wire carries 20 of the 80 MW that B may take from A: only what the wire forces is moved
    tight = run(case({"A": [10.0] * 2, "B": [120.0] * 2}, [{**u, "marginal_cost": 30 + 10 * (i % 2)} for i, u in enumerate(units)], lines=[{**WIRE[0], "s_nom": 20}]), step_of(0, hours=2))
    mw, market = by(tight["dispatch"], "mw"), by(tight["dispatch"], "market_mw")
    moved = sum(abs(mw[g][0] - market[g][0]) for g in mw)
    assert mw["u0"][0] + mw["u2"][0] == pytest.approx(30) and moved == pytest.approx(2 * (120 - 30))


def test_start_and_no_load_costs_in_the_price() -> None:
    """slow gives 60 MW for 4 h after a start of 1,200 and with 300 an hour: 20, then 20 + 300/60, then + 1,200/240."""
    unit = {**SLOW, "start_up_cost": 1200, "stand_by_cost": 300, "up_time_before": 0, "down_time_before": 9, "min_down_time": 1}
    units = [{"name": "cheap", "p_nom": 90, "marginal_cost": 10}, unit]
    for how, price in {"none": 20, "no_load": 25, "no_load_and_start": 30}.items():
        out = run(case({"A": [150.0] * 4}, units, {"commitment_in_price": how}), step_of(0, hours=4))
        assert smp(out) == pytest.approx([price] * 4)
    with pytest.raises(ExchangeError, match=r"state commitment_in_price.*slow"):
        run(case({"A": [150.0] * 4}, units), step_of(0, hours=4))


def test_who_may_set_the_price() -> None:
    tables = case({"A": [130.0] * 2}, [FLAT[0], {**FLAT[1], "carrier": "oil"}], {"price_setters": "gas, coal"})
    out = run(tables, step_of(0, hours=2))
    assert smp(out) == [10] * 2 and out["prices"][0]["set_by"] == "base"
    with pytest.raises(ExchangeError, match=r"price_setters.*wind"):
        run(case({"A": [130.0]}, FLAT, {"price_setters": "wind"}), step_of(0, hours=1))


def _site(price_rule: str = "uniform", owner: str = "Roof", **contract) -> dict:
    """Unit base at 10, the plant ``roof`` of the works at 60. The works at A uses 30 MW, B uses 40 MW over a line."""
    flat = {"annual_mwh": 30 * 8760, "shape": "flat", "use": "base"}
    tables = case(
        {"A": [0.0] * 4, "B": [40.0] * 4}, [{"name": "base", "p_nom": 100, "marginal_cost": 10}, {"name": "roof", "p_nom": 50, "marginal_cost": 60, "owner": owner}],
        {"price_rule": price_rule}, lines=WIRE, RAGNAROK_SimSites=[{"site": "works", "actor": "Factory", "bus": "A"}], RAGNAROK_SimDemands=[{"demand": "work", "site": "works", **flat}],
        RAGNAROK_SimActors=[{"actor": "Roof", "type": "entrant"}, {"actor": "Factory", "type": "company"}],
    )
    tables["RAGNAROK_SimShapes"] = [{"snapshot": r["snapshot"], "flat": 1} for r in tables["snapshots"]]
    row = {"contract": "c", "kind": "ppa", "seller": "Roof", "buyer": "Factory", "subject": "roof", "price": 70, "price_unit": "currency/MWh", "on_site": "works"}
    return {**tables, "RAGNAROK_SimContracts": [row | contract]}


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_an_on_site_plant_serves_its_site_whatever_the_price(rule) -> None:
    """The works takes its 30 MW from the roof although base is cheaper; base gives the 40 MW of B, and the price stays 10."""
    step = step_of(0, hours=4)
    out = run(_site(rule), step)
    assert by(out["dispatch"], "mw") == {"base": pytest.approx([40] * 4), "roof": pytest.approx([30] * 4)}
    assert {r["value"] for r in out["prices"]} == {10}
    # up to the size of the contract, and not at all when the grid is between them
    assert by(run(_site(rule, quantity=20, quantity_unit="MW"), step)["dispatch"], "mw")["roof"] == pytest.approx([20] * 4)
    assert by(run(_site(rule, on_site=None), step)["dispatch"], "mw")["roof"] == pytest.approx([0] * 4)


def test_an_on_site_ppa_needs_a_plant_at_the_site_without_on_off() -> None:
    step = step_of(0, hours=4)
    tables = _site()
    tables["generators"][1]["bus"] = "B"
    with pytest.raises(ExchangeError, match="roof is at B, not at the site works"):
        run(tables, step)
    tables = _site()
    tables["generators"][1]["committable"] = True
    with pytest.raises(ExchangeError, match="switched on and off"):
        run(tables, step)
