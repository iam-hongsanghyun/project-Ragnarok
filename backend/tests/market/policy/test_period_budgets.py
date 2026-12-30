"""Period budgets (``RAGNAROK_PeriodBudgets``) and whole-run limits under rolling horizon.

Baselines are worked by hand. The model: one bus, 80 MW flat load, 24 hours over the turn of a month (12 h of January
and 12 h of February 2030). A free hydro unit (100 MW, 0/MWh) and gas at 50/MWh.
Hydro's monthly budgets (Jan 400 MWh, Feb 300 MWh) bind, so gas serves the rest:

    objective = 50 * (80 * 24 - (400 + 300)) = 50 * 1220 = 61 000

A rolling run must reach the same answer whatever the window length: each window gets what is left of the month's
budget, so the months' totals come out exactly at the budget, never above.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
import xarray as xr
from fastapi import HTTPException

from backend.run.engine.results import run_pypsa

STEP_H = 1
LOAD = 80.0
JAN, FEB = 400.0, 300.0
HOURS = 24 * STEP_H
OBJECTIVE = 50.0 * (LOAD * HOURS - (JAN + FEB))


def _model(budgets: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    stamps = pd.date_range("2030-01-31 12:00", periods=24, freq=f"{STEP_H}h")
    return {
        "snapshots": [{"snapshot": s.isoformat(), "objective": STEP_H, "generators": STEP_H, "stores": STEP_H} for s in stamps],
        "buses": [{"name": "b"}],
        "carriers": [{"name": "hydro", "co2_emissions": 0.0}, {"name": "gas", "co2_emissions": 0.5}],
        "loads": [{"name": "L", "bus": "b", "p_set": LOAD}],
        "generators": [
            {"name": "hydro", "bus": "b", "carrier": "hydro", "p_nom": 100, "marginal_cost": 0},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 1000, "marginal_cost": 50},
        ],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
        **({"RAGNAROK_PeriodBudgets": budgets} if budgets is not None else {}),
    }


MONTHLY = [
    {"name": "hydro-jan", "measure": "energy", "carrier": "hydro", "period": "2030-01", "sense": "<=", "value": JAN},
    {"name": "hydro-feb", "measure": "energy", "carrier": "hydro", "period": "2030-02", "sense": "<=", "value": FEB},
]


def _run(model: dict[str, Any], rolling: dict[str, Any] | None = None) -> dict[str, Any]:
    opts: dict[str, Any] = {"enableLoadShedding": False}
    if rolling:
        opts["rollingConfig"] = {"enabled": True, **rolling}
    return run_pypsa(model, {"carbonPrice": 0.0, "discountRate": 0.0}, opts)


def _monthly_energy(res: dict[str, Any], gen: str) -> dict[str, float]:
    rows = res["outputs"]["series"]["generators-p"]
    frame = pd.DataFrame(rows)
    frame["month"] = pd.to_datetime(frame["snapshot"]).dt.strftime("%Y-%m")
    return {m: float(g[gen].sum() * STEP_H) for m, g in frame.groupby("month")}


def _objective(res: dict[str, Any]) -> float:
    rows = res["outputs"]["series"]["generators-p"]
    frame = pd.DataFrame(rows)
    return float(frame["gas"].sum() * STEP_H * 50.0 + frame["hydro"].sum() * 0.0)


def test_single_solve_binds_each_month_exactly() -> None:
    res = _run(_model(MONTHLY))
    energy = _monthly_energy(res, "hydro")
    assert energy["2030-01"] == pytest.approx(JAN, rel=1e-6)
    assert energy["2030-02"] == pytest.approx(FEB, rel=1e-6)
    assert _objective(res) == pytest.approx(OBJECTIVE, rel=1e-6)


@pytest.mark.parametrize("horizon,overlap", [(12, 0), (7, 0), (6, 2)])
def test_rolling_windows_keep_every_month_at_its_budget(horizon: int, overlap: int) -> None:
    """Aligned (12 = January), misaligned (7) and overlapping (6 + 2) windows all give the single-solve answer."""
    res = _run(_model(MONTHLY), {"horizonSnapshots": horizon, "overlapSnapshots": overlap})
    energy = _monthly_energy(res, "hydro")
    assert energy["2030-01"] == pytest.approx(JAN, rel=1e-6)
    assert energy["2030-02"] == pytest.approx(FEB, rel=1e-6)
    assert _objective(res) == pytest.approx(OBJECTIVE, rel=1e-6)


def test_rolling_without_budgets_would_let_every_window_spend_the_month() -> None:
    """The failure being fixed: the same month limit applied to each window in full overspends."""
    res = _run(_model(None), {"horizonSnapshots": 7, "overlapSnapshots": 0})
    assert _monthly_energy(res, "hydro")["2030-01"] == pytest.approx(LOAD * 12)  # all of the load, more than twice the budget


def test_rolling_co2_cap_is_tracked_not_refused() -> None:
    """A whole-run CO2 cap of 500 t, which rolling used to refuse. Hydro is limited to 20 MW, so 60 MW must come
    from gas (0.5 t/MWh, 50/MWh) or clean (0 t, 500/MWh): gas could make 60 * 24 = 1440 MWh = 720 t, so the
    cap binds at 500 t = 1000 MWh of gas - in a single solve and in a rolling run of 7 h windows alike."""
    m = _model(None)
    m["generators"][0]["p_nom"] = 20
    m["carriers"].append({"name": "clean", "co2_emissions": 0.0})
    m["generators"].append({"name": "clean", "bus": "b", "carrier": "clean", "p_nom": 1000, "marginal_cost": 500})
    cap = 500.0
    m["global_constraints"] = [{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": cap}]
    single = _run(m)
    rolled = _run(m, {"horizonSnapshots": 7, "overlapSnapshots": 0})
    for res in (single, rolled):
        frame = pd.DataFrame(res["outputs"]["series"]["generators-p"])
        assert float(frame["gas"].sum() * STEP_H * 0.5) == pytest.approx(cap, rel=1e-6)
    assert any("applied per window from what is left" in n for n in rolled.get("narrative", []))


def test_rolling_e_sum_max_is_tracked() -> None:
    m = _model(None)
    m["generators"][0]["e_sum_max"] = 1000.0
    res = _run(m, {"horizonSnapshots": 7, "overlapSnapshots": 0})
    total = sum(_monthly_energy(res, "hydro").values())
    assert total == pytest.approx(1000.0, rel=1e-6)


def test_emissions_budget_by_month() -> None:
    """Gas emits 0.5 t/MWh; a January emissions budget of 100 t allows 200 MWh of gas in January."""
    m = _model(None)
    m["generators"][0]["p_nom"] = 0  # no hydro: gas or clean only
    m["carriers"].append({"name": "clean", "co2_emissions": 0.0})
    m["generators"].append({"name": "clean", "bus": "b", "carrier": "clean", "p_nom": 1000, "marginal_cost": 500})
    m["RAGNAROK_PeriodBudgets"] = [{"name": "co2-jan", "measure": "emissions", "sense": "<=", "period": "2030-01", "value": 100.0}]
    for rolling in (None, {"horizonSnapshots": 7, "overlapSnapshots": 0}):
        res = _run(m, rolling)
        assert _monthly_energy(res, "gas")["2030-01"] == pytest.approx(200.0, rel=1e-6)
        assert _monthly_energy(res, "gas")["2030-02"] == pytest.approx(LOAD * 12 * STEP_H, rel=1e-6)  # unbounded


@pytest.mark.parametrize("row,fragment", [
    ({"period": "2030-01"}, "needs a carrier or a generator"),
    ({"carrier": "hydro", "period": "2030-13"}, "period"),
    ({"carrier": "hydro", "period": "2030-01", "value": "lots"}, "not a number"),
    ({"carrier": "hydro", "period": "2030-01", "sense": "<>"}, "sense"),
    ({"carrier": "hydro", "period": "2030-01", "sense": None}, "sense must be <=, >= or ==, got None"),
    ({"carrier": "hydro", "period": "2030-01", "measure": None}, "measure must be energy, emissions or dispatch, got None"),
    ({"generator": "nope", "period": "2030-01"}, "no generator named nope"),
])
def test_a_misread_row_stops_the_run(row: dict[str, Any], fragment: str) -> None:
    with pytest.raises(HTTPException) as ei:
        _run(_model([{"measure": "energy", "sense": "<=", "value": 1, **row}]))
    assert ei.value.status_code == 400 and fragment in str(ei.value.detail)


@pytest.mark.parametrize("lookahead_days", [0, 1])
def test_calendar_month_windows_keep_every_month_at_its_budget(lookahead_days: int) -> None:
    """Calendar-month windows (rollingConfig.window = 'month'): one window per month, each looking ahead
    ``lookahead_days`` into the next month without committing it, give the single-solve answer."""
    res = _run(_model(MONTHLY), {"window": "month", "lookaheadDays": lookahead_days})
    energy = _monthly_energy(res, "hydro")
    assert energy["2030-01"] == pytest.approx(JAN, rel=1e-6)
    assert energy["2030-02"] == pytest.approx(FEB, rel=1e-6)
    assert _objective(res) == pytest.approx(OBJECTIVE, rel=1e-6)
    windows = res["runMeta"]["rolling"]["windows"]
    assert [w["acceptedCount"] for w in windows] == [12, 12]
    assert [w["solvedCount"] for w in windows] == [12 + lookahead_days * 12, 12]


# ── storage dispatch (measure dispatch) ──────────────────────────────────────────


def _storage_model(budgets: list[dict[str, Any]]) -> dict[str, Any]:
    """The base model plus a pumped-hydro unit (50 MW, 6 h, 0.75 round trip, cyclic, free) on the same bus. With a
    flat load and flat costs it has no reason to move energy, so it rests unless a dispatch budget makes it."""
    m = _model(None)
    m["generators"][0]["p_nom"] = 0  # gas alone serves the load (and the pumping)
    m["carriers"].append({"name": "phs", "co2_emissions": 0.0})
    m["storage_units"] = [{"name": "phs1", "bus": "b", "carrier": "phs", "p_nom": 50, "max_hours": 6,
                           "efficiency_store": 0.75 ** 0.5, "efficiency_dispatch": 0.75 ** 0.5,
                           "cyclic_state_of_charge": True, "marginal_cost": 0}]
    m["RAGNAROK_PeriodBudgets"] = budgets
    return m


def _dispatch_by_month(res: dict[str, Any], unit: str) -> dict[str, float]:
    series = res["outputs"]["series"]
    key = next(k for k in series if k.lower().startswith("storage_units") and k.endswith("p_dispatch"))
    frame = pd.DataFrame(series[key])
    frame["month"] = pd.to_datetime(frame["snapshot"]).dt.strftime("%Y-%m")
    return {m: float(g[unit].sum() * STEP_H) for m, g in frame.groupby("month")}


@pytest.mark.parametrize("rolling", [None, {"horizonSnapshots": 7, "overlapSnapshots": 0}])
def test_dispatch_floor_on_a_storage_unit(rolling: dict[str, Any] | None) -> None:
    """A January dispatch floor of 200 MWh: discharging costs gas for the pumping (0.75 round trip), so the unit
    discharges exactly the floor in January and nothing more; February has no budget and stays near 0."""
    m = _storage_model([{"name": "phs-jan", "measure": "dispatch", "storage_unit": "phs1", "period": "2030-01",
                         "sense": ">=", "value": 200.0}])
    if rolling:  # rolling needs non-cyclic storage; it starts empty
        m["storage_units"][0]["cyclic_state_of_charge"] = False
    res = _run(m, rolling)
    d = _dispatch_by_month(res, "phs1")
    assert d["2030-01"] == pytest.approx(200.0, rel=1e-5)
    assert d.get("2030-02", 0.0) == pytest.approx(0.0, abs=1e-3)


@pytest.mark.parametrize("rolling", [None, {"horizonSnapshots": 7, "overlapSnapshots": 0}, {"horizonSnapshots": 6, "overlapSnapshots": 2}])
def test_dispatch_cap_by_carrier(rolling: dict[str, Any] | None) -> None:
    """A January cap of 100 MWh on carrier phs. The unit is paid 100/MWh to discharge and pumping costs
    50 / 0.75 = 66.7 per MWh discharged, so it discharges all it may: January ends exactly at the cap, in a single
    solve and in rolling runs alike, and February (no budget) goes past it."""
    m = _storage_model([{"name": "phs-cap", "measure": "dispatch", "carrier": "phs", "period": "2030-01", "sense": "<=", "value": 100.0}])
    m["storage_units"][0]["cyclic_state_of_charge"] = False
    m["storage_units"][0]["marginal_cost"] = -100
    d = _dispatch_by_month(_run(m, rolling), "phs1")
    assert d["2030-01"] == pytest.approx(100.0, rel=1e-6)
    assert d["2030-02"] > 150.0


def test_dispatch_budget_unknown_unit_is_refused() -> None:
    with pytest.raises(HTTPException):
        _run(_storage_model([{"name": "x", "measure": "dispatch", "storage_unit": "nope", "period": "2030-01", "sense": ">=", "value": 1.0}]))


def test_dispatch_budget_on_a_model_without_generators() -> None:
    """A dispatch budget limits ``StorageUnit-p_dispatch`` and needs no generator: here a full tank (1/MWh) serves
    the load and the pumped unit (free, non-cyclic, starts empty) rests, until a January floor of 200 MWh makes it
    discharge exactly that. The run used to fail with ``'Generator-p'``."""
    m = _storage_model([{"name": "phs-jan", "measure": "dispatch", "storage_unit": "phs1", "period": "2030-01",
                         "sense": ">=", "value": 200.0}])
    m["generators"] = []
    m["storage_units"][0]["cyclic_state_of_charge"] = False
    m["storage_units"].append({"name": "tank", "bus": "b", "carrier": "phs", "p_nom": 1000, "max_hours": 1000,
                               "state_of_charge_initial": 500_000, "marginal_cost": 1})
    d = _dispatch_by_month(_run(m), "phs1")
    assert d["2030-01"] == pytest.approx(200.0, rel=1e-5)
    assert d.get("2030-02", 0.0) == pytest.approx(0.0, abs=1e-3)


def test_calendar_month_windows_ignore_the_fixed_window_sizes() -> None:
    """Calendar-month windows do not use horizon / overlap, so stale fixed-window sizes (overlap >= horizon) must not
    refuse the run, and the notes describe the month windows."""
    res = _run(_model(MONTHLY), {"window": "month", "horizonSnapshots": 10, "overlapSnapshots": 24})
    assert _monthly_energy(res, "hydro")["2030-01"] == pytest.approx(JAN, rel=1e-6)
    assert any("calendar-month windows" in n for n in res.get("narrative", []))


# ── the rows handed to the solver ────────────────────────────────────────────────

ROWS = [
    {"name": "hydro jan", "measure": "energy", "carrier": "hydro", "period": "2030-01", "sense": "<=", "value": JAN},
    {"name": "both-day", "measure": "energy", "generator": "gas,hydro", "start": "2030-02-01 02:00", "end": "2030-02-01 06:00", "sense": ">=", "value": 200.0},
    {"name": "co2-feb", "measure": "emissions", "period": "2030-02", "sense": "<=", "value": 1_500.0},
    {"name": "exact", "measure": "energy", "generator": "gas", "start": "2030-02-01 08:00", "end": "2030-02-01 11:00", "sense": "==", "value": 120.0},
    {"name": "listed twice", "measure": "energy", "generator": "hydro,hydro", "period": "2030-02", "sense": "<=", "value": 2 * FEB},
    {"name": "whole run", "measure": "energy", "carrier": "gas", "sense": "<=", "value": 1_300.0},
]


def _budget_network() -> pypsa.Network:
    from backend.run.engine.network import build_network

    n, _notes = build_network(_model(ROWS), {"carbonPrice": 0.0, "discountRate": 0.0}, {"enableLoadShedding": False})
    n.generators.loc["gas", "efficiency"] = 0.4
    # A month-dependent weight: the period mask and the weighting must both be right.
    n.snapshot_weightings["generators"] = np.where(n.snapshots.month == 1, 1.0, 0.8)
    return n


def _contribution(n: pypsa.Network) -> Callable[[Any, Any], None]:
    from backend.app.hook_registry import module_hooks as mh
    from backend.market.policy.limits import period_budgets

    contribute = period_budgets.prepare(mh.RunContext(model=_model(ROWS), scenario={}, notes=[], network=n))
    assert contribute is not None
    return contribute


def _add_reference_rows(n: pypsa.Network, window: pd.DatetimeIndex) -> None:
    """The documented equation written out in linopy arithmetic over the whole window, with ``B_W`` by hand."""
    p = n.model["Generator-p"]
    w = n.snapshot_weightings["generators"]
    hours = pd.Timedelta(hours=STEP_H)
    periods = {
        "hydro jan": ("2030-01-01", "2030-02-01"), "both-day": ("2030-02-01 02:00", "2030-02-01 06:00"), "co2-feb": ("2030-02-01", "2030-03-01"),
        "exact": ("2030-02-01 08:00", "2030-02-01 11:00"), "listed twice": ("2030-02-01", "2030-03-01"), "whole run": ("2030-01-01", "2030-03-01"),
    }
    factor = {"hydro jan": {"hydro": 1}, "both-day": {"gas": 1, "hydro": 1}, "co2-feb": {"gas": 0.5 / 0.4, "hydro": 0},
              "exact": {"gas": 1}, "listed twice": {"hydro": 2}, "whole run": {"gas": 1}}
    for i, r in enumerate(ROWS):
        start, end = (pd.Timestamp(x) for x in periods[r["name"]])
        inside = pd.Series((n.snapshots >= start) & (n.snapshots <= end - hours / 2), index=n.snapshots)
        here = inside & n.snapshots.isin(window)
        if not here.any():
            continue
        a = pd.Series(factor[r["name"]], dtype=float).reindex(n.generators.index, fill_value=0.0)
        before = inside & (n.snapshots < window[0])
        used = float((n.generators_t.p.reindex(index=n.snapshots, columns=a.index).fillna(0.0)[before].mul(w[before], axis=0) * a).sum().sum())
        left = float(w[inside & (n.snapshots >= window[0])].sum())
        rhs = (r["value"] - used) * float(w[here].sum()) / left
        terms = p * xr.DataArray(a.rename_axis("name")) * xr.DataArray((w * here).loc[window].rename_axis("snapshot"))
        name = f"period_budget_{i}_{r['name'].replace(' ', '_')}"
        n.model.add_constraints(terms.sum(), r["sense"].replace("==", "="), rhs, name=name)


@pytest.mark.parametrize("window", [slice(None), slice(8, 20), slice(12, 24)])
def test_budget_rows_equal_the_documented_equation(window: slice) -> None:
    """The rows are written sparsely (only the period's snapshots). The LP must be the one the plain arithmetic gives -
    same rows, names, senses and right-hand sides - for a single solve and for rolling windows with dispatch behind
    them, and so must the solution: objective, dispatch, prices and each budget's dual."""
    nets = []
    for reference in (False, True):
        n = _budget_network()
        sns = n.snapshots[window]
        rng = np.random.default_rng(7)  # what earlier windows committed
        n.generators_t.p = pd.DataFrame(rng.uniform(0, 5, (len(n.snapshots), 2)), index=n.snapshots, columns=n.generators.index)
        contribute = _contribution(n)
        n.optimize.create_model(sns, include_objective_constant=False)
        _add_reference_rows(n, sns) if reference else contribute(n, sns)
        nets.append(n)
    new, ref = nets
    budget_names = [c for c in ref.model.constraints if c.startswith("period_budget_")]
    assert list(new.model.constraints) == list(ref.model.constraints) and budget_names
    for part in ("b", "c", "lb", "ub"):
        np.testing.assert_allclose(getattr(new.model.matrices, part), getattr(ref.model.matrices, part), rtol=1e-12, atol=1e-9)
    assert (new.model.matrices.sense == ref.model.matrices.sense).all()
    np.testing.assert_allclose((new.model.matrices.A - ref.model.matrices.A).toarray(), 0.0, atol=1e-12)
    day = [c for c in budget_names if "both-day" in c]
    if day:  # four hours, two units - not the whole window
        assert new.model.constraints[day[0]].nterm == 8

    for n in nets:
        assert n.optimize.solve_model(solver_name="highs", io_api="direct")[1] == "optimal"
    np.testing.assert_allclose(new.objective, ref.objective, rtol=1e-9)
    sns = new.snapshots[window]
    np.testing.assert_allclose(new.generators_t.p.loc[sns], ref.generators_t.p.loc[sns], rtol=1e-9, atol=1e-6)
    np.testing.assert_allclose(new.buses_t.marginal_price.loc[sns], ref.buses_t.marginal_price.loc[sns], rtol=1e-9, atol=1e-6)
    duals = [[float(n.model.constraints[c].dual) for c in budget_names] for n in nets]
    np.testing.assert_allclose(duals[0], duals[1], rtol=1e-9, atol=1e-6)


def test_every_budget_is_still_reported_by_name_with_its_dual() -> None:
    """appliedConstraints lists one entry per budget; an hour of free hydro replaces gas at 50/MWh, so each binding
    monthly cap has a dual of -50."""
    rows = {r["name"]: r["shadowPrice"] for r in _run(_model(MONTHLY))["appliedConstraints"]}
    np.testing.assert_allclose(
        [rows["period_budget_0_hydro-jan"], rows["period_budget_1_hydro-feb"]], [-50.0, -50.0], rtol=1e-6
    )


def test_budget_rows_reach_a_solver_that_reads_an_lp_file() -> None:
    """Solvers other than HiGHS, and the LP export, get the problem as a file: the sparse rows must be in it."""
    objectives = []
    for io_api in ("direct", "lp"):
        n = _budget_network()
        status, condition = n.optimize(
            solver_name="highs", io_api=io_api, include_objective_constant=False,
            extra_functionality=_contribution(n),
        )
        assert (status, condition) == ("ok", "optimal")
        objectives.append(n.objective)
    np.testing.assert_allclose(objectives[1], objectives[0], rtol=1e-9)
    unbounded = _budget_network()
    unbounded.optimize(solver_name="highs", io_api="direct", include_objective_constant=False)
    assert unbounded.objective < objectives[0] * 0.9  # the budgets bind, so a lost row would show
