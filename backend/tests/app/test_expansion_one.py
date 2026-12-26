"""One expansion calculation: what each united function answers, on cases by hand. The numbers are those of the copies it replaced."""
from __future__ import annotations

import math
import subprocess
import sys
from typing import Any

import pandas as pd
import pypsa
import pytest

from backend.app.expansion import rules
from backend.app.utils.capacity import fixed_mw, split_mw, total_mw
from backend.market.market.companies.build_limits import building, lines
from backend.market.market.companies.build_limits.total_limits import Totals
from backend.app.exchange.lookups import Cells
from backend.market.market.companies.project_finance.inputs import PROJECTS


def _asset(name: str, mw: float, status: str = "running", **more: Any) -> dict[str, Any]:
    return {"asset": name, "component": "generators", "status": status, "mw": mw, **more}


ASSETS = [
    _asset("pv", 10.0),  # the name of the project, and no project
    _asset("pv 2030", 20.0, project="pv", online_year=2031),
    _asset("pv 2031", 40.0, "building", project="pv", online_year=2033),
    _asset("pv old", 80.0, "retired", project="pv", online_year=2020),
    _asset("pv 2032", 160.0, "waiting", project="pv", decided_year=2030),
]
PROJECT = Cells(PROJECTS, 1, {"project": "pv", "carrier": "solar", "bus": "N", "max_mw": 1000.0, "lead_years": 2})


# ── projects ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("of", "used"), [(building.by_cell, 220.0), (building.by_cell_else_name, 230.0), (building.by_cell_or_name, 230.0)])
def test_mw_left_of_a_project(of: Any, used: float) -> None:
    assert building.mw_used("pv", ASSETS, of) == used
    assert building.mw_left(PROJECT, ASSETS, of) == 1000.0 - used


def test_the_name_counts_beside_another_project_only_where_the_caller_says_so() -> None:
    own = [_asset("pv", 10.0, project="other")]
    assert [building.mw_used("pv", own, of) for of in (building.by_cell, building.by_cell_else_name, building.by_cell_or_name)] == [0, 0, 10.0]


@pytest.mark.parametrize(("limit", "room"), [(None, 780.0), (300.0, 230.0), (60.0, -10.0)])
def test_room_of_a_project_in_a_year(limit: float | None, room: float) -> None:
    """What stands or is being built counts 70 MW against the total: 10 + 20 + 40; what waits is given by the caller."""
    tables = {PROJECTS: [PROJECT.row], "buses": [{"name": "N", "carrier": "AC"}], "generators": [{"name": "pv", "bus": "N", "carrier": "solar"}],
              "RAGNAROK_SimBuildLimits": [] if limit is None else [{"kind": "total", "applies_to": "solar", "mw": limit}]}
    totals = Totals(tables)
    assert building.room(PROJECT, 2031, building.mw_left(PROJECT, ASSETS), totals, totals.standing(ASSETS) if totals else []) == room


def test_mw_begun_in_a_year() -> None:
    """Begun = online_year less lead_years: 40 MW in 2031. What waits has not begun, and a row without a project is no decision."""
    projects = {"pv": PROJECT}
    for kind, whom, used in (("building", "solar", 40.0), ("building", "wind", 0.0), ("connection", "N", 40.0), ("connection", "S", 0.0), ("building", "all", 40.0)):
        limit = Cells("RAGNAROK_SimBuildLimits", 1, {"kind": kind, "applies_to": whom, "mw": 100.0})
        assert building.used_in(limit, ASSETS, projects, 2031) == used
    assert building.used_in(Cells("RAGNAROK_SimBuildLimits", 1, {"kind": "building", "applies_to": "solar", "mw": 100.0}), ASSETS, projects, 2029) == 20.0


def test_mw_added_to_a_line() -> None:
    """Stated 100, now 130, and 50 being built: 80 MW on top of the sheet. Another line and a plant that is being built count nothing."""
    tables = {"lines": [{"name": "L", "s_nom": 100.0}], "links": [{"name": "K", "p_nom": 7.0}]}
    assets = [{**_asset("L", 130.0), "component": "lines"}, {**_asset("L 2030", 50.0, "building", project="L"), "component": "lines"},
              {**_asset("K 2030", 9.0, "building", project="K"), "component": "links"}, _asset("L plant", 5.0, "building", project="L")]
    assert lines.line_of(tables, "L", "here") == ("lines", 100.0) and lines.line_of(tables, "K", "here") == ("links", 7.0)
    assert lines.line_added("L", "lines", 100.0, assets) == 80.0
    assert lines.line_added("K", "links", 7.0, assets) == 9.0
    assert lines.line_added("L", "lines", 100.0, []) == 0.0


