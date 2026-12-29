"""Choices of the component functions that were fixed in the code: what is entered is what is applied, against values computed by hand."""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
from numpy.testing import assert_allclose

from backend.component.demand.ev import ev_movement, fleet
from backend.component.demand.flexible import flex, flex_network
from backend.component.demand.forecast import drivers, growth
from backend.component.demand.p2x import technologies
from backend.component.network.line_rating import on_log
from backend.component.renewables.siting import availability, tables
from backend.model.build import conversions
from backend.run.engine.emission_charges import term
from backend.run.engine.emission_charges.price import CarbonPriceConfig
from backend.run.engine.results import run_pypsa
from backend.tests._p2x_fixtures import H2_SPEC, SCENARIO, night_gas_network, series, stamps, with_chain
from backend.tests._plants_fixtures import SCENARIO as PLANT_SCENARIO
from backend.tests.component.generation.test_plants_cofiring import S_MAX, _flows, _network_case
from backend.tests.component.network.test_contingency import _triangle

DAY = tuple(stamps("2030-07-01", 24))


def at(*hours: int, of: int = 24) -> tuple[float, ...]:
    return tuple(1.0 if h in hours else 0.0 for h in range(of))


# ── demand forecast and electric vehicles ─────────────────────────────────────

def test_added_heat_follows_the_stated_hours_and_months() -> None:
    """240 MWh in hours 12 and 13 alone, half each: 120 MW. With the peak in January the season of July is 0, so there is no hour for it."""
    mw = drivers.added_mw(DAY, 240.0, 0.0, 1.0, heat_profile=at(12, 13), heat_peak_month=7)
    assert_allclose(mw, [120.0 if h in (12, 13) else 0.0 for h in range(24)], atol=1e-9)
    with pytest.raises(ValueError, match="no hour to go to"):
        drivers.added_mw(DAY, 240.0, 0.0, 1.0, heat_profile=at(12, 13), heat_peak_month=1)


def test_month_weights_split_the_energy() -> None:
    """One noon snapshot in January and one in July, weights 1 and 3: 25 and 75 of 100 MWh."""
    months = (1.0, *[0.0] * 5, 3.0, *[0.0] * 5)
    mw = drivers.added_mw(("2030-01-01T12:00:00", "2030-07-01T12:00:00"), 100.0, 0.0, 1.0, heat_profile=(1.0,) * 24, heat_months=months)
    assert_allclose(mw, [25.0, 75.0], rtol=1e-12)


def test_the_season_is_a_cosine_around_the_peak_month() -> None:
    """Weights by hand: January 1, April and October 0.5 with the peak in January."""
    stamp = tuple(f"2030-{m:02d}-01T12:00:00" for m in (1, 4, 10))
    assert_allclose(drivers.added_mw(stamp, 100.0, 0.0, 1.0, heat_profile=(1.0,) * 24, heat_peak_month=1), [50.0, 25.0, 25.0], rtol=1e-12)


@pytest.mark.parametrize(("plan", "said"), [
    ({"heat_profile": [1.0] * 23}, "24 values"), ({"ev_profile": [0.0] * 24}, "above 0"), ({"heat_peak_month": 13}, "month from 1 to 12"),
])
def test_a_shape_that_cannot_be_used_is_refused(plan: dict[str, Any], said: str) -> None:
    with pytest.raises(ValueError, match=said):
        drivers.shapes(plan)


def test_a_snapshot_without_a_date_is_refused_not_guessed() -> None:
    with pytest.raises(ValueError, match="no date and time"):
        drivers.check_stamps(["now"])


def test_a_trend_below_zero_is_said() -> None:
    """Differenced twice (0, 2, 0) a total that falls by 1, then 2, then 3 goes on falling: 0 is reached, and the note says so."""
    rows = {"loads-p_set": [{"snapshot": f"{2016 + i}-01-01T00:00:00", "L": 100.0 - i * (i + 1) / 2} for i in range(7)]}
    factor, note = growth.estimate_growth_factor(rows, 2022, 2050, "arima", [0, 2, 0])
    assert factor == 0.0 and "ARIMA(0,2,0)" in note and "falls below 0" in note


def test_ev_charging_follows_the_stated_hours() -> None:
    """1000 cars x 10 kWh x 1 day = 10 MWh; 60 % at home in hour 2, 40 % at work in hour 11."""
    night, work, energy = ev_movement.charging_mw(DAY, 1000, 10, 0.6, 1.0, at(2), at(11))
    assert_allclose(energy, 10.0)
    assert_allclose([night[2], work[11], night.sum(), work.sum()], [6.0, 4.0, 6.0, 4.0], atol=1e-9)


CARS = {"name": "cars", "bus": "b", "vehicles": 1000, "batteryKWh": 40.0, "chargerKW": 10.0, "dailyKWh": 4.0, "cyclic": True, "driving": [1.0] * 24}


