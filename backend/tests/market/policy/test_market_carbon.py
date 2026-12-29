"""A carbon price with a floor, paid shares and free allowances: cases by hand, from the price of a tonne to the ledger of three years."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables, check
from backend.market.market.companies import market_ledger
from backend.market.market.companies.market_ledger.allowances import REASONS, carbon_income
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.market.companies.project_finance import compare, describe
from backend.market.market.companies.project_finance.inputs import lacking_carbon
from backend.market.policy.carbon.carbon import Carbon, Terms
from backend.market.policy.support.market_policies.view import policies
from backend.market.policy.support.policy_reach import Subject
from backend.market.structure.stages.market_baseline.ways import decide_year
from backend.market.structure.stages.market_clock import seen
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_dispatch import run as dispatch
from backend.market.structure.stages.market_optimise.st import settle, st
from backend.tests._market_dispatch_case import by, case, smp, step_of
from backend.tests._market_example import sheets as example_sheets
from backend.tests.market.market import test_market_project_finance as finance
from backend.tests.market.structure import test_market_baseline as baseline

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


@pytest.mark.parametrize(("floor", "to", "ceiling", "price", "top_up"), [
    (None, None, 15, 15, 0), (30, None, 25, 25, 0), (30, "Fund", 25, 20, 5), (30, "Fund", 12, 12, 0), (None, None, 50, 20, 0), (None, None, -5, -5, 0)])
def test_a_ceiling_cuts_price_and_floor(floor: float | None, to: str | None, ceiling: float, price: float, top_up: float) -> None:
    """The market price is 20; p = min(max(P, F), K), and the charge on top is what is left of it above the allowance."""
    t = terms(PRICE, TO, ("carbon_ceiling", ceiling, "currency/t"), *([("carbon_floor", floor, "currency/t")] if floor else []), *([("carbon_floor_receiver", to, "actor")] if to else []))
    assert (t.price, t.top_up) == (price, top_up)
    assert t.cost(100, 80) == pytest.approx((price + top_up) * 80)


def test_what_is_left_can_have_a_price_of_its_own() -> None:
    """30 t are left of 50 t free. At 8 per tonne they bring 240, and one more MWh gives up 0.3 t of them."""
    t = terms(PRICE, TO, ("carbon_free_benchmark", 0.5, "t/MWh"), ("carbon_surplus_buyer", "Fund", "actor"), ("carbon_surplus_price", 8, "currency/t"))
    assert t.cost(100, 20) == pytest.approx(-8 * 30) and t.offered(0.2) == pytest.approx(-8 * 0.3) and t.cost(100, 60) == pytest.approx(20 * 10)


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
    _, money = play(world(*parts, carbon_in_offer="paid"))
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
    assert sums(end["ledger"]) == {("coal", "carbon"): pytest.approx(700_000 * 20)} and end["state_carbon"] == []
    back = end["ledger"][0]
    assert (back["payer"], back["quantity"]) == ("State", pytest.approx(-700_000))
    assert carbon_income(money["ledger"] + end["ledger"])["State", 2030] == pytest.approx(
        {"received": emitted * 20, "returned": 700_000 * 20, "bought": 0, "net": (emitted - 700_000) * 20})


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


# ── the finance of a project, and the optimised years ──────────────────────────
def project(*parts: tuple[Any, ...], market: list[Row] | None = None, **more: Any) -> Tables:
    """10 MWh per MW and year for three years from 2030, 300 per MW, 5 per MWh and 0.5 t/MWh; no loan, no tax, no return."""
    tables = finance.world(equity_return=0, max_debt_share=0, tax_rate=0)
    tables["RAGNAROK_SimProjects"][0] |= {"capex": 300, "connection_cost": 0, "fixed_cost": 0, "variable_cost": 5, "availability": 10 / 8760, "lead_years": 0, "life_years": 3,
                                          "carrier": "gas", "co2": 0.5} | more
    tables["RAGNAROK_SimActors"] += [{"actor": a, "type": "state"} for a in ("State", "Fund")]
    tables["RAGNAROK_SimPolicies"] = rows(*parts)
    tables["RAGNAROK_SimMarket"] += market or []
    return tables


def test_the_needed_price_holds_the_carbon_of_every_year() -> None:
    """0, 50 and 100 % of 5 t are paid at 20, 30 and 40: 0 + 75 + 200. With 300 of investment and 150 of fuel over 30 MWh the price is 725 / 30."""
    parts = [("carbon_price", p, "currency/t", {"from_year": y, "to_year": y}) for y, p in ((2030, 20), (2031, 30), (2032, 40))]
    parts += [("carbon_paid_share", s, "0-1", {"from_year": y, "to_year": y}) for y, s in ((2030, 0), (2031, 0.5), (2032, 1))]
    out = describe(project(*parts, TO), "pv", 2030, "P")
    assert out["numbers"]["needed_price"] == pytest.approx(725 / 30)
    assert [r["cost"] for r in out["carbon"]] == pytest.approx([0, 75, 200])
    assert out["items"]["variable_cost"]["value"] == pytest.approx(5 + 275 / 30)
    assert {"carbon_paid", "carbon_offer"} <= set(out["formulas"]) and "carbon_cost" not in out["formulas"]
    assert out["numbers"]["yearly_cost"] == pytest.approx(100)  # what is left for the investment


def test_a_year_after_the_last_row_has_no_price_and_that_is_said() -> None:
    tables = project(("carbon_price", 20, "currency/t", {"to_year": 2030}), TO)
    out = describe(tables, "pv", 2030, "P")
    assert out["numbers"]["needed_price"] == pytest.approx((300 + 150 + 100) / 30)
    assert any("No row of carbon_price holds in 2031-2032" in n for n in out["notes"])
    # the old price alone is that of the decision for the whole life, as before
    assert describe(project(("carbon_price", 20, "currency/t", {"to_year": 2030})), "pv", 2030, "P")["numbers"]["needed_price"] == pytest.approx((450 + 300) / 30)


def test_a_policy_against_another_counts_rows_of_later_years() -> None:
    tables = project(PRICE, TO, ("carbon_floor", 50, "currency/t", {"from_year": 2032}))
    found = compare(tables, ["pv"], ["P"], 2030)["projects"][0]["policies"][0]
    assert found["together"]["results"]["needed_price"]["change"] == pytest.approx((100 + 100 + 250) / 30)
    assert [x["instrument"] for x in found["alone"]] == ["carbon_price"] and found["interaction"]["needed_price"] == pytest.approx(0)


@pytest.mark.parametrize(("rule", "share"), [("full", 0.5), ("paid", 1.0)])
def test_what_would_have_been_sold_follows_the_offer(rule: str, share: float) -> None:
    """Prices of 15 and 35 last year. All allowances are free, so it is dispatched from 5 on, or from 5 + 0.5 * 40 = 25 at the full price."""
    tables = project(("carbon_price", 40, "currency/t"), TO, ("carbon_paid_share", 0, "0-1"), market=[{"name": "carbon_in_offer", "value": rule}])
    tables["RAGNAROK_SimOutlooks"][0] |= {"price": "last_year", "sells": "in_merit"}
    tables["prices"] = [{"name": "smp", "snapshot": f"2029-01-01 {h}", "value": v} for h, v in (("00:00", 15), ("12:00", 35))]
    assert describe(tables, "pv", 2030, "P")["outlook"]["sold_share"] == pytest.approx(share)


@pytest.mark.parametrize("more", [[], [("carbon_free_benchmark", 0.4, "t/MWh"), ("carbon_free_amount", 800, "t/MW/year")],
                                  [("carbon_free_benchmark", 1.1, "t/MWh"), ("carbon_free_amount", 5000, "t/year"), ("carbon_surplus_buyer", "Fund", "actor")]])
def test_the_finance_pays_what_the_ledger_books(more: list[tuple[Any, ...]]) -> None:
    """100 MW of coal at full output all year: the two hours of the day stand for the 8,760 of the year."""
    parts = [PRICE, TO, ("carbon_floor", 30, "currency/t"), ("carbon_floor_receiver", "Fund", "actor"), ("carbon_paid_share", 0.3, "0-1"), *more]
    tables = world(*parts, carbon_in_offer="paid")
    tables["generators"][1]["marginal_cost"] = 500  # coal always runs
    _, money = play(tables, weight=4380.0)
    booked = [r for r in money["ledger"] + close(tables, money)["ledger"] if r["subject"] == "coal" and str(r["reason"]).startswith("carbon")]
    paid = sum(r["amount"] * (1 if r["receiver"] in ("State", "Fund") and r["reason"] != "carbon_surplus" and r["quantity"] > 0 else -1) for r in booked)
    out = describe(project(*parts, availability=1, co2=0.9, market=[{"name": "carbon_in_offer", "value": "paid"}]), "pv", 2030, "P")
    assert out["carbon"][0]["cost"] * 100 == pytest.approx(paid) and paid != 0


def test_what_stops_a_run_is_said_before_it() -> None:
    tables = project(PRICE, ("carbon_paid_share", 0.5, "0-1"))
    assert [("no row of carbon_receiver" in t) for t in lacking_carbon(tables, "P", 2030)] == [True]
    with pytest.raises(ExchangeError, match="policy 'P' has carbon_price for pv but no row for carbon_receiver"):
        describe(tables, "pv", 2030, "P")
    assert "no row named carbon_in_offer" in lacking_carbon(project(PRICE, TO, ("carbon_paid_share", 0.5, "0-1")), "P", 2030)[0]
    assert lacking_carbon(project(PRICE), "P", 2030) == []


def test_the_optimised_years_see_the_offer_and_count_what_is_paid() -> None:
    """As with a price of 20 alone (test_market_baseline), but half of the 0.5 t/MWh is free: the choice is by the full price, the payment half of it."""
    capex = (105 * baseline.FULL - 20_000) / baseline.annuity(0.05, 20)
    sheets = baseline.system(RAGNAROK_SimProjects=[baseline.project("new", capex=capex, co2=0)], carriers=[{"name": "gas", "co2_emissions": 0.5}, {"name": "new", "co2_emissions": 0}],
                             RAGNAROK_SimDemandPath=baseline.path((2033, 100, None)), RAGNAROK_SimPolicies=rows(PRICE, ("carbon_receiver", "outside", "actor"), ("carbon_paid_share", 0.5, "0-1")))
    sheets["RAGNAROK_SimMarket"].append({"name": "carbon_in_offer", "value": "full"})
    choice, answers = decide_year(sheets, 2031, "P")
    assert choice == pytest.approx({("build", "new", 2031): 50})
    assert answers[2033].years[2033]["carbon_payments"] == pytest.approx(0.5 * 20 * 0.5 * 50 * baseline.FULL)
    sheets["RAGNAROK_SimMarket"][-1]["value"] = "paid"  # 5 per MWh is less than the project lacks
    assert decide_year(sheets, 2031, "P")[0] in ({}, pytest.approx({("build", "new", 2031): 50}))


def test_the_screen_and_the_tools_say_what_a_carbon_block_lacks() -> None:
    def said(*parts: tuple[Any, ...]) -> dict[str, Any]:
        return policies(project(*parts), "P", 2030)

    assert said(PRICE)["projects"][0]["missing"] == {}
    assert said(PRICE, ("carbon_paid_share", 0.5, "0-1"))["projects"][0]["missing"] == {"carbon_price": ["carbon_receiver"]}
    assert said(TO, ("carbon_floor", 30, "currency/t"))["projects"][0]["missing"] == {"carbon_price": ["carbon_price"]}
    whole = said(PRICE, TO, ("carbon_paid_share", 0.5, "0-1"))
    assert whole["projects"][0]["missing"] == {} and {"carbon_floor", "carbon_paid", "carbon_offer"} <= set(whole["formulas"])


def test_three_years_of_the_clock_with_a_floor_a_growing_share_and_a_yearly_amount() -> None:
    """The real dispatch, finance and ledger. Per tonne 20 is paid to Kepco and 10 on top to the state fund, for 20, 60 and 100 % of the emissions; gas1 has 1,000 t a year instead."""
    tables = example_sheets("uniform")
    tables["RAGNAROK_SimActors"].append({"actor": "Fund", "type": "state"})
    tables["RAGNAROK_SimMarket"] += [{"name": "shortage_value", "value": 3000}, {"name": "carbon_in_offer", "value": "full"}]
    tables["carriers"] = [{"name": c, "co2_emissions": r} for c, r in (("coal", 0.9), ("gas", 0.4), ("wind", 0))]
    tables["RAGNAROK_SimProjects"] = [r | {"co2": 0} for r in tables["RAGNAROK_SimProjects"]]
    shares = {2030: 0.2, 2031: 0.6, 2032: 1.0}
    tables["RAGNAROK_SimPolicies"] = [r | {"policy": "p"} for r in rows(
        PRICE, ("carbon_floor", 30, "currency/t"), ("carbon_floor_receiver", "Fund", "actor"), ("carbon_receiver", "Kepco", "actor"),
        *(("carbon_paid_share", s, "0-1", {"from_year": y, "to_year": y}) for y, s in shares.items()),
        ("carbon_paid_share", 0, "0-1", {"applies_to": "gas1"}), ("carbon_free_amount", 1000, "t/year", {"applies_to": "gas1"}))]
    settings = {"fromYear": 2030, "toYear": 2032, "days": "all", "seriesYear": 2030, "seed": 7, "actors": "table", "policy": "p"}
    assert check_inputs(tables, settings)["problems"] == []
    done: list[Any] = []

    def history(first: int, last: int) -> Tables:
        days = [d for d in done if d.entry.stage == "ST" and first <= d.entry.year <= last]
        return {t: [r for d in days for r in d.results[t]] for t in ("prices", "dispatch")} | {
            "step": [{"step": d.entry.number, "stage": "ST", "start": d.entry.start, "end": d.entry.end, "weight": d.entry.weight, "run": "c", "seed": 1} for d in days]}

    sim = Simulation(tables, settings, replace(resolve(tables, "table"), actors=lambda _t, _s: {"decisions": []}), "carbon", history=history)
    while not sim.finished:
        done.append(sim.advance())
    ledger = [r for d in done for r in d.results.get("ledger", [])]
    tonnes: dict[tuple[int, str], float] = {}  # a day of the example has two rows of 12 hours
    hours: dict[int, float] = {}
    for d in (d for d in done if d.results.get("dispatch")):
        assert sum(net_payments(d.results["ledger"]).values()) == pytest.approx(0, abs=1e-6)
        hours[d.entry.year] = hours.get(d.entry.year, 0) + 24 * d.entry.weight
        for r in d.results["dispatch"]:
            if r.get("co2"):
                tonnes[d.entry.year, r["asset"]] = tonnes.get((d.entry.year, r["asset"]), 0) + 12 * d.entry.weight * r["mw"] * r["co2"]
    got = carbon_income(ledger)
    for year, share in shares.items():
        free = 1000 * hours[year] / (8784 if year == 2032 else 8760)
        due = sum(t * share for (y, a), t in tonnes.items() if y == year and a != "gas1") + max(tonnes.get((year, "gas1"), 0) - free, 0)
        assert due > 0 and got["Kepco", year]["net"] == pytest.approx(20 * due) and got["Fund", year]["net"] == pytest.approx(10 * due)
    assert not [r for r in ledger if r["reason"] == "fuel" and r["receiver"] in ("Kepco", "Fund")]


# ── beside chosen policies and optimised stages ────────────────────────────────
@pytest.mark.parametrize(("taken", "paid"), [(None, 0.0), (frozenset(), 0.0), (frozenset({"carbon_price"}), 20.0)])
def test_a_carbon_block_that_is_chosen_holds_only_for_who_has_it(taken: frozenset[str] | None, paid: float) -> None:
    tables = {"RAGNAROK_SimPolicies": rows(PRICE, TO), "RAGNAROK_SimActors": [{"actor": a, "type": "x"} for a in ("State", "Gen")],
              "RAGNAROK_SimPolicyRules": [{"policy": "P", "block": "carbon_price", "applies": "chosen"}]}
    project_ = Subject("", "new", "Gen", "generator", "coal", "A")
    carbon = Carbon(tables, "P", taken)
    assert carbon.terms(project_, 2030).paid == paid and carbon.without_price(project_, 2030, 2030) == ([] if paid else [2030])


def test_an_optimised_st_settles_the_same_carbon_as_a_simulated_day() -> None:
    parts = (PRICE, TO, ("carbon_floor", 30, "currency/t"), ("carbon_floor_receiver", "Fund", "actor"), ("carbon_paid_share", 0.5, "0-1"))
    tables = world(*parts, load=150.0, carbon_in_offer="paid")
    step = step_of(0, hours=2, policy="P")
    _, money = play(tables)
    solved = st(tables, step, None, 0.0)
    settled = settle({**tables, **solved, "demand": []}, step)
    want, got = (sums([r for r in m["ledger"] if r["reason"] in REASONS]) for m in (money, settled))
    assert got == pytest.approx(want) and got and settled["state_carbon"] == money["state_carbon"]


def test_negative_emissions_and_negative_carbon_price_keep_their_sign() -> None:
    # Negative emissions: allowances go below 0 with their sign (not clamped to 0).
    tables = world(PRICE, TO, ("carbon_paid_share", 0.5, "0-1"), carbon_in_offer="paid")
    tables["carriers"] = [{"name": "coal", "co2_emissions": -0.5}, {"name": "gas", "co2_emissions": 0.4}, {"name": "AC"}]
    _, money = play(tables)
    state = next(r for r in money["state_carbon"] if r["asset"] == "coal")
    assert state["emissions_t"] == pytest.approx(-100.0)
    assert state["bought_t"] == pytest.approx(-50.0)  # 0.5 * -100, below 0 with its sign
    paid_row = next(r for r in money["ledger"] if r["subject"] == "coal" and r["reason"] == "carbon")
    assert paid_row["payer"] == "State" and paid_row["receiver"] == "Gen"
    assert paid_row["amount"] == pytest.approx(50.0 * 20.0) and paid_row["quantity"] == pytest.approx(-50.0)

    # Negative carbon_price without a floor is accepted and not clamped to 0.
    neg_tables = world(("carbon_price", -15.0, "currency/t"), TO)
    terms = Carbon(neg_tables, "P").terms(Subject("coal", "", "Gen", "generator", "coal", "A"), 2030)
    assert terms.price == pytest.approx(-15.0) and terms.top_up == pytest.approx(0.0) and terms.paid == pytest.approx(-15.0)
    assert terms.cost(200.0, 180.0) == pytest.approx(-15.0 * 180.0)
