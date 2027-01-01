"""Runs of the clock with optimised and simulated stages in one, by value: against cases by hand, the baselines and a run without a stop.

The model is the one place of ``test_market_baseline``: 100 MW of flat use, gas at 100, and a project of 50 MW that is worth its cost from the first year it can stand (2032).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.optimised import PLANS
from backend.market.structure.stages.market_clock.parts import Parts, resolve
from backend.market.structure.stages.market_clock.runner import Done, Simulation
from backend.market.structure.stages.market_clock.settings import (
    STAGES,
    clean,
    deciding,
    missing,
    optimised,
    running,
)
from backend.market.structure.stages.market_clock.store import RunStore
from backend.market.structure.stages.market_clock.worker import work
from backend.tests.market.structure.test_market_baseline import (
    project,
    settings,
    system,
)
from backend.tests.market.structure.test_market_baseline_clock import PARTS as BASELINES
from backend.tests.market.structure.test_market_baseline_clock import full
from backend.tests.market.structure.test_market_baseline_clock import (
    simulate as baseline,
)

FIRST, LAST = 2030, 2033
#: MW: the use of a year in the hours of a leap year.
LEAP = 100 * 8760 / 8784


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RAGNAROK_MARKET_PARTS", BASELINES)


def company(tables: Tables, step: Row) -> Tables:
    """Companies that build 20 MW in 2030, or what there is room for, whatever a planner would do, and decide nothing else."""
    if step["stage"] != "LT" or not str(step["start"]).startswith("2030"):
        return {"decisions": []}
    room = [r["value"] for r in tables["seen"] if r["name"] == "buildable_mw"]
    return {"decisions": [{"step": step["step"], "actor": "E", "kind": "build", "subject": "new", "time": None, "quantity": min([20, *room]), "unit": "MW", "reason": "its own rule"}]}


def model(**more: Any) -> Tables:
    tables = full(system(RAGNAROK_SimBaseline=settings(last_year=LAST, series_year=None), **more))
    tables["RAGNAROK_Sim_state_accounts"] += [{"actor": a["actor"], "account": "debt", "value": 0, "rate": 0.05} for a in tables["RAGNAROK_SimActors"]]
    tables["RAGNAROK_SimMarket"] = [*tables["RAGNAROK_SimMarket"], {"name": "shortage_sets_price", "value": "yes"}]
    return tables


def on_days(tables: Tables, one: str, two: str) -> Tables:
    """The two days of the model on two others."""
    for r in [*tables["snapshots"], *tables["RAGNAROK_SimShapes"]]:
        r["snapshot"] = r["snapshot"].replace("-07-01", f"-{two}").replace("-01-01", f"-{one}")
    return tables


def two_plants(cap: float | None = None) -> Tables:
    """Coal of 80 MW at 20 with a day of maintenance in the year, and gas of 90 MW at 100."""
    tables = model()
    need = {"maintainable": True, "maintenance_duration": 24, "maintenance_events": 1, "maintenance_pu": 1.0}
    tables["generators"] = [{"name": "gas", "bus": "A", "carrier": "gas", "owner": "G", "p_nom": 90, "marginal_cost": 100},
                            {"name": "coal", "bus": "A", "carrier": "coal", "owner": "G", "p_nom": 80, "marginal_cost": 20} | (need if cap is None else {})]
    if cap is None:  # an outage of the last snapshot before a gap is spread over the gap
        on_days(tables, "01-01", "01-02")
    else:
        tables["RAGNAROK_PeriodBudgets"] = [{"name": f"coal {y}", "measure": "energy", "carrier": "coal", "sense": "<=", "value": cap, "period": str(y)} for y in range(FIRST, LAST + 1)]
    return tables


def chosen(tables: Tables, ways: str, **more: Any) -> dict[str, Any]:
    """``ways``: a letter for each of LT, PASA, MT, ST: ``-`` off, ``o`` optimise, ``s`` simulate."""
    words = {"-": "off", "o": "optimise", "s": "simulate"}
    out = {"fromYear": FIRST, "toYear": LAST, "seriesYear": 2030, "stages": {s: words[w] for s, w in zip(STAGES, ways, strict=True)}, **more}
    out |= {"days": "all"} if ways[3] != "-" else {}
    out = clean(out | ({"seed": 1, "actors": "table"} if deciding(out) else {}))
    assert missing(out) == []
    return out


def ran(tables: Tables, ways: str, name: str | None = None, *, asks: Any = company, stop_after: int | None = None, **more: Any) -> tuple[RunStore, list[Done], Simulation]:
    use = chosen(tables, ways, **more)
    store = RunStore.create(name or ways.replace("-", "x"), tables, {"title": ways, "session": "t", "settings": use, "steps": 0})
    parts = resolve(tables, use.get("actors"), running(use), optimised(use))
    parts = replace(parts, actors=asks) if deciding(use) and asks else parts
    sim, done = Simulation(tables, use, parts, store.run if hasattr(store, "run") else ways, history=store.history), []
    while not sim.finished and (stop_after is None or len(done) < stop_after):
        before = sim.state
        done.append(sim.advance())
        store.save(done[-1], before, sim.state, 0.0)
    return store, done, sim


def rows(store: RunStore, table: str) -> list[Row]:
    return store.page(table, 0, 100_000)["rows"]


def output(store: RunStore) -> dict[tuple[str, str], float]:
    """MWh of each plant in the simulated days of each year; a snapshot lasts 12 h, and ``new 2031`` is a part of ``new``."""
    out: dict[tuple[str, str], float] = defaultdict(float)
    for r in rows(store, "dispatch"):
        out[r["asset"].split()[0], str(r["snapshot"])[:4]] += 12 * r["mw"]
    return out


def balanced(store: RunStore, sim: Simulation) -> None:
    """Every payment is taken from one account and given to another, and the balances are those of the opening and the payments."""
    net: dict[str, float] = defaultdict(float)
    for r in rows(store, "ledger"):
        net[r["payer"]] -= r["amount"]
        net[r["receiver"]] += r["amount"]
    assert net and sum(net.values()) == pytest.approx(0, abs=1e-3)
    cash = {r["actor"]: r["value"] for r in sim.state["tables"]["state_accounts"] if r["account"] == "cash"}
    for actor, value in cash.items():
        assert value - 1e12 == pytest.approx(net[actor], abs=1)


def test_the_example_of_the_user_lt_simulated_pasa_optimised_st_simulated() -> None:
    """The company builds 20 MW. PASA takes coal out for a day of each year, where gas and the new plant carry the use of 100 MW; the other day coal runs."""
    tables = two_plants()
    # the baseline that decides for the companies takes its series year from its own settings, not from the run
    planned = tables | {"RAGNAROK_SimBaseline": [*tables["RAGNAROK_SimBaseline"], {"name": "series_year", "value": 2030}]}
    assert check_inputs(planned, chosen(tables, "so-s") | {"actors": "yearly"})["problems"] == []
    store, _, sim = ran(tables, "so-s", toYear=2032)
    outages = [r for r in rows(store, "decisions") if r["kind"] == "outage"]
    assert len({r["step"] for r in outages}) == 3 and {(r["subject"], r["quantity"]) for r in outages} == {("coal", 80)}
    got = output(store)
    # 2032, with 20 MW of new: a day with coal has 80 of coal and no gas, a day without it 80 of gas.
    assert (got["new", "2032"], got["coal", "2032"], got["gas", "2032"]) == pytest.approx((20 * 48, 80 * 24 - (100 - LEAP) * 24, 80 * 24 - (100 - LEAP) * 24), abs=1)
    assert got["coal", "2030"] == pytest.approx(80 * 24, abs=1) and got["gas", "2030"] == pytest.approx(20 * 24 + 90 * 24, abs=1)
    assert sum(12 * r["actual"] for r in rows(store, "shortage") if str(r["snapshot"]).startswith("2030")) == pytest.approx(10 * 24, abs=1)
    balanced(store, sim)


def test_an_optimised_lt_gives_its_plants_to_simulated_days_and_the_ledger_adds_to_nothing() -> None:
    store, _, sim = ran(model(), "o--s")
    assert [r["quantity"] for r in rows(store, "decisions") if r["kind"] == "build"] == pytest.approx([50])
    got = output(store)
    assert (got["new", "2031"], got["new", "2032"], got["gas", "2032"]) == pytest.approx((0, 50 * 48, (LEAP - 50) * 48), abs=1)
    balanced(store, sim)


def test_all_optimised_is_the_baseline() -> None:
    """The baselines decide as actors and leave the days to the simulated ST; without offers and storage both are the least cost."""
    plan = "yearly"
    way, _, sim = ran(model(), "oooo", ltPlan=plan)
    named = model()
    named["RAGNAROK_SimBaseline"] = settings(last_year=LAST)  # the clock gives its series year to an optimised LT only
    baseline(named, plan, LAST)
    other = RunStore(plan)
    builds = [[(r["subject"], r["quantity"]) for r in rows(s, "decisions") if r["kind"] == "build"] for s in (way, other)]
    assert builds[0] == builds[1] == [("new", pytest.approx(50))]
    assert output(way) == pytest.approx({k: v for k, v in output(other).items() if k in output(way)}, abs=1)
    prices = [sorted((r["snapshot"], r["value"]) for r in rows(s, "prices") if r["name"] == "smp") for s in (way, other)]
    assert [p for _, p in prices[0]] == pytest.approx([p for _, p in prices[1]]) and len(prices[0]) == 4 * 4
    paid = [sum(r["amount"] for r in rows(s, "ledger") if r["receiver"] == "E" and r["payer"] == "Pool") for s in (way, other)]
    assert paid[0] == pytest.approx(paid[1], rel=1e-6) and paid[0] > 0
    balanced(way, sim)


def test_the_days_follow_the_plan_of_an_optimised_mt() -> None:
    """Coal may give a quarter of what it could: the plan of the year holds it over days that MT decides six months apart."""
    st = "s"
    free = output(ran(two_plants(1e9), f"--o{st}", "free", toYear=2030)[0])["coal", "2030"]
    assert free == pytest.approx(80 * 48)
    store, done, sim = ran(two_plants(free / 4), f"--o{st}", "held", toYear=2030, timing={"MT": {"every": 12}})
    assert output(store)["coal", "2030"] == pytest.approx(free / 4, abs=1)
    assert {r["name"] for r in sim.state["paths"]} == {"coal 2030"} and PLANS == "RAGNAROK_ChainPaths"
    assert any("the days follow a plan for coal 2030" in n for d in done for n in d.notes)


def test_a_limit_at_a_bus_is_kept_in_both_kinds_of_lt() -> None:
    """The bus has 200 MW of gas. With 215 MW at most only 15 of the 20 MW of the company or of the 50 MW of the optimisation come."""
    tables = model(RAGNAROK_SimBuildLimits=[{"kind": "total", "applies_to": "all", "bus": "A", "mw": 215}])
    for ways in ("s--s", "o--s", "o--o"):
        store, _, _ = ran(tables, ways, toYear=2032)
        assert output(store)["new", "2032"] == pytest.approx(15 * 48, abs=1), ways
    for plan in ("yearly", "whole"):
        assert output(ran(tables, "o--o", plan + "_plan", toYear=2032, ltPlan=plan)[0])["new", "2032"] == pytest.approx(15 * 48, abs=1)


def test_what_lt_decides_for_a_later_year_begins_in_that_year() -> None:
    """LT every four years: the project may add 20 MW a year, so the solve of 2030 decides for 2030, 2031 and 2032."""
    tables = model(RAGNAROK_SimProjects=[project("new", lead_years=1)], RAGNAROK_SimBuildLimits=[{"kind": "building", "applies_to": "new", "mw": 20}])
    every, _, _ = ran(tables, "o--o", "every", timing={"LT": {"every": 4}}, ltPlan="whole")
    yearly, _, _ = ran(tables, "o--o", "yearly", ltPlan="whole")
    once, _, _ = ran(tables, "o--o", "once", order="once")
    for store in (every, yearly, once):
        got = output(store)
        assert [got["new", str(y)] for y in range(2030, 2034)] == pytest.approx([0, 20 * 48, 40 * 48, 50 * 48], abs=1)


def test_a_mixed_run_that_stops_goes_on_to_the_same_result() -> None:
    ways, more = "ooso", {}
    tables = two_plants()
    # The table of decisions is the source, so that the worker makes the same parts again.
    whole, done, sim = ran(tables, ways, "whole_run", asks=None, toYear=2032, **more)
    for after in (1, len(done) // 2, len(done) - 1):
        part, _, _ = ran(tables, ways, f"part{after}", asks=None, stop_after=after, toYear=2032, **more)
        assert work(f"part{after}") == "done"
        for table in ("decisions", "dispatch", "prices", "ledger", "pasa"):
            assert rows(part, table) == rows(whole, table), (after, table)
        assert part.state() == sim.state


def test_the_check_says_what_cannot_work_and_why() -> None:
    def problems(tables: Tables, ways: str, **more: Any) -> str:
        return " | ".join(check_inputs(tables, chosen(tables, ways, **more))["problems"])

    offered = model()
    offered["RAGNAROK_SimMarket"].append({"name": "payment_rule", "value": "as_offered"})
    assert "as_offered" in problems(offered, "---o")
    changes = model()
    changes["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 5000, "from_date": "2030-07-01"})
    assert problems(changes, "---o") == "" and problems(model(), "oooo") == ""
    assert "last_year" in problems(model() | {"RAGNAROK_SimBaseline": settings(last_year=None)}, "o---")
    assert "last_year must reach" in problems(full(system(RAGNAROK_SimBaseline=settings(last_year=2031))), "o---", ltPlan="whole")
    said = " ".join(check_inputs(two_plants(), chosen(two_plants(), "s--s"))["notes"])
    assert "coal: maintainable is on, and nobody places this maintenance" in said


def test_a_plan_must_reach_as_far_as_the_days_look() -> None:
    """The last day of January looks at the first of February: with a plan of January the check says what the run would stop at."""
    tables, blind = on_days(two_plants(1000), "01-31", "02-01"), {"ST": {"ahead": 1}}
    for st in "so":
        said = check_inputs(tables, chosen(tables, f"--o{st}", toYear=2030, timing=blind) | ({"actors": "yearly"} if st == "s" else {}))["problems"]
        assert len(said) == 1 and "the plan from MT ends at 2030-01-31" in said[0]
        with pytest.raises(ExchangeError, match="MT must look as far ahead"):
            ran(tables, f"--o{st}", f"short_{st}", toYear=2030, timing=blind)
        far = blind | {"MT": {"ahead": 1}}
        assert check_inputs(tables, chosen(tables, f"--o{st}", toYear=2030, timing=far) | ({"actors": "yearly"} if st == "s" else {}))["problems"] == []
        store, _, _ = ran(tables, f"--o{st}", f"far_{st}", toYear=2030, timing=far)
        assert output(store)["coal", "2030"] == pytest.approx(1000, abs=1)


def test_an_optimised_stage_asks_for_no_company() -> None:
    """No companies, no rules, no seed: PASA and MT need none, and an optimised LT without projects neither."""
    tables = two_plants(1000)
    tables["RAGNAROK_SimMarket"] = []
    for sheet in ("RAGNAROK_Sim_state_accounts", "RAGNAROK_Sim_state_assets", "RAGNAROK_SimSites", "RAGNAROK_SimDemands", "RAGNAROK_SimShapes", "RAGNAROK_SimProjects", "RAGNAROK_SimFinance", "RAGNAROK_SimActors", "RAGNAROK_SimRules"):
        tables.pop(sheet, None)
    use = chosen(tables, "-oo-")
    assert "seed" not in use and check_inputs(tables, use)["problems"] == []
    assert isinstance(resolve(tables, None, running(use), optimised(use)), Parts)
