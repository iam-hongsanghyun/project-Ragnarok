"""Live solve progress: the HiGHS log parser on real logs, the progress files, and a real solve that reports.

``fixtures/highs_logs`` holds logs HiGHS 1.15.1 wrote for small PyPSA models (8 buses; 1500 h LP, 120 h MILP,
300 h PDLP), through linopy's direct interface with ``log_file`` set.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from backend.run.queue.progress import solve_progress
from backend.paths import BACKEND_DIR
from backend.run.engine.results import run_pypsa

LOGS = BACKEND_DIR / "tests" / "fixtures" / "highs_logs"


def _log(name: str) -> str:
    return (LOGS / f"{name}.txt").read_text(encoding="utf-8")


def _until(name: str, marker: str) -> str:
    """The log as it stood once the line containing ``marker`` was written."""
    text = _log(name)
    end = text.index(marker)
    return text[: text.index("\n", end) + 1]


@pytest.fixture(autouse=True)
def _reporting_off():
    yield
    solve_progress.activate(None)


# ── parser ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["simplex", "hipo", "ipx", "milp", "pdlp"])
def test_complete_log_is_finished(name: str) -> None:
    assert solve_progress.parse_solver_log(_log(name))["finished"] is True


@pytest.mark.parametrize("name", ["simplex", "hipo", "ipx", "milp", "pdlp"])
def test_presolve(name: str) -> None:
    assert solve_progress.parse_solver_log(_until(name, "Presolving model"))["method"] == "presolve"


def test_simplex_reports_iterations_without_a_fraction() -> None:
    got = solve_progress.parse_solver_log(_until("simplex", "      30123     "))
    assert got == {"method": "simplex", "finished": False, "iteration": 30123}


@pytest.mark.parametrize(
    ("name", "marker", "iteration", "error"),
    [("hipo", "   24   3.", 24, 1.12e-2), ("ipx", "  40    3.", 40, 2.48e-3), ("ipx", "  47*  ", 47, 9.14e-9)],
)
def test_interior_point_row(name: str, marker: str, iteration: int, error: float) -> None:
    got = solve_progress.parse_solver_log(_until(name, marker))
    assert (got["method"], got["iteration"], got["finished"]) == ("ipm", iteration, False)
    assert got["error"] == pytest.approx(error)


@pytest.mark.parametrize("name", ["hipo", "ipx"])
def test_interior_point_fraction_only_rises_and_ends_at_one(name: str) -> None:
    lines = _log(name).splitlines()
    fractions = []
    for i in range(1, len(lines) + 1):
        got = solve_progress.parse_solver_log("\n".join(lines[:i]))
        if got["method"] == "ipm":
            fractions.append(got["fraction"])
    assert fractions == sorted(fractions)
    assert fractions[0] < 0.1 and fractions[-1] == 1.0


@pytest.mark.parametrize("name", ["hipo", "ipx"])
def test_crossover_follows_interior_point(name: str) -> None:
    assert solve_progress.parse_solver_log(_until(name, "Running crossover")) == {
        "method": "crossover", "finished": False,
    }


def test_mip_reports_the_gap_once_there_is_a_solution() -> None:
    assert solve_progress.parse_solver_log(_until("milp", "961060.545963"))["gap"] is None
    got = solve_progress.parse_solver_log(_until("milp", "968202.412845"))
    assert got == {"method": "mip", "finished": False, "gap": pytest.approx(0.0053)}


def test_mip_is_recognised_from_the_end_of_a_long_log() -> None:
    tail = _until("milp", "963466.735911").splitlines()[-1]
    assert solve_progress.parse_solver_log(tail)["method"] == "mip"


def test_pdlp_says_nothing_while_it_runs() -> None:
    got = solve_progress.parse_solver_log(_until("pdlp", "Solving the presolved LP"))
    assert got == {"method": None, "finished": False}


def test_unknown_text_is_no_progress() -> None:
    assert solve_progress.parse_solver_log("garbage 1 2 3\n\x00") == {"method": None, "finished": False}


def test_ipm_fraction_by_hand() -> None:
    # decades closed of 8: 4, 8 (clamped from 12) and 0 -> (0.5 + 1 + 0) / 3
    assert solve_progress.ipm_fraction(1e-4, 1e-12, 3.0) == pytest.approx(0.5)
    assert solve_progress.ipm_fraction(0.0, 0.0, 1e-8) == pytest.approx(1.0)


# ── progress files ───────────────────────────────────────────────────────────


def _write_log(job: Path, text: str, mtime: float | None = None) -> None:
    path = job / solve_progress.SOLVER_LOG_FILE
    path.write_text(text, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def test_phases_of_a_single_solve(tmp_path: Path) -> None:
    assert solve_progress.read_progress(tmp_path) is None
    solve_progress.activate(tmp_path)
    solve_progress.stage(solve_progress.STAGE_BUILDING)
    assert solve_progress.read_progress(tmp_path)["phase"] == "building"

    hook = solve_progress.track_solves(lambda n, snapshots: None)
    hook(None, None)
    assert solve_progress.read_progress(tmp_path)["phase"] == "solving"  # no log yet
    _write_log(tmp_path, _until("hipo", "   24   3."))
    got = solve_progress.read_progress(tmp_path)
    assert (got["phase"], got["method"], got["iteration"]) == ("solving", "ipm", 24)
    assert 0.6 < got["fraction"] < 0.8 and "remainingSeconds" not in got
    _write_log(tmp_path, _until("hipo", "Running crossover"))
    assert solve_progress.read_progress(tmp_path)["phase"] == "crossover"
    _write_log(tmp_path, _log("hipo"))
    assert solve_progress.read_progress(tmp_path)["phase"] == "results"

    solve_progress.clear(tmp_path)
    assert list(tmp_path.iterdir()) == []


def _state(job: Path, **state: object) -> None:
    (job / solve_progress.PROGRESS_FILE).write_text(json.dumps(state), encoding="utf-8")


def test_rolling_windows(tmp_path: Path) -> None:
    # 10 windows; window 5 started at t=1040 s after four took 10 s each, and 4 s have passed
    _state(tmp_path, stage="solving", solveIndex=5, solveCount=10, firstSolveAt=1000.0, solveStartedAt=1040.0)
    _write_log(tmp_path, _until("simplex", "      30123     "), mtime=1041.0)
    got = solve_progress.read_progress(tmp_path, now=1044.0)
    assert (got["phase"], got["solveIndex"], got["solveCount"]) == ("solving", 5, 10)
    assert got["fraction"] == pytest.approx(0.4)
    assert got["remainingSeconds"] == pytest.approx(10.0 * 6 - 4.0)

    _write_log(tmp_path, _log("simplex"), mtime=1045.0)  # window 5 done, window 6 being built
    got = solve_progress.read_progress(tmp_path, now=1046.0)
    assert (got["phase"], got["fraction"]) == ("building", pytest.approx(0.5))


def test_log_of_the_previous_window_is_ignored(tmp_path: Path) -> None:
    _state(tmp_path, stage="solving", solveIndex=2, solveCount=10, firstSolveAt=1000.0, solveStartedAt=1040.0)
    _write_log(tmp_path, _log("simplex"), mtime=1039.0)
    got = solve_progress.read_progress(tmp_path, now=1041.0)
    assert got["phase"] == "solving" and got["method"] is None
    assert got["remainingSeconds"] is None  # one window is too few to go by


@pytest.mark.parametrize("content", ["", "{", "[]", '{"stage": "solving", "solveIndex": "x"}'])
def test_unreadable_progress_is_none(tmp_path: Path, content: str) -> None:
    (tmp_path / solve_progress.PROGRESS_FILE).write_text(content, encoding="utf-8")
    assert solve_progress.read_progress(tmp_path) is None


def test_options_unchanged_when_not_reporting(tmp_path: Path) -> None:
    options = {"threads": 2}
    assert solve_progress.with_solver_log(options, "highs") is options
    solve_progress.activate(tmp_path)
    assert solve_progress.with_solver_log(options, "gurobi") is options
    own = {"log_file": "mine.log"}
    assert solve_progress.with_solver_log(own, "highs") is own
    assert solve_progress.with_solver_log(options, "highs")["log_file"].endswith("solver.log")


# ── a real solve ─────────────────────────────────────────────────────────────


def _model(hours: int = 48) -> dict:
    snapshots = [f"2030-01-{1 + h // 24:02d} {h % 24:02d}:00" for h in range(hours)]
    return {
        "buses": [{"name": "b", "carrier": "AC"}],
        "carriers": [{"name": "AC"}, {"name": "gas"}],
        "generators": [
            {"name": "g1", "bus": "b", "carrier": "gas", "p_nom": 100, "marginal_cost": 20},
            {"name": "g2", "bus": "b", "carrier": "gas", "p_nom": 100, "marginal_cost": 40},
        ],
        "loads": [{"name": "d", "bus": "b", "p_set": 120}],
        "snapshots": [{"snapshot": s} for s in snapshots],
    }


def _recorded(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Every state the reporter writes, in order."""
    seen: list[dict] = []
    write = solve_progress.ProgressReporter._write

    def spy(self: solve_progress.ProgressReporter) -> None:
        seen.append(dict(self._state))
        write(self)

    monkeypatch.setattr(solve_progress.ProgressReporter, "_write", spy)
    return seen


