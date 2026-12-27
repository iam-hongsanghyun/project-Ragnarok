"""The price expected from costs: a case solved by hand, the same prices as real days at cost, what moves them, and how finance reads them."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables, run_part
from backend.market.market.companies.project_finance import describe, run
from backend.market.market.companies.project_finance import outlook as reading
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.store import RunStore
from backend.market.structure.stages.market_dispatch import solve_day
from backend.market.structure.stages.market_price_outlook import (
    chosen_days,
    lacking,
    look_ahead,
    outlook,
    remarks,
)
from backend.market.structure.stages.market_price_outlook.ahead import fleets
from backend.market.structure.stages.market_price_outlook.figures import figures

DAYS = "RAGNAROK_SimOutlookDays"
TIMES = ("2031-01-01 00:00", "2031-01-01 12:00", "2031-01-02 00:00", "2031-01-02 12:00")


def step(year: int, policy: str | None = None) -> Row:
    return {"step": 1, "stage": "LT", "start": f"{year}-01-01", "end": f"{year}-12-31", "run": "t", "policy": policy, "seed": 1, "weight": 1.0}


def small(load: tuple[float, ...] = (80, 150, 80, 80), **more: list[Row]) -> Tables:
    """One bus, coal 100 MW at 30 and gas 100 MW at 70, four snapshots of 12 h in 2031, and one solar project that takes a year."""
    mean = sum(load) / len(load)
    out: Tables = {
        "snapshots": [{"snapshot": t, "generators": 12, "objective": 12, "stores": 12} for t in TIMES], "buses": [{"name": "A"}],
        "carriers": [{"name": "coal", "co2_emissions": 0.9}, {"name": "gas", "co2_emissions": 0.4}, {"name": "solar"}, {"name": "nuclear"}],
        "generators": [{"name": "coal", "bus": "A", "carrier": "coal", "owner": "Old", "p_nom": 100, "marginal_cost": 30},
                       {"name": "gas", "bus": "A", "carrier": "gas", "owner": "Old", "p_nom": 100, "marginal_cost": 70}],
        "RAGNAROK_SimActors": [{"actor": "Old", "type": "generator"}, {"actor": "New", "type": "entrant"}, {"actor": "Town", "type": "consumer"}],
        "RAGNAROK_SimSites": [{"site": "town", "actor": "Town", "bus": "A"}],
        "RAGNAROK_SimDemands": [{"demand": "use", "site": "town", "use": "homes", "annual_mwh": mean * 8760, "shape": "s"}],
        "RAGNAROK_SimShapes": [{"snapshot": t, "s": v} for t, v in zip(TIMES, load)],
        "RAGNAROK_SimMarket": [{"name": "price_rule", "value": "uniform"}, {"name": "constrained_on", "value": "cost"}, {"name": "constrained_off", "value": "none"}],
        "RAGNAROK_SimProjects": [
            {"project": "sun", "actor": "New", "carrier": "solar", "bus": "A", "max_mw": 10, "capex": 100000, "connection_cost": 0, "fixed_cost": 0, "variable_cost": 0,
             "availability": 0.5, "lead_years": 1, "life_years": 20, "finance": "plain", "co2": 0},
            {"project": "atom", "actor": "Old", "carrier": "nuclear", "bus": "A", "max_mw": 100, "capex": 100000, "connection_cost": 0, "fixed_cost": 0, "variable_cost": 5,
             "availability": 1, "lead_years": 1, "life_years": 20, "finance": "plain", "co2": 0}],
        "RAGNAROK_SimFinance": [{"finance": "plain", "base_rate": 0.05, "spread": 0, "max_debt_share": 0, "dscr": 1.3, "tenor_years": 10, "equity_return": 0.05,
                                 "tax_rate": 0, "terms": "real"}],
        "RAGNAROK_SimOutlooks": [{"applies_to": "all", "price": "last_year", "sells": "available", "curtailment": "ignored", "building": "ignored"}],
        DAYS: [{"from": "01-01", "to": "01-01", "weight": 100}, {"from": "01-02", "to": "01-02", "weight": 265}],
        "state_assets": [{"asset": "coal", "component": "generators", "actor": "Old", "status": "running", "mw": 100},
                         {"asset": "gas", "component": "generators", "actor": "Old", "status": "running", "mw": 100}],
        "RAGNAROK_SimPolicies": [{"policy": "tax", "instrument": "carbon_price", "applies_to": "all", "value": 50, "unit": "currency/t"}],
    }
    return out | copy.deepcopy(more)


def asset(name: str, **more: Any) -> Row:
    return {"asset": name, "component": "generators", "actor": "Old", "status": "running", "mw": 100} | more


def read(tables: Tables, project: str, year: int = 2031, rows: Tables | None = None, policy: str = "") -> dict[str, Any]:
    """What finance makes of a project from the rows of an outlook."""
    now = tables | (outlook(tables, step(year, policy or None)) if rows is None else rows)
    return describe(now, project, year, policy)


def prices(rows: Tables) -> list[float]:
    return [r["value"] for r in rows["prices"]]


# ── by hand ───────────────────────────────────────────────────────────────────


def test_price_and_income_by_hand() -> None:
    """Coal serves 80 MW at 30; at 150 MW gas is needed, at 70.

    Mean over the year: (100 (12 x 30 + 12 x 70) + 265 (24 x 30)) / (365 x 24) = 310,800 / 8,760 = 35.4795.
    Solar with half its capacity: 4,380 MWh per MW at that price. Its yearly cost at 5 % over 20 years: 100,000 x 0.0802426 = 8,024.26 per MW,
    so it needs 8,024.26 / 4,380 = 1.83202.
    """
    tables = small()
    found = look_ahead(tables, step(2031))
    assert list(found.years.items()) == [(2032, ["sun", "atom"])]
    assert prices(found.tables) == pytest.approx([30, 70, 30, 30])
    assert [r["set_by"] for r in found.tables["prices"]] == ["coal", "gas", "coal", "coal"]
    assert [(r["start"], r["end"], r["weight"], r["stage"]) for r in found.tables["step"]] == [
        ("2032-01-01 00:00", "2032-01-01 12:00", 100, "ST"), ("2032-01-02 00:00", "2032-01-02 12:00", 265, "ST")]
    got = read(tables, "sun", rows=found.tables)
    assert got["outlook"]["years"] == [2032] and got["outlook"]["market_price"] == pytest.approx(310800 / 8760)
    assert got["numbers"]["needed_price"] == pytest.approx(100000 * 0.05 / (1 - 1.05**-20) / 4380)
    first = got["cash_flow_at_expected_price"][0]
    assert first["cfads"] == pytest.approx(4380 * 310800 / 8760)

    [year] = figures(tables, found, hourly=True)
    assert year["prices"] == [{"place": None, "mean": pytest.approx(310800 / 8760, abs=1e-6), "lowest": 30, "highest": 70, "hours": 8760}]
    assert {r["asset"]: r["share"] for r in year["set_by"]} == pytest.approx({"coal": 1 - 1200 / 8760, "gas": 1200 / 8760}, abs=1e-6)
    sold = {r["carrier"]: r["sold_share"] for r in year["technologies"]}
    demand = 8760 / 8784  # 2032 is a leap year: the same energy over more hours
    assert sold["gas"] == pytest.approx(1200 * (150 * demand - 100) / (100 * 8760), abs=1e-6)
    assert len(year["hourly"]) == 4 and year["shortage_mwh"] == 0


def test_every_day_and_other_years() -> None:
    tables = small(**{DAYS: [{"weight": 1}]})
    assert [d[3] for d in chosen_days(tables, 2031)] == [1, 1]
    found = look_ahead(tables, step(2031), [2033, 2031])
    assert list(found.fleets) == [2031, 2033] and prices(found.tables) == pytest.approx([30, 70, 30, 30] * 2)
    with pytest.raises(ExchangeError, match="2030 is before 2031"):
        look_ahead(tables, step(2031), [2030])


# ── the same as real days ─────────────────────────────────────────────────────


def _run_of_days(tables: Tables, folder: Path, monkeypatch: pytest.MonkeyPatch, offers: bool) -> Tables:
    """A real year of the clock in which every company offers its cost and nothing fails."""
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(folder))
    sheets = {k: v for k, v in tables.items() if k != "state_assets"} | {"RAGNAROK_SimProjects": []}
    costs = {"coal": 30, "gas": 70}
    sheets["RAGNAROK_Sim_decisions"] = [
        {"step": n, "actor": "Old", "kind": "offer", "subject": g, "quantity": 100, "unit": "MW", "price": c} for n in (3, 4) for g, c in costs.items()] if offers else []
    settings = {"fromYear": 2031, "toYear": 2031, "days": "all", "seed": 7, "actors": "table"}
    store = RunStore.create("days", sheets, {"title": "days", "session": "t", "settings": settings, "steps": 0})
    sim = Simulation(sheets, settings, resolve(sheets, "table"), "days", history=store.history)
    while not sim.finished:
        before = sim.state
        store.save(sim.advance(), before, sim.state, 0.0)
    return store.history(2031, 2031)


BATTERY = {"storage_units": [{"name": "battery", "bus": "A", "carrier": "battery", "owner": "Old", "p_nom": 20, "max_hours": 24, "efficiency_store": 0.9,
                              "efficiency_dispatch": 0.9, "state_of_charge_initial": 0}]}


@pytest.mark.parametrize("offers", [False, True])
def test_all_days_give_the_prices_of_a_real_run_at_cost(offers: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Under both offer rules, with a battery that carries energy from one day to the next."""
    market = [*small()["RAGNAROK_SimMarket"], {"name": "buyer", "value": "Town"}] + ([{"name": "offer_rule", "value": "offer"}] if offers else [])
    market += [{"name": "lookahead_hours", "value": 12}]
    tables = small((80, 90, 80, 115), RAGNAROK_SimMarket=market, **{DAYS: [{"weight": 1}]}, **BATTERY)
    tables["state_assets"].append({"asset": "battery", "component": "storage_units", "actor": "Old", "status": "running", "mw": 20})
    real = _run_of_days(tables, tmp_path, monkeypatch, offers)
    ahead = look_ahead(tables, step(2031), [2031]).tables
    assert any(r["asset"] == "battery" and r["mw"] < -1 for r in ahead["dispatch"])
    for name, key in (("prices", ("name", "snapshot")), ("dispatch", ("asset", "snapshot"))):
        a, b = ({tuple(r[k] for k in key): r for r in rows[name]} for rows in (real, ahead))
        assert a.keys() == b.keys() and a
        for k, r in b.items():
            for column, value in r.items():
                assert a[k][column] == (pytest.approx(value, abs=1e-6) if isinstance(value, float) else value), (k, column)


