"""The growth limit in a solve counts what is new: hand answers on one bus with two periods (:mod:`backend.app.expansion.growth`)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import pypsa
import pytest

from backend.app.expansion import growth
from backend.run.engine.optimise_extras import export_lp_file
from backend.run.engine.optimise_options import parse_optimise_options


def _network(units: dict[str, dict[str, Any]], *, relative: float = 0.0, load: float = 100.0) -> pypsa.Network:
    """10 MW of new solar per period; without it the load is shed at 10000."""
    n = pypsa.Network()
    n.set_snapshots(pd.MultiIndex.from_product([[2030, 2040], [0]], names=["period", "timestep"]))
    n.investment_periods = [2030, 2040]
    n.add("Carrier", ["solar", "other"], max_growth=[10.0, float("inf")], max_relative_growth=[relative, 0.0])
    n.add("Bus", "b")
    n.add("Load", "d", bus="b", p_set=load)
    n.add("Generator", "shed", bus="b", carrier="other", p_nom=1000.0, marginal_cost=1e4)
    for name, row in units.items():
        n.add("Generator", name, **{"bus": "b", "carrier": "solar", "p_nom_extendable": True, "capital_cost": 1.0, "build_year": 2020, "lifetime": 50} | row)
    return n


def _built(n: pypsa.Network) -> dict[str, float]:
    status, condition = n.optimize(multi_investment_periods=True, solver_name="highs", include_objective_constant=False, extra_functionality=growth.limit_new_capacity)
    assert (status, condition) == ("ok", "optimal")
    return n.generators.p_nom_opt.drop("shed").to_dict()


OLD: dict[str, Any] = {"p_nom": 12.0}
LATER: dict[str, Any] = {"build_year": 2040}


@pytest.mark.parametrize("floor", [0.0, 12.0])
@pytest.mark.parametrize(("relative", "second"), [(0.0, 10.0), (0.5, 10.0 + 0.5 * 10.0)])
def test_what_stands_does_not_count_and_the_ratio_refers_to_what_was_new(floor: float, relative: float, second: float) -> None:
    built = _built(_network({"old": OLD | {"p_nom_min": floor}, "later": LATER}, relative=relative))
    assert built == pytest.approx({"old": 12 + 10, "later": second})


def test_a_unit_that_gets_smaller_gives_no_room_to_another() -> None:
    """The old unit costs more than shedding, so it goes; 10 MW may be new all the same, not 22."""
    built = _built(_network({"old": OLD | {"capital_cost": 1e6}, "new": {"build_year": 2030}}))
    assert built == pytest.approx({"old": 0.0, "new": 10.0})


def test_a_unit_that_may_only_retire_is_in_neither_sum() -> None:
    """It goes too, and with a ratio of 1 the second period has 10 + 1 * 10: neither its 12 MW nor their loss count."""
    built = _built(_network({"old": OLD | {"capital_cost": 1e6, "p_nom_max": 12.0}, "new": {"build_year": 2030}, "later": LATER}, relative=1.0))
    assert built == pytest.approx({"old": 0.0, "new": 10.0, "later": 20.0})


def test_a_unit_of_a_fixed_size_uses_none_of_the_limit() -> None:
    fixed = {"p_nom": 30.0, "p_nom_extendable": False}
    built = _built(_network({"fixed": fixed, "old": OLD, "later": LATER}))
    assert built["old"] == pytest.approx(22) and built["later"] == pytest.approx(10)


def test_the_size_in_the_sheet_of_a_unit_of_a_later_year_is_new() -> None:
    """Nothing of it stands before 2030, so its 4 MW are part of the 10."""
    built = _built(_network({"old": OLD, "later": LATER | {"p_nom": 4.0}}))
    assert built == pytest.approx({"old": 22.0, "later": 10.0})


def test_components_share_the_limit_of_their_carrier() -> None:
    """A link and a generator of one carrier: 5 + 12 stand and 10 may be new in all."""
    n = _network({"old": OLD})
    n.add("Bus", "far")
    n.add("Generator", "source", bus="far", carrier="other", p_nom=1000.0)
    n.add("Link", "feed", bus0="far", bus1="b", carrier="solar", p_nom=5.0, p_nom_extendable=True, capital_cost=2.0, build_year=2020, lifetime=50)
    n.optimize(multi_investment_periods=True, solver_name="highs", include_objective_constant=False, extra_functionality=growth.limit_new_capacity)
    assert (n.generators.p_nom_opt["old"], n.links.p_nom_opt["feed"]) == pytest.approx((22.0, 5.0))


def test_pypsas_row_stays_where_nothing_stands() -> None:
    n = _network({"first": {"build_year": 2030}, "later": LATER})
    m = n.optimize.create_model(multi_investment_periods=True, include_objective_constant=False)
    before = m.constraints[growth.ROW]
    growth.limit_new_capacity(n)
    assert m.constraints[growth.ROW].labels.equals(before.labels)


def test_the_note_names_the_units_whose_loss_would_count() -> None:
    [said] = growth.notes(_network({"old": OLD, "later": LATER}, relative=0.5))
    assert "old" in said and "later" not in said and "p_nom_min" in said
    assert growth.notes(_network({"old": OLD, "later": LATER})) == []
    assert growth.notes(_network({"old": OLD | {"p_nom_min": 12.0}, "later": LATER}, relative=0.5)) == []


def test_near_optimal_alternatives_keep_the_limit_of_the_run() -> None:
    """The most solar near the least cost, called as the study does: 22 MW, as in the run. PyPSA's row alone would allow 10."""
    n = _network({"old": OLD})
    assert _built(n)["old"] == pytest.approx(22.0)
    status, _ = n.optimize.optimize_mga(weights={"Generator": {"p_nom": pd.Series({"old": 1.0})}}, sense="max", slack=0.05, multi_investment_periods=True,
                                        include_objective_constant=True, solver_name="highs", extra_functionality=growth.limit_new_capacity)
    assert status == "ok" and n.generators.p_nom_opt["old"] == pytest.approx(22.0)


def test_the_exported_problem_has_the_same_row(tmp_path: Path) -> None:
    n = _network({"old": OLD, "later": LATER})
    export_lp_file(n, tmp_path / "model.lp", parse_optimise_options({}), multi_investment_periods=True)
    assert "growth_new_Generator" in n.model.variables


def test_the_study_of_alternatives_runs_with_investment_periods() -> None:
    """A period weight below 1: the cost of the run is its objective, and the alternatives stay within the slack of it. PyPSA's own limit has none."""
    from backend.run.engine.results import mga

    n = _network({"old": OLD})
    n.investment_period_weightings["objective"] = [1.0, 0.5]
    _built(n)
    n.model.solver_model = None  # as a finished run is, so it can be copied
    assert mga._solution_cost(n) == pytest.approx(n.objective)  # 22 + 11 + 780000 + 390000, the standing 12 MW in it
    found = mga.build_mga_directions(n, {"directions": [{"solar": 1.0}, {"solar": -1.0}]}, slack=0.05, solver_name="highs", solver_options={}, io_api=None,
                                     multi_investment_periods=True, default_carriers=["solar"])
    assert found["failed"] == 0 and len(found["results"]) == 2
    most, least = found["results"]
    assert most["coordinates"]["solar"] == pytest.approx(22.0) and least["coordinates"]["solar"] < 22.0
    assert all(1.0 - 1e-6 <= r["costRatio"] <= 1.05 + 1e-4 for r in found["results"])
