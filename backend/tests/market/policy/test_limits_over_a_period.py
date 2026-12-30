"""Limits over a period: the shared rules of ``market/policy/limits/shares.py``, and small runs that show what each kind of limit gives.

The model: 24 hours, one bus, load that changes by the hour. Coal costs 20, gas 60 and peak 150 per MWh, so each limit binds; coal and peak get dearer by the hour, so
every problem has one solution. A run in one solve must give the least cost of the same problem written out for ``scipy``; a rolling run of three windows of 8 hours
must use the whole limit and no more.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest
from scipy.optimize import linprog

from backend.market.policy.limits import (
    annual_budgets,
    carrier_output_cap,
    period_budgets,
)
from backend.market.policy.limits.shares import annual_to_run, use_on, window_share
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa

HOURS, HALF = 24, 12
RUN = HOURS / 8760.0  # yearly amounts are stated so that the 24 hours are the year
ROLLING = {"enabled": True, "horizonHours": 8, "overlapHours": 0}
STAMPS = [f"2030-01-01T{h:02d}:00:00" for h in range(HOURS)]
LOAD = [60.0 + 25.0 * np.cos(h / 24 * 2 * np.pi) + 0.3 * h for h in range(HOURS)]  # least in the second window
COAL, PEAK = [20.0 + 0.11 * h for h in range(HOURS)], [150.0 + 0.37 * h for h in range(HOURS)]


def model(**sheets: Any) -> dict[str, Any]:
    return {
        "snapshots": [{"snapshot": s, "objective": 1.0, "generators": 1.0, "stores": 1.0} for s in STAMPS],
        "buses": [{"name": "b"}],
        "carriers": [{"name": "coal", "co2_emissions": 0.34}, {"name": "gas", "co2_emissions": 0.2, "fuel_cost_thermal": 30.0}, {"name": "peak"}],
        "loads": [{"name": "L", "bus": "b", "p_set": 60.0}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(STAMPS, LOAD)],
        "generators": [
            {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 70.0, "marginal_cost": 20.0, "efficiency": 0.4},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 60.0, "efficiency": 0.5},
            {"name": "peak", "bus": "b", "carrier": "peak", "p_nom": 200.0, "marginal_cost": 150.0},
        ],
        "generators-marginal_cost": [{"snapshot": s, "coal": c, "peak": p} for s, c, p in zip(STAMPS, COAL, PEAK)],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
        **sheets,
    }


def run(given: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return run_pypsa(given, {"carbonPrice": 0.0, "discountRate": 0.0, **(scenario or {})}, {"enableLoadShedding": False, "rollingConfig": ROLLING, **options})


PERIOD = {"RAGNAROK_PeriodBudgets": [{"name": "coal-half", "measure": "energy", "sense": "<=", "carrier": "coal", "start": STAMPS[0], "end": STAMPS[HALF], "value": 200.0},
                                     {"name": "co2", "measure": "emissions", "sense": "<=", "period": "2030-01", "value": 800.0}]}
ANNUAL = {"RAGNAROK_AnnualBudgets": [{"component": "generators", "name": "gas", "attribute": "e_sum_max", "annual": 300.0 / RUN},
                                     {"component": "global_constraints", "name": "cap", "attribute": "constant", "annual": 800.0 / RUN}],
          "global_constraints": [{"name": "cap", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 0.0}]}
POLLUTANT = {"RAGNAROK_Pollutants": [{"name": "SOx", "limit": 4.0 / RUN}],
             "RAGNAROK_EmissionFactors": [{"pollutant": "SOx", "carrier": "coal", "factor": 2.0, "unit": "kg/MWh_fuel"},
                                          {"pollutant": "SOx", "carrier": "gas", "factor": 0.5, "unit": "kg/MWh_fuel"}]}
CONTRACT = {"RAGNAROK_FuelContracts": [{"name": "LNG", "carrier": "gas", "price": 5.0, "quantity": 1050.0 / RUN, "take_or_pay": 500.0 / RUN, "unused_price": 4.0}]}
CUSTOM = {"constraints": [{"enabled": True, "metric": "carrier_max_gen", "carrier": "coal", "value": 1150.0, "label": "coal cap"}]}

#: The limits of a case as rows (use per MWh of coal, of gas; hours; limit). Emissions per MWh of electricity: factor / efficiency.
CO2 = (0.34 / 0.4, 0.2 / 0.5, HOURS, 800.0)
LIMITS: dict[str, list[tuple[float, float, int, float]]] = {
    "period limits": [(1.0, 0.0, HALF, 200.0), CO2], "annual budgets": [(0.0, 1.0, HOURS, 300.0), CO2],
    "pollutant limit": [(0.002 / 0.4, 0.0005 / 0.5, HOURS, 4.0)], "fuel contract": [(0.0, 1 / 0.5, HOURS, 1050.0)], "custom constraint": [(1.0, 0.0, HOURS, 1150.0)],
}
GIVEN: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "period limits": (PERIOD, {}), "annual budgets": (ANNUAL, {}), "pollutant limit": (POLLUTANT, {}), "fuel contract": (CONTRACT, {}), "custom constraint": ({}, CUSTOM),
}


def power(result: dict[str, Any]) -> np.ndarray:
    """MW of coal, gas and peak by hour."""
    return np.array([[row.get(g, 0.0) for g in ("coal", "gas", "peak")] for row in result["outputs"]["series"]["generators-p"]])


def used(p: np.ndarray, limits: list[tuple[float, float, int, float]]) -> list[float]:
    return [float((p[:hours, :2] @ [coal, gas]).sum()) for coal, gas, hours, _ in limits]


def least_cost(limits: list[tuple[float, float, int, float]], gas_price: float) -> float:
    """The same small problem, written out for ``scipy``: load met every hour, the limits as rows."""
    price = np.column_stack([COAL, np.full(HOURS, gas_price), PEAK])
    rows = [np.column_stack([np.full(HOURS, coal), np.full(HOURS, gas), np.zeros(HOURS)]) * (np.arange(HOURS) < hours)[:, None] for coal, gas, hours, _ in limits]
    best = linprog(price.ravel(), A_ub=np.array([r.ravel() for r in rows]), b_ub=[r[3] for r in limits],
                   A_eq=np.kron(np.eye(HOURS), np.ones(3)), b_eq=LOAD, bounds=[(0, 70), (0, 60), (0, 200)] * HOURS)
    assert best.status == 0
    return float(best.fun)


@pytest.mark.parametrize("name", GIVEN)
def test_one_solve_gives_the_least_cost_under_the_limit(name: str) -> None:
    """Gas costs 30 / 0.5 = 60 per MWh, and 5 / 0.5 = 10 under the contract."""
    sheets, scenario = GIVEN[name]
    p = power(run(model(**sheets), scenario, rollingConfig={"enabled": False}))
    gas = 10.0 if name == "fuel contract" else 60.0
    np.testing.assert_allclose((p * np.column_stack([COAL, np.full(HOURS, gas), PEAK])).sum(), least_cost(LIMITS[name], gas), rtol=1e-6)
    np.testing.assert_allclose(used(p, LIMITS[name]), [r[3] for r in LIMITS[name]], rtol=1e-6)


@pytest.mark.parametrize("name", GIVEN)
def test_windows_of_a_rolling_run_use_the_whole_limit_and_no_more(name: str) -> None:
    sheets, scenario = GIVEN[name]
    np.testing.assert_allclose(used(power(run(model(**sheets), scenario)), LIMITS[name]), [r[3] for r in LIMITS[name]], rtol=1e-6)


def test_day_ahead_and_real_time_keep_the_limits_of_a_period() -> None:
    """All of the cheap contract fuel is taken; what gas burns beyond it is bought at the market price."""
    result = run(model(**PERIOD, **CONTRACT), dayAheadConfig={"enabled": True, "intervalHours": 8})
    p, limits = power(result), LIMITS["period limits"]
    np.testing.assert_allclose(p.sum(axis=1), LOAD, rtol=1e-6)
    np.testing.assert_allclose(used(p, limits), [200.0, 800.0], rtol=1e-6)
    np.testing.assert_allclose(result["fuelContracts"]["contracts"][0]["taken"], 1050.0, rtol=1e-6)


def test_a_stretch_of_the_market_simulation_gets_its_share_of_the_year() -> None:
    """Half of the 24 hours, solved in windows of 6: coal may give 600 MWh in the 24 hours, so 600 * 12 / 24 = 300 in these."""
    from backend.market.structure.stages.market_optimise import st
    from backend.tests._market_dispatch_case import case, step_of

    units = [{"name": "coal", "carrier": "coal", "p_nom": 100, "marginal_cost": 10}, {"name": "gas", "p_nom": 100, "marginal_cost": 50}]
    tables = case({"A": [40.0 + h for h in range(HOURS)]}, units, {"price_rule": "zonal", "shortage_value": 1000},
                  RAGNAROK_AnnualBudgets=[{"component": "generators", "name": "coal", "attribute": "e_sum_max", "annual": 600.0 / RUN}])
    out = st(tables, step_of(0, hours=HALF), 6, 0)
    assert sum(r["mw"] for r in out["dispatch"] if r["asset"] == "coal") == pytest.approx(300.0, rel=1e-6)


# ── one test for each shared rule: the same value as every copy it replaced, to the last bit unless said otherwise ──


RNG = np.random.default_rng(11)


def test_annual_to_run_gives_what_the_four_copies_gave() -> None:
    for value, hours in RNG.uniform(1, 1e7, (500, 2)):
        assert annual_to_run(value, hours) == value * hours / 8760.0  # pollutant limits, market simulation
        assert value * annual_to_run(1.0, hours) == value * (hours / 8760.0)  # annual budgets, fuel contracts
        np.testing.assert_allclose(annual_to_run(value, hours), value * (hours / 8760.0), rtol=1e-15, atol=0)  # the two orders differ in the last digit only
    assert annual_to_run(8760.0, 168.0) == 168.0


def test_window_share_gives_what_the_three_copies_gave() -> None:
    hours, period = RNG.uniform(0.5, 3.0, 96), np.arange(96) < 80
    for first, end in ((0, 24), (16, 40), (64, 96)):
        now, left = slice(first, end), slice(first, None)
        inside = hours * period
        part = float(inside[now].sum()) / float(inside[left].sum())
        assert window_share(inside, now, left) == part  # period budgets, fuel contracts
        rows = np.arange(96)
        bools = (rows >= first) & (rows < end) & period, (rows >= first) & period
        rest = 1234.5
        assert window_share(hours, *bools, rest) == rest * float(hours[bools[0]].sum()) / float(hours[bools[1]].sum())  # market simulation
        np.testing.assert_allclose(window_share(hours, *bools, rest), rest * part, rtol=1e-14, atol=0)
    assert window_share(hours * period, slice(80, 96), slice(80, None)) is None
    assert window_share(np.ones(4), slice(0, 1), slice(0, None), of=100.0) == 25.0


def test_use_on_gives_what_the_copies_gave() -> None:
    power = pd.DataFrame(RNG.uniform(0, 300, (96, 5)), columns=list("abcde"))
    power.iloc[3, 1] = np.nan
    factors, hours, rows = pd.Series({"b": 0.85, "d": 0.4, "not there": 1.0}), RNG.uniform(0.5, 3.0, 96), RNG.random(96) < 0.6
    filled = power.reindex(columns=factors.index).fillna(0.0)
    got = use_on(power, factors, hours, rows)
    assert got == float((filled.loc[rows].mul(hours[rows], axis=0) * factors).to_numpy().sum())  # period budgets
    np.testing.assert_allclose(got, (filled * factors).sum(axis=1).to_numpy() @ (hours * rows), rtol=1e-13, atol=0)  # pollutant limits, market simulation
    column = power["a"].to_numpy()
    assert use_on(pd.DataFrame({"a": column}), pd.Series({"a": 1.0}), hours, rows) == float((column * hours)[rows].sum())  # fuel contracts
    assert use_on(power, factors, hours, np.zeros(96, dtype=bool)) == use_on(power, factors.iloc[:0], hours, rows) == 0.0


def _context(**given: Any) -> SimpleNamespace:
    off = SimpleNamespace(enabled=False)
    return SimpleNamespace(**{"options": {}, "pathway": off, "stochastic": off, "pf_enabled": False, "contingency_enabled": False, **given})


def test_the_output_cap_and_the_budgets_refuse_the_same_modes() -> None:
    on = SimpleNamespace(enabled=True)
    assert carrier_output_cap.refused_modes is period_budgets.refused_modes
    assert period_budgets.refused_modes(_context()) == []
    assert period_budgets.refused_modes(_context(pathway=on, stochastic=on, pf_enabled=True, contingency_enabled=True)) == ["power-flow", "contingency"]
    assert period_budgets.refused_modes(_context(pathway=on, stochastic=on)) == []


# ── what carries over between windows ────────────────────────────────────────


def test_a_standard_constraint_carries_over_and_the_constraint_language_does_not() -> None:
    """Both limit coal to 1150 MWh, 383.3 in each of the three windows. The second window has 343 MWh of load: a standard constraint gives the rest to the third window,
    a line of the constraint language keeps a flat share for each window, so the run ends below the limit (docs/backend.md, "Period budgets")."""
    second = sum(LOAD[8:16])
    assert second < 1150 / 3
    np.testing.assert_allclose(power(run(model(), CUSTOM))[:, 0].sum(), 1150.0, rtol=1e-6)
    np.testing.assert_allclose(power(run(model(), {"customDsl": "gen(coal) <= 1150"}))[:, 0].sum(), 2 * 1150 / 3 + second, rtol=1e-6)


@pytest.mark.parametrize("rolling", [ROLLING, {"enabled": True, "window": "month"}, {"enabled": False}], ids=["hours", "month", "off"])
def test_every_annual_budget_of_a_rolling_run_is_tracked(rolling: dict[str, Any]) -> None:
    """So the share without carry-over (``annual_budgets.extra_functionality``) has nothing left to limit: it needs a rolling step and a budget that is not tracked."""
    n, _ = build_network(model(**ANNUAL), {}, {"enableLoadShedding": False, "rollingConfig": rolling})
    table = n.meta[annual_budgets.META_KEY]
    assert len(table) == 2
    assert all(bool(t.get("tracked")) == rolling["enabled"] for t in table)
    assert ("ragnarok_rolling_step" in n.meta) == rolling["enabled"]
