"""Limits on the calls of a reduction (F4): number, length, rest, levels. Small cases by hand, one against every possible schedule, and rolling windows."""
from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.component.demand.flexible import flex, flex_windows
from backend.run.engine.network import build_network
from backend.tests.component.demand.test_flex_demand import (
    CUT,
    JOB,
    MOVE,
    SNAPS,
    _model,
)
from backend.tests.component.demand.test_flex_demand_time import (
    _days,
    _resource,
    _run,
    _series,
)

#: Reducing pays above 50. Between two dear hours lies one cheap hour each.
PRICES = [10, 90, 20, 80, 10, 100, 20, 70]
CALL = {"name": "cut", "kind": "reduce", "load": "L", "p_min_mw": 10, "p_max_mw": 30, "cost": 50}


def _cut(result: dict[str, Any]) -> list[float]:
    return _series(result, "generators-p", "load_shedding_elastic_cut")


def _calls(p: list[float]) -> list[tuple[int, int]]:
    """``(first hour, length)`` of each call."""
    out, t = [], 0
    for on, run in itertools.groupby(p, lambda x: x > 1e-6):
        n = len(list(run))
        if on:
            out.append((t, n))
        t += n
    return out


def _kept(p: list[float], most: int | None = None, shortest: int = 1, longest: int = 10**6, rest: int = 0, energy: float = np.inf) -> bool:
    calls = _calls(p)
    apart = all(b - (a + n) >= rest for (a, n), (b, _) in itertools.pairwise(calls))
    return (most is None or len(calls) <= most) and all(shortest <= n <= longest for _, n in calls) and apart and sum(p) <= energy + 1e-6


# ── solved by hand ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("limits", "expected"), [
    # Going on through the cheap hour costs 10 x 30 and saves a call.
    ({"max_calls": 2}, [0, 30, 10, 30, 0, 30, 10, 30]),
    ({"max_calls": 2, "max_call_h": 1}, [0, 30, 0, 0, 0, 30, 0, 0]),
    ({"max_call_h": 1, "rest_h": 3}, [0, 30, 0, 0, 0, 30, 0, 0]),
    ({"max_call_h": 1, "rest_h": 4}, [0, 30, 0, 0, 0, 0, 0, 30]),  # 40 + 20 beat the 50 of hour 5 alone
    ({"levels": "10; 20", "p_min_mw": None, "p_max_mw": None}, [0, 20, 0, 20, 0, 20, 0, 20]),
    ({"levels": "10; 20", "energy_mwh": 45}, [0, 20, 0, 0, 0, 20, 0, 0]),  # the 5 MWh left are no level
    ({"levels": "10, 20, 40", "p_min_mw": 15, "p_max_mw": None, "max_calls": 1, "max_call_h": 1}, [0, 0, 0, 0, 0, 40, 0, 0]),
])
def test_calls_by_hand(limits: dict[str, Any], expected: list[float]) -> None:
    got = _run(_days(PRICES, {**CALL, **limits}, hours=1))
    assert _cut(got) == expected
    row = _resource(got, "cut")
    assert (row["calls"], row["longestCallH"]) == (len(_calls(expected)), max(n for _, n in _calls(expected))) and row["callsRelaxed"] is False


def test_the_shortest_call_is_kept_or_none_is_made() -> None:
    """A call of 3 hours for one dear hour: 30 x (price - 50) against 2 x 10 x 40."""
    row = {**CALL, "min_call_h": 3}
    dear, less = (_cut(_run(_days([10, 10, p, 10, 10, 10], row, hours=1))) for p in (90, 70))
    assert dear[2] == 30 and sorted(dear) == [0, 0, 0, 10, 10, 30] and _calls(dear)[0][1] == 3
    assert less == [0] * 6


def test_a_level_can_be_a_share_of_the_load() -> None:
    got = _run(_days([90, 90, 10, 90], {**CALL, "p_min_mw": None, "p_max_mw": None, "levels": "10%, 20%"}, load=[100, 50, 100, 0.0], hours=1))
    assert _cut(got) == [20, 10, 0, 0]


def test_the_rate_of_change_holds_inside_a_call() -> None:
    """A call begins and ends at any power. Inside it 10 MW an hour: from 30 at the first dear hour down to 20, and up again."""
    got = _run(_days([10, 100, 45, 100, 10], {**CALL, "max_calls": 1, "ramp_mw_per_h": 10}, hours=1))
    assert _cut(got) == [0, 30, 20, 30, 0]


