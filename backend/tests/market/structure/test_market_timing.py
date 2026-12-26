"""How a run goes: LT of all years first or in a loop, how often each stage decides, how far it looks, and on which time steps.

That a project without these settings runs as before is in ``test_market_stages.py`` (its fixture is older than all of them).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from backend.market.structure.stages import market_dispatch
from backend.app.exchange import ExchangeError, Row, Tables
from backend.app.exchange.lookups import days_in
from backend.market.structure.stages.market_baseline.results import Stored
from backend.market.structure.stages.market_clock.calendar import END, OPEN, plan, step_row
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.resolution import coarser
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.settings import (
    STAGES,
    SettingsError,
    changed,
    clean,
    missing,
    period,
)
from backend.market.structure.stages.market_clock.store import RunStore
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.market.companies.market_ledger.routes import read_statement
from backend.tests._market_example import actors, sheets
from backend.tests.market.structure.test_market_stages import (
    BASE,
    PARTS,
    _being_built,
    _expects,
    _run,
    _settings,
)

NOBODY = replace(PARTS, actors=lambda t, s: {"decisions": []})
PAID_BY_DATE = ("fixed_cost", "building", "loan", "retirement_stated", "interest", "principal")


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))


def _with_days(tables: Tables, days: list[str]) -> Tables:
    """The example with the hours of its first two days on other days in turn."""
    for name in ("snapshots", "RAGNAROK_SimShapes"):
        own = tables[name]
        tables[name] = [{**own[(2 * i + k) % 4], "snapshot": f"{d} {clock}"} for i, d in enumerate(days) for k, clock in enumerate(("00:00", "12:00"))]
    return tables


def _all_months(days: int = 1) -> list[str]:
    return [f"2030-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, days + 1)]


def _entries(sheets_: Tables, **more: Any) -> list[tuple[str, int, str, str]]:
    return [(e.stage, e.number, e.start[:10], e.end[:10]) for e in plan(sheets_, _settings(STAGES, **more))]


# the settings


def test_the_settings_are_checked_and_merged_by_stage() -> None:
    assert clean({"timing": {"ST": {"every": "2", "ahead": 0, "hours": None}, "LT": {}}, "order": None, "years": []}) == {"timing": {"ST": {"every": 2}}}
    now = changed({"timing": {"LT": {"every": 5}, "ST": {"hours": 4}}}, {"timing": {"ST": {"every": 7}, "LT": None}})
    assert now == {"timing": {"ST": {"every": 7, "hours": 4.0}}} and changed(now, {"timing": {"ST": {"hours": None}}}) == {"timing": {"ST": {"every": 7}}}
    for wrong, said in (({"order": "twice"}, "order"), ({"timing": {"XX": {}}}, "XX"), ({"timing": {"ST": {"every": 0}}}, "ST, every"), ({"timing": {"MT": {"every": 13}}}, "a year"),
                        ({"timing": {"ST": {"hours": 5}}}, "24 h"), ({"timing": {"ST": {"often": 1}}}, "often"), ({"timing": {"LT": 2}}, "timing"),
                        ({"years": [{"year": 1}]}, "standsFor"), ({"years": {"year": 1}}, "years")):
        with pytest.raises(SettingsError, match=said):
            clean(wrong)


def test_a_stage_above_does_not_decide_more_often_and_the_years_fill_the_period() -> None:
    def said(**more: Any) -> list[str]:
        return missing(clean(_settings(STAGES, **more)))

    assert said(timing={"MT": {"every": 3}, "ST": {"every": 92}, "LT": {"every": 5}}) == []
    assert "MT decides every 1 months" in said(timing={"ST": {"every": 40}})[0]
    assert missing(clean(_settings(("LT", "ST"), timing={"ST": {"every": 40}}))) == []  # no MT and no PASA of its own between them
    five = {"LT": {"every": 5}}
    assert said(timing=five, years=[{"year": 1, "standsFor": 2}, {"year": 3, "standsFor": 3}]) == []
    assert "stand for 2 years, and LT decides every 5" in said(timing=five, years=[{"year": 1, "standsFor": 2}])[0]
    assert "year 1 must be run" in said(timing=five, years=[{"year": 2, "standsFor": 5}])[0]
    assert period(_settings(STAGES, timing=five)) == (5, "years") and period(_settings(("MT", "ST"))) == (1, "months") and period(_settings(("PASA", "ST"))) == (12, "months")


# the plan


def test_steps_keep_their_numbers_whatever_the_order_and_the_intervals() -> None:
    tables = _with_days(sheets(), [*_all_months(2)])
    plain = _entries(tables)
    number = {(s, a): n for s, n, a, _ in plain}
    for more in ({"order": "once"}, {"timing": {"MT": {"every": 3}}}, {"timing": {"ST": {"every": 2}}}, {"timing": {"LT": {"every": 2}}}):
        other = _entries(tables, **more)
        assert all(number[s, a] == n for s, n, a, _ in other if s in ("LT", "MT", "ST")), more
    once = _entries(tables, order="once")
    assert [s for s, *_ in once[:3]] == ["LT", "LT", OPEN] and [e for e in once[2:] if e[0] not in (OPEN, "LT")] == [e for e in plain if e[0] != "LT"]
    quarter = [e for e in _entries(tables, timing={"MT": {"every": 3}}) if e[0] == "MT"][:4]
    assert [(a, b) for _, _, a, b in quarter] == [(f"2030-{m:02d}-01", f"2030-{m + 2:02d}-02") for m in (1, 4, 7, 10)]


def test_a_step_of_several_days_holds_days_that_follow_each_other() -> None:
    days = [f"2030-01-{d:02d}" for d in range(29, 32)] + ["2030-02-01", "2030-02-02", "2030-02-05"]
    spans = [(a[5:], b[5:]) for s, _, a, b in _entries(_with_days(sheets(), days), toYear=2030, timing={"ST": {"every": 3}}) if s == "ST"]
    assert spans == [("01-29", "01-31"), ("02-01", "02-02"), ("02-05", "02-05")]  # cut where MT decides, and where a day is missing
    without = [e for e in plan(_with_days(sheets(), days), _settings(("ST",), toYear=2030, timing={"ST": {"every": 4, "ahead": 1}})) if e.stage == "ST"]
    assert [(e.start[5:10], e.end[5:10], e.days, (e.look_to or "")[5:10]) for e in without] == [("01-29", "02-01", 4, "02-02"), ("02-02", "02-02", 1, ""), ("02-05", "02-05", 1, "")]
    assert step_row(without[0], "r", BASE)["look_to"] == "2030-02-02 12:00" and days_in(step_row(without[0], "r", BASE))[-1] == "2030-02-01"


# once and loop


def _builds_above(least: float) -> Any:
    """Builds wind_n in the first year in which its expected price is above ``least``."""
    def decide(tables: Tables, step: Row) -> Tables:
        if step["stage"] != "LT":
            return actors(tables, step) if step["stage"] == "ST" else {"decisions": []}
        price = next((r["value"] for r in tables["seen"] if (r["name"], r["item"]) == ("expected_price", "wind_n")), 0)
        there = any(a["asset"] == "wind_n" for a in tables["state_assets"])
        row = {"step": step["step"], "actor": "Entrant", "kind": "build", "subject": "wind_n", "quantity": 50, "unit": "MW"}
        return {"decisions": [row] if price > least and not there else [],
                "state_memory": [{"actor": "Entrant", "decision": "build", "name": "seen_in", "item": str(step["start"])[:4], "value": price}]}
    return decide


def test_with_loop_the_prices_of_st_change_an_investment_and_with_once_they_do_not() -> None:
    """The price at N is 40 or 80; nobody states one above 1 for the year before the run. So LT learns of a high price from ST only."""
    tables = sheets("zonal", RAGNAROK_SimOutlookValues=[{"applies_to": "all", "year": 2032, "price": 1}])
    tables["RAGNAROK_SimProjects"][0]["lead_years"] = 1
    years = {"fromYear": 2033, "toYear": 2035}
    parts = replace(PARTS, actors=_builds_above(30))

    def ran(name: str, **more: Any) -> tuple[RunStore, list[Row]]:
        store, _, _ = _run(STAGES, tables, more.pop("parts", parts), name, **years, **more)
        return store, store.page("decisions", 0, 1000, {"kind": "build"})["rows"]

    loop, built = ran("loop")
    assert [r["step"] for r in built] == [next(e.number for e in plan(tables, _settings(STAGES, **years)) if e.stage == "LT" and e.year == 2034)]
    once, none = ran("once", order="once")
    assert none == [] and [s["stage"] for s in once.steps()][:3] == ["LT"] * 3
    assert {r["asset"] for r in once.page("dispatch", 0, 1000)["rows"]} == {"coal", "gas1", "gas2"}
    # The days before the plant that only the loop builds are the same.
    first = [[r for r in s.page("dispatch", 0, 1000)["rows"] if r["snapshot"] < "2035"] for s in (loop, once)]
    assert first[0] == first[1]
    # What a price outlook expects reaches LT in the first pass, for the years ST gives no results of.
    asked: list[int] = []
    _, seen = ran("outlook", order="once", parts=replace(parts, outlook=_expects(77.0, asked)))
    assert asked == [2034, 2035] and len(seen) == 1 and seen[0]["step"] == built[0]["step"]
    said = check_inputs(tables, _settings(STAGES, **years, order="once"))
    assert said["problems"] == [] and any("order is once" in n for n in said["notes"]) and (said["steps"]["LT"], said["steps"]["ST"]) == (3, 6)


def test_once_each_year_runs_with_the_fleet_the_books_and_the_loans_lt_gave_it() -> None:
    """Nothing of it depends on a price, so both orders end in the same place."""
    ends = {}
    for order in ("loop", "once"):
        store, _, sim = _run(STAGES, _being_built(), NOBODY, order, order=order)
        ends[order] = (sim.state["tables"], [[r for r in store.page(t, 0, 1000)["rows"]] for t in ("dispatch", "prices", "ledger", "loans", "fleet")])
    assert ends["once"] == ends["loop"]
    opened, closed = store.state("open:2030"), store.state("close:2030")
    assert opened is not None and closed is not None
    assert {a["asset"]: a["status"] for a in opened["state_assets"]}["wind_n"] == {a["asset"]: a["status"] for a in closed["state_assets"]}["wind_n"] == "building"


@pytest.mark.parametrize("more", [{"order": "once"}, {"timing": {"LT": {"every": 2}}, "years": [{"year": 1, "standsFor": 2}]}], ids=["once", "stand"])
def test_a_run_goes_on_from_every_step(more: dict[str, Any]) -> None:
    tables, settings = _being_built(), _settings(STAGES, **more)
    parts = replace(PARTS, actors=_builds_above(1e9))
    whole, _, end = _run(STAGES, tables, parts, "whole", **more)
    for stop in range(1, len(end.plan)):
        store = RunStore.create(f"p{stop}", tables, {"title": "p", "session": "t", "settings": settings, "steps": 0})
        sim = Simulation(tables, settings, parts, "whole", history=store.history)
        while not sim.finished:
            if sim.state["next"] == stop:
                sim = Simulation(store.sheets(), store.meta()["settings"], parts, "whole", store.state(), store.history)
            before = sim.state
            store.save(sim.advance(), before, sim.state, 0.0)
        assert store.state() == whole.state()
        assert all(store.page(t, 0, 1000)["rows"] == whole.page(t, 0, 1000)["rows"] for t in ("fleet", "dispatch", "ledger", "decisions"))


# years between two decisions of LT


def test_lt_every_second_year_with_one_year_for_both_keeps_loans_and_dates_of_every_year() -> None:
    more = {"toYear": 2032, "timing": {"LT": {"every": 2}}, "years": [{"year": 1, "standsFor": 2}]}
    store, done, sim = _run(STAGES, _being_built(), NOBODY, **more)
    assert [(d.entry.stage, d.entry.year) for d in done if d.entry.stage in ("LT", OPEN, END)] == [
        ("LT", 2030), (END, 2030), (OPEN, 2031), (END, 2031), ("LT", 2032), (END, 2032)]
    assert {r["snapshot"][:4] for r in store.page("dispatch", 0, 1000)["rows"]} == {"2030", "2032"}

    # By the dates of each year: wind_n runs from 2031, gas2 retires in it, and the loan of 1000 at 10 % ends in it.
    fleet = {(r["time"], r["asset"]): r["status"] for r in store.page("fleet", 0, 100)["rows"]}
    assert [fleet[y, "wind_n"] for y in (2030, 2031, 2032)] == ["building", "running", "running"] and [fleet[y, "gas2"] for y in (2030, 2031, 2032)] == ["running", "retired", "retired"]
    ledger = store.page("ledger", 0, 10000)["rows"]
    loan = {(r["time"], r["reason"]): r["amount"] for r in ledger if r["subject"] == "old"}
    assert loan == pytest.approx({("2030", "interest"): 100, ("2030", "principal"): 476.190476, ("2031", "interest"): 52.380952, ("2031", "principal"): 523.809524})
    fixed = {r["time"]: r["amount"] for r in ledger if (r["subject"], r["reason"]) == ("wind_n", "fixed_cost")}
    assert fixed == {"2031": 50 * 20000, "2032": 50 * 20000}
    assert {r["time"]: r["amount"] for r in ledger if (r["subject"], r["reason"]) == ("wind_n", "building")} == {"2031": 50 * 2000000}

    # The days of 2030 are paid again in 2031, by month, and every payment of 2031 is in the accounts once.
    def sums(year: str) -> dict[tuple[str, ...], float]:
        out: dict[tuple[str, ...], float] = {}
        for r in ledger:
            if r["time"][:4] == year and r["reason"] not in PAID_BY_DATE:
                key = (r["payer"], r["receiver"], r["reason"], r["subject"] or "")
                out[key] = out.get(key, 0.0) + r["amount"]
        return out

    assert sums("2031") == pytest.approx(sums("2030")) and sums("2031") and {r["time"] for r in ledger if r["time"][:4] == "2031"} == {"2031", "2031-01"}
    accounts = [{(r["actor"], r["account"]): r["value"] for r in store.state(f"close:{y}")["state_accounts"]} for y in (2030, 2031)]
    for actor, net in net_payments([r for r in ledger if r["time"][:4] == "2031"]).items():
        if (actor, "cash") in accounts[0]:
            change = [a[actor, "cash"] - a.get((actor, "debt"), 0.0) for a in accounts]
            assert change[1] - change[0] == pytest.approx(net), actor
    said = [n for d in done for n in d.notes if n.startswith("2031")]
    assert any("booked as its own" in n for n in said) and any("gas2 (0 MW, 100 MW in 2030)" in n and "wind_n (50 MW, 0 MW in 2030)" in n for n in said)

    # The statement of the year that was not run is as whole as the others.
    statement = read_statement("r", 2031)
    assert statement["years"] == [2030, 2031, 2032] and statement["closed"]
    for a in statement["actors"]:
        assert a["closing"]["cash"] == (pytest.approx(accounts[1][a["actor"], "cash"]) if (a["actor"], "cash") in accounts[1] else None)

    # LT of 2032 looks at last year, which has the prices of the year that stood for it.
    price = {(r["time"], r["project"]): r["expected_price"] for r in store.page("project_finance", 0, 100)["rows"]}
    days = [r["value"] for r in store.page("prices", 0, 1000, {"name": "zone", "place": "S"})["rows"] if r["snapshot"] < "2031"]
    assert price[2032, "wind_s"] == pytest.approx(sum(days) / len(days))
    assert {m[:4] for m in sim.state["past"]["months"]} == {"2031", "2032"}

    checked = check_inputs(_being_built(), _settings(STAGES, **more))
    assert checked["problems"] == [] and checked["steps"]["years"]["2031"]["runAs"] == 2030 and checked["steps"]["period"] == {"every": 2, "unit": "years"}
    assert (checked["steps"]["LT"], checked["steps"]["MT"], checked["steps"]["ST"]) == (2, 2, 4)
    run = Stored("r")
    assert run.days(2031) == {"2031-01-01": 1.0, "2031-01-02": 1.0}
    frames = [next(run.months(y))["dispatch"] for y in (2030, 2031)]
    assert list(frames[1]["mw"]) == list(frames[0]["mw"]) and set(frames[1]["snapshot"].str[:4]) == {"2031"}


def test_without_stated_years_every_year_is_run_and_lt_decides_only_in_its_own() -> None:
    store, done, _ = _run(STAGES, _being_built(), NOBODY, timing={"LT": {"every": 2}})
    assert [d.entry.stage for d in done if d.entry.stage in ("LT", OPEN)] == ["LT", OPEN]
    assert {r["snapshot"][:4] for r in store.page("dispatch", 0, 1000, {"asset": "wind_n"})["rows"]} == {"2031"}
    assert {r["time"] for r in store.page("project_finance", 0, 100)["rows"]} == {2030} and {r["time"] for r in store.page("fleet", 0, 100)["rows"]} == {2030, 2031}
    assert done[0].entry.look_to == "2031-12-31"


def test_the_day_29_february_of_a_year_that_stands_for_another_is_left_out() -> None:
    tables = _with_days(sheets("zonal"), ["2032-02-28", "2032-02-29"])
    tables["RAGNAROK_SimOutlookValues"] = [{"applies_to": "all", "year": 2031, "price": 50}]
    more = {"fromYear": 2032, "toYear": 2034, "seriesYear": 2032, "timing": {"LT": {"every": 2}, "ST": {"every": 2}}, "years": [{"year": 1, "standsFor": 2}]}
    _, _, sim = _run(STAGES, tables, NOBODY, **more)
    past = sim._past(2033, 2033)
    assert {r["snapshot"][:10] for r in past["prices"]} == {"2033-02-28"} and [(r["start"][:10], r["end"][:10]) for r in past["step"]] == [("2033-02-28", "2033-02-28")]
    assert Stored("r").days(2033) == {"2033-02-28": 1.0}


# MT and ST over longer steps


def _outage_in_the_second_month(tables: Tables, step: Row) -> Tables:
    if step["stage"] != "MT":
        return {"decisions": []}
    first = int(str(step["start"])[5:7])
    return {"decisions": [{"step": step["step"], "actor": "GenA", "kind": "outage", "subject": "gas2", "quantity": 100, "unit": "MW", "time": f"2030-{first + 1:02d}"},
                          *({"step": step["step"], "actor": "Homes", "kind": "monthly_demand", "subject": "city_use", "quantity": 50000 + m, "unit": "MWh", "time": f"2030-{m:02d}"}
                            for m in range(first, first + 3))]}


def test_mt_by_quarter_decides_three_months_at_once() -> None:
    tables = _with_days(sheets("zonal"), _all_months())
    parts = replace(PARTS, actors=_outage_in_the_second_month)
    store, done, sim = _run(("PASA", "MT", "ST"), tables, parts, toYear=2030, timing={"MT": {"every": 3}})
    assert sum(d.entry.stage == "MT" for d in done) == 4 and sum(d.entry.stage == "ST" for d in done) == 12
    out = {r["snapshot"][5:7] for r in store.page("dispatch", 0, 1000, {"asset": "gas2"})["rows"] if r["available_mw"] == 0}
    assert out == {"02", "05", "08", "11"}
    assert sim.state["monthly"]["city_use"] == {f"2030-{m:02d}": 50000 + m for m in range(1, 13)}
    march = [r["mw"] for r in store.page("demand", 0, 1000, {"demand": "city_use"})["rows"] if r["snapshot"][5:7] == "03"]
    assert sum(march) * 12 * 31 == pytest.approx(50003)  # one day of two rows of 12 h stands in a month of 31 days
    assert {r["time"] for r in store.page("pasa", 0, 1000)["rows"]} == {f"2030-{m:02d}" for m in range(1, 13)}
    assert check_inputs(tables, _settings(STAGES, toYear=2030, timing={"MT": {"every": 3}}))["steps"]["MT"] == 4


def test_a_decision_of_mt_names_its_month_when_the_step_has_several() -> None:
    def blank(tables: Tables, step: Row) -> Tables:
        return {"decisions": [d | {"time": None} for d in _outage_in_the_second_month(tables, step)["decisions"] if d["kind"] == "monthly_demand"][:1]}

    tables = _with_days(sheets("zonal"), _all_months())
    with pytest.raises(ExchangeError, match="time is blank, and the step has the months 2030-01 to 2030-03"):
        _run(("MT", "ST"), tables, replace(PARTS, actors=blank), toYear=2030, timing={"MT": {"every": 3}})
    _run(("MT", "ST"), tables, replace(PARTS, actors=blank), name="month", toYear=2030)


def test_mt_that_looks_ahead_lets_pasa_look_at_the_months_after() -> None:
    tables = _with_days(sheets("zonal"), _all_months())
    store, _, _ = _run(("PASA", "MT"), tables, NOBODY, toYear=2030, timing={"MT": {"every": 6, "ahead": 2}})
    steps = {}
    for r in store.page("pasa", 0, 1000)["rows"]:
        steps.setdefault(r["step"], set()).add(int(r["time"][5:]))
    assert list(steps.values()) == [set(range(1, 9)), set(range(7, 13))]


def test_pasa_alone_has_an_interval_of_its_own() -> None:
    tables = _with_days(sheets("zonal"), _all_months())
    store, done, _ = _run(("PASA", "ST"), tables, NOBODY, toYear=2030, timing={"PASA": {"every": 6}})
    assert [d.entry.start[:7] for d in done if d.entry.stage == "PASA"] == ["2030-01", "2030-07"] and store.page("pasa", 0, 100)["total"] == 24
    followed = check_inputs(tables, _settings(STAGES, toYear=2030, timing={"PASA": {"every": 6, "ahead": 1}}))["notes"]
    assert sum("has no effect, because PASA follows LT or MT" in n for n in followed) == 2


def test_st_over_two_days_gives_the_days_the_same_when_nothing_ties_them() -> None:
    """Over the end of a month: what a month earned adds up to the same, energy by its own hours and money in their shares."""
    tables = _with_days(sheets("zonal"), ["2030-01-31", "2030-02-01"])
    one, _, a = _run(("ST",), tables, NOBODY, "one", toYear=2030)
    two, done, b = _run(("ST",), tables, NOBODY, "two", toYear=2030, timing={"ST": {"every": 2}})
    assert sum(d.entry.stage == "ST" for d in done) == 1
    assert [one.page(t, 0, 1000)["rows"][0].keys() for t in ("dispatch", "prices")] == [two.page(t, 0, 1000)["rows"][0].keys() for t in ("dispatch", "prices")]
    for t in ("dispatch", "prices", "demand"):
        first, second = ([{k: v for k, v in r.items() if k != "step"} for r in s.page(t, 0, 1000)["rows"]] for s in (one, two))
        assert sorted(map(str, first)) == sorted(map(str, second))
    assert {(r["actor"], r["account"]): r["value"] for r in b.state["tables"]["state_accounts"]} == pytest.approx(
        {(r["actor"], r["account"]): r["value"] for r in a.state["tables"]["state_accounts"]})
    months, split = a.state["past"]["months"], b.state["past"]["months"]
    assert set(split) == {"2030-01", "2030-02"}
    for asset in ("coal", "gas1"):
        for m in split:
            assert split[m]["assets"][asset]["mwh"] == pytest.approx(months[m]["assets"][asset]["mwh"]) and split[m]["prices"] == pytest.approx(months[m]["prices"])
        for k in ("income", "cost"):
            assert sum(split[m]["assets"][asset][k] for m in split) == pytest.approx(sum(months[m]["assets"][asset][k] for m in months))
    assert two.state_before("2030-02-01")["next"] == one.state_before("2030-01-31")["next"]
    assert Stored("two").days(2030) == Stored("one").days(2030)


# the real dispatch


def _real(tables: Tables, name: str, **more: Any) -> RunStore:
    """The real dispatch with nobody who decides."""
    parts = replace(NOBODY, dispatch=market_dispatch.run)
    return _run(("ST",), tables, parts, name, toYear=2030, **more)[0]


def test_st_looks_beyond_its_day_or_over_several_days_where_storage_can_use_it() -> None:
    """A battery of 10 MW and 120 MWh. The first day is cheap in all its hours, the second is not: only who sees the second day charges on the first."""
    tables = sheets("zonal")
    tables["RAGNAROK_SimShapes"] = [r | {"homes": 0.8 if i < 2 else 1.6} for i, r in enumerate(tables["RAGNAROK_SimShapes"])]
    tables["lines"][0]["s_nom"] = 250  # coal at 40 serves all of the first day, and gas at 80 the rest of the second
    tables["storage_units"] = [{"name": "battery", "bus": "S", "carrier": "battery", "owner": "GenB", "p_nom": 10, "max_hours": 12, "state_of_charge_initial": 0,
                                "efficiency_store": 1, "efficiency_dispatch": 1, "marginal_cost": 1, "cyclic_state_of_charge": False}]

    def battery(name: str, **more: Any) -> list[float]:
        return [round(r["mw"], 6) for r in _real(tables, name, **more).page("dispatch", 0, 1000, {"asset": "battery"})["rows"]]

    blind, ahead, together = battery("blind"), battery("ahead", timing={"ST": {"ahead": 1}}), battery("together", timing={"ST": {"every": 2}})
    assert blind[:2] == [0, 0]
    assert min(ahead[:2]) == -10 and min(together[:2]) == -10 and max(together[2:]) == 10


def test_a_coarser_st_keeps_the_energy_and_lowers_the_peak() -> None:
    """Steps of 24 h for snapshots of 12 h: the price is that of the mean load, and the energy and the payments of a fixed tariff stay."""
    tables = sheets("zonal")
    fine, coarse = _real(tables, "fine"), _real(tables, "coarse", timing={"ST": {"hours": 24}})

    def use(store: RunStore, hours: float) -> tuple[float, float]:
        by_time: dict[str, float] = {}
        for r in store.page("demand", 0, 1000)["rows"]:
            by_time[r["snapshot"]] = by_time.get(r["snapshot"], 0.0) + r["mw"]
        return sum(by_time.values()) * hours, max(by_time.values())

    (energy, peak), (same, lower) = use(fine, 12), use(coarse, 24)
    assert same == pytest.approx(energy) and lower < peak
    assert {r["snapshot"] for r in coarse.page("dispatch", 0, 1000)["rows"]} == {"2030-01-01 00:00", "2030-01-02 00:00"}
    paid = [sum(r["amount"] for r in s.page("ledger", 0, 1000, {"reason": "tariff"})["rows"]) for s in (fine, coarse)]
    assert paid[0] == pytest.approx(paid[1]) and paid[0] > 0
    note = next(n for n in check_inputs(tables, _settings(("ST",), timing={"ST": {"hours": 24}}))["notes"] if "timing of ST, hours" in n)
    assert f"{lower:g} MW instead of {peak:g} MW" in note


def test_a_step_finer_than_the_snapshots_is_refused() -> None:
    for hours, said in ((6, "6 h is finer than the snapshots"), (8, "8 h is")):
        found = check_inputs(sheets("zonal"), _settings(("ST",), timing={"ST": {"hours": hours}}))
        assert not found["ok"] and any(said in p and "timing of ST, hours" in p for p in found["problems"])


def test_the_mean_of_a_block_is_weighted_by_hours_and_its_ramps_are_longer() -> None:
    rows = [("00:00", 1, 10.0), ("01:00", 2, 40.0), ("03:00", 1, None), ("04:00", 4, 5.0), ("08:00", 16, 7.0)]
    tables: Tables = {
        "snapshots": [{"snapshot": f"2030-01-01 {t}", "objective": h, "stores": h, "generators": h} for t, h, _ in rows],
        "generators-p_max_pu": [{"snapshot": f"2030-01-01 {t}", "a": v, "b": 1} for t, _, v in rows],
        "generators": [{"name": "a", "ramp_limit_up": 0.1}],
    }
    with pytest.raises(ExchangeError, match="finer than"):
        coarser(tables, 4)
    out = coarser(tables | {"snapshots": tables["snapshots"][:4], "generators-p_max_pu": tables["generators-p_max_pu"][:4]}, 4)
    assert [(r["snapshot"][11:], r["generators"]) for r in out["snapshots"]] == [("00:00", 4), ("04:00", 4)]
    assert [r["a"] for r in out["generators-p_max_pu"]] == [None, 5.0]  # a block with a blank hour stays blank
    full = tables["generators-p_max_pu"][:2] + [tables["generators-p_max_pu"][2] | {"a": 20.0}] + tables["generators-p_max_pu"][3:4]
    out = coarser(tables | {"snapshots": tables["snapshots"][:4], "generators-p_max_pu": full}, 4)
    assert out["generators-p_max_pu"][0]["a"] == pytest.approx((10 * 1 + 40 * 2 + 20 * 1) / 4)
    assert out["generators"][0]["ramp_limit_up"] == pytest.approx(0.1 * 4 / 2)  # four rows became two
    assert coarser(tables, None) is tables
