"""The same day in three markets: by cost, by offer at one price, and paid as offered. What was refused, and by what; the cap and the floor."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError
from backend.market.structure.stages.market_dispatch import run, solve_day
from backend.tests._market_dispatch_case import by, case, smp, step_of

THREE = [
    {"name": "base", "p_nom": 100, "marginal_cost": 10}, {"name": "mid", "p_nom": 100, "marginal_cost": 30}, {"name": "peak", "p_nom": 100, "marginal_cost": 50},
]


def offers(prices: dict[str, float], mw: float = 100, **more: Any) -> list[dict[str, Any]]:
    return [{"step": 1, "actor": "Gen", "kind": "offer", "subject": g, "quantity": mw, "unit": "MW", "price": p, **more} for g, p in prices.items()]


def near(value: float, hours: int = 2) -> Any:
    return pytest.approx([value] * hours)


def test_one_day_in_three_markets() -> None:
    """130 MW. By cost: base 100, mid 30, price 30. With offers of 40, 35 and 60: mid goes first with 100, base gives 30 and sets 40, peak is priced out.
    Paid as offered, the dispatch and the published price are the same; each sale has its own price."""
    load, decisions = {"A": [130.0] * 2}, offers({"base": 40, "mid": 35, "peak": 60})
    markets = {
        "cost": {"offer_rule": "cost"}, "auction": {"offer_rule": "offer"}, "as offered": {"offer_rule": "offer", "payment_rule": "as_offered"},
    }
    out = {name: run({**case(load, THREE, rules), "decisions": decisions}, step_of(0, hours=2)) for name, rules in markets.items()}
    sold = {name: by(o["dispatch"], "market_mw") for name, o in out.items()}
    assert sold["cost"] == {"base": near(100), "mid": near(30), "peak": near(0)} and smp(out["cost"]) == [30, 30]
    assert sold["auction"] == {"base": near(30), "mid": near(100), "peak": near(0)} and smp(out["auction"]) == [40, 40]
    assert out["as offered"] == out["auction"]
    assert by(out["cost"]["dispatch"], "offer_price") == {"base": near(10), "mid": near(30), "peak": near(50)}
    rows = out["as offered"]["dispatch"]
    assert by(rows, "offer_price") == {"base": near(40), "mid": near(35), "peak": near(60)}
    assert by(rows, "cost") == {"base": near(10), "mid": near(30), "peak": near(50)}
    assert by(rows, "offer_mw") == {"base": near(100), "mid": near(100), "peak": near(100)}
    # 30 MW x 40 + 100 MW x 35 in each hour, against 130 MW x 40 at one price
    assert sum(r["market_mw"] * r["offer_price"] for r in rows) == pytest.approx(2 * 4700)
    assert by(rows, "refused_price_mw") == {"base": near(70), "mid": near(0), "peak": near(100)}
    assert all(r["refused_grid_mw"] == 0 for r in rows)


def test_paid_as_offered_needs_offers() -> None:
    with pytest.raises(ExchangeError, match=r"RAGNAROK_SimMarket, row 2 \(payment_rule\).*as_offered needs offer_rule = offer"):
        run(case({"A": [10.0]}, THREE, {"payment_rule": "as_offered"}), step_of(0, hours=1))


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_refused_by_the_grid_or_by_the_price(rule) -> None:
    """A uses 100 and B 160 MW over a wire of 100 MW. north offers 300 MW at 40, south 200 at 80, far 100 at 100. north sells 260 without the grid and
    200 with it: the wire refuses 60 of its 300 MW under one price. By zone all its 100 left MW were wanted in B at 80. far is too dear for both."""
    units = [
        {"name": "north", "bus": "A", "p_nom": 300, "marginal_cost": 40}, {"name": "south", "bus": "B", "p_nom": 200, "marginal_cost": 80},
        {"name": "far", "bus": "B", "p_nom": 100, "marginal_cost": 100},
    ]
    wire = [{"name": "ab", "bus0": "A", "bus1": "B", "s_nom": 100, "x": 0.1}]
    out = run(case({"A": [100.0] * 2, "B": [160.0] * 2}, units, {"price_rule": rule}, lines=wire), step_of(0, hours=2))
    grid, price = by(out["dispatch"], "refused_grid_mw"), by(out["dispatch"], "refused_price_mw")
    if rule == "uniform":
        assert grid == {"north": near(60), "south": near(0), "far": near(0)}
        assert price == {"north": near(40), "south": near(200), "far": near(100)}
    else:
        assert grid == {"north": near(100), "south": near(0), "far": near(0)}
        assert price == {"north": near(0), "south": near(140), "far": near(100)}


def test_what_a_must_run_rule_pushes_out_is_not_the_grid() -> None:
    """south must give 50 MW, so north gives 50 less over a wire that is not full."""
    units = [{"name": "north", "bus": "A", "p_nom": 300, "marginal_cost": 40}, {"name": "south", "bus": "B", "p_nom": 200, "marginal_cost": 80}]
    wire = [{"name": "ab", "bus0": "A", "bus1": "B", "s_nom": 500, "x": 0.1}]
    rule = [{"rule": "voltage", "reason": "voltage", "owner": "K", "units": "bus=B", "kind": "min_mw", "value": 50}]
    out = run(case({"A": [100.0] * 2, "B": [100.0] * 2}, units, lines=wire, RAGNAROK_SimMustRun=rule), step_of(0, hours=2))
    assert by(out["dispatch"], "mw")["north"] == near(150) and by(out["dispatch"], "refused_grid_mw")["north"] == near(0)


def test_cap_and_floor_stop_with_the_row_and_cut_nothing() -> None:
    def day(prices: dict[str, float], **rules: Any) -> list[float]:
        return smp(run({**case({"A": [130.0] * 2}, THREE, {"offer_rule": "offer", **rules}), "decisions": offers(prices)}, step_of(0, hours=2)))

    assert day({"base": 10, "mid": 30, "peak": 50}, price_cap=50, price_floor=10) == [30, 30]
    with pytest.raises(ExchangeError, match=r"decisions, row 2.*price 46 is above price_cap 45; the unit's own cost is 30"):
        day({"base": 10, "mid": 46, "peak": 45}, price_cap=45)
    with pytest.raises(ExchangeError, match=r"decisions, row 1.*price -5 is below price_floor 0"):
        day({"base": -5, "mid": 30, "peak": 45}, price_floor=0)
    # peak costs 50, more than the cap of 45: the market rule says whether it may offer that
    at_cost = {"base": 10, "mid": 30, "peak": 50}
    with pytest.raises(ExchangeError, match=r"decisions, row 3.*price 50 is above price_cap 45.*own cost of 50.*State offer_above_cap"):
        day(at_cost, price_cap=45)
    with pytest.raises(ExchangeError, match=r"decisions, row 3.*price 50 is above price_cap 45"):
        day(at_cost, price_cap=45, offer_above_cap="refuse")
    assert day(at_cost, price_cap=45, offer_above_cap="at_cost") == [30, 30]
    with pytest.raises(ExchangeError, match=r"decisions, row 3.*up to its own cost, which is 50"):
        day({**at_cost, "peak": 51}, price_cap=45, offer_above_cap="at_cost")
    with pytest.raises(ExchangeError, match="price_floor 50 is above price_cap 45"):
        day(at_cost, price_cap=45, price_floor=50)
    sold = [{"step": 1, "actor": "F", "kind": "sell_reduction", "subject": "use A", "quantity": 5, "unit": "MW", "price": 60}]
    with pytest.raises(ExchangeError, match=r"decisions, row 1.*price 60 is above price_cap 45"):
        run({**case({"A": [130.0]}, THREE, {"price_cap": 45}), "decisions": sold}, step_of(0, hours=1))


def test_a_start_is_paid_by_its_owner_also_under_offers() -> None:
    """The offer stands for the start in the dispatch and the price; the 700 it costs is still reported."""
    unit = {"name": "slow", "p_nom": 100, "marginal_cost": 20, "committable": True, "p_min_pu": 0.1, "start_up_cost": 700, "down_time_before": 5, "up_time_before": 0}
    tables = {**case({"A": [60.0] * 2}, [unit], {"offer_rule": "offer"}), "decisions": offers({"slow": 33})}
    day = solve_day(tables, step_of(0, hours=2))
    assert smp(day.tables) == [33, 33]
    assert by(day.tables["dispatch"], "commitment_cost")["slow"] == pytest.approx([700, 0])
    assert day.costs["actual"]["commitment"] == 700 and day.costs["actual"]["energy"] == 2 * 60 * 20


def test_one_demand_that_sells_at_two_places_has_the_mean_price_of_what_it_sold() -> None:
    """10 MW at 20 in A and 30 MW at 40 in B are both sold against a plant of 50: 40 MW at 35."""
    tables = case({"A": [100.0], "B": [100.0]}, [{**THREE[2], "p_nom": 300}], lines=[{"name": "ab", "bus0": "A", "bus1": "B", "s_nom": 500, "x": 0.1}])
    tables["RAGNAROK_SimSites"] = [{"site": s, "actor": "X", "bus": b} for s, b in (("pa", "A"), ("pb", "B"))]
    tables["RAGNAROK_SimDemands"] = [{"demand": "job", "site": "pa", "use": "x", "annual_mwh": 0, "shape": "flat"}]
    tables["RAGNAROK_SimShapes"] = [{"snapshot": tables["snapshots"][0]["snapshot"], "flat": 1}]
    base = {"step": 1, "actor": "X", "subject": "job", "unit": "MW"}
    tables["decisions"] = [
        *({**base, "kind": "demand", "place": p, "quantity": 50} for p in ("pa", "pb")),
        {**base, "kind": "sell_reduction", "place": "pa", "quantity": 10, "price": 20}, {**base, "kind": "sell_reduction", "place": "pb", "quantity": 30, "price": 40},
    ]
    row = next(r for r in run(tables, step_of(0, hours=1))["dispatch"] if r["asset"] == "job")
    assert (row["market_mw"], row["offer_price"], row["offer_mw"]) == (pytest.approx(40), pytest.approx(35), pytest.approx(40))
