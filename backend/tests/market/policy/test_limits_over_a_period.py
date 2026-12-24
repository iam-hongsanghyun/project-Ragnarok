"""Limits over a period: the shared rules of ``market/policy/limits/shares.py``, and runs that must keep the numbers they had before those rules were shared.

``fixtures/limits_over_a_period.json`` holds the runs of :data:`CASES` as the program gave them before the copies were united (commit 7839b3e7).
Write it again with ``python -m backend.tests.market.policy.test_limits_over_a_period`` only when a number is meant to change.

The model: 48 hours, two buses, load that changes by the hour. Costs change by the hour too, so every problem has one solution.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.market.policy.limits import (
    annual_budgets,
    carrier_output_cap,
    period_budgets,
)
from backend.market.policy.limits.shares import annual_to_run, use_on, window_share
from backend.paths import BACKEND_DIR
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa

FIXTURE = BACKEND_DIR / "tests" / "fixtures" / "limits_over_a_period.json"
HOURS = 48
RUN = HOURS / 8760.0
ROLLING = {"enabled": True, "horizonHours": 20, "overlapHours": 4}


def model(**sheets: Any) -> dict[str, Any]:
    stamps = [f"2030-01-{1 + h // 24:02d}T{h % 24:02d}:00:00" for h in range(HOURS)]
    load = [60.0 + 25.0 * np.sin(h / 24 * 2 * np.pi) + 0.3 * h for h in range(HOURS)]
    return {
        "snapshots": [{"snapshot": s, "objective": 1.0, "generators": 1.0, "stores": 1.0} for s in stamps],
        "buses": [{"name": "a"}, {"name": "b"}],
        "carriers": [{"name": "coal", "co2_emissions": 0.34}, {"name": "gas", "co2_emissions": 0.2, "fuel_cost_thermal": 30.0}, {"name": "peak"}],
        "loads": [{"name": "L", "bus": "b", "p_set": 60.0}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(stamps, load)],
        "links": [{"name": "ab", "bus0": "a", "bus1": "b", "p_nom": 500.0, "p_min_pu": -1.0, "efficiency": 1.0}],
        "generators": [
            {"name": "coal", "bus": "a", "carrier": "coal", "p_nom": 70.0, "marginal_cost": 20.0, "efficiency": 0.4},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 60.0, "efficiency": 0.5},
            {"name": "peak", "bus": "b", "carrier": "peak", "p_nom": 200.0, "marginal_cost": 150.0},
        ],
        "generators-marginal_cost": [{"snapshot": s, "coal": 20.0 + 0.11 * h, "peak": 150.0 + 0.37 * h} for h, s in enumerate(stamps)],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
        **sheets,
    }


def run(given: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return run_pypsa(given, {"carbonPrice": 0.0, "discountRate": 0.0, **(scenario or {})}, {"enableLoadShedding": False, "rollingConfig": ROLLING, **options})


def custom(metric: str, carrier: str, value: float) -> dict[str, Any]:
    return {"constraints": [{"enabled": True, "metric": metric, "carrier": carrier, "value": value, "label": metric}]}


PERIOD = {"RAGNAROK_PeriodBudgets": [{"name": "coal-day", "measure": "energy", "carrier": "coal", "start": "2030-01-01", "end": "2030-01-02", "value": 700.0},
                                     {"name": "co2", "measure": "emissions", "period": "2030-01", "value": 1900.0}]}
ANNUAL = {"RAGNAROK_AnnualBudgets": [{"component": "generators", "name": "gas", "attribute": "e_sum_max", "annual": 1200.0 / RUN},
                                     {"component": "global_constraints", "name": "cap", "attribute": "constant", "annual": 1900.0 / RUN}],
          "global_constraints": [{"name": "cap", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 0.0}]}
POLLUTANT = {"RAGNAROK_Pollutants": [{"name": "SOx", "limit": 8.0 / RUN}],
             "RAGNAROK_EmissionFactors": [{"pollutant": "SOx", "carrier": "coal", "factor": 2.0, "unit": "kg/MWh_fuel"},
                                          {"pollutant": "SOx", "carrier": "gas", "factor": 0.5, "unit": "kg/MWh_fuel"}]}
CONTRACT = {"RAGNAROK_FuelContracts": [{"name": "LNG", "carrier": "gas", "price": 5.0, "quantity": 2100.0 / RUN, "take_or_pay": 1000.0 / RUN, "unused_price": 4.0}]}


def _stretch() -> dict[str, Any]:
    """Three days of the market simulation, solved in windows of a day, with a yearly limit that has no plan."""
    from backend.market.structure.stages.market_optimise import st
    from backend.tests._market_dispatch_case import case, step_of

    units = [{"name": "coal", "carrier": "coal", "p_nom": 100, "marginal_cost": 10}, {"name": "gas", "p_nom": 100, "marginal_cost": 50}]
    tables = case({"A": [40.0 + h % 24 for h in range(120)]}, units, {"price_rule": "zonal", "shortage_value": 1000},
                  RAGNAROK_AnnualBudgets=[{"component": "generators", "name": "coal", "attribute": "e_sum_max", "annual": 3000.0 * 8760 / 120}])
    return {k: v for k, v in st(tables, step_of(1, hours=72), 24, 0).items() if k in ("dispatch", "state_operation")}


CASES: dict[str, Callable[[], dict[str, Any]]] = {
    "period limits": lambda: run(model(**PERIOD)),
    "period limits, one solve": lambda: run(model(**PERIOD), rollingConfig={"enabled": False}),
    "annual budgets": lambda: run(model(**ANNUAL)),
    "annual budgets, one solve": lambda: run(model(**ANNUAL), rollingConfig={"enabled": False}),
    "pollutant limit": lambda: run(model(**POLLUTANT)),
    "fuel contract": lambda: run(model(**CONTRACT)),
    "custom constraint": lambda: run(model(), custom("carrier_max_gen", "coal", 1500.0)),
    "constraint language": lambda: run(model(), {"customDsl": "gen(coal) <= 1500"}),
    "day-ahead and real time": lambda: run(model(**PERIOD, **CONTRACT), dayAheadConfig={"enabled": True, "intervalHours": 8}),
    "market simulation": _stretch,
}


def numbers(result: dict[str, Any]) -> dict[str, Any]:
    """What the limits decide: hourly output, duals, and the blocks of budgets, pollutants and contracts."""
    if "dispatch" in result:
        return {k: result[k] for k in ("dispatch", "state_operation")}
    series = result["outputs"]["series"]["generators-p"]
    out = {"p": {g: [row.get(g, 0.0) for row in series] for g in ("coal", "gas", "peak")}}
    out |= {k: result.get(k) for k in ("appliedConstraints", "annualBudgets", "pollutants", "fuelContracts", "costBreakdown")}
    return json.loads(json.dumps(out, default=str))


def same(got: Any, want: Any, where: str) -> None:
    if isinstance(want, dict):
        assert set(got) == set(want), where
        for k in want:
            same(got[k], want[k], f"{where}.{k}")
    elif isinstance(want, list):
        assert len(got) == len(want), where
        for i, (a, b) in enumerate(zip(got, want)):
            same(a, b, f"{where}[{i}]")
    elif isinstance(want, float) or (isinstance(want, int) and not isinstance(want, bool)):
        np.testing.assert_allclose(got, want, rtol=1e-9, atol=1e-7, err_msg=where)
    else:
        assert got == want, where


@pytest.mark.parametrize("name", CASES)
def test_the_run_has_the_numbers_it_had_before(name: str) -> None:
    same(numbers(CASES[name]()), json.loads(FIXTURE.read_text(encoding="utf-8"))[name], name)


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
    assert period_budgets.refused_modes(_context(pathway=on, stochastic=on, pf_enabled=True, contingency_enabled=True)) == [
        "multi-investment-period pathway", "stochastic", "power-flow", "contingency"]
    assert period_budgets.refused_modes(_context(pathway=on, options={"chainStage": {"kind": "invest"}})) == []


# ── what carries over between windows ────────────────────────────────────────


def test_a_standard_constraint_carries_over_and_the_constraint_language_does_not() -> None:
    """Both limit coal to 1500 MWh. The night of the second day cannot use its hours' share: a standard constraint gives the rest to the later windows, a line of the
    constraint language keeps a flat share for each window, so the run ends below the limit (docs/backend.md, "Period budgets")."""
    kept = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert sum(kept["custom constraint"]["p"]["coal"]) == pytest.approx(1500.0, rel=1e-6)
    assert sum(kept["constraint language"]["p"]["coal"]) < 1500.0 - 1.0


@pytest.mark.parametrize("rolling", [ROLLING, {"enabled": True, "window": "month"}, {"enabled": False}], ids=["hours", "month", "off"])
def test_every_annual_budget_of_a_rolling_run_is_tracked(rolling: dict[str, Any]) -> None:
    """So the share without carry-over (``annual_budgets.extra_functionality``) has nothing left to limit: it needs a rolling step and a budget that is not tracked."""
    n, _ = build_network(model(**ANNUAL), {}, {"enableLoadShedding": False, "rollingConfig": rolling})
    table = n.meta[annual_budgets.META_KEY]
    assert len(table) == 2
    assert all(bool(t.get("tracked")) == rolling["enabled"] for t in table)
    assert ("ragnarok_rolling_step" in n.meta) == rolling["enabled"]


def _capture(name: str) -> tuple[str, Any]:
    return name, numbers(CASES[name]())


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(8) as pool:
        FIXTURE.write_text(json.dumps(dict(pool.map(_capture, CASES)), separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