# ── the three rules ──────────────────────────────────────────────────────────
def test_the_three_rules_are_three() -> None:
    assert rules.begins_in_year(40.0, 60.0, 100.0) and not rules.begins_in_year(41.0, 60.0, 100.0)
    assert rules.stands_in_later_years(40.0, 40.0, 100.0) and not rules.stands_in_later_years(41.0, 40.0, 100.0)
    assert not rules.stands_in_later_years(1.0, -5.0, 100.0)
    assert (rules.growth_in_period(None, 2.0, 30.0), rules.growth_in_period(10.0, None, 30.0), rules.growth_in_period(10.0, 2.0, 30.0)) == (math.inf, 10.0, 70.0)
    assert rules.growth_in_period(10.0, -1.0, 30.0) == 10.0


@pytest.mark.parametrize("relative", [None, 1.0])
def test_growth_per_period_is_what_pypsa_allows(relative: float | None) -> None:
    """Two periods, 10 MW of growth, and dear shedding: the run builds as much as the rule lets it."""
    n = pypsa.Network()
    n.set_snapshots(pd.MultiIndex.from_product([[2030, 2040], [0]], names=["period", "timestep"]))
    n.investment_periods = [2030, 2040]
    n.add("Carrier", "solar", max_growth=10.0, **({} if relative is None else {"max_relative_growth": relative}))
    n.add("Bus", "b")
    n.add("Load", "d", bus="b", p_set=100.0)
    n.add("Generator", "shed", bus="b", p_nom=1000.0, marginal_cost=1e4)
    for year in (2030, 2040):
        n.add("Generator", f"pv {year}", bus="b", carrier="solar", p_nom_extendable=True, capital_cost=1.0, build_year=year, lifetime=50)
    n.optimize(multi_investment_periods=True, solver_name="highs")
    first = rules.growth_in_period(10.0, relative)
    built = n.generators.p_nom_opt
    assert built["pv 2030"] == pytest.approx(first) and built["pv 2040"] == pytest.approx(rules.growth_in_period(10.0, relative, first))


# ── fixed plus variable MW ───────────────────────────────────────────────────
def _network() -> pypsa.Network:
    n = pypsa.Network()
    n.set_snapshots([0])
    n.add("Bus", "b")
    n.add("Load", "d", bus="b", p_set=30.0)
    n.add("Generator", "old", bus="b", p_nom=10.0)
    n.add("Generator", "blank", bus="b")
    n.generators.loc["blank", "p_nom"] = math.nan
    n.add("Generator", "new", bus="b", p_nom=3.0, p_nom_extendable=True, capital_cost=1.0, p_nom_max=50.0)
    return n


def test_fixed_plus_variable_mw() -> None:
    n = _network()
    g, names = n.generators, ["old", "blank", "new"]
    assert fixed_mw(g, names) == 10.0
    assert total_mw(g, names, None) == 13.0  # nothing is sized: the stated size counts
    assert total_mw(g, ["old"], None) == 10.0
    assert math.isnan(split_mw(g, ["old", "blank"], None, blank_is_zero=False)[0])  # an unknown size stays unknown
    assert split_mw(g, ["old", "new"], None, per_mw={"old": 0.5, "new": 2.0}) == (11.0, None)
    n.generators.loc["blank", "p_nom"] = 0.0
    m = n.optimize.create_model()
    size = m["Generator-p_nom"]
    fixed, variable = split_mw(g, names, size, per_mw={"old": 0.5, "blank": 1.0, "new": 2.0})
    assert fixed == 5.0 and variable.coeffs.values.ravel().tolist() == [2.0]
    assert split_mw(g, names, size, sized=())[1] is None
    whole = total_mw(g, names, size)
    assert float(whole.const) == 10.0 and whole.coeffs.values.ravel().tolist() == [1.0]


# ── the modules load in any order ────────────────────────────────────────────
@pytest.mark.parametrize("first", ["backend.market.market.companies.build_limits.building", "backend.market.market.companies.build_limits.lines", "backend.market.market.companies.build_limits.total_limits", "backend.market.market.companies.project_finance"])
def test_each_module_can_be_the_first(first: str) -> None:
    done = subprocess.run([sys.executable, "-c", f"import {first}"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
