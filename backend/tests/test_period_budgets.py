"""Period budgets (``RAGNAROK_PeriodBudgets``) and whole-run limits under rolling horizon.

Baselines are worked by hand. The model: one bus, 80 MW flat load, 6-hourly snapshots (weight 6 h) over January
and February 2030 (124 + 112 = 236 snapshots, 1416 h). A free hydro unit (100 MW, 0/MWh) and gas at 50/MWh.
Hydro's monthly budgets (Jan 5000 MWh, Feb 3000 MWh) bind, so gas serves the rest:

    objective = 50 * (80 * 1416 - (5000 + 3000)) = 50 * 105 280 = 5 264 000

A rolling run must reach the same answer whatever the window length: each window gets what is left of the month's
budget, so the months' totals come out exactly at the budget, never above.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.pypsa.results import run_pypsa

STEP_H = 6
LOAD = 80.0
JAN, FEB = 5000.0, 3000.0
HOURS = 236 * STEP_H
OBJECTIVE = 50.0 * (LOAD * HOURS - (JAN + FEB))


def _model(budgets: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    stamps = pd.date_range("2030-01-01", "2030-02-28 18:00", freq=f"{STEP_H}h")
    assert len(stamps) == 236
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


@pytest.mark.parametrize("horizon,overlap", [(124, 0), (59, 0), (40, 8)])
def test_rolling_windows_keep_every_month_at_its_budget(horizon: int, overlap: int) -> None:
    """Aligned (124 = January), misaligned (59) and overlapping (40 + 8) windows all give the single-solve answer."""
    res = _run(_model(MONTHLY), {"horizonSnapshots": horizon, "overlapSnapshots": overlap})
    energy = _monthly_energy(res, "hydro")
    assert energy["2030-01"] == pytest.approx(JAN, rel=1e-6)
    assert energy["2030-02"] == pytest.approx(FEB, rel=1e-6)
    assert _objective(res) == pytest.approx(OBJECTIVE, rel=1e-6)


def test_rolling_without_budgets_would_let_every_window_spend_the_month() -> None:
    """The failure being fixed: the same month limit applied to each window in full overspends."""
    res = _run(_model(None), {"horizonSnapshots": 59, "overlapSnapshots": 0})
    assert _monthly_energy(res, "hydro")["2030-01"] > JAN * 5


def test_rolling_co2_cap_is_tracked_not_refused() -> None:
    """A whole-run CO2 cap of 30 000 t, which rolling used to refuse. Hydro is limited to 20 MW, so 60 MW must come
    from gas (0.5 t/MWh, 50/MWh) or clean (0 t, 500/MWh): gas could make 60 * 1416 = 84 960 MWh = 42 480 t, so the
    cap binds at 30 000 t = 60 000 MWh of gas - in a single solve and in a 59-snapshot rolling run alike."""
    m = _model(None)
    m["generators"][0]["p_nom"] = 20
    m["carriers"].append({"name": "clean", "co2_emissions": 0.0})
    m["generators"].append({"name": "clean", "bus": "b", "carrier": "clean", "p_nom": 1000, "marginal_cost": 500})
    cap = 30_000.0
    m["global_constraints"] = [{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": cap}]
    single = _run(m)
    rolled = _run(m, {"horizonSnapshots": 59, "overlapSnapshots": 0})
    for res in (single, rolled):
        frame = pd.DataFrame(res["outputs"]["series"]["generators-p"])
        assert float(frame["gas"].sum() * STEP_H * 0.5) == pytest.approx(cap, rel=1e-6)
    assert any("applied per window from what is left" in n for n in rolled.get("narrative", []))


def test_rolling_e_sum_max_is_tracked() -> None:
    m = _model(None)
    m["generators"][0]["e_sum_max"] = 9000.0
    res = _run(m, {"horizonSnapshots": 59, "overlapSnapshots": 0})
    total = sum(_monthly_energy(res, "hydro").values())
    assert total == pytest.approx(9000.0, rel=1e-6)


def test_emissions_budget_by_month() -> None:
    """Gas emits 0.5 t/MWh; a January emissions budget of 1000 t allows 2000 MWh of gas in January."""
    m = _model(None)
    m["generators"][0]["p_nom"] = 0  # no hydro: gas or clean only
    m["carriers"].append({"name": "clean", "co2_emissions": 0.0})
    m["generators"].append({"name": "clean", "bus": "b", "carrier": "clean", "p_nom": 1000, "marginal_cost": 500})
    m["RAGNAROK_PeriodBudgets"] = [{"name": "co2-jan", "measure": "emissions", "period": "2030-01", "value": 1000.0}]
    for rolling in (None, {"horizonSnapshots": 59, "overlapSnapshots": 0}):
        res = _run(m, rolling)
        assert _monthly_energy(res, "gas")["2030-01"] == pytest.approx(2000.0, rel=1e-6)
        assert _monthly_energy(res, "gas")["2030-02"] == pytest.approx(LOAD * 112 * STEP_H, rel=1e-6)  # unbounded


@pytest.mark.parametrize("row,fragment", [
    ({"measure": "energy", "period": "2030-01", "value": 1}, "needs a carrier or a generator"),
    ({"carrier": "hydro", "period": "2030-13", "value": 1}, "period"),
    ({"carrier": "hydro", "period": "2030-01", "value": "lots"}, "not a number"),
    ({"carrier": "hydro", "period": "2030-01", "value": 1, "sense": "<>"}, "sense"),
    ({"generator": "nope", "period": "2030-01", "value": 1}, "no generator named nope"),
])
def test_a_misread_row_stops_the_run(row: dict[str, Any], fragment: str) -> None:
    with pytest.raises(HTTPException) as ei:
        _run(_model([row]))
    assert ei.value.status_code == 400 and fragment in str(ei.value.detail)


@pytest.mark.parametrize("lookahead_days", [0, 3])
def test_calendar_month_windows_keep_every_month_at_its_budget(lookahead_days: int) -> None:
    """Calendar-month windows (rollingConfig.window = 'month'): one window per month, each looking ahead
    ``lookahead_days`` into the next month without committing it, give the single-solve answer."""
    res = _run(_model(MONTHLY), {"window": "month", "lookaheadDays": lookahead_days})
    energy = _monthly_energy(res, "hydro")
    assert energy["2030-01"] == pytest.approx(JAN, rel=1e-6)
    assert energy["2030-02"] == pytest.approx(FEB, rel=1e-6)
    assert _objective(res) == pytest.approx(OBJECTIVE, rel=1e-6)
    windows = res["runMeta"]["rolling"]["windows"]
    assert [w["acceptedCount"] for w in windows] == [124, 112]
    assert [w["solvedCount"] for w in windows] == [124 + lookahead_days * 4, 112]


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


@pytest.mark.parametrize("rolling", [None, {"horizonSnapshots": 59, "overlapSnapshots": 0}])
def test_dispatch_floor_on_a_storage_unit(rolling: dict[str, Any] | None) -> None:
    """A January dispatch floor of 2000 MWh: discharging costs gas for the pumping (0.75 round trip), so the unit
    discharges exactly the floor in January and nothing more; February has no budget and stays near 0."""
    m = _storage_model([{"name": "phs-jan", "measure": "dispatch", "storage_unit": "phs1", "period": "2030-01",
                         "sense": ">=", "value": 2000.0}])
    if rolling:  # rolling needs non-cyclic storage; it starts empty
        m["storage_units"][0]["cyclic_state_of_charge"] = False
    res = _run(m, rolling)
    d = _dispatch_by_month(res, "phs1")
    assert d["2030-01"] == pytest.approx(2000.0, rel=1e-5)
    assert d.get("2030-02", 0.0) == pytest.approx(0.0, abs=1e-3)


@pytest.mark.parametrize("rolling", [None, {"horizonSnapshots": 59, "overlapSnapshots": 0}, {"horizonSnapshots": 40, "overlapSnapshots": 8}])
def test_dispatch_cap_by_carrier(rolling: dict[str, Any] | None) -> None:
    """A January cap of 1000 MWh on carrier phs. The unit is paid 100/MWh to discharge and pumping costs
    50 / 0.75 = 66.7 per MWh discharged, so it discharges all it may: January ends exactly at the cap, in a single
    solve and in rolling runs alike, and February (no budget) goes well past it."""
    m = _storage_model([{"name": "phs-cap", "measure": "dispatch", "carrier": "phs", "period": "2030-01", "sense": "<=", "value": 1000.0}])
    m["storage_units"][0]["cyclic_state_of_charge"] = False
    m["storage_units"][0]["marginal_cost"] = -100
    d = _dispatch_by_month(_run(m, rolling), "phs1")
    assert d["2030-01"] == pytest.approx(1000.0, rel=1e-6)
    assert d["2030-02"] > 5000.0


def test_dispatch_budget_unknown_unit_is_refused() -> None:
    with pytest.raises(HTTPException):
        _run(_storage_model([{"name": "x", "measure": "dispatch", "storage_unit": "nope", "period": "2030-01", "sense": ">=", "value": 1.0}]))


def test_dispatch_budget_on_a_model_without_generators() -> None:
    """A dispatch budget limits ``StorageUnit-p_dispatch`` and needs no generator: here a full tank (1/MWh) serves
    the load and the pumped unit (free, non-cyclic, starts empty) rests, until a January floor of 2000 MWh makes it
    discharge exactly that. The run used to fail with ``'Generator-p'``."""
    m = _storage_model([{"name": "phs-jan", "measure": "dispatch", "storage_unit": "phs1", "period": "2030-01",
                         "sense": ">=", "value": 2000.0}])
    m["generators"] = []
    m["storage_units"][0]["cyclic_state_of_charge"] = False
    m["storage_units"].append({"name": "tank", "bus": "b", "carrier": "phs", "p_nom": 1000, "max_hours": 1000,
                               "state_of_charge_initial": 500_000, "marginal_cost": 1})
    d = _dispatch_by_month(_run(m), "phs1")
    assert d["2030-01"] == pytest.approx(2000.0, rel=1e-5)
    assert d.get("2030-02", 0.0) == pytest.approx(0.0, abs=1e-3)


def test_calendar_month_windows_ignore_the_fixed_window_sizes() -> None:
    """Calendar-month windows do not use horizon / overlap, so stale fixed-window sizes (overlap >= horizon) must not
    refuse the run, and the notes describe the month windows."""
    res = _run(_model(MONTHLY), {"window": "month", "horizonSnapshots": 10, "overlapSnapshots": 24})
    assert _monthly_energy(res, "hydro")["2030-01"] == pytest.approx(JAN, rel=1e-6)
    assert any("calendar-month windows" in n for n in res.get("narrative", []))
