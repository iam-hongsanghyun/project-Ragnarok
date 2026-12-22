"""The common format of flexible demand: hand-solved results, refusals with a reason, and the sheets behind the API.

Prices are 10, 60, 90 and 40 per MWh in the four hours and one generator can serve everything, so each resource can be solved by hand.
The load is 100 MW in every hour: 20,000 without flexibility.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.app.core.session import model_store
from backend.app.core.session.timeseries import is_series_sheet_name
from backend.app.model.model_check import checks
from backend.app.modules import demand_response as dr
from backend.app.modules.demand_response import flex, flex_network, hooks, routes_flex
from backend.pypsa.network import build_network

SNAPS = [f"2030-01-01T{h:02d}:00:00" for h in range(4)]
PRICES = [10.0, 60.0, 90.0, 40.0]
OPTIONS = {"snapshotStart": 0, "snapshotCount": 4, "snapshotWeight": 1.0}
LOAD_COST = 100 * sum(PRICES)
CUT = {"name": "cut", "kind": "reduce", "load": "L", "p_max_mw": 30, "energy_mwh": 40, "cost": 50}
JOB = {"name": "job", "kind": "serve", "bus": "b", "p_min_mw": 5, "p_max_mw": 20, "energy_mwh": 50, "start": SNAPS[1], "end": SNAPS[3]}
MOVE = {"name": "move", "kind": "shift", "load": "L", "p_min_mw": 90, "p_max_mw": 120, "energy_mwh": 15}


def _model(*resources: dict[str, Any], load: list[float] | None = None, **sheets: Any) -> dict[str, Any]:
    return {
        "buses": [{"name": "b", "carrier": "AC"}],
        "carriers": [{"name": "AC"}, {"name": "gas"}],
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "loads": [{"name": "L", "bus": "b"}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(SNAPS, load or [100.0] * 4)],
        "generators": [{"name": "G", "bus": "b", "carrier": "gas", "p_nom": 1000.0}],
        "generators-marginal_cost": [{"snapshot": s, "G": p} for s, p in zip(SNAPS, PRICES)],
        flex.SHEET: list(resources),
        **sheets,
    }


def _solve(model: dict[str, Any], periods: bool = False, **options: Any) -> Any:
    n, notes = build_network(model, {"discountRate": 0.0, "carbonPrice": 0.0}, {**OPTIONS, **options})
    status = n.optimize(solver_name="highs", multi_investment_periods=periods)
    assert status[1] == "optimal"
    n.build_notes = notes
    return n


def _row(n: Any, name: str) -> dict[str, Any]:
    return next(r for r in flex_network.outcome(n)["resources"] if r["name"] == name)


# ── solved by hand ──────────────────────────────────────────────────────────────────

def test_reduction_uses_its_limit_energy_and_cost() -> None:
    """Reducing pays only above 50: hour 2 (90) first, 30 MW is the limit, and 10 of the 40 MWh are left for hour 1 (60)."""
    n = _solve(_model(CUT))
    np.testing.assert_allclose(n.generators_t.p["load_shedding_elastic_cut"], [0, 10, 30, 0], atol=1e-6)
    np.testing.assert_allclose(n.objective, LOAD_COST - 30 * (90 - 50) - 10 * (60 - 50), rtol=1e-9)
    assert _row(n, "cut") == {"name": "cut", "kind": "reduce", "place": "L", "energyMWh": 40.0, "peakMW": 30.0, "unservedMWh": None, "cost": 2000.0}
    assert dr.build_price_elastic(n) is None and dr.build_demand_response(n) is None  # reported once


def test_work_is_served_by_its_deadline_within_its_limits() -> None:
    """50 MWh in hours 1 to 3 at 20 MW at most: the two cheaper hours run full, 10 MWh are left for hour 2. Hour 0 is cheaper but outside."""
    n = _solve(_model(JOB))
    np.testing.assert_allclose(n.links_t.p0["flexlink_job"], [0, 20, 10, 20], atol=1e-6)
    np.testing.assert_allclose(n.objective, LOAD_COST + 20 * 60 + 10 * 90 + 20 * 40, rtol=1e-9)
    assert _row(n, "job")["energyMWh"] == 50.0 and _row(n, "job")["unservedMWh"] == 0.0


def test_work_that_may_stay_undone_is_given_up_where_power_costs_more() -> None:
    """At 70 per MWh not served, hour 2 (90) runs only at the lower limit of 5 MW and 5 MWh are given up."""
    n = _solve(_model({**JOB, "cost": 70}))
    np.testing.assert_allclose(n.links_t.p0["flexlink_job"], [0, 20, 5, 20], atol=1e-6)
    np.testing.assert_allclose(n.objective, LOAD_COST + 20 * 60 + 5 * 90 + 20 * 40 + 5 * 70, rtol=1e-9)
    assert _row(n, "job")["unservedMWh"] == 5.0 and _row(n, "job")["cost"] == 350.0


def test_shift_keeps_the_energy_and_stays_in_its_limits() -> None:
    """Hour 2 gives 10 MW back (lower limit 90), hour 1 the other 5 of the 15 MWh buffer; hour 0 takes the 15 MWh."""
    n = _solve(_model(MOVE))
    np.testing.assert_allclose(n.links_t.p0["drlink_L"], [115, 95, 90, 100], atol=1e-6)
    np.testing.assert_allclose(n.objective, LOAD_COST + 15 * 10 - 5 * 60 - 10 * 90, rtol=1e-9)
    assert _row(n, "move")["energyMWh"] == 15.0


def test_the_rate_of_change_is_kept() -> None:
    """30 MWh at 20 MW at most: hour 0 runs full, and a ramp of 10 MW per hour forces hour 1 to run at 10 instead of the cheaper hour 3."""
    job = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 30}
    free, ramped = _solve(_model(job)), _solve(_model({**job, "ramp_mw_per_h": 10}))
    np.testing.assert_allclose(free.links_t.p0["flexlink_job"], [20, 0, 0, 10], atol=1e-6)
    np.testing.assert_allclose(ramped.links_t.p0["flexlink_job"], [20, 10, 0, 0], atol=1e-6)


def test_snapshots_of_two_hours_count_double() -> None:
    """60 MWh at 20 MW at most: 40 MWh in the cheapest snapshot, 20 MWh (10 MW) in the next one."""
    m = _model({"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 60})
    every_two = [f"2030-01-01T{h:02d}:00:00" for h in range(0, 8, 2)]
    for sheet in ("snapshots", "loads-p_set", "generators-marginal_cost"):
        m[sheet] = [{**r, "snapshot": s} for r, s in zip(m[sheet], every_two)]
    m["snapshots"] = [{**r, "objective": 2.0, "stores": 2.0, "generators": 2.0} for r in m["snapshots"]]
    n = _solve(m)
    np.testing.assert_allclose(n.links_t.p0["flexlink_job"], [20, 0, 0, 10], atol=1e-6)
    np.testing.assert_allclose(n.objective, 2 * (LOAD_COST + 20 * 10 + 10 * 40), rtol=1e-9)
    assert _row(n, "job")["energyMWh"] == 60.0


def test_a_reduction_is_never_more_than_the_load() -> None:
    """The load is 10 MW in the dearest hour. The rest of the 30 MW must not become power for the grid, also with a second row."""
    n = _solve(_model({**CUT, "energy_mwh": None}, {**CUT, "name": "more", "energy_mwh": None, "cost": 55}, load=[100, 100, 10, 100]))
    p = n.generators_t.p[["load_shedding_elastic_cut", "load_shedding_elastic_more"]]
    np.testing.assert_allclose(p.sum(axis=1), [0, 60, 10, 0], atol=1e-6)
    np.testing.assert_allclose(p["load_shedding_elastic_cut"], [0, 30, 10, 0], atol=1e-6)


def test_hourly_limits_replace_the_fixed_one_where_stated() -> None:
    highs = [{"snapshot": s, "cut": v} for s, v in zip(SNAPS, [None, None, 12, None])]
    n = _solve(_model({**CUT, "energy_mwh": None}, **{flex.SHEET_MAX: highs}))
    np.testing.assert_allclose(n.generators_t.p["load_shedding_elastic_cut"], [0, 30, 12, 0], atol=1e-6)


def test_shift_and_reduction_on_one_load_and_beside_the_old_settings() -> None:
    move = {**MOVE, "p_min_mw": None}
    both = _solve(_model(move, CUT))
    assert list(both.links.index) == ["drlink_L"] and set(both.generators.index) == {"G", "load_shedding_elastic_cut"}
    assert both.objective < min(_solve(_model(move)).objective, _solve(_model(CUT)).objective)
    old = {"enabled": True, "shiftFraction": 0.1, "maxShiftHours": 1.0}
    beside = _solve(_model(CUT), demandResponseConfig=old)
    assert dr.build_demand_response(beside)["loads"][0]["name"] == "L" and _row(beside, "cut")["energyMWh"] > 0
    with pytest.raises(HTTPException, match="already moves in time by the demand response settings"):
        build_network(_model(MOVE), {}, {**OPTIONS, "demandResponseConfig": old})


def test_shift_closes_in_every_investment_period() -> None:
    m = _model({**MOVE, "p_min_mw": None})
    axis = [{"period": p, "snapshot": s} for p in (2030, 2040) for s in SNAPS]
    m["snapshots"] = axis
    m["loads-p_set"] = [{**r, "L": 100.0} for r in axis]
    # 2040 is cheaper: without the per-period rule energy would wait for it
    m["generators-marginal_cost"] = [{**r, "G": p} for r, p in zip(axis, [50, 60, 90, 40, 1, 2, 3, 4])]
    periods = [{"period": p, "objectiveWeight": 1.0, "yearsWeight": 1.0} for p in (2030, 2040)]
    n = _solve(m, periods=True, pathwayConfig={"enabled": True, "snapshotMappingMode": "explicit_period_column", "periods": periods})
    drawn = n.links_t.p0["drlink_L"].groupby(level=0).sum()
    np.testing.assert_allclose(drawn, [400, 400], rtol=1e-9)


# ── a row that cannot be used stops the run ─────────────────────────────────────────

def _series(sheet: str, name: str, values: list[Any]) -> dict[str, Any]:
    return {sheet: [{"snapshot": s, name: v} for s, v in zip(SNAPS, values)]}


@pytest.mark.parametrize(("rows", "sheets", "reason"), [
    ([{**CUT, "kind": "stop"}], {}, "kind 'stop' is not one of"),
    ([{**CUT, "name": ""}], {}, "row 1 has no name"),
    ([CUT, CUT], {}, "used twice"),
    ([{**CUT, "p_max_mw": "a lot"}], {}, "p_max_mw is not a number"),
    ([{**CUT, "pmax": 3}], {}, "unknown column.*pmax"),
    ([{**CUT, "p_max_mw": None}], {}, "upper power limit p_max_mw is needed"),
    ([{**CUT, "p_min_mw": 31}], {}, "lower limit .31 MW. is above"),
    ([{**CUT, "cost": None}], {}, "cost is needed"),
    ([{**CUT, "cost": -1}], {}, "cost is below 0"),
    ([{**CUT, "bus": "b"}], {}, "clear the column bus"),
    ([{**CUT, "load": "gone"}], {}, "load 'gone' is not in the model"),
    ([{**CUT, "p_min_mw": 20}], {}, "reduces 80 MWh, more than energy_mwh"),
    ([{**CUT, "p_min_mw": 1, "p_max_mw": 200, "energy_mwh": None, "load": "L"}, {**CUT, "name": "c2", "p_min_mw": 100, "p_max_mw": 200, "energy_mwh": None}], {}, "asks to reduce 101 MW"),
    ([{**JOB, "energy_mwh": None}], {}, "energy_mwh above 0 is needed"),
    ([{**JOB, "energy_mwh": 61}], {}, "can draw 60 MWh by the deadline, but it needs 61"),
    ([{**JOB, "energy_mwh": 14}], {}, "lower limit draws 15 MWh"),
    ([{**JOB, "start": SNAPS[3], "end": SNAPS[1]}], {}, "ends .* before it starts"),
    ([{**JOB, "end": "2030-01-02T00:00:00"}], {}, "outside the run"),
    ([{**JOB, "end": "tomorrow"}], {}, "not a date and time"),
    ([{**JOB, "ramp_mw_per_h": 0}], {}, "ramp_mw_per_h is 0"),
    ([{**JOB, "per": "fortnight"}], {}, "per 'fortnight' is not day, week, month, year or a number of hours"),
    ([{**CUT, "energy_mwh": None, "per": "day"}], {}, "per day needs energy_mwh"),
    ([MOVE, {**MOVE, "name": "again"}], {}, "already moves by 'move'"),
    ([{**MOVE, "p_max_mw": 95}], {}, "draw 380 MWh, but it needs 400 MWh"),
    ([{**MOVE, "p_min_mw": 110}], {}, "draw 440 MWh, but it uses only 400 MWh"),
    ([{**MOVE, "p_min_mw": 0}], _series(flex.SHEET_MAX, "move", [150, 150, 80, 150]), "needs 100 MW, but the upper limit .80 MW."),
    ([CUT], _series(flex.SHEET_MAX, "cutt", [1, 1, 1, 1]), "cutt name no resource"),
    ([CUT], _series(flex.SHEET_MAX, "cut", [1, "x", 1, 1]), "is not a number"),
    ([{**CUT, "p_max_mw": None}], _series(flex.SHEET_MAX, "cut", [1, None, 1, 1]), "no upper power limit at 2030-01-01 01:00"),
    ([], _series(flex.SHEET_MIN, "cut", [1, 1, 1, 1]), "cut name no resource"),
])
def test_an_unusable_row_stops_the_run_with_the_reason(rows: list[dict[str, Any]], sheets: dict[str, Any], reason: str) -> None:
    with pytest.raises(HTTPException, match=reason) as stopped:
        build_network(_model(*rows, **sheets), {}, OPTIONS)
    assert stopped.value.status_code == 400


def test_a_reduction_outside_the_run_is_noted() -> None:
    later = {**CUT, "energy_mwh": None, "start": "2031-01-01"}
    n, notes = build_network(_model(later), {}, OPTIONS)
    assert any("cut: nothing to do in this run" in x for x in notes) and "dr_L" not in n.buses.index


@pytest.mark.parametrize(("row", "active", "refused"), [
    (CUT, {"rolling": SimpleNamespace(enabled=True)}, None),
    (MOVE, {"options": {"chainRun": {}, "chainStage": {"kind": "invest"}}}, None),
    ({**JOB, "per": "day"}, {"pathway": SimpleNamespace(enabled=True)}, None),
    (MOVE, {"pathway": SimpleNamespace(enabled=True)}, None),
    (JOB, {"pathway": SimpleNamespace(enabled=True)}, "multi-investment-period"),
    (JOB, {"sampling": SimpleNamespace(enabled=True)}, "sampled"),
    (CUT, {"stochastic": SimpleNamespace(enabled=True)}, "stochastic"),
    (CUT, {"pf_enabled": True}, "power-flow"),
    (CUT, {"options": {"marketSimConfig": {"enabled": True}}}, "market simulation"),
])
def test_run_types_that_cannot_honour_a_resource_refuse_it(row: dict[str, Any], active: dict[str, Any], refused: str | None) -> None:
    ctx = hooks.mh.RunContext(model=_model(row), **active)
    if refused is None:
        hooks._flex_guard(ctx)
        return
    with pytest.raises(HTTPException, match=refused):
        hooks._flex_guard(ctx)


def test_the_model_check_names_an_unusable_resource() -> None:
    found: list[dict[str, Any]] = []
    checks._check_flex_demand(_model({**CUT, "load": "gone"}), found)
    assert [f["code"] for f in found] == ["flex_demand_unusable"] and "'gone' is not in the model" in found[0]["message"]
    checks._check_flex_demand(_model(CUT, JOB), good := [])
    assert good == []


# ── API on a stored project ─────────────────────────────────────────────────────────

@pytest.fixture
def session(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> str:
    from backend.app.core.session import session_store

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model_store.save_model("flex-test", _model())
    return "flex-test"


def test_set_preview_and_remove_a_resource(session: str) -> None:
    assert is_series_sheet_name(flex.SHEET_MIN) and is_series_sheet_name(flex.SHEET_MAX)
    body = routes_flex.FlexDemandSet(sessionId=session, resource=CUT, pMaxSeries=[5, 6, 7, None])
    assert routes_flex.flex_demand_set(body)["resources"][0]["hourlyMax"] is True
    routes_flex.flex_demand_set(routes_flex.FlexDemandSet(sessionId=session, resource={**CUT, "cost": 60}))  # hourly limits stay
    listed = routes_flex.flex_demand_list(session)
    assert [(r["name"], r["cost"], r["hourlyMax"], r["hourlyMin"]) for r in listed["resources"]] == [("cut", 60, True, False)]
    assert listed["problem"] is None and listed["loads"] == ["L"] and listed["buses"] == ["b"]

    n = _solve(model_store.load_full_model(session))  # the run reads what the API stored
    np.testing.assert_allclose(n.generators_t.p["load_shedding_elastic_cut"], [0, 0, 7, 0], atol=1e-6)

    shown = routes_flex.flex_demand_preview(routes_flex.FlexDemandPreview(sessionId=session))
    assert [r["name"] for r in shown["components"]["generators"]] == ["load_shedding_elastic_cut"]
    assert shown["components"]["generators"][0]["e_sum_max"] == 40

    site = {"name": "hall", "kind": "site", "load": "L", "bus": "b", "p_max_mw": 250, "factor": 1.25, "cost": 2}
    assert routes_flex.flex_demand_set(routes_flex.FlexDemandSet(sessionId=session, resource=site))["resources"][1]["factor"] == 1.25
    link = routes_flex.flex_demand_preview(routes_flex.FlexDemandPreview(sessionId=session))["components"]["links"][0]
    assert {k: link[k] for k in ("name", "bus0", "bus1", "efficiency", "marginal_cost")} == {
        "name": "flexsite_hall", "bus0": "b", "bus1": "flexnode_L", "efficiency": 0.8, "marginal_cost": 2.0}
    routes_flex.flex_demand_remove(routes_flex.FlexDemandRemove(sessionId=session, name="hall"))

    with pytest.raises(HTTPException, match="3 hourly values for 4 snapshots"):
        routes_flex.flex_demand_set(routes_flex.FlexDemandSet(sessionId=session, resource=CUT, pMinSeries=[1, 1, 1]))
    with pytest.raises(HTTPException, match="No flexible demand resource is called 'x'"):
        routes_flex.flex_demand_remove(routes_flex.FlexDemandRemove(sessionId=session, name="x"))
    assert routes_flex.flex_demand_remove(routes_flex.FlexDemandRemove(sessionId=session, name="cut"))["resources"] == []
    assert not model_store.load_full_model(session).get(flex.SHEET_MAX)


def test_a_refused_edit_leaves_the_project_as_it_was(session: str) -> None:
    before = model_store.load_full_model(session)
    with pytest.raises(HTTPException, match="not in the model"):
        routes_flex.flex_demand_set(routes_flex.FlexDemandSet(sessionId=session, resource={**CUT, "load": "gone"}))
    assert model_store.load_full_model(session) == before
