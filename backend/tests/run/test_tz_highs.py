"""TZ-HiGHS as ``solverName = "tz-highs"``: option parsing, refusals, and the same optimum as HiGHS.

A process can load one HiGHS build only, so the solve runs in a child process, as a queued run does.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.run.scenarios.run_settings import CONTROLS_KEY, SETTINGS_KEY, payload_defaults
from backend.paths import REPO_ROOT
from backend.run.engine import tz_highs
from backend.run.engine.optimise_options import (
    parse_optimise_options,
    solver_capabilities,
    solver_label,
)

REPO = REPO_ROOT
needs_tz = pytest.mark.skipif(not tz_highs.is_installed(), reason=f"TZ-HiGHS not installed ({tz_highs.INSTALL_COMMAND})")

_SOLVE = """
import json, sys
from backend.run.engine.results import run_pypsa
from backend.tests.component.network.test_sclopf import _three_bus_model
res = run_pypsa(_three_bus_model(), {"discountRate": 0.05}, json.loads(sys.argv[1]))
import highspy
print("RESULT " + json.dumps({
    "module": highspy.__file__, "solver": res["optimiseOptions"]["solver"], "narrative": res["narrative"],
    "energy": [r["value"] for r in res["generatorEnergy"]],
}))
"""


def _solve(options: dict[str, object]) -> dict[str, object]:
    done = subprocess.run(
        [sys.executable, "-c", _SOLVE, json.dumps(options)], cwd=REPO, check=False, capture_output=True, text=True, timeout=300
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(next(x for x in done.stdout.splitlines() if x.startswith("RESULT "))[7:])


@needs_tz
@pytest.mark.parametrize("method", ["auto", "hipo"])
def test_same_optimum_as_highs(method: str) -> None:
    highs = _solve({"solverType": method})
    tz = _solve({"solverType": method, "solverName": "tz-highs"})
    folder = tz_highs.install_dir().resolve()
    assert folder in Path(str(tz["module"])).resolve().parents
    assert folder not in Path(str(highs["module"])).resolve().parents
    assert (highs["solver"], tz["solver"]) == ("highs", "tz-highs")
    assert any("TZ-HiGHS" in line for line in tz["narrative"])
    assert tz["energy"] == pytest.approx(highs["energy"], rel=1e-5, abs=1e-5)


def test_parses_to_highs_for_linopy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tz_highs, "is_installed", lambda: True)
    oo = parse_optimise_options({"solverName": "TZ-HiGHS"})
    assert (oo.solver_name, oo.use_tz_highs, oo.io_api()) == ("highs", True, "direct")
    assert not parse_optimise_options({}).use_tz_highs
    assert {c["name"]: c["installed"] for c in solver_capabilities()}["tz-highs"]


def test_not_installed_is_refused_with_the_install_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(tz_highs, "install_dir", lambda: tmp_path / "tz-highs")
    with pytest.raises(HTTPException) as exc:
        parse_optimise_options({"solverName": "tz-highs"})
    assert exc.value.status_code == 400 and tz_highs.INSTALL_COMMAND in exc.value.detail
    with pytest.raises(tz_highs.SolverBuildError):
        tz_highs.activate()
    # A run solved elsewhere still opens here: reading its options needs no solver.
    assert parse_optimise_options({"solverName": "tz-highs"}, require_installed=False).use_tz_highs


def test_activate_refuses_to_switch_a_process_that_loaded_highs(monkeypatch: pytest.MonkeyPatch) -> None:
    import highspy  # noqa: F401 - the standard build is loaded now

    monkeypatch.setattr(tz_highs, "is_installed", lambda: True)
    before = list(sys.path)
    with pytest.raises(tz_highs.SolverBuildError, match="already loaded"):
        tz_highs.activate()
    assert sys.path == before


def test_solver_label() -> None:
    assert solver_label({}) is None
    assert solver_label({"solverType": "hipo"}) == "hipo"
    assert solver_label({"solverName": "tz-highs", "solverType": "hipo"}) == "tz-highs hipo"
    assert solver_label({"solverName": "gurobi", "solverType": "hipo"}) == "gurobi"


def test_a_run_submitted_without_options_uses_the_projects_solver() -> None:
    state = {SETTINGS_KEY: json.dumps({"solverType": "hipo", "advancedSolve": {"solverName": "tz-highs"}}), CONTROLS_KEY: "{}"}
    assert payload_defaults(state)[1]["solverName"] == "tz-highs"
    assert "solverName" not in payload_defaults({SETTINGS_KEY: "{}"})[1]