def test_the_number_of_calls_counts_in_each_period() -> None:
    row = {**CALL, "max_calls": 1, "per": "4h", "max_call_h": 1}
    got = _run(_days(PRICES, row, hours=1))
    assert _cut(got) == [0, 30, 0, 0, 0, 30, 0, 0] and [p["calls"] for p in _resource(got, "cut")["periods"]] == [1, 1]


@pytest.mark.parametrize("limits", [
    {"most": 3, "longest": 3, "rest": 2}, {"most": 2, "shortest": 2, "longest": 4}, {"shortest": 2, "longest": 3, "rest": 3, "energy": 130.0},
])
def test_the_best_of_every_possible_schedule_is_found(limits: dict[str, Any]) -> None:
    prices = np.random.default_rng(3).integers(5, 130, 12)
    best = max(float(np.dot(p, prices - 50.0)) for on in itertools.product((0, 20), repeat=12) if _kept(p := [float(x) for x in on], **limits))
    names = {"most": "max_calls", "shortest": "min_call_h", "longest": "max_call_h", "rest": "rest_h", "energy": "energy_mwh"}
    row = {**CALL, "p_min_mw": None, "p_max_mw": None, "levels": "20", **{names[k]: v for k, v in limits.items()}}
    p = _cut(_run(_days(prices.tolist(), row, hours=1)))
    assert _kept(p, **limits) and np.dot(p, prices - 50.0) == pytest.approx(best)


def test_without_the_new_fields_there_are_no_on_off_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []
    real = flex_windows.contribute
    monkeypatch.setattr(flex_windows, "contribute", lambda n, snapshots, moves: (real(n, snapshots, moves), seen.append(len(n.model.binaries))))
    without = _run(_model(CUT, MOVE))
    limited = _run(_model({**CUT, "p_min_mw": 5, "max_calls": 1}))
    assert seen[0] == 0 and seen[1] > 0
    assert "callsRelaxed" not in _resource(without, "cut") and _resource(limited, "cut")["calls"] == 1


# ── rolling windows ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("window", "overlap"), [(1, 0), (3, 1), (5, 0), (24, 0)])
@pytest.mark.parametrize("limits", [
    {"most": 3, "longest": 3, "rest": 2}, {"most": 2, "shortest": 3, "longest": 4, "energy": 200.0}, {"shortest": 4, "rest": 3, "energy": 150.0},
])
def test_rolling_windows_keep_every_limit(limits: dict[str, Any], window: int, overlap: int) -> None:
    prices = np.random.default_rng(5).integers(5, 130, 24).tolist()
    names = {"most": "max_calls", "shortest": "min_call_h", "longest": "max_call_h", "rest": "rest_h", "energy": "energy_mwh"}
    row = {**CALL, "ramp_mw_per_h": 8, **{names[k]: v for k, v in limits.items()}}
    p = _cut(_run(_days(prices, row, hours=1), window, overlap))
    assert _kept(p, **limits) and sum(p) > 0
    inside = [(a, b) for a, b in itertools.pairwise(p) if a > 1e-6 and b > 1e-6]
    assert all(abs(a - b) <= 8 + 1e-6 for a, b in inside) and all(10 - 1e-6 <= x <= 30 + 1e-6 for x in p if x > 1e-6)


def test_a_call_that_cannot_last_long_enough_is_not_begun() -> None:
    """Calls of 3 hours, one snapshot a window, and hour 4 cannot be reduced: hour 2 is the dearest, but only hour 1 or before can begin a call."""
    row = {**CALL, "min_call_h": 3}
    highs = [{"snapshot": f"2030-01-01 {h:02d}:00:00", "cut": v} for h, v in enumerate([30, 30, 30, 30, 0, 30, 30])]
    m = _days([40, 40, 200, 200, 200, 200, 200], row, hours=1)
    m[flex.SHEET_MIN] = [{"snapshot": s["snapshot"], "cut": 0 if h == 4 else 10} for h, s in enumerate(m["snapshots"])]
    m[flex.SHEET_MAX] = [{**r, "snapshot": s["snapshot"]} for r, s in zip(highs, m["snapshots"])]
    assert _calls(_cut(_run(m))) == [(1, 3)] and _cut(_run(m, 1)) == [0] * 7  # one hour ahead no call pays at 40


# ── chains, Force LP, other run types ───────────────────────────────────────────────

def test_force_lp_relaxes_the_calls_and_says_so() -> None:
    """2 calls of 1 hour: 2 hours in all remain. They go to the dearest hours, 100 and 90."""
    row = {**CALL, "max_calls": 2, "max_call_h": 1, "rest_h": 3}
    got = _run(_days(PRICES, row, hours=1), forceLp=True)
    assert _cut(got) == [0, 30, 0, 0, 0, 30, 0, 0] and _resource(got, "cut")["callsRelaxed"] is True and "calls" not in _resource(got, "cut")
    assert any("its limits on calls are relaxed" in n for n in got["narrative"])


