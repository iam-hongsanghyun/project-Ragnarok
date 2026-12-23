"""A carbon price with a floor, paid shares and free allowances: cases by hand, from the price of a tonne to the ledger of three years."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.market import market_ledger
from backend.app.market.exchange import ExchangeError, Row, Tables, check
from backend.app.market.exchange.carbon import Carbon, Terms
from backend.app.market.exchange.policy_reach import Subject
from backend.app.market.market_clock import seen
from backend.app.market.market_dispatch import run as dispatch
from backend.app.market.market_ledger.allowances import carbon_income
from backend.tests._market_dispatch_case import by, case, smp, step_of

COAL = Subject("coal", "", "Gen", "generator", "coal", "A")


def rows(*parts: tuple[Any, ...]) -> list[Row]:
    """``(instrument, value, unit)`` or ``(instrument, value, unit, {more columns})``."""
    return [{"policy": "P", "instrument": p[0], "applies_to": "all", "value": p[1], "unit": p[2]} | (p[3] if len(p) > 3 else {}) for p in parts]


PRICE, TO = ("carbon_price", 20, "currency/t"), ("carbon_receiver", "State", "actor")


def terms(*parts: tuple[Any, ...], market: list[Row] | None = None, year: int = 2030) -> Terms:
    tables = {"RAGNAROK_SimPolicies": rows(*parts), "RAGNAROK_SimMarket": market or [],
              "RAGNAROK_SimActors": [{"actor": a, "type": "x"} for a in ("State", "Fund", "Gen")]}
    return Carbon(tables, "P").terms(COAL, year)


# ── the price of a tonne ───────────────────────────────────────────────────────
@pytest.mark.parametrize(("floor", "to", "price", "top_up"), [
    (15, None, 20, 0), (30, None, 30, 0), (15, "Fund", 20, 0), (30, "Fund", 20, 10)])
def test_the_higher_of_price_and_floor_is_paid(floor: float, to: str | None, price: float, top_up: float) -> None:
    t = terms(PRICE, TO, ("carbon_floor", floor, "currency/t"), *([("carbon_floor_receiver", to, "actor")] if to else []))
    assert (t.price, t.top_up, t.paid) == (price, top_up, max(20, floor))
    assert t.cost(100, 80) == max(20, floor) * 80


@pytest.mark.parametrize(("share", "cost", "full", "paid", "half"), [(0, 0, 18, 0, 9), (0.5, 800, 18, 9, 13.5), (1, 1600, 18, 18, 18)])
def test_the_share_that_is_paid_and_what_the_offer_holds(share: float, cost: float, full: float, paid: float, half: float) -> None:
    """80 t at 20; a MWh emits 0.9 t, so its full price is 18."""
    for rule, want in ((("full",), full), (("paid",), paid), (("share", 0.5), half)):
        market = [{"name": n, "value": v} for n, v in zip(("carbon_in_offer", "carbon_offer_share"), rule)]
        t = terms(PRICE, TO, ("carbon_paid_share", share, "0-1"), market=market)
        assert t.cost(100, 80) == pytest.approx(cost) and t.offered(0.9) == pytest.approx(want)


def test_a_benchmark_lowers_the_margin_and_a_yearly_amount_does_not() -> None:
    per_mwh, fixed = terms(PRICE, TO, ("carbon_free_benchmark", 0.4, "t/MWh")), terms(PRICE, TO, ("carbon_free_amount", 40, "t/year"))
    assert per_mwh.cost(100, 90) == fixed.cost(100, 90) == 20 * (90 - 40)  # the same money for 100 MWh
    assert per_mwh.offered(0.9) == pytest.approx(20 * 0.5) and fixed.offered(0.9) == pytest.approx(18)
    assert per_mwh.cost(101, 90.9) - per_mwh.cost(100, 90) == pytest.approx(per_mwh.offered(0.9))  # one MWh more
    assert fixed.cost(101, 90.9) - fixed.cost(100, 90) == pytest.approx(fixed.offered(0.9))
    half = terms(PRICE, TO, ("carbon_free_benchmark", 0.4, "t/MWh"), ("carbon_paid_share", 0.25, "0-1"))
    assert half.cost(100, 90) == pytest.approx(20 * (90 - 30))
    assert terms(PRICE, TO, ("carbon_free_amount", 2, "t/MW/year")).cost(100, 90, mw=10) == 20 * (90 - 20)


@pytest.mark.parametrize(("buyer", "cost", "margin"), [(None, 0, 0), ("Fund", -20 * 30, -20 * 0.3)])
def test_what_is_left_is_sold_only_where_someone_buys(buyer: str | None, cost: float, margin: float) -> None:
    """100 MWh with 0.5 t/MWh free and 0.2 t/MWh emitted leave 30 t. The charge on top up to the floor is no part of what an allowance sells for."""
    t = terms(PRICE, TO, ("carbon_floor", 30, "currency/t"), ("carbon_floor_receiver", "Fund", "actor"), ("carbon_free_benchmark", 0.5, "t/MWh"),
              *([("carbon_surplus_buyer", buyer, "actor")] if buyer else []))
    assert t.cost(100, 20) == pytest.approx(cost) and t.offered(0.2) == pytest.approx(margin)


@pytest.mark.parametrize(("parts", "said"), [
    ([PRICE, ("carbon_paid_share", 0.5, "0-1")], "no row of carbon_receiver holds for coal in 2030"),
    ([("carbon_floor", 30, "currency/t"), TO], "row 1: carbon_floor holds for coal in 2030, and no row of carbon_price does"),
    ([PRICE, ("carbon_receiver", "Nobody", "actor")], "row 2: carbon_receiver 'Nobody' is not in RAGNAROK_SimActors"),
    ([PRICE, TO, ("carbon_paid_share", 1.2, "0-1")], "row 3: carbon_paid_share: 1.2 must be 0 or more and 1 or less")])
def test_what_is_missing_is_named(parts: list[tuple[Any, ...]], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        terms(*parts)


def test_the_offer_needs_the_rule_of_the_market_only_for_a_free_share() -> None:
    with pytest.raises(ExchangeError, match="no row named carbon_in_offer"):
        terms(PRICE, TO, ("carbon_paid_share", 0.5, "0-1")).offered(0.9)
    with pytest.raises(ExchangeError, match="no row named carbon_offer_share"):
        terms(PRICE, TO, ("carbon_paid_share", 0.5, "0-1"), market=[{"name": "carbon_in_offer", "value": "share"}])


# ── a day of the market, its ledger, and the end of the year ───────────────────
def world(*parts: tuple[Any, ...], load: float = 100.0, **market: Any) -> Tables:
    """Coal at 10 with 0.9 t/MWh, gas at 22 with 0.4 t/MWh, each 100 MW, and a load that one of them can serve; two hours, uniform price."""
    tables = case({"A": [load] * 2}, [{"name": "coal", "p_nom": 100, "marginal_cost": 10, "carrier": "coal"}, {"name": "gas", "p_nom": 100, "marginal_cost": 22, "carrier": "gas"}])
    tables["carriers"] = [{"name": "coal", "co2_emissions": 0.9}, {"name": "gas", "co2_emissions": 0.4}]
    tables["RAGNAROK_SimPolicies"] = rows(*parts)
    owners = {a["actor"] for a in tables["state_assets"]}
    tables["RAGNAROK_SimActors"] = [{"actor": a, "type": "generator" if a in owners else "state"} for a in sorted({*owners, "State", "Fund", "Pool"})]
    names = {r["name"] for r in tables["RAGNAROK_SimMarket"]}
    tables["RAGNAROK_SimMarket"] += [{"name": k, "value": v} for k, v in ({"buyer": "Pool", "constrained_on": "cost", "constrained_off": "none"} | market).items() if k not in names]
    tables["state_accounts"] = []
    return tables


def play(tables: Tables, **more: Any) -> tuple[Tables, Tables]:
    step = step_of(0, hours=2, policy="P", **more)
    out = dispatch(tables, step)
    money = market_ledger.run({**tables, **out, "demand": []}, step)
    for name, found in {**out, **money}.items():
        check(name, found)
    return out, money


def close(tables: Tables, money: Tables, year: int = 2030) -> Tables:
    states = {k: v for k, v in money.items() if k.startswith("state_")}
    return market_ledger.run({**tables, **states}, {"step": 9, "stage": "LT", "start": f"{year}-01-01", "end": f"{year}-12-31", "run": "t", "policy": "P", "seed": 1})


def sums(ledger: list[Row]) -> dict[tuple[str, str], float]:
    out: dict[tuple[str, str], float] = {}
    for r in ledger:
        out[r["subject"], r["reason"]] = out.get((r["subject"], r["reason"]), 0.0) + r["amount"]
    return out


def net(ledger: list[Row]) -> dict[str, float]:
    out: dict[str, float] = {}
    for r in ledger:
        out[r["receiver"]], out[r["payer"]] = out.get(r["receiver"], 0.0) + r["amount"], out.get(r["payer"], 0.0) - r["amount"]
    return out


@pytest.mark.parametrize(("parts", "coal", "gas"), [
    ([PRICE], 28, 30), ([PRICE, TO, ("carbon_floor", 30, "currency/t")], 37, 34),
    ([PRICE, TO, ("carbon_floor", 30, "currency/t"), ("carbon_free_amount", 50, "t/year")], 37, 34),
    ([PRICE, TO, ("carbon_floor", 30, "currency/t"), ("carbon_free_benchmark", 0.4, "t/MWh")], 25, 22),
    ([PRICE, TO, ("carbon_floor", 30, "currency/t"), ("carbon_free_benchmark", 0.6, "t/MWh", {"applies_to": "coal"})], 19, 34)])
def test_the_merit_order(parts: list[tuple[Any, ...]], coal: float, gas: float) -> None:
    """The floor turns the order round. A yearly amount changes nothing in it; a benchmark for coal alone turns it back."""
    out, _ = play(world(*parts))
    cost = by(out["dispatch"], "cost")
    assert cost["coal"] == pytest.approx([coal] * 2) and cost["gas"] == pytest.approx([gas] * 2)
    first = "coal" if coal < gas else "gas"
    assert by(out["dispatch"], "mw")[first] == pytest.approx([100] * 2) and smp(out) == pytest.approx([min(coal, gas)] * 2)


def test_carbon_is_booked_once_beside_the_fuel() -> None:
    """Coal runs 200 MWh and emits 180 t: 40 % are bought at 20 and 10 on top. Everything else stays with the fuel."""
    parts = [PRICE, TO, ("carbon_floor", 30, "currency/t"), ("carbon_floor_receiver", "Fund", "actor"), ("carbon_paid_share", 0.4, "0-1")]
    out, money = play(world(*parts, carbon_in_offer="paid"))
    found = sums(money["ledger"])
    assert found["coal", "fuel"] == pytest.approx(200 * 10)
    assert found["coal", "carbon"] == pytest.approx(0.4 * 180 * 20) and found["coal", "carbon_floor"] == pytest.approx(0.4 * 180 * 10)
    assert {r["receiver"] for r in money["ledger"] if r["reason"] == "carbon"} == {"State"}
    assert sum(net(money["ledger"]).values()) == pytest.approx(0)
    assert carbon_income(money["ledger"]) == {("State", 2030): {"received": pytest.approx(1440), "returned": 0, "bought": 0, "net": pytest.approx(1440)},
                                              ("Fund", 2030): {"received": pytest.approx(720), "returned": 0, "bought": 0, "net": pytest.approx(720)}}
    # the full price in the offer moves the price of the market, not what is paid
    _, dear = play(world(*parts, carbon_in_offer="full", load=99))
    assert sums(dear["ledger"])["gas", "carbon"] == pytest.approx(0.4 * 0.4 * 198 * 20)


def test_the_old_price_alone_stays_in_the_fuel_cost() -> None:
    out, money = play(world(PRICE))
    assert "state_carbon" not in money and all("carbon_cost" not in r and "co2" not in r for r in out["dispatch"])
    assert {r["reason"] for r in money["ledger"]} <= {"energy", "fuel"}
    assert sums(money["ledger"])["coal", "fuel"] == pytest.approx(200 * 28)


def test_a_yearly_amount_is_settled_at_the_end_for_the_simulated_time() -> None:
    """The two hours stand for the whole year, so all of the amount counts: 180 * 4380 t are emitted, 700,000 t of them are free."""
    tables = world(PRICE, TO, ("carbon_free_amount", 700_000, "t/year", {"applies_to": "coal"}))
    _, money = play(tables, weight=4380.0)
    emitted = 180 * 4380
    assert sums(money["ledger"])["coal", "carbon"] == pytest.approx(emitted * 20)
    state = next(r for r in money["state_carbon"] if r["asset"] == "coal")
    assert (state["emissions_t"], state["bought_t"], state["hours"]) == pytest.approx((emitted, emitted, 8760))
    end = close(tables, money)
    assert sums(end["ledger"]) == {("coal", "carbon_returned"): pytest.approx(700_000 * 20)} and end["state_carbon"] == []
    assert carbon_income(money["ledger"] + end["ledger"])["State", 2030]["net"] == pytest.approx((emitted - 700_000) * 20)


@pytest.mark.parametrize("buyer", [None, "Fund"])
def test_a_surplus_is_sold_at_the_end_or_lapses(buyer: str | None) -> None:
    tables = world(PRICE, TO, ("carbon_free_benchmark", 1.0, "t/MWh"), *([("carbon_surplus_buyer", buyer, "actor")] if buyer else []))
    out, money = play(tables)
    assert by(out["dispatch"], "cost")["coal"] == pytest.approx([10 - (2 if buyer else 0)] * 2)  # 0.1 t left per MWh
    end = close(tables, money)
    assert sums(end["ledger"]) == ({("coal", "carbon_surplus"): pytest.approx(20 * 20)} if buyer else {})


def test_a_share_that_grows_over_three_years_leaves_nothing_over() -> None:
    """100 MW of coal for two hours: 180 t a day, and 0, 50 and 100 % of them bought at 20, 30 and 40."""
    parts = [("carbon_price", p, "currency/t", {"from_year": y, "to_year": y}) for y, p in ((2030, 20), (2031, 30), (2032, 40))]
    parts += [("carbon_paid_share", s, "0-1", {"from_year": y, "to_year": y}) for y, s in ((2030, 0), (2031, 0.5), (2032, 1))]
    tables, ledger = world(*parts, TO, carbon_in_offer="paid"), []
    for year in (2030, 2031, 2032):
        now = {**tables, "snapshots": [{**r, "snapshot": f"{year}{str(r['snapshot'])[4:]}"} for r in tables["snapshots"]]}
        for k in [k for k in tables if k.startswith("loads-")]:
            now[k] = [{**r, "snapshot": f"{year}{str(r['snapshot'])[4:]}"} for r in tables[k]]
        step = {**step_of(0, hours=2, policy="P"), "start": f"{year}-01-01 00:00", "end": f"{year}-01-01 23:00"}
        out = dispatch(now, step)
        money = market_ledger.run({**now, **out, "demand": []}, step)
        ledger += money["ledger"] + close(now, money, year)["ledger"]
    income = carbon_income(ledger)
    burnt = {y: sum(r["amount"] for r in ledger if r["reason"] == "carbon" and str(r["time"])[:4] == str(y)) for y in (2030, 2031, 2032)}
    assert burnt == pytest.approx({2030: 0, 2031: 180 * 0.5 * 30, 2032: 80 * 40})  # in 2032 gas is cheaper: 0.4 t/MWh
    assert income["State", 2031]["net"] == pytest.approx(2700) and income["State", 2032]["net"] == pytest.approx(3200)
    assert sum(net(ledger).values()) == pytest.approx(0)


def test_a_plant_that_burns_a_fuel_pays_for_it_and_no_benchmark_reaches_a_fuel() -> None:
    tables = world(PRICE, TO, ("carbon_paid_share", 0.5, "0-1"), carbon_in_offer="paid")
    tables["generators"] = [{"name": "gas supply", "bus": "G", "carrier": "gas", "p_nom": 1000, "marginal_cost": 5}]
    tables["buses"].append({"name": "G", "carrier": "gas"})
    tables["links"] = [{"name": "ccgt", "bus0": "G", "bus1": "A", "carrier": "CCGT", "p_nom": 250, "efficiency": 0.5, "marginal_cost": 1}]
    tables["state_assets"] = [{"asset": "ccgt", "component": "links", "actor": "State", "status": "running", "mw": 250}]
    out, money = play(tables)
    found = sums(money["ledger"])  # 400 MWh of gas emit 160 t
    assert found["ccgt", "fuel"] == pytest.approx(400 * 6) and found["ccgt", "carbon"] == pytest.approx(160 * 0.5 * 20)
    assert by(out["dispatch"], "co2")["ccgt"] == pytest.approx([0.8] * 2)
    tables["RAGNAROK_SimPolicies"] += rows(("carbon_free_benchmark", 0.3, "t/MWh"))
    with pytest.raises(ExchangeError, match="carbon_free_benchmark or carbon_free_amount holds for gas supply, which only supplies fuel"):
        play(tables)


def test_what_a_plant_paid_is_in_the_margin_its_owner_sees() -> None:
    """The end of the year gives 100 t back; the margin a plant is judged by when it may retire holds that."""
    tables = world(PRICE, TO, ("carbon_free_amount", 438_000, "t/year", {"applies_to": "coal"}))
    out, money = play(tables)
    past = seen.record_day(seen.empty_past(), {**tables, **out, **money, "decisions": []}, step_of(0, hours=2, policy="P", weight=1.0), 2030)
    assert past["months"]["2030-01"]["assets"]["coal"]["cost"] == pytest.approx(200 * 28)
    end = close(tables, money)  # two of 8,760 hours
    after = seen.record_year(past, end["ledger"], 2030)
    assert after["months"]["2030-01"]["assets"]["coal"]["cost"] == pytest.approx(200 * 28 - 100 * 20)
    assert past["months"]["2030-01"]["assets"]["coal"]["cost"] == pytest.approx(200 * 28)
