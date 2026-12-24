"""``options.crossover`` (on / off / auto): the HiGHS option it becomes, what wins over it, the run note and the setting."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.app import main as _app  # noqa: F401 - importing the app registers every router's run options
from backend.run.scenarios import run_settings as rs
from backend.run.queue.options.reference import all_entries
from backend.run.engine.optimise_options import (
    crossover_note,
    merge_solver_options,
    parse_optimise_options,
)
from backend.run.engine.results import _build_solver_options, run_pypsa

NOTE = "not a vertex solution"


def _solver_options(**options: Any) -> dict[str, Any]:
    return merge_solver_options(_build_solver_options(options), parse_optimise_options(options, require_installed=False), options)


@pytest.mark.parametrize(("value", "highs"), [("on", "on"), ("off", "off"), ("auto", "choose"), ("OFF", "off")])
def test_the_setting_becomes_run_crossover(value: str, highs: str) -> None:
    assert _solver_options(solverType="ipm", crossover=value) == {"solver": "ipm", "run_crossover": highs}


def test_unset_adds_nothing_and_a_bad_value_is_refused() -> None:
    assert _solver_options(solverType="ipm") == {"solver": "ipm"}
    with pytest.raises(HTTPException) as err:
        parse_optimise_options({"crossover": "choose"})
    assert err.value.status_code == 400 and "on, off, auto" in err.value.detail


def test_a_raw_solver_option_wins_and_other_solvers_do_not_get_it() -> None:
    assert _solver_options(crossover="off", solverOptions={"run_crossover": "on"})["run_crossover"] == "on"
    assert "run_crossover" not in _solver_options(solverName="gurobi", crossover="off")


def test_the_note_only_where_crossover_shapes_the_solution() -> None:
    assert NOTE in (crossover_note("highs", {"solver": "hipo", "run_crossover": "off"}) or "")
    assert "auto" in (crossover_note("highs", {"solver": "ipm", "run_crossover": "choose"}) or "")
    assert "where HiGHS chose interior point" in (crossover_note("highs", {"run_crossover": "off"}) or "")
    for name, options in (("highs", {"solver": "ipm"}), ("highs", {"solver": "ipm", "run_crossover": "on"}),
                          ("highs", {"solver": "simplex", "run_crossover": "off"}),
                          ("highs", {"solver": "pdlp", "run_crossover": "off"}), ("gurobi", {"run_crossover": "off"})):
        assert crossover_note(name, options) is None, (name, options)
    assert crossover_note("highs", {"solver": "ipm", "run_crossover": "off"}, has_integers=True) is None


def _run(committable: bool = False, **options: Any) -> dict[str, Any]:
    hours = [f"2030-01-01T{h:02d}:00:00" for h in range(4)]
    return run_pypsa(
        {
            "snapshots": [{"snapshot": h} for h in hours],
            "buses": [{"name": "b"}],
            "loads": [{"name": "L", "bus": "b"}],
            "loads-p_set": [{"snapshot": h, "L": 60.0 + 10 * i} for i, h in enumerate(hours)],
            # two equally cheap units: the optimum is a whole face, not one vertex
            "generators": [
                {"name": n, "bus": "b", "p_nom": 100, "marginal_cost": 20, "p_min_pu": 0.1, "committable": committable}
                for n in ("g1", "g2")
            ],
            "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
        },
        {"carbonPrice": 0.0, "discountRate": 0.0}, {"enableLoadShedding": False, "solverType": "ipm", **options},
    )


def _notes(result: dict[str, Any]) -> list[str]:
    return [n for n in result["narrative"] if NOTE in n]


def test_a_solve_without_crossover_says_so_and_costs_the_same() -> None:
    cost = {}
    for value, expected in (("on", 0), ("off", 1), ("auto", 1)):
        result = _run(crossover=value)
        assert len(_notes(result)) == expected, value
        total = sum(float(v) for row in result["outputs"]["series"]["generators-p"] for k, v in row.items() if k != "snapshot")
        cost[value] = 20 * total
    np.testing.assert_allclose([cost["off"], cost["auto"]], cost["on"], rtol=1e-6)
    assert not _notes(_run())
    assert not _notes(_run(crossover="off", solverOptions={"run_crossover": "on"}))
    assert not _notes(_run(crossover="off", committable=True))


def test_the_setting_round_trips_and_is_listed() -> None:
    state = rs.apply({}, {"crossover": "Auto"})
    assert rs.read(state)["crossover"] == "auto"
    assert rs.payload_defaults(state)[1]["crossover"] == "auto"
    assert rs.read(rs.apply({}, rs.from_rows(rs.sheet_rows(state))))["crossover"] == "auto"
    assert "crossover" not in rs.payload_defaults(rs.apply(state, {"crossover": "on"}))[1]
    with pytest.raises(HTTPException):
        rs.apply({}, {"crossover": "sometimes"})
    entry = next(e for e in all_entries() if e.path == "options.crossover")
    assert entry.default == "on" and entry.allowed == ["on", "off", "auto"]
