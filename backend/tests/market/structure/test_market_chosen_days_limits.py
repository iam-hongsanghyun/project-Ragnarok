"""Limits over a year in a run that solves chosen days only, each standing for many."""

from __future__ import annotations

import pytest

from backend.app.exchange import Tables
from backend.market.structure.stages import market_dispatch
from backend.market.structure.stages.market_dispatch.limits import RUN_DAYS
from backend.market.structure.stages.market_dispatch.supply import unheld
from backend.market.structure.stages.market_optimise import st
from backend.tests._market_dispatch_case import by, case, step_of

PATHS = "RAGNAROK_ChainPaths"
LIMIT = {"name": "cap", "measure": "energy", "carrier": "coal", "period": "2030"}
WEIGHT = 365 / 3


def tables_of(sense: str, value: float, coal: float) -> Tables:
    """100 days of 1200 MWh, of which the run solves days 11 to 13; ``value`` is of the whole year."""
    units = [{"name": "coal", "carrier": "coal", "p_nom": 100, "marginal_cost": coal}, {"name": "gas", "p_nom": 100, "marginal_cost": 50}]
    out = case({"A": [50.0] * 2400}, units, {"price_rule": "zonal", "shortage_value": 1000}, RAGNAROK_PeriodBudgets=[{**LIMIT, "sense": sense, "value": value}])
    return {**out, RUN_DAYS: [{"day": f"2030-01-{d}", "weight": WEIGHT} for d in (11, 12, 13)]}


def used(rows: list[dict]) -> float:
    return next(r["used"] for r in rows if r["asset"] == "limit: cap")


@pytest.mark.parametrize(("sense", "coal"), [("<=", 10), (">=", 90)])
def test_chosen_days_use_the_limit_of_the_year_evenly(sense: str, coal: float) -> None:
    year = 365 * 600.0  # half of what is used
    tables = tables_of(sense, year, coal)
    # A plan over the 100 days there are, straight in time.
    tables[PATHS] = [{"kind": "yearly_limits", "name": "cap", "time": t, "value": v, "unit": "MWh", "price": 40, "method": "hard"} for t, v in (("2030-01-01T00:00", 0), ("2030-04-11T00:00", 60000))]
    daily = []
    for d in (10, 11, 12):
        out = market_dispatch.run(tables, step_of(d, weight=WEIGHT))
        tables = {**tables, "state_operation": out["state_operation"]}
        daily.append(sum(by(out["dispatch"], "mw")["coal"]))
    assert daily == pytest.approx([600] * 3, abs=1e-2)
    assert used(tables["state_operation"]) == pytest.approx(year, rel=1e-4)


def test_the_plan_of_mt_gives_the_proportions() -> None:
    tables = tables_of("<=", 365 * 600.0, 10)
    times = (("2030-01-01T00:00", 0), ("2030-01-11T00:00", 100), ("2030-01-12T00:00", 200), ("2030-01-13T00:00", 500), ("2030-01-14T00:00", 700), ("2030-04-11T00:00", 60000))
    tables[PATHS] = [{"kind": "yearly_limits", "name": "cap", "time": t, "value": v, "unit": "MWh", "price": 40, "method": "hard"} for t, v in times]
    daily = []
    for d in (10, 11, 12):
        out = market_dispatch.run(tables, step_of(d, weight=WEIGHT))
        tables = {**tables, "state_operation": out["state_operation"]}
        daily.append(sum(by(out["dispatch"], "mw")["coal"]))
    assert daily == pytest.approx([300, 900, 600], abs=1e-2)  # 1 : 3 : 2


def test_an_optimised_stretch_without_a_plan_uses_its_part() -> None:
    tables = tables_of("<=", 365 * 600.0, 10)
    out = st(tables, step_of(10, hours=72, weight=WEIGHT), 72, 0)
    assert sum(by(out["dispatch"], "mw")["coal"]) == pytest.approx(1800, abs=1e-2)
    assert used(out["state_operation"]) == pytest.approx(365 * 600.0, rel=1e-4)


def test_days_that_stand_only_for_themselves_use_their_part_of_the_year() -> None:
    tables = tables_of("<=", 365 * 600.0, 10)
    tables[RUN_DAYS] = [{**r, "weight": 1.0} for r in tables[RUN_DAYS]]
    out = st(tables, step_of(10, hours=72), 72, 0)
    assert sum(by(out["dispatch"], "mw")["coal"]) == pytest.approx(1800, abs=1e-2)