def test_a_chain_keeps_the_calls_in_st(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.session import session_store
    from backend.results.results.history import run_store
    from backend.tests.market.structure import test_chain_run as chain

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    m = chain._model(limit=True)
    m[flex.SHEET] = [{**CALL, "p_max_mw": 20, "cost": 1, "max_calls": 5, "min_call_h": 2, "max_call_h": 6, "rest_h": 10}]
    signal, outcome = chain._work(tmp_path, m)
    assert signal == "ok", outcome.get("error")
    st = run_store.get_run(outcome["runName"])["result"]
    assert _kept(_cut(st), 5, 2, 6, 10) and _resource(st, "cut")["calls"] == 5
    mt = next(run_store.get_run(r["name"])["result"] for r in run_store.list_runs() if r.get("chainStage"))
    assert _resource(mt, "cut")["callsRelaxed"] is True and _resource(mt, "cut")["energyMWh"] <= 5 * 6 * 20 + 1e-3


def test_sampled_days_keep_the_calls_of_a_day() -> None:
    row = {**CALL, "max_calls": 1, "max_call_h": 6, "per": "day"}
    sample = {"samplingConfig": {"enabled": True, "mode": "gap", "blockSize": 4, "gapSnapshots": 4}}
    assert _cut(_run(_days([90, 10, 80, 10] * 2, row), **sample)) == [30, 0, 0, 0]
    with pytest.raises(HTTPException, match="solves a sample of the time"):
        _run(_days([90, 10, 80, 10] * 2, {**row, "per": "week"}), **sample)


def test_a_call_ends_with_its_investment_period() -> None:
    m = _model({**CALL, "max_calls": 1, "per": "year", "min_call_h": 2})
    axis = [{"period": p, "snapshot": s} for p in (2030, 2040) for s in SNAPS]
    m["snapshots"], m["loads-p_set"] = axis, [{**a, "L": 100.0} for a in axis]
    m["generators-marginal_cost"] = [{**a, "G": p} for a, p in zip(axis, [10, 10, 10, 200, 200, 10, 10, 10])]
    pathway = {"enabled": True, "snapshotMappingMode": "explicit_period_column",
               "periods": [{"period": p, "objectiveWeight": 1.0, "yearsWeight": 1.0} for p in (2030, 2040)]}
    assert _cut(_run(m, pathwayConfig=pathway)) == [0, 0, 10, 30, 30, 10, 0, 0]


def test_a_shift_and_calls_on_one_load_over_windows() -> None:
    prices = np.random.default_rng(8).integers(5, 130, 12).tolist()
    m = _days(prices, {**MOVE, "p_min_mw": 0}, {**CALL, "max_calls": 2, "min_call_h": 2, "max_call_h": 3}, hours=1)
    got = _run(m, 3)
    p, drawn = _cut(got), _series(got, "links-p0", "drlink_L")
    assert _kept(p, 2, 2, 3) and sum(p) + sum(drawn) == pytest.approx(1200)


# ── rows that cannot be used ────────────────────────────────────────────────────────

@pytest.mark.parametrize(("row", "reason"), [
    ({**CALL, "p_min_mw": None, "max_calls": 2}, "limits on calls need p_min_mw above 0"),
    ({**CALL, "max_calls": 1.5}, "not a whole number"),
    ({**CALL, "min_call_h": 3, "max_call_h": 2}, "the shortest call \\(3 h\\) is longer"),
    ({**CALL, "max_call_h": 0.5}, "shorter than a snapshot"),
    ({**CALL, "min_call_h": 1.5, "max_call_h": 1.8}, "the shortest call takes 2 of them"),
    ({**CALL, "min_call_h": 3, "energy_mwh": 20}, "the smallest call takes 30 MWh"),
    ({**CALL, "levels": "10, fast"}, "'fast' is not a number"),
    ({**CALL, "levels": "10, 40"}, "the level 40 MW is above the upper limit"),
    ({**JOB, "max_calls": 2}, "max_calls limit the calls of a reduction"),
    ({**CALL, "energy_mwh": None, "per": "day"}, "per day needs energy_mwh"),
])
def test_an_unusable_limit_stops_the_run_with_the_reason(row: dict[str, Any], reason: str) -> None:
    with pytest.raises(HTTPException, match=reason):
        build_network(_model(row), {}, {"snapshotStart": 0, "snapshotCount": 4, "snapshotWeight": 1.0})