@pytest.mark.parametrize("terms", ["real", "nominal"])
def test_finance_makes_the_same_of_an_outlook_and_of_real_days(terms: str) -> None:
    """The same fleet and use last year as in the start-up year: the finance is the same number for number, inflation and in-merit sale included."""
    tables = small(RAGNAROK_SimOutlooks=[{"applies_to": "all", "price": "last_year", "sells": "in_merit", "curtailment": "bus", "building": "ignored"}])
    tables["RAGNAROK_SimFinance"][0] |= {"terms": terms} | ({"inflation": 0.02, "money_year": 2031} if terms == "nominal" else {})
    for p, lead in zip(tables["RAGNAROK_SimProjects"], (2, 2)):
        p |= {"lead_years": lead, "variable_cost": 35}
    ahead = outlook(tables, step(2031))  # 2033, no leap year
    past = {
        name: [{k: v.replace("2033", "2030") if isinstance(v, str) else v for k, v in r.items()} for r in rows] for name, rows in ahead.items()}
    a, b = (read(tables, "atom", rows=rows) for rows in (ahead, past))
    assert (a["outlook"].pop("years"), b["outlook"].pop("years")) == ([2033], [2030])
    assert a == b and a["outlook"]["sold_share"] == pytest.approx(1200 / 8760)