@pytest.mark.parametrize("sense", ["<=", ">="])
def test_a_day_does_not_put_the_limit_off_to_its_look_ahead(sense: str) -> None:
    """With a whole day of look-ahead , each day still uses its own share."""
    tables = tables_of(sense, 365 * 600.0, 10 if sense == "<=" else 90)
    tables["RAGNAROK_SimMarket"] = [*[r for r in tables["RAGNAROK_SimMarket"] if r["name"] != "lookahead_hours"], {"name": "lookahead_hours", "value": 24}]
    tables[PATHS] = [{"kind": "yearly_limits", "name": "cap", "time": t, "value": v, "unit": "MWh", "price": 40, "method": "hard"} for t, v in (("2030-01-01T00:00", 0), ("2030-04-11T00:00", 60000))]
    daily = []
    for d in (10, 11, 12):
        out = market_dispatch.run(tables, step_of(d, weight=WEIGHT))
        tables = {**tables, "state_operation": out["state_operation"]}
        daily.append(sum(by(out["dispatch"], "mw")["coal"]))
    if sense == ">=":
        assert daily == pytest.approx([600] * 3, abs=1e-2)
    assert used(tables["state_operation"]) == pytest.approx(365 * 600.0, rel=1e-4)


def test_a_limit_that_began_years_ago_and_has_no_end_counts_by_year() -> None:
    tables = tables_of("<=", 365 * 600.0, 10)
    tables["RAGNAROK_PeriodBudgets"] = [{**{k: v for k, v in tables["RAGNAROK_PeriodBudgets"][0].items() if k != "period"}, "start": "2025-01-01 00:00"}]
    out = st(tables, step_of(10, hours=72, weight=WEIGHT), 72, 0)
    assert sum(by(out["dispatch"], "mw")["coal"]) == pytest.approx(1800, abs=1e-2)


def _least(start: str, end: str, value: float = 480, name: str = "heat") -> dict:
    return {"name": name, "measure": "energy", "carrier": "coal", "sense": ">=", "value": value, "start": start, "end": end}


@pytest.mark.parametrize(("start", "end", "rows"), [("2030-01-11", "2030-01-12", range(24)), ("2030-01-11 06:00", "2030-01-11 12:00", range(6, 12))])
@pytest.mark.parametrize("solve", ["simulated", "optimised"])
def test_a_limit_of_one_day_is_held_by_that_day_without_a_plan(solve: str, start: str, end: str, rows: range) -> None:
    """Coal at 90 beside gas at 50 runs only for its least use, which is of the day itself however many days that day stands for."""
    tables = tables_of(">=", 0, 90)
    tables["RAGNAROK_PeriodBudgets"] = [_least(start, end, 240), _least("2030-01-20", "2030-01-21", name="later")]

    def go(day: int) -> tuple[list[float], list[str]]:
        step = step_of(day, weight=WEIGHT)
        out = market_dispatch.run(tables, step) if solve == "simulated" else st(tables, step, 24, 0)
        return by(out["dispatch"], "mw")["coal"], [str(r.get("text") or r) for r in out.get("state_memory") or []]

    coal, said = go(10)
    assert sum(coal[i] for i in rows) == pytest.approx(240, abs=1e-3)
    assert sum(coal) == pytest.approx(240, abs=1e-3)
    assert not any("later" in x for x in said)  # it has nothing to do with this day
    assert sum(go(11)[0]) == pytest.approx(0, abs=1e-3)


def test_the_check_tells_which_limits_no_day_holds() -> None:
    tables = tables_of("<=", 1000, 10)
    tables["RAGNAROK_PeriodBudgets"] += [_least("2030-01-11", "2030-01-12"), _least("2025-01-01", "2025-01-02", name="old"), _least("2025-02-01", "2025-02-02", name="old2")]
    past, open_ended, blank = unheld(tables, years=(2030, 2031))
    assert past.startswith("RAGNAROK_PeriodBudgets: old and 1 more hold nothing in this run, because their dates are outside 2030 to 2031")
    assert "holds 1 limit(s) over a longer time" in open_ended
    assert "each counts as 1 h" in blank
    assert unheld(tables, planning=True, years=(2025, 2030)) == [blank]
