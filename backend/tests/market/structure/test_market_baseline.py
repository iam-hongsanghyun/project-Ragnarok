"""The two optimisation baselines: cases solved by hand, a stand-in for the clock, the periods against all hours, and the comparison."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.exchange import ExchangeError, Row, Tables, run_part
from backend.app.main import app
from backend.market.market.companies.project_finance import run as finance
from backend.market.structure.stages.market_baseline.compare import compare
from backend.market.structure.stages.market_baseline.results import InMemory
from backend.market.structure.stages.market_baseline.solve import Task, check_hours, solve
from backend.market.structure.stages.market_baseline.ways import (
    decide_year,
    run_whole,
    run_yearly,
)


def annuity(rate: float, years: int) -> float:
    return rate / (1 - (1 + rate) ** -years)


#: Yearly cost of the project ``new`` below (currency/MW/yr): 5 % over 20 years and the fixed cost.
NEW = 2_000_000 * annuity(0.05, 20) + 20_000
FULL = 8760.0


def settings(**more: Any) -> list[Row]:
    rows = {"time": "all", "series_year": 2030, "demand": "uses", "retirement": "none", "project_cost": "policy", "discount_rate": 0.05, "last_year": 2034} | more
    return [{"name": k, "value": v} for k, v in rows.items() if v is not None]


def system(**more: list[Row]) -> Tables:
    """One place with 100 MW of flat use, gas of 100 MW at 100, and a project of 50 MW that runs always and costs nothing to run.

    A MW of it saves 100 * 8760 = 876,000 a year and costs ``NEW`` = 180,485.
    """
    times = ["2030-01-01 00:00", "2030-07-01 00:00"]
    base: Tables = {
        "snapshots": [{"snapshot": t, "objective": FULL / 2, "stores": FULL / 2, "generators": FULL / 2} for t in times],
        "buses": [{"name": "A"}],
        "generators": [{"name": "gas", "bus": "A", "carrier": "gas", "owner": "G", "p_nom": 200, "marginal_cost": 100}],
        "RAGNAROK_SimActors": [{"actor": "G", "type": "generator"}, {"actor": "E", "type": "entrant"}, {"actor": "C", "type": "consumer"},
                               {"actor": "T", "type": "grid"}],
        "RAGNAROK_SimSites": [{"site": "town", "actor": "C", "bus": "A"}],
        "RAGNAROK_SimDemands": [{"demand": "use", "site": "town", "use": "homes", "annual_mwh": 100 * FULL, "shape": "flat"}],
        "RAGNAROK_SimShapes": [{"snapshot": t, "flat": 1} for t in times],
        "RAGNAROK_SimProjects": [project("new")],
        "RAGNAROK_SimFinance": [{"finance": "plain", "base_rate": 0.05, "spread": 0, "max_debt_share": 0, "dscr": 1.3, "tenor_years": 10, "equity_return": 0.05,
                                 "tax_rate": 0, "terms": "real"}],
        "RAGNAROK_SimOutlooks": [{"applies_to": "all", "price": "last_year", "sells": "available", "curtailment": "ignored", "building": "ignored"}],
        "RAGNAROK_SimMarket": [{"name": "price_rule", "value": "uniform"}, {"name": "constrained_on", "value": "cost"}, {"name": "constrained_off", "value": "none"}],
        "RAGNAROK_SimBaseline": settings(),
    }
    return copy.deepcopy(base | more)


def project(name: str, **more: Any) -> Row:
    return {"project": name, "actor": "entrant", "carrier": "new", "bus": "A", "max_mw": 50, "capex": 2_000_000, "connection_cost": 0, "fixed_cost": 20_000,
            "variable_cost": 0, "availability": 1.0, "lead_years": 2, "life_years": 20, "finance": "plain"} | more


def path(*rows: tuple[int, float, int | None]) -> list[Row]:
    """(year, MW of flat use, year from which it is known)"""
    return [{"demand": "use", "year": y, "annual_mwh": mw * (8784 if y % 4 == 0 else 8760)} | ({} if k is None else {"known_from": k}) for y, mw, k in rows]


def step(year: int, policy: str = "") -> Row:
    return {"step": year, "stage": "LT", "start": f"{year}-01-01", "end": f"{year}-12-31", "run": "t", "policy": policy, "seed": 1}


def play(sheets: Tables, way: Callable[[Tables, Row], Tables], first: int, last: int,
         kept: dict[int, list[Row]] | None = None) -> tuple[dict[tuple[str, str, int], float], Tables]:
    """Stand-in for the clock over the LT steps: finance, the way in the place of the actors, finance with the decisions."""
    state: Tables = {"state_assets": [], "state_loans": [], "state_memory": []}
    for sheet in ("generators", "lines"):
        state["state_assets"] += [{"asset": r["name"], "component": sheet, "actor": r["owner"], "status": "running", "mw": r.get("p_nom", r.get("s_nom"))}
                                  for r in sheets.get(sheet, []) if "owner" in r]
    found = {}
    for year in range(first, last + 1):
        now, books = step(year), {k: v for k, v in sheets.items() if not k.startswith("RAGNAROK_Sim_")}
        prices = [{"name": "smp", "snapshot": f"{year - 1}-{t}", "value": 50} for t in ("01-01 00:00", "07-01 00:00")]
        given = run_part("project_finance", finance, books | state | {"prices": prices}, now)
        state |= {k: v for k, v in given.items() if k.startswith("state_")}
        actors = {k: v for k, v in books.items() if k.startswith("RAGNAROK_Sim")}  # what the clock lets actors see
        said = run_part("actors", (way.with_sheets(books) if hasattr(way, "with_sheets") else way), actors | state | {"step": [now], "seen": given.get("seen", [])}, now)
        state["state_memory"] = [r for r in state["state_memory"] if r["name"] not in {x["name"] for x in said["state_memory"]}] + said["state_memory"]
        given = run_part("project_finance", finance, books | state | {"prices": prices, "decisions": said["decisions"]}, now)
        state |= {k: v for k, v in given.items() if k.startswith("state_")}
        found |= {(r["kind"], r["subject"], year): r["quantity"] for r in said["decisions"] if r["kind"] != "annual_demand"}
        assert all(r["reason"] for r in said["decisions"])
        if kept is not None:
            kept[year] = copy.deepcopy(state["state_assets"])
    return found, state


# ── projects ───────────────────────────────────────────────────────────────────
def test_a_project_is_decided_its_lead_time_ahead_and_not_twice() -> None:
    choice, answers = decide_year(system(), 2030)
    assert choice == pytest.approx({("build", "new", 2030): 50}) and list(answers) == [2032]
    year = answers[2032].years[2032]
    H = 8784
    assert year["new_plants_cost"] == pytest.approx(50 * NEW, rel=1e-6)
    assert year["generation_mwh"] == pytest.approx({"gas": 100 * FULL - 50 * H, "new": 50 * H}, rel=1e-6)
    found, state = play(system(), run_yearly, 2030, 2033)
    assert found == pytest.approx({("build", "new", 2030): 50})
    assert [a["status"] for a in state["state_assets"] if a.get("project") == "new"] == ["running"]


def test_a_project_that_costs_more_than_it_saves_is_not_built() -> None:
    dear = 876_000 / annuity(0.05, 20)  # with the fixed cost on top it is dearer than the gas it saves
    assert decide_year(system(RAGNAROK_SimProjects=[project("new", capex=dear)]), 2031)[0] == {}


def test_without_surprises_both_ways_decide_the_same() -> None:
    limits = [{"kind": "building", "applies_to": "new", "mw": 20}]
    sheets = system(RAGNAROK_SimBuildLimits=limits)
    whole, _ = play(sheets, run_whole, 2030, 2034)
    yearly, _ = play(sheets, run_yearly, 2030, 2034)
    want = {("build", "new", 2030): 20, ("build", "new", 2031): 20, ("build", "new", 2032): 10}
    assert whole == pytest.approx(want) and yearly == pytest.approx(want)


def test_the_yearly_way_errs_where_the_future_is_not_what_it_seemed() -> None:
    """In 2030 use of 100 MW is known for all years; in 2031 it turns out to be 10 MW from 2032 on. 40 of the 50 MW stand idle."""
    years = [(y, 100, None) for y in range(2030, 2035)] + [(y, 10, 2031) for y in range(2032, 2035)]
    sheets = system(RAGNAROK_SimDemandPath=path(*years))
    assert play(sheets, run_yearly, 2030, 2034)[0] == pytest.approx({("build", "new", 2030): 50})
    assert play(sheets, run_whole, 2030, 2034)[0] == pytest.approx({("build", "new", 2030): 10})


def test_a_longer_lead_time_waits_for_what_is_decided_first() -> None:
    """``quick`` (1 year, dear) and ``slow`` (3 years, cheap): the slow one is decided for 2033 knowing that both could stand then."""
    quick = project("quick", lead_years=1, max_mw=100, capex=6_000_000)
    sheets = system(RAGNAROK_SimProjects=[quick, project("slow", lead_years=3, max_mw=100)])
    choice, answers = decide_year(sheets, 2030)
    assert choice == pytest.approx({("build", "quick", 2030): 100, ("build", "slow", 2030): 0}, abs=1e-6) or choice == pytest.approx({("build", "quick", 2030): 100})
    assert list(answers) == [2031, 2033]


# ── plants that close ──────────────────────────────────────────────────────────
def test_a_plant_nobody_needs_closes_and_a_needed_one_stays() -> None:
    old = {"name": "old", "bus": "A", "carrier": "oil", "owner": "G", "p_nom": 150, "marginal_cost": 120, "fom_cost": 10_000}
    sheets = system(RAGNAROK_SimBaseline=settings(retirement="whole", retire_years=1), RAGNAROK_SimProjects=[])
    sheets["generators"][0]["fom_cost"] = 10_000
    sheets["generators"].append(old)
    for way in (run_whole, run_yearly):
        found, state = play(sheets, way, 2030, 2032)
        assert found == {("retire", "old", 2030): 150}
        assert {a["asset"]: a["status"] for a in state["state_assets"]} == {"gas": "running", "old": "retired"}
    sheets["RAGNAROK_SimDemands"][0]["annual_mwh"] = 250 * FULL
    assert decide_year(sheets, 2030)[0] == {}
    sheets["generators"][1].pop("fom_cost")
    with pytest.raises(ExchangeError, match="generators, row 2: fom_cost is blank"):
        decide_year(sheets, 2030)


# ── lines ──────────────────────────────────────────────────────────────────────
def two_places(capex: float, **more: Any) -> Tables:
    """Coal at 40 in N, gas at 80 and all use in S, and a line of 60 MW: a MW more saves 40 * 8760 = 350,400 a year."""
    spec = {"line": "ns", "actor": "T", "max_mw": 200, "capex": capex, "fixed_cost": 0, "rate": 0.05, "life_years": 20, "lead_years": 1} | more
    return system(
        buses=[{"name": "N"}, {"name": "S"}], lines=[{"name": "ns", "bus0": "N", "bus1": "S", "s_nom": 60, "x": 0.1, "owner": "T"}],
        generators=[{"name": "coal", "bus": "N", "carrier": "coal", "owner": "G", "p_nom": 300, "marginal_cost": 40},
                    {"name": "gas", "bus": "S", "carrier": "gas", "owner": "G", "p_nom": 300, "marginal_cost": 80}],
        RAGNAROK_SimSites=[{"site": "town", "actor": "C", "bus": "S"}], RAGNAROK_SimProjects=[], RAGNAROK_SimLines=[spec],
        RAGNAROK_SimDemandPath=path(*((y, 100, None) for y in range(2030, 2035))))  # the same MW in a leap year


def test_a_dear_line_stays_and_a_cheap_one_ends_the_congestion() -> None:
    worth = 40 * FULL / annuity(0.05, 20)
    for way in (run_whole, run_yearly):
        assert play(two_places(worth * 1.01), way, 2030, 2032)[0] == {}
        found, state = play(two_places(worth * 0.9), way, 2030, 2032)
        assert found == pytest.approx({("expand_line", "ns", 2030): 40})
        assert next(a["mw"] for a in state["state_assets"] if a["asset"] == "ns") == pytest.approx(100)
    year = decide_year(two_places(1.0), 2030)[1][2031].years[2031]
    assert year["generation_mwh"] == pytest.approx({"coal": 100 * FULL}, abs=1)


def test_the_stated_plan_of_a_line_is_the_least() -> None:
    sheets = two_places(1e9)
    sheets["RAGNAROK_SimLinePlan"] = [{"line": "ns", "year": 2032, "mw": 15}]
    for way in (run_whole, run_yearly):
        assert play(sheets, way, 2030, 2033)[0] == pytest.approx({("expand_line", "ns", 2031): 15})
    sheets["RAGNAROK_SimLinePlan"][0]["year"] = 2030
    with pytest.raises(ExchangeError, match="RAGNAROK_SimLinePlan, row 1"):
        decide_year(sheets, 2030)


# ── hours, demand, policy ──────────────────────────────────────────────────────
def two_days(**more: Any) -> Tables:
    """Day 1 has wind for all use and more, day 2 none. A store of 50 MW and 12 h without losses could carry 600 MWh over."""
    times = [f"2030-01-0{d} {h}:00" for d in (1, 2) for h in ("00", "12")]
    return system(
        snapshots=[{"snapshot": t, "objective": 12, "stores": 12, "generators": 12} for t in times],
        RAGNAROK_SimShapes=[{"snapshot": t, "flat": 1, "peak": 1 if "01-01" in t else 3} for t in times], RAGNAROK_SimProjects=[],
        generators=[{"name": "gas", "bus": "A", "carrier": "gas", "owner": "G", "p_nom": 200, "marginal_cost": 100},
                    {"name": "wind", "bus": "A", "carrier": "wind", "owner": "G", "p_nom": 150, "marginal_cost": 0}],
        storage_units=[{"name": "store", "bus": "A", "carrier": "battery", "owner": "G", "p_nom": 50, "max_hours": 12}],
        **{"generators-p_max_pu": [{"snapshot": t, "wind": 1 if "01-01" in t else 0} for t in times]}, **more)


def test_the_periods_are_held_against_all_hours() -> None:
    days = [{"from": "01-01", "to": "01-01", "weight": 182.5}, {"from": "01-02", "to": "01-02", "weight": 182.5}]
    sheets = two_days(RAGNAROK_SimBaselinePeriods=days, RAGNAROK_SimBaseline=settings(time="periods", peak_days=0))
    task = Task(sheets, 2030, [2031])
    answer = solve(task)
    found = check_hours(task, answer)[2031]
    dark = 100 * 24 * 182.5
    assert found["expected"]["generation_mwh"]["gas"] == pytest.approx(dark)  # each period ends as it began
    assert found["all_hours"]["generation_mwh"]["gas"] == pytest.approx(dark - 600 * 182.5)
    assert found["difference"]["running_cost"] == pytest.approx(-600 * 182.5 * 100)
    assert any("each storage ends a period as it began it" in n for n in answer.notes)
    sheets["RAGNAROK_SimBaselinePeriods"][0]["weight"] = 100
    with pytest.raises(ExchangeError, match="must stand for the 365 days"):
        solve(task)


def test_the_peak_day_is_built_for_only_when_it_is_stated() -> None:
    days = [{"from": "01-01", "to": "01-01", "weight": 365}]
    sheets = two_days(RAGNAROK_SimBaselinePeriods=days, RAGNAROK_SimBaseline=settings(time="periods", peak_days=0))
    sheets["RAGNAROK_SimDemands"][0]["shape"] = "peak"
    out = solve(Task(sheets, 2030, [2031]))
    assert (out.years[2031]["peak_mw"], out.years[2031]["peak_solved_mw"]) == pytest.approx((150, 50))
    assert any("State peak_days" in n for n in out.notes)
    sheets["RAGNAROK_SimBaseline"] = settings(time="periods", peak_days=1)
    out = solve(Task(sheets, 2030, [2031]))
    assert out.years[2031]["peak_solved_mw"] == pytest.approx(150)
    assert sum(out.years[2031]["generation_mwh"].values()) == pytest.approx(50 * 24 * 364 + 150 * 24)


def test_a_carbon_price_of_the_policy_changes_the_choice_and_is_no_cost_of_the_system() -> None:
    """A MW of the project saves 100 * 8760 a year; it costs a little more. With 0.5 t/MWh and 20 currency/t it saves 110 * 8760."""
    capex = (105 * FULL - 20_000) / annuity(0.05, 20)
    sheets = system(RAGNAROK_SimProjects=[project("new", capex=capex, co2=0)], carriers=[{"name": "gas", "co2_emissions": 0.5}, {"name": "new", "co2_emissions": 0}],
                    RAGNAROK_SimDemandPath=path((2033, 100, None)),
                    RAGNAROK_SimPolicies=[{"policy": "carbon", "instrument": "carbon_price", "applies_to": "all", "value": 20, "unit": "currency/t"}])
    assert decide_year(sheets, 2031)[0] == {}
    choice, answers = decide_year(sheets, 2031, "carbon")
    assert choice == pytest.approx({("build", "new", 2031): 50})
    year = answers[2033].years[2033]
    assert year["emissions_t"] == pytest.approx(0.5 * 50 * FULL) and year["carbon_payments"] == pytest.approx(20 * 0.5 * 50 * FULL)
    assert year["running_cost"] == pytest.approx(100 * 50 * FULL)


def test_use_that_cannot_be_served_stops_unless_it_has_a_price() -> None:
    sheets = system(RAGNAROK_SimProjects=[], RAGNAROK_SimDemandPath=path((2031, 250, None)))
    with pytest.raises(ExchangeError, match="State shortage_value"):
        solve(Task(sheets, 2030, [2031]))
    sheets["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    year = solve(Task(sheets, 2030, [2031])).years[2031]
    assert year["shortage_mwh"] == pytest.approx(50 * FULL) and year["shortage_cost"] == pytest.approx(3000 * 50 * FULL)


def test_a_stored_run_gives_every_way_its_hourly_demand() -> None:
    times = ["2030-01-01 00:00", "2030-07-01 00:00"]
    kept = [{"demand": "use", "site": "town", "snapshot": t, "mw": mw, "base_mw": 80} for t, mw in zip(times, (120, 40))]
    sheets = system(RAGNAROK_Sim_demand=kept, RAGNAROK_SimBaseline=settings(demand="run", last_year=2030))
    year = solve(Task(sheets, 2030, [2030])).years[2030]
    assert year["peak_mw"] == 120 and sum(year["generation_mwh"].values()) == pytest.approx(80 * FULL)
    said = run_yearly.with_sheets(sheets)({}, step(2030))["decisions"]
    assert [(r["kind"], r["actor"], r["quantity"]) for r in said] == [("annual_demand", "C", pytest.approx(80 * FULL))]
    sheets["RAGNAROK_SimDemands"][0]["annual_mwh"] = 80 * FULL
    month = {"step": 2, "stage": "MT", "start": times[1], "end": times[1], "run": "t", "seed": 1}
    assert run_yearly(sheets, month)["decisions"] == []
    sheets["RAGNAROK_Sim_demand"][1]["base_mw"] = 40
    assert run_yearly(sheets, month)["decisions"][0]["quantity"] == pytest.approx(40 * 31 * 24)
    day = run_yearly(sheets, {**month, "stage": "ST"})["decisions"]
    assert [(r["kind"], r["place"], r["time"], r["quantity"]) for r in day] == [("demand", "town", times[1], 40)]


@pytest.mark.parametrize(("name", "words"), [("time", "RAGNAROK_SimBaseline: no row with name 'time'"), ("last_year", "no row with name 'last_year'"),
                                             ("retirement", "no row with name 'retirement'"), ("project_cost", "no row with name 'project_cost'")])
def test_a_setting_that_is_not_stated_stops(name: str, words: str) -> None:
    with pytest.raises(ExchangeError, match=words):
        decide_year(system(RAGNAROK_SimBaseline=settings(**{name: None})), 2030)


# ── the three ways side by side ────────────────────────────────────────────────
def results(sheets: Tables, way: Callable[[Tables, Row], Tables] | None, first: int, last: int) -> InMemory:
    """Play a way and dispatch its years by hand: ``new`` first, then gas; the price is 100 while gas runs, else 0. Everything in one place."""
    found: Tables = {"step": [], "dispatch": [], "prices": [], "demand": [], "ledger": [], "shortage": []}
    assets: dict[int, list[Row]] = {}
    _, state = play(sheets, way or (lambda t, s: {"decisions": [], "state_memory": []}), first, last, assets)
    for year in range(first, last + 1):
        new = sum(a["mw"] for a in assets[year] if a.get("project") == "new" and a["status"] == "running")
        use = _use(sheets, year)
        for t in ("01-01 00:00", "07-01 00:00"):
            t = f"{year}-{t}"
            made = {"new": min(new, use), "gas": max(use - new, 0)}
            found["step"].append({"step": len(found["step"]), "stage": "ST", "start": t, "end": t, "weight": 1})
            found["dispatch"] += [{"asset": a, "snapshot": t, "mw": mw, "market_mw": mw, "available_mw": 200 if a == "gas" else new} for a, mw in made.items()
                                  if a == "gas" or new]
            found["prices"].append({"name": "smp", "snapshot": t, "value": 100 if made["gas"] > 0 else 0})
            found["demand"].append({"demand": "use", "site": "town", "snapshot": t, "mw": use, "base_mw": use})
            found["ledger"].append({"time": t[:10], "payer": "C", "receiver": "pool", "reason": "energy", "amount": found["prices"][-1]["value"] * use * FULL / 2})
    return InMemory("run", sheets, found | {"state_memory": state["state_memory"]}, assets, series_year=2030)


def _use(sheets: Tables, year: int) -> float:
    rows = [r for r in sheets["RAGNAROK_SimDemandPath"] if r["year"] == year]
    return max(rows, key=lambda r: r.get("known_from", 0))["annual_mwh"] / (8784 if year % 4 == 0 else 8760)


def test_the_three_ways_side_by_side() -> None:
    """Use falls from 100 to 10 MW in 2033, known from 2032 on. The yearly way has built 50 MW, the whole way 50 too if two dear years pay for it, else 10."""
    capex = (0.45 * 100 * FULL - 20_000) / annuity(0.05, 20)  # a MW costs 45 % of what it saves in a full year
    years = [(y, 100, None) for y in range(2030, 2035)] + [(y, 10, 2032) for y in (2033, 2034)]
    sheets = system(RAGNAROK_SimDemandPath=path(*years), RAGNAROK_SimProjects=[project("new", capex=capex)],
                    RAGNAROK_SimBaseline=settings(curtailed_carriers="new", discount_rate=0))
    sheets["generators"][0]["fom_cost"] = 1_000
    a_mw = 0.45 * 100 * FULL
    # whole: 2032 at 100 MW, 2033 and 2034 at 10 MW. The 11th MW costs 3 * 0.45 and saves 1 full year: not built.
    ways = {"whole": results(sheets, run_whole, 2030, 2034), "yearly": results(sheets, run_yearly, 2030, 2034), "actors": results(sheets, None, 2030, 2034)}
    out = compare(ways)
    built = {w: out["ways"][w]["years"][2034]["capacity_mw"].get("new", 0) for w in ways}
    assert built == pytest.approx({"whole": 10, "yearly": 50, "actors": 0})
    y2032, y2033 = (out["differences"]["foresight"]["years"][y] for y in (2032, 2033))
    assert y2032["system_cost"] == pytest.approx(40 * a_mw - 40 * 100 * 8784, rel=1e-6)
    assert y2033["system_cost"] == pytest.approx(40 * a_mw, rel=1e-6) and y2033["curtailment_mwh"] == pytest.approx(40 * FULL)
    total = out["differences"]["foresight"]["total"]
    assert total["system_cost"] == pytest.approx(120 * a_mw - 40 * 100 * 8784) and total["system_cost"] > 0
    actors = out["differences"]["actors"]["years"][2032]
    assert actors["capacity_mw"] == pytest.approx({"gas": 0, "new": -50}) and actors["running_cost"] == pytest.approx(50 * 100 * 8784)
    base = out["ways"]["actors"]["years"][2031]
    assert base["old_plants_cost"] == 200_000 and base["price"] == 100 and base["consumer_payments"] == pytest.approx(100 * 100 * FULL)
    assert out["ways"]["whole"]["years"][2034]["price"] == 0
    # The solve of 2032 saw the same day as the dispatch: nothing is left of the difference.
    check = out["ways"]["whole"]["expected"][2032]
    assert check["running_cost"]["difference"] == pytest.approx(0, abs=1) and check["peak_solved_mw"] == pytest.approx(100)
    assert any("in another order each would have another share" in n for n in out["notes"])
    assert not any("same use" in n or "same sheets" in n for n in out["notes"])


def test_the_comparison_says_when_the_ground_is_not_the_same() -> None:
    sheets = system(RAGNAROK_SimDemandPath=path(*((y, 100, None) for y in range(2030, 2032))), RAGNAROK_SimBaseline=settings(last_year=2030))
    other = copy.deepcopy(sheets)
    other["RAGNAROK_SimDemandPath"][0]["annual_mwh"] /= 2
    notes = " ".join(compare({"yearly": results(sheets, run_yearly, 2030, 2030), "actors": results(other, None, 2030, 2030)})["notes"])
    assert "do not serve the same use" in notes and "RAGNAROK_SimDemandPath" in notes
    with pytest.raises(ExchangeError, match="at least two ways"):
        compare({"whole": results(sheets, None, 2030, 2030)})


def test_days_that_were_not_simulated_are_filled_up_and_said() -> None:
    sheets = system(RAGNAROK_SimDemandPath=path((2030, 100, None)), RAGNAROK_SimBaseline=settings(last_year=2030))
    runs = {w: results(sheets, None, 2030, 2030) for w in ("yearly", "actors")}
    for name, rows in runs["yearly"]._tables.items():
        runs["yearly"]._tables[name] = rows[:1]
    out = compare(runs)
    assert out["differences"]["actors"]["years"][2030]["running_cost"] == pytest.approx(0)
    assert out["differences"]["actors"]["years"][2030]["consumer_payments"] == pytest.approx(0)
    assert any("are scaled to the 8760 h" in n for n in out["notes"])


# ── routes ─────────────────────────────────────────────────────────────────────
def test_the_api_decides_and_names_what_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.session import model_store

    sheets = system(RAGNAROK_SimBaseline=settings(last_year=2032))
    monkeypatch.setattr(model_store, "load_full_model", lambda session: sheets)
    client = TestClient(app)
    ask = {"way": "whole", "year": 2030, "allHours": True}
    out = client.post("/api/market/baseline/decide", json=ask).json()
    assert [(r["kind"], r["subject"], r["decided_year"], r["actor"]) for r in out["decisions"]] == [("build", "new", 2030, "E")]
    assert set(out["years"]) == {"2030", "2031", "2032"} and out["all_hours"]["2032"]["difference"]["running_cost"] == pytest.approx(0, abs=1)
    missing = client.post("/api/market/baseline/decide", json={**ask, "tables": {"RAGNAROK_SimBaseline": settings(discount_rate=None)}})
    assert missing.status_code == 422 and missing.json()["detail"] == "RAGNAROK_SimBaseline: no row with name 'discount_rate'"
    none = client.post("/api/market/baseline/compare", json={"whole": "a", "yearly": "b"})
    assert none.status_code == 422 and isinstance(none.json()["detail"], str)


def test_a_carrier_or_a_year_the_baseline_cannot_use_is_refused() -> None:
    with pytest.raises(ExchangeError, match="curtailed_carriers names 'wnd', which no plant, project or carrier of the model has; it has gas, new"):
        decide_year(system(RAGNAROK_SimBaseline=settings(curtailed_carriers="wnd")), 2030)
    late = {"sessionId": "none", "way": "yearly", "year": 2099, "tables": system()}
    assert "2099 is after last_year of RAGNAROK_SimBaseline, which is 2034" in TestClient(app).post("/api/market/baseline/decide", json=late).json()["detail"]