def test_a_fleet_that_drives_at_weekends_only() -> None:
    """168 values: driving in the noon hour of Saturday and Sunday. A week is 7 x 4 MWh = 28, so 14 MWh in each of the two hours."""
    snaps = stamps("2030-01-04", 72)  # Friday to Sunday
    driving = [1.0 if h in (5 * 24 + 12, 6 * 24 + 12) else 0.0 for h in range(168)]
    out = fleet.compute_rows({"buses": [{"name": "b"}], "snapshots": [{"snapshot": s} for s in snaps]}, {"fleets": [{**CARS, "driving": driving}]})
    drain = np.array([r["ev_cars"] for r in out["model"]["storage_units-inflow"]])
    assert_allclose(drain[[12, 36, 60]], [0.0, -14.0, -14.0], atol=1e-9)
    assert_allclose(drain.sum(), -28.0)


def test_a_fleet_that_cannot_recharge_is_built_and_said() -> None:
    out = fleet.compute_rows({"buses": [{"name": "b"}], "snapshots": [{"snapshot": s} for s in DAY]}, {"fleets": [{**CARS, "chargerKW": 0.1}]})
    assert out["fleets"] and any("more than the chargers can put back" in n for n in out["notes"])


# ── flexible demand: periods with another first day ───────────────────────────

@pytest.mark.parametrize(("per", "when", "first", "hours"), [
    ("week", "2030-01-02 05:00", "2029-12-31", 168.0), ("week@thu", "2030-01-02 05:00", "2029-12-27", 168.0),
    ("month@15", "2030-03-14 23:00", "2030-02-15", 28 * 24.0), ("month@15", "2030-03-15 00:00", "2030-03-15", 31 * 24.0),
    ("year@04-01", "2030-03-31 23:00", "2029-04-01", 8760.0), ("year@04-01", "2027-04-01 00:00", "2027-04-01", 8784.0),
    ("year", "2028-06-01", "2028-01-01", 8784.0), ("month", "2028-02-10", "2028-02-01", 29 * 24.0), ("day", "2030-01-02 05:00", "2030-01-02", 24.0),
])
def test_a_period_starts_on_its_first_day(per: str, when: str, first: str, hours: float) -> None:
    t = pd.Timestamp(when)
    assert flex_network._calendar(t, per) == pd.Timestamp(first)
    assert flex_network._calendar_hours(t, per) == hours


@pytest.mark.parametrize("per", ["week@xyz", "month@31", "year@02-30", "day@3", "week@"])
def test_a_first_day_there_is_not(per: str) -> None:
    assert flex.calendar_of(per) is None


# ── power-to-X and co-firing ──────────────────────────────────────────────────

def test_loaded_costs_are_converted_and_a_stated_one_is_not() -> None:
    one, many = (technologies.load_values(["electrolyser_aec"], rate) for rate in (1.0, 1500.0))
    found = technologies.resolve_parameters({**many, "electrolyser_aec.capex": 600})["electrolyser_aec"]
    assert found["capex"] == 600 and found["lifetime"] == one["electrolyser_aec.lifetime"]
    assert_allclose(many["electrolyser_aec.capex"], 1500.0 * one["electrolyser_aec.capex"])


TWO = {"enabled": True, "scenarios": [{"name": "low", "weight": 0.5}, {"name": "high", "weight": 0.5, "overrides": [
    {"sheet": "loads", "attribute": "p_set", "scopeType": "all", "scopeValue": "", "operation": "multiply", "value": 1.2}]}]}


@pytest.mark.parametrize("scope", ["hourly", "period"])
def test_a_blend_cap_holds_with_scenarios(scope: str) -> None:
    """The cheap hydrogen is used up to the cap in each scenario, so the mean over the scenarios has the share of the cap too: for each of the
    hours with hydrogen (hourly), or over the day (period)."""
    model, built = _network_case({"blendMax": 0.30, "blendUnit": "vol", "blendScope": scope})
    h, g = _flows(run_pypsa(model, PLANT_SCENARIO, {"stochasticConfig": TWO}), built)
    assert h.sum() > 100.0
    if scope == "hourly":
        assert_allclose((h / (h + g))[:12], S_MAX, rtol=1e-6)
    else:
        assert_allclose(h.sum() / (h + g).sum(), S_MAX, rtol=1e-6)


def test_monthly_matching_with_scenarios() -> None:
    """The electrolyser energy of the month is at most that of the wind, while single hours without wind may run."""
    model, _ = with_chain(night_gas_network(hours=24), H2_SPEC)
    res = run_pypsa(model, SCENARIO, {"rfnboConfig": {"enabled": True, "temporal": "monthly"}, "stochasticConfig": TWO})
    used, wind = (np.array(series(res, sheet, name)).sum() for sheet, name in (("links-p0", "p2x_electrolyser"), ("generators-p", "wind")))
    assert used > 100.0
    assert_allclose(wind, used, rtol=1e-6)  # wind (30) is dearer than gas (20): no more of it than the rule asks for