# ── what moves the price ──────────────────────────────────────────────────────


def test_a_cheap_plant_on_its_way_lowers_the_price_and_one_that_retires_raises_it() -> None:
    before = prices(outlook(small(), step(2031)))
    atom = asset("atom", status="building", decided_year=2030, online_year=2032, project="atom")
    coming = small()
    coming["state_assets"].append(atom)
    assert prices(outlook(coming, step(2031))) == pytest.approx([5, 30, 5, 5]) and before == pytest.approx([30, 70, 30, 30])
    coming["state_assets"][-1] = atom | {"online_year": 2033}
    assert prices(outlook(coming, step(2031))) == before  # comes a year too late
    going = small()
    going["state_assets"][0]["retire_year"] = 2032
    going["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    assert prices(outlook(going, step(2031))) == pytest.approx([70, 3000, 70, 70])


def test_plants_wait_for_their_turn_as_they_do_in_the_run() -> None:
    """60 MW may begin a year: the second plant begins in 2032 and is online a year later. Every year equals what finance itself would do."""
    tables = small(RAGNAROK_SimBuildLimits=[{"kind": "building", "applies_to": "all", "mw": 60}])
    tables["state_assets"] += [asset(n, status="waiting", mw=60, decided_year=2030, project="atom") for n in ("atom", "atom 2")]
    tables["RAGNAROK_SimProjects"][1]["max_mw"] = 120
    own = {y: {a["asset"]: a["status"] for a in rows} for y, rows in fleets(tables, 2031, 2033)}
    assert own[2032] == {"coal": "running", "gas": "running", "atom": "running", "atom 2": "building"} and own[2033]["atom 2"] == "running"
    tables["RAGNAROK_SimOutlooks"][0]["price"] = "stated"
    tables["RAGNAROK_SimOutlookValues"] = [{"applies_to": "all", "year": y, "price": 50} for y in range(2031, 2036)]
    state = dict(tables)
    for year in (2031, 2032, 2033):
        state |= {k: v for k, v in run(state, step(year)).items() if k != "seen"}
        assert {a["asset"]: a["status"] for a in state["state_assets"]} == own[year]
    assert {a["asset"] for a in tables["state_assets"] if a["status"] == "waiting"} == {"atom", "atom 2"}  # the input is not changed


def test_a_carbon_price_raises_the_price() -> None:
    """50 per tonne: coal 30 + 50 x 0.9 = 75, gas 70 + 50 x 0.4 = 90, both at an efficiency of 1."""
    tables = small()
    tables["RAGNAROK_SimPolicies"][0]["from_year"] = 2032  # in force in the start-up year, not yet in that of the decision
    assert prices(outlook(tables, step(2031, "tax"))) == pytest.approx([75, 90, 75, 75])


def test_a_capacity_payment_changes_income_and_not_the_price() -> None:
    paid = small(RAGNAROK_SimContracts=[{"contract": "cap", "kind": "capacity", "seller": "New", "buyer": "outside", "subject": "sun", "price": 4000, "price_unit": "currency/MW/year"}])
    a, b = outlook(small(), step(2031)), outlook(paid, step(2031))
    assert a == b
    without, given = read(small(), "sun", rows=a), read(paid, "sun", rows=b)
    assert given["numbers"]["expected_price"] == without["numbers"]["expected_price"]
    assert given["cash_flow_at_expected_price"][0]["cfads"] - without["cash_flow_at_expected_price"][0]["cfads"] == pytest.approx(4000)
    assert "a capacity contract is stated" in " ".join(remarks(paid, look_ahead(paid, step(2031))))


def test_a_plant_in_the_outlook_is_not_counted_again() -> None:
    """``building = counted`` lowers the price only by what was decided after the outlook was made."""
    tables = small(RAGNAROK_SimOutlooks=[{"applies_to": "all", "price": "last_year", "sells": "available", "curtailment": "ignored", "building": "counted", "building_effect": 0.1}])
    tables["RAGNAROK_SimProjects"][1]["max_mw"] = 300
    tables["state_assets"] += [asset("atom", status="building", mw=50, decided_year=2030, online_year=2032, project="atom"),
                               asset("atom late", status="building", mw=50, decided_year=2030, online_year=2032, project="atom", component="generators")]
    ahead = outlook(tables, step(2031))
    assert read(tables, "atom", rows=ahead)["outlook"]["price_change_by_building"] == 0
    tables["state_assets"].append(asset("atom 2031", status="building", mw=40, decided_year=2031, online_year=2032, project="atom"))
    assert read(tables, "atom", rows=ahead)["outlook"]["price_change_by_building"] == pytest.approx(-4)
    # A plant that was known and waits behind the others is not counted either: the outlook left it out because it comes later.
    tables["state_assets"][-1] = asset("atom 2031", status="waiting", mw=40, decided_year=2030, project="atom")
    assert read(tables, "atom", rows=ahead)["outlook"]["price_change_by_building"] == 0


# ── the rules of the market ───────────────────────────────────────────────────


def test_offers_at_cost_keep_to_the_cap() -> None:
    tables = small()
    tables["RAGNAROK_SimMarket"] += [{"name": "offer_rule", "value": "offer"}, {"name": "price_cap", "value": 50}]
    with pytest.raises(ExchangeError, match=r"price outlook of 2032 for decisions in 2031: gas offers its cost.*State offer_above_cap"):
        outlook(tables, step(2031))
    tables["RAGNAROK_SimMarket"].append({"name": "offer_above_cap", "value": "at_cost"})
    assert prices(outlook(tables, step(2031))) == pytest.approx([30, 70, 30, 30])
    day = {"step": 3, "stage": "ST", "start": TIMES[0], "end": TIMES[1], "run": "t", "seed": 1}
    with pytest.raises(ExchangeError, match="has no offer with a price"):  # a real day still needs the offers
        solve_day(tables | {"decisions": []}, day)


def test_pay_as_offered_is_said_in_a_note() -> None:
    tables = small()
    tables["RAGNAROK_SimMarket"] += [{"name": "offer_rule", "value": "offer"}, {"name": "payment_rule", "value": "as_offered", "from_date": "2032-01-01"}]
    said = " ".join(remarks(tables, look_ahead(tables, step(2031))))
    assert "as_offered in 2032" in said and "each plant would be paid only its variable cost" in said and "neither a capacity contract nor a shortage price" in said


def test_a_shortage_needs_a_stated_price() -> None:
    tables = small((80, 250, 80, 80))
    with pytest.raises(ExchangeError, match=r"price outlook of 2032 for decisions in 2031.*shortage_value"):
        outlook(tables, step(2031))
    tables["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    found = look_ahead(tables, step(2031))
    assert prices(found.tables) == pytest.approx([30, 3000, 30, 30])
    [year] = figures(tables, found)
    assert year["shortage_mwh"] == pytest.approx(1200 * (250 * 8760 / 8784 - 200)) and any(r["asset"] == "shortage" for r in year["set_by"])
    assert "load is not met in 1" in " ".join(remarks(tables, found))


def test_zonal_prices_name_the_plant_that_sets_them() -> None:
    """A line of 20 MW between coal and the load at B: gas at B sets the price there, coal at A the price of A."""
    tables = small()
    tables["buses"].append({"name": "B"})
    tables["lines"] = [{"name": "ab", "bus0": "A", "bus1": "B", "s_nom": 20, "x": 0.1, "r": 0.01}]
    tables["generators"][1] |= {"bus": "B", "p_nom": 200}
    tables["state_assets"][1]["mw"] = 200
    tables["RAGNAROK_SimSites"][0]["bus"] = "B"
    tables["RAGNAROK_SimMarket"][0]["value"] = "zonal"
    found = look_ahead(tables, step(2031))
    [year] = figures(tables, found)
    assert {(p["place"], p["mean"]) for p in year["prices"]} == {("A", 30), ("B", 70)}
    assert {(r["place"], r["asset"], r["share"]) for r in year["set_by"]} == {("A", "coal", 1), ("B", "gas", 1)}
    assert read(tables, "sun", rows=found.tables)["outlook"]["market_price"] == pytest.approx(30)


# ── what is missing ───────────────────────────────────────────────────────────


def test_days_are_asked_for_and_never_chosen() -> None:
    tables = small(**{DAYS: []})
    assert "RAGNAROK_SimOutlookDays: no rows" in lacking(tables, 2031)[0]
    with pytest.raises(ExchangeError, match="RAGNAROK_SimOutlookDays: no rows"):
        outlook(tables, step(2031))
    for rows, said in (
        ([{"weight": 1}, {"from": "01-01", "to": "01-02", "weight": 1}], "row 1: from and to are blank"),
        ([{"from": "01-01", "weight": 1}], "row 1: to is ''"),
        ([{"from": "01-01", "to": "01-02", "weight": 0}], "row 1: weight must be above 0"),
        ([{"from": "01-01", "to": "01-03", "weight": 1}], "RAGNAROK_SimOutlookDays: snapshots: period 1"),
        ([{"from": "01-01", "to": "01-02", "weight": 1}, {"from": "01-02", "to": "01-02", "weight": 1}], "rows 1 and 2 share days"),
    ):
        assert said in lacking(small(**{DAYS: rows}), 2031)[0]
    assert lacking(small(), 2031) == []


def test_no_day_is_solved_when_no_project_needs_a_price() -> None:
    tables = small(**{DAYS: []}, RAGNAROK_SimOutlooks=[{"applies_to": "all", "price": "stated", "sells": "available", "curtailment": "ignored", "building": "ignored"}])
    assert outlook(tables, step(2031)) == {"prices": [], "dispatch": [], "step": []} and lacking(tables, 2031) == [] and remarks(tables, look_ahead(tables, step(2031))) == []
    assert len(reading.lacking(tables, 2031, {}, outlook=True)) == 2  # a stated price is still asked for
    tables = small()
    assert reading.lacking(tables, 2031, {}, outlook=True) == [] and len(reading.lacking(tables, 2031, {})) == 2
    tables["state_assets"] += [asset("sun", mw=10), asset("atom")]  # both complete; a blank project is the one of the same name
    assert outlook(tables, step(2031))["prices"] == []


def test_the_29th_of_february_is_only_in_leap_years() -> None:
    times = [f"2032-{d} {h}" for d in ("02-28", "02-29") for h in ("00:00", "12:00")]
    tables = small(snapshots=[{"snapshot": t, "generators": 12, "objective": 12, "stores": 12} for t in times],
                   RAGNAROK_SimShapes=[{"snapshot": t, "s": v} for t, v in zip(times, (80, 150, 80, 80))], **{DAYS: [{"from": "02-28", "to": "02-29", "weight": 3}]})
    assert [r["start"][:10] for r in outlook(tables, step(2032))["step"]] == ["2033-02-28"]
    tables[DAYS] = [{"from": "02-29", "to": "02-29", "weight": 1}]
    with pytest.raises(ExchangeError, match="only 29 February is stated, which 2033 does not have"):
        outlook(tables, step(2032))


# ── the clock's call and the route ────────────────────────────────────────────


def test_the_yearly_finance_step_reads_it_before_and_after_the_decisions() -> None:
    """As the clock would call it: once for what the companies see, once with their decisions, on the same rows."""
    tables, now = small(), step(2031)
    tables |= outlook(tables, now)
    tables["step"] = [*tables["step"], now]
    seen = {(r["name"], r["item"]): (r["value"], r["time"]) for r in run_part("project_finance", run, tables, now)["seen"]}
    assert seen["expected_price", "sun"] == (pytest.approx(310800 / 8760), 2032)
    decided = [{"step": 1, "actor": "New", "kind": "build", "subject": "sun", "quantity": 10, "unit": "MW"}]
    after = run_part("project_finance", run, tables | {"decisions": decided}, now)
    assert [(a["asset"], a["status"], a["online_year"]) for a in after["state_assets"] if a["asset"] == "sun"] == [("sun", "building", 2032)]


def test_the_api_shows_prices_and_names_what_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.app.session import model_store

    sheets = {k: v for k, v in small().items() if k != "state_assets"}
    monkeypatch.setattr(model_store, "load_full_model", lambda session: sheets)
    monkeypatch.setattr(model_store, "get_app_state", lambda session: {"ragnarok:market:settings": '{"seriesYear": 2031, "policy": "tax"}'})
    client = TestClient(app)

    def ask(**body: Any) -> Any:
        return client.post("/api/market/price-outlook", json={"year": 2032, **body})

    got = ask().json()
    assert got["policy"] == "tax" and [y["year"] for y in got["years"]] == [2033] and "hourly" not in got["years"][0]
    assert {p["project"]: p["start_year"] for p in got["projects"]} == {"sun": 2033, "atom": 2033}
    plain = ask(policy="", hourly=True, years=[2034]).json()
    assert plain["years"][0]["prices"][0]["highest"] == 70 and len(plain["years"][0]["hourly"]) == 4
    assert plain["projects"] == [] and "2033 too" in plain["notes"][-1]
    wrong = ask(tables={DAYS: []})
    assert wrong.status_code == 422 and "RAGNAROK_SimOutlookDays: no rows" in wrong.json()["detail"]
