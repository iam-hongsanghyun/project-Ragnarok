"""The clock of the market simulation on the two-region example, with stand-ins for the actors and the dispatch."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import numpy as np
import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.market.companies import market_ledger
from backend.market.structure.stages.market_clock import seen
from backend.market.structure.stages.market_clock.calendar import days_of, plan, step_seed
from backend.market.structure.stages.market_clock.parts import TABLE, Parts, resolve, table_actors
from backend.market.structure.stages.market_clock.runner import Done, Simulation
from backend.market.structure.stages.market_clock.settings import SettingsError, clean, missing
from backend.tests._market_dispatch_case import say
from backend.tests._market_example import EXAMPLE, actors, dispatch, sheets

SETTINGS = {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "example"}
PARTS = Parts(actors, dispatch, market_ledger.run)


def _go(tables: Tables, parts: Parts = PARTS, **settings: Any) -> tuple[Simulation, list[Done]]:
    sim = Simulation(tables, SETTINGS | settings, parts, "t")
    done = []
    while not sim.finished:
        done.append(sim.advance())
    return sim, done


def _rows(done: list[Done], table: str) -> list[Row]:
    return [r for d in done for r in d.results.get(table, [])]


def _deciding(*decisions: Row) -> Parts:
    """Actors that give the same decisions at every step of the stage they belong to; days follow the example."""
    kinds = {"build": "LT", "sign": "LT", "annual_demand": "LT", "open_site": "LT", "close_site": "LT", "retire": "LT", "outage": "MT", "monthly_demand": "MT"}

    def run(tables: Tables, step: Row) -> Tables:
        mine = [{"step": step["step"], "unit": "MW"} | d for d in decisions if kinds.get(d["kind"], "ST") == step["stage"]]
        return {"decisions": mine}

    return replace(PARTS, actors=run)


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_the_example_over_two_days(rule: str) -> None:
    sim, done = _go(sheets(rule))
    assert [(d.entry.number, d.entry.stage) for d in done] == [(1, "LT"), (2, "MT"), (3, "ST"), (4, "ST"), (1, "END")]
    want = EXAMPLE["answers"][rule]
    for day, block, clock in ((1, "night", "00:00"), (1, "day", "12:00"), (2, "night", "00:00"), (2, "day", "12:00")):
        t = f"2030-01-0{day} {clock}"
        assert {r["asset"]: r["mw"] for r in _rows(done, "dispatch") if r["snapshot"] == t} == pytest.approx(want["mw"][f"day{day}"][block])
    places = [next(r["place"] for r in d.results["decisions"]) for d in done if d.entry.stage == "ST"]
    assert places == [want["training_site"]["day1"], want["training_site"]["day2"]]
    assert "no PASA is connected: adequacy is not checked" in done[0].notes and not any("PASA" in n for n in done[1].notes)  # said once
    # Kepco's debt has 10 % interest at the end of the year, and an opening balance is the closing one of the step before.
    interest, = [r["amount"] for r in done[-1].results["ledger"] if r["subject"] == "debt"]
    paid = sum(r["amount"] * ((r["receiver"] == "Kepco") - (r["payer"] == "Kepco")) for r in _rows(done, "ledger"))
    after = {r["account"]: r["value"] for r in sim.state["tables"]["state_accounts"]}
    assert after["cash"] - (after["debt"] - 100000) == pytest.approx(paid) and interest > 0


def test_stopping_after_any_step_and_going_on_gives_the_same_run() -> None:
    whole, done = _go(sheets("zonal"))
    for stop in range(1, len(whole.plan)):
        first = Simulation(sheets("zonal"), SETTINGS, PARTS, "t")
        begun = [first.advance() for _ in range(stop)]
        second = Simulation(sheets("zonal"), SETTINGS, PARTS, "t", json.loads(json.dumps(first.state)))
        while not second.finished:
            begun.append(second.advance())
        assert [d.results for d in begun] == [d.results for d in done] and second.state == whole.state


def test_the_seed_of_a_step_comes_from_the_run_and_the_number_alone() -> None:
    drawn: list[int] = []
    watch = replace(PARTS, actors=lambda t, s: drawn.append(s["seed"]) or actors(t, s))  # type: ignore[func-returns-value]
    _go(sheets(), watch)
    _go(sheets(), watch)
    assert drawn[:4] == drawn[4:] == [step_seed(7, n) for n in (1, 2, 3, 4)] and len(set(drawn[:4])) == 4


def test_actors_see_only_what_is_theirs_and_past() -> None:
    tables = sheets("zonal")
    tables["RAGNAROK_SimShapes"][2]["homes"], tables["RAGNAROK_SimShapes"][3]["homes"] = 0.9, 1.1  # tomorrow differs from today
    asked: list[Tables] = []

    def watch(given: Tables, step: Row) -> Tables:
        asked.append(copy.deepcopy(given))
        return {} if step["stage"] == "ST" else actors(given, step)

    _go(tables, replace(PARTS, actors=watch))
    _, _, first, second = asked
    assert not {"dispatch", "prices", "demand", "RAGNAROK_SimShapes", "ledger"} & set().union(*asked)
    assert first["generators"] == [{"name": "coal", "bus": "N", "carrier": "coal"}, {"name": "gas1", "bus": "S", "carrier": "gas"}, {"name": "gas2", "bus": "S", "carrier": "gas"}] and [r["snapshot"][:10] for r in first["snapshots"]] == ["2030-01-01"] * 2
    owner = {"coal": "GenA", "gas2": "GenA", "gas1": "GenB"}
    for given in asked:
        for r in given["seen"]:
            if r["item"] in owner:
                assert r["actor"] == owner[r["item"]]
            assert r["name"] in ("price", "sold_mw", "under_construction") or r["actor"] != "all"
    assert not [r for r in first["seen"] if r["name"] == "price"]  # nothing was dispatched before the first day
    days = {str(r["time"])[:10] for r in second["seen"] if r["name"] in ("price", "margin", "output")} - {"2029-04", "2029-07"}  # opening rows
    assert days == {"2030-01-01"}
    # The base demand of the day goes to its owner; nobody else, and no other day.
    base = [r for r in first["seen"] if r["name"] == "base_demand"]
    assert {(r["actor"], r["item"]) for r in base} == {("Homes", "town_use"), ("Homes", "city_use"), ("Compute", "service"), ("Compute", "training")}
    assert {r["time"][:10] for r in base} == {"2030-01-01"}
    margin = {r["item"]: r["value"] for r in second["seen"] if r["name"] == "margin" and r["time"] == "2030-01-01"}
    assert margin["coal"] == pytest.approx(0) and margin["gas2"] == 0


@pytest.mark.parametrize(("row", "message"), [
    ({"actor": "GenB", "name": "cost", "item": "coal"}, "only its owner GenA"),
    ({"actor": "all", "name": "margin", "item": "coal"}, "only its owner GenA"),
    ({"actor": "GenA", "name": "needed_price", "item": "wind_n"}, "only an actor that may build it"),
    ({"actor": "all", "name": "price", "item": "N", "time": "2030-01-02 00:00"}, "not over"),
    ({"actor": "GenA", "name": "capacity_short", "item": "N"}, "only the operator"),
    ({"actor": "Nobody", "name": "price", "item": "N"}, "is not an actor"),
])
def test_a_row_that_leaks_stops_the_run(row: Row, message: str) -> None:
    tables = sheets()
    tables["RAGNAROK_Sim_seen"] = [{"value": 1, "unit": "currency/MWh"} | row]
    with pytest.raises(ExchangeError, match=message):
        _go(tables)


def _use(place: str = "dc_s", quantity: float = 40, **more: Any) -> Row:
    return {"actor": "Compute", "kind": "demand", "subject": "training", "place": place, "quantity": quantity} | more


@pytest.mark.parametrize(("decisions", "message"), [
    ([_use(actor="Homes")], "the owner is Compute"),
    ([_use("town")], "belongs to Homes"),
    ([_use(quantity=30)], "720 MWh of use is decided and 960 MWh"),
    ([_use(time="2030-01-01 00:00", quantity=80), _use(time="2030-01-01 12:00", quantity=0)], "shifted by 12 h, more than shift_hours 0"),
    ([_use(step=9)], "answers step 9"),
    ([_use(kind="build")], "Compute, build of training: not in RAGNAROK_SimProjects"),
    ([{"actor": "Entrant", "kind": "build", "subject": "wind_n", "quantity": 51}], "more than max_mw 50"),
    ([{"actor": "GenA", "kind": "build", "subject": "wind_n", "quantity": 5}], "leaves it to entrant"),
    ([{"actor": "Entrant", "kind": "build", "subject": "wind_n", "quantity": 50}], "no finance part is connected to carry it out"),
    ([{"actor": "GenB", "kind": "outage", "subject": "coal", "quantity": 300, "time": "2030-01"}], "the owner is GenA"),
    ([{"actor": "GenA", "kind": "offer", "subject": "coal", "quantity": 301, "price": 1}], "more than its 300 MW"),
    ([{"actor": "Homes", "kind": "sell_reduction", "subject": "town_use", "quantity": 5}], "price is blank"),
    ([{"actor": "Homes", "kind": "sell_reduction", "subject": "town_use", "quantity": 500, "price": 1}], "more than the 100 MW it uses"),
])
def test_a_wrong_answer_stops_and_is_named(decisions: list[Row], message: str) -> None:
    with pytest.raises(ExchangeError, match=message):
        _go(sheets(), _deciding(*decisions))


@pytest.mark.parametrize(("change", "message"), [
    (lambda t: t["RAGNAROK_SimMoves"][0].update(max_mw=39), "more than max_mw 39"),
    (lambda t: next(s for s in t["RAGNAROK_SimSites"] if s["site"] == "dc_n").update(connection_mw=30), "more than connection_mw 30"),
    (lambda t: next(d for d in t["RAGNAROK_SimDemands"] if d["demand"] == "training").update(move_share=0.5), "more than move_share 0.5"),
    (lambda t: t["RAGNAROK_SimMoves"][0].update(factor=1.1), "36.36"),
])
def test_moving_keeps_to_its_limits(change: Callable[[Tables], None], message: str) -> None:
    tables = sheets()
    change(tables)
    with pytest.raises(ExchangeError, match=message if message != "36.36" else "872.727 MWh of use is decided and 960"):
        _go(tables, _deciding(_use("dc_n")))


def test_use_may_wait_within_its_hours_and_is_paid_for() -> None:
    tables = sheets()
    next(d for d in tables["RAGNAROK_SimDemands"] if d["demand"] == "training").update(shift_hours=12, shift_cost=2)
    next(s for s in tables["RAGNAROK_SimSites"] if s["site"] == "dc_s")["connection_mw"] = 100

    def run(t: Tables, step: Row) -> Tables:
        day = step["start"][:10]
        return {} if step["stage"] != "ST" else {"decisions": [
            {"step": step["step"], "unit": "MW"} | _use(time=f"{day} 00:00", quantity=80), {"step": step["step"], "unit": "MW"} | _use(time=f"{day} 12:00", quantity=0)]}

    _, done = _go(tables, replace(PARTS, actors=run))
    assert [r["amount"] for r in _rows(done, "ledger") if r["reason"] == "shift"] == [40 * 12 * 2] * 2


def test_a_stated_period_stands_for_its_days() -> None:
    periods = [{"from": "01-02", "to": "01-02", "weight": 10}]
    sim, done = _go(sheets(), days="periods", periods=periods)
    assert [(d.entry.start, d.entry.weight) for d in done if d.entry.stage == "ST"] == [("2030-01-02 00:00", 10)]
    _, plain = _go(sheets(), days="periods", periods=[periods[0] | {"weight": 1}])
    ten, one = ({(r["payer"], r["reason"], r["subject"]): r["amount"] for r in d[2].results["ledger"]} for d in (done, plain))
    assert ten == pytest.approx({k: 10 * v for k, v in one.items()})
    assert sim.state["past"]["months"]["2030-01"]["hours"] == 240
    with pytest.raises(ExchangeError, match=r"period 1 .* has 2 of its 3 days"):
        days_of(sheets(), 2030, SETTINGS | {"days": "periods", "periods": [{"from": "01-01", "to": "01-03", "weight": 1}]})


def test_two_years_on_one_series_and_last_year_is_seen() -> None:
    asked: list[Tables] = []
    watch = replace(PARTS, actors=lambda t, s: asked.append(t) or actors(t, s))  # type: ignore[func-returns-value]
    grow = {"actor": "Homes", "kind": "annual_demand", "subject": "town_use", "quantity": 438000, "unit": "MWh/year"}

    def run(t: Tables, step: Row) -> Tables:
        out = watch.actors(t, step)
        if step["stage"] == "LT" and step["start"][:4] == "2031":
            out["decisions"].append({"step": step["step"]} | grow)
        return out

    sim, done = _go(sheets(), replace(PARTS, actors=run), toYear=2031, seriesYear=2030)
    assert [d.entry.start[:4] for d in done if d.entry.stage == "LT"] == ["2030", "2031"] and sim.finished
    use = [r["mw"] for r in _rows(done, "demand") if r["demand"] == "town_use"]
    assert use == [100] * 4 + [50] * 4
    second = next(t["seen"] for t in asked if t["step"][0]["stage"] == "LT" and t["step"][0]["start"].startswith("2031"))
    last = {(r["name"], r["item"]): (r["value"], r["unit"]) for r in second if r["time"] == "2030"}
    assert last["price", None] == (pytest.approx(60), "currency/MWh")
    # Coal earned 144 000 a day over two days, on 300 MW.
    assert last["margin", "coal"] == (pytest.approx(2 * 144000 / 300), "currency/MW/year")


def test_monthly_energy_and_outages_hold_through_the_month() -> None:
    month_hours = 31 * 24
    more = _deciding({"actor": "Homes", "kind": "monthly_demand", "subject": "town_use", "quantity": 80 * month_hours, "unit": "MWh"},
                     {"actor": "GenA", "kind": "outage", "subject": "gas2", "quantity": 100, "time": "2030-01"})
    _, done = _go(sheets(), more)
    assert {round(r["mw"], 6) for r in _rows(done, "demand") if r["demand"] == "town_use"} == {80}
    assert {r["available_mw"] for r in _rows(done, "dispatch") if r["asset"] == "gas2"} == {0}


def test_an_offered_contract_begins_when_it_is_signed() -> None:
    tables = sheets()
    tables["RAGNAROK_SimContracts"].append({"contract": "cheap", "kind": "tariff", "seller": "Kepco", "buyer": "data centre", "price": 1, "price_unit": "currency/MWh", "status": "offered"})
    next(a for a in tables["RAGNAROK_SimActors"] if a["actor"] == "Compute")["type"] = "data centre"
    _, unsigned = _go(tables)
    assert not [r for r in _rows(unsigned, "ledger") if str(r["subject"]).startswith("cheap")]
    sim, done = _go(tables, _deciding({"actor": "Compute", "kind": "sign", "subject": "cheap", "quantity": 10}))
    assert [(r["subject"], r["amount"]) for r in _rows(done, "ledger") if r["payer"] == "Compute" and r["reason"] == "tariff"] == [("cheap:Compute", 240)] * 2
    assert [c["contract"] for c in sim.state["books"]["RAGNAROK_SimContracts"]] == ["homes_tariff", "cheap", "cheap:Compute"]


def test_a_short_pasa_asks_the_operator_once_more() -> None:
    tables = sheets()
    tables["RAGNAROK_SimMarket"].append({"name": "operator", "value": "KPX"})
    tables["RAGNAROK_SimActors"].append({"actor": "KPX", "type": "operator"})
    asked: list[Any] = []

    def pasa(t: Tables, step: Row) -> list[Row]:
        out = sum(d["quantity"] for d in t["decisions"] if d["kind"] == "outage")
        return [{"item": "S", "value": out}]

    def run(t: Tables, step: Row) -> Tables:
        short = [r["value"] for r in t["seen"] if r["name"] == "capacity_short"]
        asked.append((step["stage"], short))
        row = {"step": step["step"], "kind": "outage", "subject": "gas1", "time": "2030-01", "unit": "MW"}
        if step["stage"] != "MT":
            return {}
        return {"decisions": [row | {"actor": "GenB", "quantity": 200}, *([row | {"actor": "KPX", "quantity": 0}] if short else [])]}

    _, done = _go(tables, replace(PARTS, actors=run, pasa=pasa))
    assert asked[:3] == [("LT", []), ("MT", []), ("MT", [200])]
    assert [(d["actor"], d["quantity"]) for d in done[1].results["decisions"]] == [("KPX", 0)]
    assert done[1].notes == ["PASA: S is 200 MW short in 2030-01", "KPX replaced outage of gas1 decided by GenB"]


def test_an_outage_put_off_to_a_month_is_shown_to_the_operator_again_in_it() -> None:
    """January and February: the operator moves gas1 on by a month as long as PASA is short, and it is out nowhere it was moved from."""
    tables = sheets()
    tables["RAGNAROK_SimMarket"].append({"name": "operator", "value": "KPX"})
    tables["RAGNAROK_SimActors"].append({"actor": "KPX", "type": "operator"})
    tables["snapshots"] = [{**r, "snapshot": str(r["snapshot"]).replace("2030-01", m)} for m in ("2030-01", "2030-02") for r in tables["snapshots"]]
    if "RAGNAROK_SimShapes" in tables:
        tables["RAGNAROK_SimShapes"] = [{**r, "snapshot": str(r["snapshot"]).replace("2030-01", m)} for m in ("2030-01", "2030-02") for r in tables["RAGNAROK_SimShapes"]]
    shown: list[Any] = []

    def pasa(t: Tables, step: Row) -> list[Row]:
        month = str(step["start"])[:7]
        return [{"item": "S", "value": sum(d["quantity"] for d in t["decisions"] if d["kind"] == "outage" and d["time"] == month)}]

    pasa.places = lambda t, step, assets: {a: "S" for a in assets}  # type: ignore[attr-defined]

    def run(t: Tables, step: Row) -> Tables:
        if step["stage"] != "MT":
            return {}
        month = int(str(step["start"])[5:7])
        row = {"step": step["step"], "kind": "outage", "subject": "gas1", "unit": "MW", "quantity": 200}
        first = [row | {"actor": "GenB", "time": "2030-01"}] if month == 1 else []
        if not any(r["name"] == "capacity_short" for r in t["seen"]):
            return {"decisions": first}
        shown.append([(d["actor"], d["subject"], d["place"], d["time"]) for d in t["decisions"]])
        return {"decisions": [*first, row | {"actor": "KPX", "time": f"2030-{month + 1:02d}"}]}

    sim, done = _go(tables, replace(PARTS, actors=run, pasa=pasa))
    assert shown == [[("GenB", "gas1", "S", "2030-01")], [("KPX", "gas1", "S", "2030-02")]]
    assert [(d["actor"], d["time"]) for d in sim.state["standing"]] == [("KPX", "2030-03")]
    assert "KPX replaced outage of gas1 decided before by KPX" in [n for d in done for n in d.notes]


def test_a_finance_part_is_called_before_and_after_the_decisions() -> None:
    calls: list[Any] = []

    def finance(t: Tables, step: Row) -> Tables:
        year, chosen = int(step["start"][:4]), t.get("decisions")
        assert [r["start"][:4] for r in t["step"]] == (["2030", "2031"] if year == 2031 else ["2030"])
        calls.append((year, None if chosen is None else len(chosen), sorted({r["snapshot"][:4] for r in t.get("prices", [])})))
        assets = [r | {"status": "running"} if r["status"] == "building" and r["online_year"] <= year else r for r in t["state_assets"]]
        assets += [{"asset": d["subject"], "component": "generators", "actor": d["actor"], "status": "building", "mw": d["quantity"], "decided_year": year,
                    "online_year": year + 1, "project": d["subject"]} for d in chosen or []]
        return {"state_assets": assets, "state_loans": [], "seen": [{"actor": "Entrant", "name": "needed_price", "item": "wind_n", "time": year, "value": 45, "unit": "currency/MWh"}]}

    def run(t: Tables, step: Row) -> Tables:
        assert t["step"] == [step]  # the past days are for the finance part alone
        if step["stage"] == "LT" and step["step"] == 1:
            assert [r["value"] for r in t["seen"] if r["name"] == "needed_price"] == [45]
            return {"decisions": [{"step": 1, "actor": "Entrant", "kind": "build", "subject": "wind_n", "quantity": 50, "unit": "MW"}]}
        return {}

    kept: list[Done] = []
    sim = Simulation(sheets(), SETTINGS | {"toYear": 2031, "seriesYear": 2030}, replace(PARTS, actors=run, finance=finance), "t",
                     history=lambda a, b: {"step": [{"step": 3, "stage": "ST", "start": "2030-01-01 00:00", "weight": 1}] if b == 2030 else [],
                                           "prices": [r for r in _rows(kept, "prices") if a <= int(r["snapshot"][:4]) <= b]})
    while not sim.finished:
        kept.append(sim.advance())
    assert calls == [(2030, None, []), (2030, 1, []), (2031, None, ["2030"]), (2031, 0, ["2030"])]
    wind = [r["mw"] for r in _rows(kept, "dispatch") if r["asset"] == "wind_n"]
    assert wind == [50] * 4  # it runs in 2031 only, first in merit order
    assert [r["amount"] for r in _rows(kept, "ledger") if r["reason"] == "building"] == [100e6]  # paid when it comes online


def test_decisions_written_in_a_sheet() -> None:
    tables = sheets()
    tables["RAGNAROK_Sim_decisions"] = [{"step": 4, "unit": "MW"} | _use("dc_n")]
    _, done = _go(tables, replace(PARTS, actors=table_actors(tables)))
    sites = [{r["site"] for r in d.results["demand"] if r["demand"] == "training" and r["mw"]} for d in done if d.entry.stage == "ST"]
    assert sites == [{"dc_s"}, {"dc_n"}]


def test_connections_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_MARKET_PARTS", "actors.example=backend.tests._market_example:actors, dispatch=backend.tests._market_example:dispatch")
    assert resolve(sheets(), "example").actors is actors and resolve(sheets(), TABLE).dispatch is dispatch
    with pytest.raises(ExchangeError, match=r"'other' is not connected; connected: example, (mago, )?table"):
        resolve(sheets(), "other")


def test_settings_are_checked_and_nothing_is_chosen() -> None:
    assert len(missing({})) == 5 and missing(SETTINGS) == []
    assert missing(SETTINGS | {"days": "periods"}) == ["periods is not set (days is periods)"]
    assert clean({"fromYear": "2030", "policy": ""}) == {"fromYear": 2030}
    for wrong in ({"fromYear": 20.5}, {"days": "some"}, {"x": 1}, {"periods": [{"from": "02-30", "to": "03-01", "weight": 1}]},
                  {"periods": [{"from": "01-01", "to": "01-05", "weight": 1}, {"from": "01-05", "to": "01-06", "weight": 1}]}, {"periods": [{"from": "01-01", "to": "01-02"}]}):
        with pytest.raises(SettingsError):
            clean(wrong)
    with pytest.raises(ExchangeError, match="no row in 2031"):
        plan(sheets(), SETTINGS | {"toYear": 2031})


def _offering(asked: list[Tables]) -> Parts:
    """Companies that offer 45 for coal and 90 for gas1 on the first day, and then what they remember plus a draw from the seed of the step."""
    def run(given: Tables, step: Row) -> Tables:
        asked.append(copy.deepcopy(given))
        if step["stage"] != "ST":
            return {}
        memory = {r["item"]: r["value"] for r in given["state_memory"]}
        out: Tables = {"decisions": [], "state_memory": []}
        for actor, asset, mw, first in (("GenA", "coal", 300, 45), ("GenB", "gas1", 200, 90)):
            price = first if asset not in memory else memory[asset] + float(np.random.default_rng(step["seed"]).uniform(0, 5))
            out["decisions"].append({"step": step["step"], "actor": actor, "kind": "offer", "subject": asset, "time": None, "quantity": mw, "unit": "MW", "price": price})
            out["state_memory"].append({"actor": actor, "decision": "offer", "name": "last", "item": asset, "value": price})
        return out
    return replace(PARTS, actors=run)


def _offer_market(**rules: str) -> Tables:
    public = {"offers_published_after_days": "1"} if rules.get("offers_published") == "yes" else {}
    return say(sheets(), **{"offer_rule": "offer", "payment_rule": "as_offered", **public, **rules})


@pytest.mark.parametrize(("rules", "public"), [
    ({}, False), ({"offers_published": "no"}, False), ({"offers_published": "yes"}, True), ({"offers_published": "yes", "offers_published_after_days": "2"}, False),
])
def test_a_rival_sees_an_offer_only_when_the_rule_publishes_it(rules: dict[str, str], public: bool) -> None:
    asked: list[Tables] = []
    _go(_offer_market(**rules), _offering(asked))
    _, _, first, second = asked
    assert not [r for r in first["seen"] if r["name"].startswith("offer")]
    offers = {(r["actor"], r["item"], r["name"], r["time"]): r["value"] for r in second["seen"] if r["name"].startswith("offer")}
    day, times = "2030-01-01", ("2030-01-01 00:00", "2030-01-01 12:00")
    own = {("GenA", "coal", "offer_price", day): 45, ("GenA", "coal", "offer_mw", day): 300, ("GenB", "gas1", "offer_price", day): 90, ("GenB", "gas1", "offer_mw", day): 200}
    everyone = {("all", item, name, t): v for t in times
                for item, name, v in (("coal", "offered_price", 45), ("coal", "offered_mw", 300), ("gas1", "offered_price", 90), ("gas1", "offered_mw", 200))}
    assert offers == own | (everyone if public else {})
    # What all generators sold without grid limits, and each one's own output.
    assert {r["time"]: r["value"] for r in second["seen"] if r["name"] == "sold_mw" and r["actor"] == "all"} == dict(zip(times, (260, 310)))
    assert {(r["actor"], r["item"], r["value"]) for r in second["seen"] if r["name"] == "output_mw"} == {
        ("GenA", "coal", 200), ("GenB", "gas1", 60), ("GenB", "gas1", 110), ("GenA", "gas2", 0)}


def test_an_owner_learns_why_it_could_not_sell() -> None:
    asked: list[Tables] = []

    def refusing(t: Tables, step: Row) -> Tables:
        out = dispatch(t, step)
        for r in out["dispatch"]:
            r |= {"refused_price_mw": 100.0, "refused_grid_mw": 0.0} if r["asset"] == "gas2" else {"refused_grid_mw": 60.0} if r["asset"] == "coal" else {}
        return out

    _go(_offer_market(), replace(_offering(asked), dispatch=refusing))
    times = ("2030-01-01 00:00", "2030-01-01 12:00")
    assert not [r for r in asked[2]["seen"] if r["name"].startswith("refused")]
    assert [(r["actor"], r["item"], r["name"], r["time"], r["value"]) for r in asked[3]["seen"] if r["name"].startswith("refused")] == [
        ("GenA", asset, name, t, mw) for t in times for asset, name, mw in (("coal", "refused_grid_mw", 60), ("gas2", "refused_price_mw", 100), ("gas2", "refused_grid_mw", 0))]
    with pytest.raises(ExchangeError, match="only its owner GenA may see it"):
        seen.check(asked[3], asked[3]["step"][0], [{"actor": "GenB", "name": "refused_price_mw", "item": "gas2", "time": times[0], "value": 100, "unit": "MW"}])


def test_offers_published_later_stay_until_newer_ones_are_public() -> None:
    past: list[Row] = []
    tables = {"RAGNAROK_SimMarket": [{"name": "offers_published", "value": "yes"}, {"name": "offers_published_after_days", "value": 2}]}
    kept = []
    for day in ("2030-01-01", "2030-01-02", "2030-01-03", "2030-01-04", "2030-03-01"):
        past = [*seen._keep_offers(tables, past, day), {"made": day, "rows": []}]
        kept.append([o["made"][5:] for o in past])
    assert kept == [["01-01"], ["01-01", "01-02"], ["01-01", "01-02", "01-03"], ["01-02", "01-03", "01-04"], ["01-04", "03-01"]]


def test_an_owner_learns_what_its_offers_of_yesterday_brought() -> None:
    # Accepted 260 and 300 MW, held at 200 MW by the grid: 4800 MWh at 45 and the lost margin of 5 on 1920 MWh; fuel 4800 x 40.
    asked: list[Tables] = []
    _go(_offer_market(), _offering(asked))
    seen = {(r["actor"], r["name"]): r["value"] for r in asked[-1]["seen"] if r["item"] == "coal" and r["time"] == "2030-01-01"}
    assert {a for a, _ in seen} == {"GenA"}
    got = {n: seen["GenA", n] for n in ("accepted_mwh", "output", "income", "variable_cost", "margin")}
    assert got == pytest.approx({"accepted_mwh": 6720, "output": 4800, "income": 216000 + 9600, "variable_cost": 192000, "margin": 7})


def test_learning_from_memory_and_the_seed_repeats_also_after_a_stop() -> None:
    whole, done = _go(_offer_market(offers_published="yes"), _offering([]))
    again, repeated = _go(_offer_market(offers_published="yes"), _offering([]))
    assert _rows(done, "decisions") == _rows(repeated, "decisions") and whole.state == again.state
    assert _rows(done, "decisions")[-1]["price"] > 90  # the second day was drawn
    for cut in range(1, len(done)):
        sim = Simulation(_offer_market(offers_published="yes"), SETTINGS, _offering([]), "t")
        rows = [sim.advance() for _ in range(cut)]
        sim = Simulation(_offer_market(offers_published="yes"), SETTINGS, _offering([]), "t", json.loads(json.dumps(sim.state)))
        while not sim.finished:
            rows.append(sim.advance())
        assert _rows(rows, "decisions") == _rows(done, "decisions") and _rows(rows, "seen") == _rows(done, "seen") and sim.state == whole.state


def test_what_is_left_of_a_project_is_shown_to_all_who_may_build_it_and_the_plant_to_its_owner() -> None:
    """GenA built a part of ``wind_n``, which both may build: the plant has the name of the project."""
    tables = sheets()
    tables["RAGNAROK_SimProjects"][0]["actor"] = "generator"
    tables["state_assets"] = [{"asset": "wind_n", "actor": "GenA", "component": "generators", "status": "running", "mw": 20, "project": "wind_n"}]
    step = {"step": 1, "stage": "LT", "start": "2030-01-01 00:00"}
    for name in ("needed_price", "expected_price", "buildable_mw"):
        rows = [{"actor": a, "name": name, "item": "wind_n", "time": 2031, "value": 1, "unit": "-"} for a in ("GenA", "GenB")]
        seen.check(tables, step, rows)
        with pytest.raises(ExchangeError, match="only an actor that may build it"):
            seen.check(tables, step, [rows[0] | {"actor": "Homes"}])
    with pytest.raises(ExchangeError, match="only its owner GenA"):
        seen.check(tables, step, [{"actor": "GenB", "name": "cost", "item": "wind_n", "value": 1}])


@pytest.mark.parametrize(("rules", "row", "message"), [
    ({}, ("all", "offered_price", "2029-12-31 00:00"), "says offers are not published"),
    ({"offers_published": "no"}, ("GenA", "offered_mw", "2029-12-31 00:00"), "says offers are not published"),
    ({"offers_published": "yes", "offers_published_after_days": "2"}, ("all", "offered_price", "2029-12-31 00:00"), "public 2 days after"),
    ({"offers_published": "yes"}, ("all", "offered_price", "2030-01-01 00:00"), "is not over"),
    ({"offers_published": "yes"}, ("GenB", "offer_price", "2029-12-31"), "only its owner GenA may see it"),
    ({}, ("GenB", "output_mw", "2029-12-31 00:00"), "only its owner GenA may see it"),
    ({"offers_published": "maybe"}, ("GenA", "cost", None), "offers_published is 'maybe', not yes or no"),
    ({"offers_published": "yes"}, ("all", "offered_price", "2029-12-31 00:00"), None),
    ({}, ("GenA", "offer_price", "2029-12-31"), None),
])
def test_the_check_of_what_is_seen_covers_offers(rules: dict[str, str], row: tuple[str, str, str | None], message: str | None) -> None:
    tables = _offer_market(**rules)
    actor, name, time = row
    tables["RAGNAROK_Sim_seen"] = [{"actor": actor, "name": name, "item": "coal", "time": time, "value": 45, "unit": "currency/MWh"}]
    if message is None:
        _go(tables, _offering([]))
        return
    with pytest.raises(ExchangeError, match=message):
        _go(tables, _offering([]))


def test_demand_is_not_asked_before_there_is_a_price() -> None:
    def rules_given(tables: Tables) -> tuple[list[Any], list[list[str]]]:
        asked: list[Tables] = []

        def watch(given: Tables, step: Row) -> Tables:
            asked.append(copy.deepcopy(given))
            return {}
        _, done = _go(tables, replace(PARTS, actors=watch))
        return [g["RAGNAROK_SimRules"][0].get("active") for g in asked], [d.notes for d in done]

    active, notes = rules_given(sheets())
    assert active == [None, None, False, None]  # LT, MT, first day, second day
    assert any("no price of an earlier day" in n for n in notes[2]) and not any("no price" in n for n in notes[3])
    stated = sheets()
    stated["RAGNAROK_Sim_seen"].append({"actor": "all", "name": "price", "item": None, "time": "2029-12-31 00:00", "value": 50, "unit": "currency/MWh"})
    assert rules_given(stated)[0] == [None] * 4