def test_matching_holds_in_every_scenario() -> None:
    """Wind is there by day only, so with hourly matching the electrolyser stands still at night whatever the demand of the scenario."""
    model, _ = with_chain(night_gas_network(hours=24), H2_SPEC)
    res = run_pypsa(model, SCENARIO, {"rfnboConfig": {"enabled": True, "temporal": "hourly"}, "stochasticConfig": TWO})
    p0 = np.array(series(res, "links-p0", "p2x_electrolyser"))
    assert_allclose(p0[[h for h in range(24) if not 8 <= h < 20]], 0.0, atol=1e-6)
    assert p0.sum() > 100.0


# ── network ───────────────────────────────────────────────────────────────────

def test_an_emergency_rating_decides_what_is_overloaded() -> None:
    """An outage puts 200 MW on 150 MVA, 133 % of s_nom: overloaded at a factor of 1.2, not at 1.4. The loading shown stays the same."""
    seen = {}
    for factor in (1.2, 1.4):
        res = run_pypsa(_triangle(150.0), {"discountRate": 0.0, "carbonPrice": 0.0}, {"contingencyConfig": {"enabled": True, "ratingFactor": factor}})
        seen[factor] = res["contingency"]
    assert (seen[1.2]["secure"], seen[1.4]["secure"]) == (False, True)
    assert_allclose(seen[1.4]["contingencies"][0]["worstLoadingPct"], 200 / 150 * 100, rtol=1e-3)


def test_a_line_rated_by_month() -> None:
    p = {"name": "l", "shares": {"l": [m / 10 for m in range(1, 13)]}, "stamps": ("2030-01-15T00:00:00", "2030-08-15T00:00:00"), "summer_months": (4, 5), "compose": False}
    p = {**p, "shares": {"l": tuple(p["shares"]["l"])}}
    assert_allclose(on_log._effect(np.array([math.nan, math.nan]), 1.0, p).astype(float), [0.1, 0.8])


# ── siting ────────────────────────────────────────────────────────────────────

def test_a_gap_is_filled_as_stated() -> None:
    """Values 0.2 at 00:00 and 0.8 at 03:00; 01:00 and 02:00 lie on the line between: 0.4 and 0.6."""
    frame = pd.DataFrame({"a": [0.2, 0.8]}, index=pd.to_datetime(["2030-01-01T00:00", "2030-01-01T03:00"]))
    labels = stamps("2030-01-01", 5)
    between = availability.align(frame, 0.0, labels, "between")
    nothing = availability.align(frame, 0.0, labels, "none")
    assert_allclose(np.asarray(between.values)[:, 0], [0.2, 0.4, 0.6, 0.8, math.nan], rtol=1e-12)
    assert np.isnan(np.asarray(nothing.values)[1:3, 0]).all()


def test_times_that_cannot_be_read_are_left_out_and_counted() -> None:
    df = pd.DataFrame({"timestamp": ["x", "2030-01-01T01:00", "2030-01-01T02:00"], "S": [1, 0.5, 0.6]})
    wide, report = tables.to_wide(df, "wide", "UTC", "sites")
    assert len(wide) == 2 and report["timestamps"]["unparseable"] == 1


# ── conversions ───────────────────────────────────────────────────────────────

MODEL = {"buses": [{"name": "h2", "carrier": "hydrogen"}, {"name": "north", "carrier": "HV"}, {"name": "h2b", "carrier": "hydrogen"}],
         "carriers": [{"name": "HV", "electricity": "true"}]}


def test_a_conversion_takes_the_stated_numbers_and_bus() -> None:
    template = conversions.get_template("electrolyser")
    assert conversions.default_anchor_bus(MODEL) == "north"
    own = conversions.with_values(template, {"efficiency": 0.5, "lifetime": 12})
    carrier = template["output"]["carrier"]
    model = {**MODEL, "buses": [{**b, "carrier": carrier} if b["name"].startswith("h2") else b for b in MODEL["buses"]]}
    link = conversions.build_conversion_fragment(own, anchor_bus="north", p_nom=10, extendable=False, name=None, model=model,
                                        carrier_buses={carrier: "h2b"})["sheets"]["links"][0]
    assert (link["bus0"], link["bus1"], link["efficiency"], link["lifetime"], link["p_nom"]) == ("north", "h2b", 0.5, 12, 10)
    with pytest.raises(ValueError, match="takes efficiency"):
        conversions.with_values(template, {"colour": 1})


# ── carbon ────────────────────────────────────────────────────────────────────

def test_a_link_that_pays_no_carbon_is_said() -> None:
    n = pypsa.Network()
    n.add("Carrier", "gas", co2_emissions=0.2)
    n.add("Bus", ["f", "e"])
    n.add("Link", "plant", bus0="f", bus1="e", carrier="gas", p_nom=1)
    assert any("plant" in note and "pays nothing itself" in note for note in term.build_notes(n, CarbonPriceConfig(scalar=10.0, schedule=(), enabled=True), "EUR"))