def test_real_solve_reports_and_gives_the_same_result(tmp_path: Path, monkeypatch) -> None:
    options = {"snapshotStart": 0, "snapshotEnd": 48, "snapshotWeight": 1}
    plain = run_pypsa(_model(), {}, options)
    seen = _recorded(monkeypatch)
    solve_progress.activate(tmp_path)
    reported = run_pypsa(_model(), {}, options, progress=solve_progress)
    assert reported["summary"] == plain["summary"]
    assert [s["stage"] for s in seen] == ["building", "solving", "results"]
    assert solve_progress.parse_solver_log(
        (tmp_path / solve_progress.SOLVER_LOG_FILE).read_text(encoding="utf-8")
    )["finished"]


def test_real_rolling_solve_counts_its_windows(tmp_path: Path, monkeypatch) -> None:
    seen = _recorded(monkeypatch)
    solve_progress.activate(tmp_path)
    run_pypsa(_model(), {}, {
        "snapshotStart": 0, "snapshotEnd": 48, "snapshotWeight": 1,
        "rollingConfig": {"enabled": True, "horizonHours": 12, "overlapHours": 0},
    }, progress=solve_progress)
    solving = [s for s in seen if s["stage"] == "solving"]
    assert [s["solveIndex"] for s in solving] == [1, 2, 3, 4]
    assert {s["solveCount"] for s in solving} == {4}
    assert seen[-1]["stage"] == "results"


def test_unwritable_folder_does_not_fail_the_solve(tmp_path: Path) -> None:
    solve_progress.activate(tmp_path / "missing" / "folder")
    result = run_pypsa(_model(), {}, {"snapshotStart": 0, "snapshotEnd": 48, "snapshotWeight": 1}, progress=solve_progress)
    assert result["summary"]


def test_a_backend_is_told_to_report_only_when_it_can(tmp_path: Path, monkeypatch) -> None:
    from backend.run.engine.adapter import PypsaBackend

    def other(model: dict, scenario: dict, options: dict | None = None) -> dict:
        return {"other": True}

    assert solve_progress.reporting(other) is other
    seen = _recorded(monkeypatch)
    solve_progress.activate(tmp_path)
    solve_progress.reporting(PypsaBackend().run)(_model(), {}, {"snapshotStart": 0, "snapshotEnd": 48, "snapshotWeight": 1})
    assert [s["stage"] for s in seen] == ["building", "solving", "results"]
    seen.clear()
    PypsaBackend().run(_model(), {}, {"snapshotStart": 0, "snapshotEnd": 48, "snapshotWeight": 1})
    assert not seen
