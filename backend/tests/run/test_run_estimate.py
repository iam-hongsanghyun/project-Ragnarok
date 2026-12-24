"""Approximate run duration from comparable stored runs (backend/run/queue/progress/estimate.py)."""
from __future__ import annotations

import pytest

from backend.run.queue.progress import estimate as run_estimate
from backend.results.results.history import run_store

MODEL = {
    "buses": [{"name": f"b{i}"} for i in range(10)],
    "generators": [{"name": f"g{i}", "committable": False} for i in range(90)],
    "snapshots": [{"snapshot": i} for i in range(1000)],
}
OPTIONS = {"snapshotStart": 0, "snapshotEnd": 1000, "solverType": "ipm"}


def _profile(snapshots: int = 1000, components: int = 100, kind: str = "k") -> dict:
    return {"kind": kind, "snapshots": snapshots, "components": components}


def test_profile_counts_size() -> None:
    got = run_estimate.run_profile(MODEL, OPTIONS)
    assert got == {"kind": "pypsa|highs|ipm|uc=none", "snapshots": 1000, "components": 100}
    # a window past the end of the model solves only what is there
    assert run_estimate.run_profile(MODEL, {**OPTIONS, "snapshotEnd": 8760})["snapshots"] == 1000


@pytest.mark.parametrize(
    "change",
    [
        {"solverType": "simplex"},
        {"rollingConfig": {"enabled": True, "horizonHours": 168, "overlapHours": 24}},
        {"pathwayConfig": {"enabled": True, "periods": [2030, 2040]}},
        {"stochasticConfig": {"enabled": True}},
        {"twoStage": {"enabled": True}},
    ],
)
def test_kind_separates_solver_and_modes(change: dict) -> None:
    base = run_estimate.run_profile(MODEL, OPTIONS)
    other = run_estimate.run_profile(MODEL, {**OPTIONS, **change})
    assert other["kind"] != base["kind"]
    assert run_estimate.size_distance(base, other) is None


def test_disabled_mode_does_not_count() -> None:
    off = {**OPTIONS, "rollingConfig": {"enabled": False, "horizonHours": 168}}
    assert run_estimate.run_profile(MODEL, off) == run_estimate.run_profile(MODEL, OPTIONS)


def test_unit_commitment_is_its_own_kind() -> None:
    uc = {**MODEL, "generators": [{"name": f"g{i}", "committable": "TRUE"} for i in range(90)]}
    assert "uc=integer" in run_estimate.run_profile(uc, OPTIONS)["kind"]
    assert "uc=linear" in run_estimate.run_profile(uc, {**OPTIONS, "forceLp": True})["kind"]


def test_bad_options_give_no_profile() -> None:
    assert run_estimate.run_profile(MODEL, {"snapshotCount": "many"}) is None


def test_size_limit() -> None:
    assert run_estimate.size_distance(_profile(1000), _profile(1250)) is not None
    assert run_estimate.size_distance(_profile(1000), _profile(1251)) is None
    assert run_estimate.size_distance(_profile(components=0), _profile(components=0)) is None


def test_median_of_the_nearest_runs() -> None:
    history = [
        (_profile(1200), 999.0),          # farther than the five exact matches: left out
        *[(_profile(), s) for s in (60.0, 100.0, 80.0, 70.0, 90.0)],
        (_profile(kind="other"), 5.0),
    ]
    assert run_estimate.estimate_from(_profile(), history) == {
        "seconds": 80.0, "lowSeconds": 60.0, "highSeconds": 100.0, "runs": 5,
    }
    assert run_estimate.estimate_from(_profile(kind="unseen"), history) is None


def test_estimate_reads_stored_runs(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    profile = run_estimate.run_profile(MODEL, OPTIONS)
    assert run_estimate.estimate(profile) is None  # no run folder yet
    meta = run_store.store_run(
        MODEL, {}, OPTIONS, {"summary": []},
        started_at="2026-12-15T10:00:00+00:00", finished_at="2026-12-15T10:12:00+00:00", solve_profile=profile,
    )
    assert meta["solveProfile"] == profile
    assert run_estimate.estimate(profile) == {
        "seconds": 720.0, "lowSeconds": 720.0, "highSeconds": 720.0, "runs": 1,
    }
    # the run itself, or one that overlapped it, is no precedent
    assert run_estimate.estimate(profile, before="2026-12-15T10:05:00+00:00") is None
    assert run_estimate.estimate(profile, before="2026-12-15T11:00:00+00:00")["runs"] == 1
    # an import (no timing, no profile) adds nothing
    run_store.store_run(MODEL, {}, OPTIONS, {"summary": []}, origin="xlsx_import")
    assert run_estimate.estimate(profile)["runs"] == 1
    assert run_estimate.estimate(None) is None
