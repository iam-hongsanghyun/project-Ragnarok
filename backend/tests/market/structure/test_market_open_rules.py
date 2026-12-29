"""Choices of the baselines, the clock, PASA and the optimised stages that were fixed before, each against an answer by hand."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.exchange import ExchangeError
from backend.market.structure.stages.market_baseline.compare import compare
from backend.market.structure.stages.market_baseline.hours import choose
from backend.market.structure.stages.market_baseline.inputs import settings_of
from backend.market.structure.stages.market_baseline.solve import Task, solve
from backend.market.structure.stages.market_baseline.system import _part
from backend.market.structure.stages.market_baseline.ways import decide_year
from backend.market.structure.stages.market_clock import seen
from backend.market.structure.stages.market_clock.state import _end
from backend.market.structure.stages.market_dispatch.settings import Market
from backend.market.structure.stages.market_optimise.st import _one_price
from backend.tests.market.structure.test_market_baseline import (
    FULL,
    path,
    results,
    settings,
    system,
    two_days,
)
from backend.tests.market.structure.test_market_pasa import _out, _short, _tables

STORE = {"name": "lake", "bus": "A", "carrier": "hydro", "owner": "G", "p_nom": 50, "max_hours": 24}


# ── baselines ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("own", "saved"), [({"state_of_charge_initial": 600, "cyclic_state_of_charge": False}, 600), ({"state_of_charge_initial": 600, "cyclic_state_of_charge": True}, 0)])
def test_a_storage_that_is_not_cyclic_uses_its_first_energy_once(own: dict[str, Any], saved: float) -> None:
    """600 MWh in store take the place of gas once in two years, not once in each. A cyclic one saves nothing, and so does every one under ``all``."""
    for rule, less in (("as_stated", saved), ("all", 0)):
        sheets = system(RAGNAROK_SimProjects=[], storage_units=[STORE | own], RAGNAROK_SimBaseline=settings(storage_cycle=rule))
        out = solve(Task(sheets, 2030, [2033, 2034]))
        assert sum(out.years[y]["generation_mwh"]["gas"] for y in (2033, 2034)) == pytest.approx(2 * 100 * FULL - less, abs=1)


def test_a_storage_that_is_not_cyclic_cannot_go_from_period_to_period() -> None:
    days = [{"from": "01-01", "to": "01-01", "weight": 365}]
    sheets = two_days(RAGNAROK_SimBaselinePeriods=days, RAGNAROK_SimBaseline=settings(time="periods", peak_days=0, storage_cycle="as_stated"))
    with pytest.raises(ExchangeError, match="store is not cyclic, but periods do not follow"):
        solve(Task(sheets, 2030, [2031]))


def test_the_peak_day_by_date_and_by_net_load() -> None:
    """Flat use of 100 MW, wind of 150 MW on the first day only, one period that stands for the year. The day with the highest net load is the second: 2,400 MWh of gas."""
    days = [{"from": "01-01", "to": "01-01", "weight": 365}]

    def gas(**stated: Any) -> float:
        sheets = two_days(RAGNAROK_SimBaselinePeriods=days, RAGNAROK_SimBaseline=settings(time="periods", **stated))
        return solve(Task(sheets, 2030, [2031])).years[2031]["generation_mwh"].get("gas", 0.0)

    assert gas(peak_days=1) == pytest.approx(0, abs=1e-3)
    assert gas(peak_days=1, peak_less_carriers="wind") == pytest.approx(2400)
    assert gas(peak_dates="01-02") == pytest.approx(2400)
    with pytest.raises(ExchangeError, match="peak_dates names 05-05"):
        gas(peak_dates="05-05")


def test_a_period_may_go_over_the_new_year() -> None:
    days = [d.strftime("%Y-%m-%d 00:00") for d in pd.date_range("2031-01-01", "2031-12-31")]
    series = {"snapshots": [{"snapshot": t, "objective": 24, "stores": 24, "generators": 24} for t in days]}
    tables = {"RAGNAROK_SimBaselinePeriods": [{"from": "12-30", "to": "01-02", "weight": 365 / 4}], "RAGNAROK_SimBaseline": settings(time="periods", peak_days=0)}
    found = choose(tables, settings_of(tables), 2031, series, np.ones(365))
    assert [days[i][5:10] for i in found.take] == ["12-30", "12-31", "01-01", "01-02"]


def test_years_seen_ahead_decide_what_can_still_be_built_in_them() -> None:
    """The project takes 2 years. Seen from 2030, three years hold its first year; two years hold none of it."""
    build = {("build", "new", 2030): pytest.approx(50)}
    assert decide_year(system(RAGNAROK_SimBaseline=settings(foresight_years=3)), 2030)[0] == build == decide_year(system(), 2030)[0]
    assert decide_year(system(RAGNAROK_SimBaseline=settings(foresight_years=2)), 2030)[0] == {}


def test_the_parts_of_the_system_cost_are_a_setting() -> None:
    def cost(parts: str | None) -> tuple[dict[str, Any], list[str]]:
        sheets = system(RAGNAROK_SimDemandPath=path((2030, 100, None)), RAGNAROK_SimBaseline=settings(last_year=2030, system_cost_parts=parts))
        out = compare({w: results(sheets, None, 2030, 2030) for w in ("yearly", "actors")})
        return next(iter(out["ways"].values()))["years"][2030] if isinstance(out["ways"], dict) else out["ways"][0]["years"][2030], out["notes"]

    year, _ = cost(None)
    assert year["system_cost"] == pytest.approx(sum(year[k] for k in ("running_cost", "commitment_cost", "old_plants_cost", "new_plants_cost", "lines_cost", "shortage_cost")))
    year, notes = cost("running_cost, consumer_payments")
    assert year["system_cost"] == pytest.approx(year["running_cost"] + year["consumer_payments"])
    assert any("as system_cost_parts states" in n for n in notes)
    with pytest.raises(ExchangeError, match="system_cost_parts names 'price'"):
        cost("price")


def test_the_fuel_of_a_link_in_the_comparison() -> None:
    fuel = np.array([[10.0, 40.0]])
    assert [float((_part(fuel, r) * fuel).sum()) for r in ("cheapest", "dearest", "mean")] == [10, 40, 25]


# ── clock ─────────────────────────────────────────────────────────────────────
def test_a_stated_year_of_closing_goes_before_the_age() -> None:
    assert _end({"name": "u", "build_year": 2000, "lifetime": 40})["retire_year"] == 2040
    assert _end({"name": "u", "build_year": 2000, "lifetime": 40, "retire_year": 2035})["retire_year"] == 2035
    with pytest.raises(ExchangeError, match="u: retire_year is 'soon', not a year"):
        _end({"name": "u", "retire_year": "soon"})


def test_a_stated_value_that_is_not_seen_is_named() -> None:
    row = {"actor": "a", "name": "price", "item": None, "time": "2030-01", "value": 5}
    assert seen.replaced([row], [row | {"value": 7}]) == ["price"]
    assert seen.replaced([row], [row]) == [] == seen.replaced([row], [row | {"time": "2030-02", "value": 7}])


# ── PASA and optimised ST ─────────────────────────────────────────────────────
def test_a_margin_of_pasa_in_mw_and_of_the_largest_unit() -> None:
    """Without gas1 S is short of 10 MW. 31 MW more of 310 MW load are 21 MW in S. The largest unit has 300 MW: 300 * 210 / 310 more in S."""
    assert _short(_tables({"pasa_margin_mw": 31}, decisions=_out(gas1=200)))["S"] == pytest.approx(31)
    assert _short(_tables({"pasa_margin_largest": "yes"}, decisions=_out(gas1=200)))["S"] == pytest.approx(10 + 300 * 210 / 310)


@pytest.mark.parametrize(("rule", "want"), [("load_mean", 35), ("plain_mean", 30), ("highest", 40), ("bus", 20)])
def test_the_one_price_of_an_optimised_day(rule: str, want: float) -> None:
    """Prices 20 and 40, loads 10 and 30 MW: (200 + 1200) / 40 = 35."""
    price, load = pd.DataFrame({"A": [20.0], "B": [40.0]}), pd.DataFrame({"A": [10.0], "B": [30.0]})
    assert _one_price(price, load, Market(price_rule="uniform", optimised_price=rule, optimised_price_bus="A")) == pytest.approx([want])
    with pytest.raises(ExchangeError, match="C is no electric bus"):
        _one_price(price, load, Market(price_rule="uniform", optimised_price="bus", optimised_price_bus="C"))
