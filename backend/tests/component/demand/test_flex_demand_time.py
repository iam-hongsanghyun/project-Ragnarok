"""Flexible demand in time (F2): totals per period, window and cost of a shift, and limits that hold over rolling windows.

Prices are given by hour and one generator can serve everything, so each case can be solved by hand.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.component.demand.flexible import flex
from backend.market.structure.stages.chain import figures
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa
from backend.tests.component.demand.test_flex_demand import CUT, JOB, MOVE, PRICES, SNAPS, _model

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def _days(prices: list[float], *resources: dict[str, Any], load: float | list[float] = 100.0, start: str = "2030-01-01", hours: int = 6) -> dict[str, Any]:
    """A model with one snapshot every ``hours`` hours."""
    snaps = [str(t) for t in np.datetime64(start) + np.arange(len(prices)) * np.timedelta64(hours, "h")]
    loads = load if isinstance(load, list) else [load] * len(prices)
    m = _model(*resources)
    m["snapshots"] = [{"snapshot": s, "objective": hours, "stores": hours, "generators": hours} for s in snaps]
    m["loads-p_set"] = [{"snapshot": s, "L": v} for s, v in zip(snaps, loads)]
    m["generators-marginal_cost"] = [{"snapshot": s, "G": p} for s, p in zip(snaps, prices)]
    return m


def _run(model: dict[str, Any], window: int | None = None, overlap: int = 0, **options: Any) -> dict[str, Any]:
    if window:
        options["rollingConfig"] = {"enabled": True, "horizonSnapshots": window, "overlapSnapshots": overlap}
    return run_pypsa(model, SCENARIO, {"snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, **options})


def _series(result: dict[str, Any], sheet: str, name: str) -> list[float]:
    return [round(float(r.get(name) or 0.0), 6) + 0.0 for r in result["outputs"]["series"][sheet]]


def _resource(result: dict[str, Any], name: str) -> dict[str, Any]:
    return next(r for r in result["flexDemand"]["resources"] if r["name"] == name)


def _cost(result: dict[str, Any], label: str) -> float:
    return next(c["value"] for c in result["costBreakdown"] if c["label"] == label)


# ── solved by hand ──────────────────────────────────────────────────────────────────

def test_a_daily_total_is_done_in_each_day() -> None:
    """120 MWh a day at 20 MW at most: one 6 h step a day. The second day is dearer, and its work still has to run in it."""
    pace = {"name": "plant", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 120, "per": "day"}
    got = _run(_days([10, 20, 30, 40, 70, 60, 50, 80], pace))
    assert _series(got, "links-p0", "flexlink_plant") == [20, 0, 0, 0, 0, 0, 20, 0]
    assert [p["energyMWh"] for p in _resource(got, "plant")["periods"]] == [120, 120]


def test_a_period_that_the_run_covers_in_part_needs_that_part() -> None:
    """The run ends at noon of the second day, so that day needs half of the 120 MWh."""
    pace = {"name": "plant", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 120, "per": "day"}
    got = _run(_days([10, 20, 30, 40, 70, 60], pace))
    assert _series(got, "links-p0", "flexlink_plant") == [20, 0, 0, 0, 0, 10]


def test_a_paid_reduction_is_not_called_load_shedding() -> None:
    """120 MWh reduced at 5 is 600: a cost of its own, and nothing is shed."""
    got = _run(_days([10, 20, 40, 30], {**CUT, "energy_mwh": 60, "per": "12h", "cost": 5}))
    assert _cost(got, "Demand reduction") == 600 and _cost(got, "Load shedding") == 0
    assert figures.of_result(got)["sheddingCost"] == 0
    assert "Load shedding totalled 0.00 MWh in the run." in got["narrative"]


def test_a_reduction_total_counts_in_each_period_of_any_length() -> None:
    """60 MWh in every 12 hours: 10 MW for one 6 h step, in the dearer of the two."""
    cut = {**CUT, "energy_mwh": 60, "per": "12h", "cost": 5}
    got = _run(_days([10, 20, 40, 30], cut))
    assert _series(got, "generators-p", "load_shedding_elastic_cut") == [0, 10, 10, 0]


def test_a_shift_moves_only_inside_its_window() -> None:
    """The window is the hours 1 to 3. Hour 0 is the cheapest, but the load draws what it uses there: 15 MWh move from hour 2 to hour 3."""
    move = {**MOVE, "p_min_mw": 0, "start": SNAPS[1], "end": SNAPS[3]}
    got = _run(_model(move))
    assert _series(got, "links-p0", "drlink_L") == [100, 100, 85, 115]


def test_moving_costs_per_mwh_moved() -> None:
    """Hour 2 to hour 0 saves 80 per MWh and hour 1 to hour 0 saves 50. At 60 per MWh only the first is worth it, 10 MWh with the lower limit of 90."""
    got = _run(_model({**MOVE, "cost": 60}))
    assert _series(got, "links-p0", "drlink_L") == [110, 100, 90, 100]
    assert _resource(got, "move")["cost"] == 600.0 and _cost(got, "Moving demand in time") == 600


def test_a_daily_shift_closes_each_day() -> None:
    """Without a period the cheap second day would serve the first one."""
    move = {**MOVE, "p_min_mw": 0, "p_max_mw": 200, "energy_mwh": 60}
    prices = [50, 60, 70, 80, 1, 2, 3, 4]
    daily = _series(_run(_days(prices, {**move, "per": "day"})), "links-p0", "drlink_L")
    np.testing.assert_allclose([sum(daily[:4]), sum(daily[4:])], [400, 400])
    assert daily == [110, 100, 100, 90, 110, 100, 100, 90]


# ── rolling windows ─────────────────────────────────────────────────────────────────

ROLL = [(2, 0), (3, 1), (1, 0)]


@pytest.mark.parametrize(("window", "overlap"), ROLL)
def test_rolling_keeps_a_deadline_beyond_the_window(window: int, overlap: int) -> None:
    """70 MWh at 20 MW in 4 hours, prices falling: a window sees no reason to start, but hour 0 has to give at least 10 MW."""
    job = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 70}
    m = _model(job)
    m["generators-marginal_cost"] = [{"snapshot": s, "G": p} for s, p in zip(SNAPS, [90, 60, 40, 10])]
    got = _run(m, window, overlap)
    assert _series(got, "links-p0", "flexlink_job") == [10, 20, 20, 20]
    assert _resource(got, "job")["energyMWh"] == 70.0


@pytest.mark.parametrize(("window", "overlap"), ROLL)
def test_rolling_keeps_the_total_of_a_reduction(window: int, overlap: int) -> None:
    got = _run(_model({**CUT, "cost": 0}), window, overlap)
    p = np.array(_series(got, "generators-p", "load_shedding_elastic_cut"))
    np.testing.assert_allclose(p.sum(), 40, atol=1e-6)  # each hour is worth reducing, and what a window leaves passes on
    assert p.max() <= 30 + 1e-6


def test_rolling_keeps_room_for_the_lower_limit_of_later_hours() -> None:
    lows = [{"snapshot": s, "cut": v} for s, v in zip(SNAPS, [0, 0, 0, 30])]
    got = _run(_model({**CUT, "cost": 0}, **{flex.SHEET_MIN: lows}), 2)
    p = _series(got, "generators-p", "load_shedding_elastic_cut")
    assert p[3] == 30 and sum(p) == pytest.approx(40)


@pytest.mark.parametrize(("window", "overlap"), ROLL)
def test_rolling_keeps_the_energy_and_the_buffer_of_a_shift(window: int, overlap: int) -> None:
    prices = [10, 60, 90, 40, 5, 80, 20, 30]
    m = _days(prices, {**MOVE, "p_min_mw": 70, "p_max_mw": 130}, hours=1)
    got = _run(m, window, overlap)
    drawn = np.array(_series(got, "links-p0", "drlink_L"))
    level = np.concatenate([[0], np.cumsum(drawn - 100)])
    assert drawn.sum() == pytest.approx(800) and drawn.min() >= 70 - 1e-6 and drawn.max() <= 130 + 1e-6
    assert level.max() - level.min() <= 15 + 1e-6


def test_a_window_as_long_as_the_run_gives_the_result_of_one_solve() -> None:
    resources = [{**MOVE, "p_min_mw": 0, "cost": 4}, CUT, {**JOB, "ramp_mw_per_h": 15}]
    once, rolled = _run(_model(*resources)), _run(_model(*resources), 4)
    total = [sum(c["value"] for c in r["costBreakdown"]) for r in (once, rolled)]
    np.testing.assert_allclose(total[0], total[1], rtol=1e-9)


@pytest.mark.parametrize("window", [1, 2])
def test_rolling_foresees_a_rate_of_change(window: int) -> None:
    """45 MWh by hour 3 with 10 MW per hour: 0, 5, 15, 25 is the latest start. The limit falls to 5 in hour 4, so 25 is too much for hour 3."""
    job = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 40, "energy_mwh": 60, "ramp_mw_per_h": 10}
    highs = [{"snapshot": f"2030-01-01 0{h}:00:00", "job": v} for h, v in enumerate([40, 40, 40, 40, 5, 5])]
    m = _days([90, 80, 70, 60, 50, 40], job, hours=1)
    m[flex.SHEET_MAX] = [{**r, "snapshot": s["snapshot"]} for r, s in zip(highs, m["snapshots"])]
    p = np.array(_series(_run(m, window), "links-p0", "flexlink_job"))
    assert p.sum() == pytest.approx(60) and np.abs(np.diff(p)).max() <= 10 + 1e-6 and p[4] <= 5 + 1e-6


def test_rolling_works_with_daily_totals_and_given_up_work() -> None:
    pace = {"name": "plant", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 120, "per": "day", "cost": 55}
    got = _run(_days([10, 20, 30, 40, 70, 60, 80, 90], pace), 3)
    assert [p["energyMWh"] for p in _resource(got, "plant")["periods"]] == [120, 0]
    assert _resource(got, "plant")["unservedMWh"] == 120.0


def test_the_cost_of_moving_holds_over_windows() -> None:
    got = _run(_model({**MOVE, "cost": 60}), 2)
    drawn = np.array(_series(got, "links-p0", "drlink_L"))
    moved = float(np.abs(drawn - 100).sum() / 2)
    assert _resource(got, "move")["cost"] == pytest.approx(60 * moved)


def test_rolling_counts_on_the_reductions_of_the_same_load() -> None:
    """The draw is 95 MW at most and the load 100, so 20 MWh have to be reduced. A window leaves no more than later ones can still do."""
    got = _run(_model({**MOVE, "p_min_mw": 0, "p_max_mw": 95}, {**CUT, "energy_mwh": None, "cost": 200}), 2)
    drawn, reduced = _series(got, "links-p0", "drlink_L"), _resource(got, "cut")["energyMWh"]
    assert sum(drawn) + reduced == pytest.approx(400) and max(drawn) <= 95 + 1e-6 and 20 - 1e-6 <= reduced <= 20 + 15


def test_rolling_failure_names_flexible_demand() -> None:
    m = _model({**JOB, "p_min_mw": 20, "energy_mwh": 60})
    m["generators"][0]["p_nom"] = 110.0
    with pytest.raises(HTTPException) as stopped:
        _run(m, 2)
    assert "flexible demand" in str(stopped.value.detail)


# ── periods ─────────────────────────────────────────────────────────────────────────

def test_investment_periods_keep_their_own_totals() -> None:
    m = _model({**CUT, "per": "year", "energy_mwh": 40 * 8760 / 4})
    axis = [{"period": p, "snapshot": s} for p in (2030, 2040) for s in SNAPS]
    m["snapshots"], m["loads-p_set"] = axis, [{**a, "L": 100.0} for a in axis]
    m["generators-marginal_cost"] = [{**a, "G": p} for a, p in zip(axis, PRICES * 2)]
    pathway = {"enabled": True, "snapshotMappingMode": "explicit_period_column",
               "periods": [{"period": p, "objectiveWeight": 1.0, "yearsWeight": 1.0} for p in (2030, 2040)]}
    got = _run(m, pathwayConfig=pathway)
    assert [p["energyMWh"] for p in _resource(got, "cut")["periods"]] == [40, 40]


def test_sampled_days_keep_the_daily_totals() -> None:
    """One day of two is solved. In it the work needs its 120 MWh and the reduction may use its 60 MWh; both stand for two days in the totals."""
    pace = {"name": "plant", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 120, "per": "day"}
    cut = {**CUT, "energy_mwh": 60, "per": "day", "cost": 5}
    m = _days([10, 20, 30, 40] * 2, pace, cut)
    got = _run(m, samplingConfig={"enabled": True, "mode": "gap", "blockSize": 4, "gapSnapshots": 4})
    assert _series(got, "links-p0", "flexlink_plant") == [20, 0, 0, 0]
    assert _series(got, "generators-p", "load_shedding_elastic_cut") == [0, 0, 0, 10]
    assert _resource(got, "plant")["energyMWh"] == 240 and _resource(got, "cut")["energyMWh"] == 120


@pytest.mark.parametrize(("row", "reason"), [
    ({**JOB, "start": None, "end": None, "p_min_mw": 0, "per": "day", "energy_mwh": 800}, "can draw 80 MWh in the day from 2030-01-01 00:00:00, but it needs 133.333"),
    ({**CUT, "per": "day", "p_min_mw": 20, "energy_mwh": 100}, "reduces 80 MWh in the day from"),
    ({**MOVE, "p_max_mw": 99, "start": SNAPS[1]}, "draw 297 MWh, but it needs 300"),
])
def test_a_period_that_cannot_be_met_stops_the_run(row: dict[str, Any], reason: str) -> None:
    with pytest.raises(HTTPException, match=reason):
        build_network(_model(row), {}, {"snapshotStart": 0, "snapshotCount": 4, "snapshotWeight": 1.0})


def test_a_chain_paces_work_by_its_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """MT plans the 2,000 MWh of work into the first 100 hours, where the load is low, and ST follows it: the cost of one solve of the whole run."""
    from backend.app.session import session_store
    from backend.results.results.history import run_store
    from backend.tests.market.structure import test_chain_run as chain

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    m = chain._model(limit=True)
    m[flex.SHEET] = [
        {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 2000, "end": m["snapshots"][180]["snapshot"]},
        {"name": "move", "kind": "shift", "load": "L", "p_max_mw": 210, "energy_mwh": 900},
        {"name": "cut", "kind": "reduce", "load": "L", "p_max_mw": 10, "energy_mwh": 300, "cost": 1},
    ]
    signal, outcome = chain._work(tmp_path, m)
    assert signal == "ok", outcome.get("error")
    st = run_store.get_run(outcome["runName"])["result"]
    once = chain.run_pypsa(m, dict(chain.SCENARIO), {"snapshotStart": 0, "snapshotCount": 200, "snapshotWeight": 1.0, "enableLoadShedding": False})
    assert chain._cost(st) == pytest.approx(chain._cost(once), rel=1e-6)
    assert _resource(st, "job")["energyMWh"] == pytest.approx(2000) and _resource(st, "cut")["energyMWh"] <= 300 + 1e-3
    assert max(_series(st, "links-p0", "flexlink_job")[181:]) == 0
    plan = next(run_store.get_run(r["name"])["result"]["chainPlan"] for r in run_store.list_runs() if r.get("chainStage"))
    assert {r["name"] for r in plan["rows"]} == {"C-e_sum_max", "flexstore_job"}
