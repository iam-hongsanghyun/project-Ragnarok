"""Plans that MT makes again while ST runs.

The hand-solved system: eight days, load 100 MW. C at 10/MWh (100 MW) may give 9,600 MWh, half of the load; D at 30/MWh (100 MW) gives the rest; diesel
at 200/MWh is the last resort. The plan of C is a straight line, 1,200 MWh a day, and D is out on day 5.

* The plan stays: C gives 1,200 MWh on day 5 and diesel the other 1,200. 9,600*10 + 8,400*30 + 1,200*200 = 588,000.
* The plan is made again before day 5: C gives all 2,400 MWh of that day, D what C lacks later. 9,600*10 + 9,600*30 = 384,000, as in one solve of
  all eight days.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.market.policy.limits import period_budgets
from backend.market.structure.stages.chain import mt_update, report
from backend.run.queue.progress import solve_progress
from backend.results.results.history import run_store
from backend.app.outages import samples as outages
from backend.market.structure.stages.chain import paths, settings
from backend.app.outages.maintenance_schedule import Outage
from backend.run.engine.results import run_pypsa
from backend.tests.app.test_chain_outages import ON, _system
from backend.tests.market.structure.test_chain_paths import SCENARIO, _model, _run, _storage_plan
from backend.tests.market.structure.test_chain_report import _solve_again
from backend.tests.market.structure.test_chain_run import _work, store  # noqa: F401 - fixture

HOURS = pd.date_range("2030-01-01", periods=192, freq="h")
LAST = HOURS[-1] + pd.Timedelta(hours=1)
KEEP, AGAIN = 588_000, 384_000


def _days(*days: int) -> list[dict[str, Any]]:
    """D is out on these days, counted from 1."""
    return [
        {"sample": 1, "component": "generators", "name": "D", "start": str(HOURS[24 * (d - 1)]), "end": str(HOURS[24 * (d - 1)] + pd.Timedelta(days=1)), "share_out": 1.0}
        for d in days
    ]


def _eight_days(*out: int, method: str = "hard", limit: dict[str, Any] | None = None) -> dict[str, Any]:
    def gen(name: str, carrier: str, cost: float, p_nom: float = 100.0, **more: Any) -> dict[str, Any]:
        return {"name": name, "bus": "b", "carrier": carrier, "p_nom": p_nom, "marginal_cost": cost, "forced_outage_rate": 0.0, **more}

    model: dict[str, Any] = {
        "buses": [{"name": "b"}], "carriers": [{"name": "coal"}, {"name": "gas"}, {"name": "oil"}], "snapshots": [{"snapshot": str(t)} for t in HOURS],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [gen("C", "coal", 10.0, **({"e_sum_max": 9_600.0} if limit is None else {})),
                       gen("D", "gas", 30.0, forced_outage_rate=0.01, mean_time_to_repair=10.0), gen("diesel", "oil", 200.0, 1000.0)],
        outages.SHEET: _days(*out),
        paths.SHEET: [{"kind": "yearly_limits", "name": "C-e_sum_max" if limit is None else limit["name"], "time": str(t), "value": v, "price": 20.0, "method": method}
                      for t, v in ((HOURS[0], 0.0), (LAST, 9_600.0))],
    }
    if limit is not None:
        model[period_budgets.SHEET] = [limit]
    return model


def _solve(model: dict[str, Any], overlap: int = 0, **chain: Any) -> dict[str, Any]:
    return run_pypsa(model, dict(SCENARIO), {
        "snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": False, outages.OPTION_KEY: 1,
        "rollingConfig": {"enabled": True, "horizonHours": 24 + overlap, "overlapHours": overlap}, "chainSettings": {"stepHours": 3, **chain},
    })


def _power(res: dict[str, Any], gen: str) -> np.ndarray:
    return np.array([float(r[gen]) for r in res["outputs"]["series"]["generators-p"]])


def _cost(res: dict[str, Any]) -> float:
    return float(sum(_power(res, g).sum() * c for g, c in (("C", 10.0), ("D", 30.0), ("diesel", 200.0))))


# ── the hand-solved system ───────────────────────────────────────────────────


@pytest.mark.parametrize("chain,cost", [
    ({}, KEEP), ({"mtUpdate": "off", "mtUpdateWindows": 1}, KEEP),
    ({"mtUpdate": "deviation"}, AGAIN), ({"mtUpdate": "both", "mtUpdateWindows": 100}, AGAIN), ({"mtUpdate": "every", "mtUpdateWindows": 4}, AGAIN),
    ({"mtUpdate": "deviation", "mtUpdateOutPct": 100}, KEEP),  # 99 MW more out than planned, 99 % of peak load
    ({"mtUpdate": "every", "mtUpdateWindows": 8}, KEEP),
])
def test_an_outage_the_plan_did_not_expect(chain: dict[str, Any], cost: float) -> None:
    res = _solve(_eight_days(5), **chain)
    assert _cost(res) == pytest.approx(cost, rel=1e-6)
    assert _power(res, "C").sum() == pytest.approx(9_600, rel=1e-6)  # the limit holds, and nothing of it is lost


def test_off_gives_the_same_result_and_says_nothing() -> None:
    plain, off = _solve(_eight_days(5, 7)), _solve(_eight_days(5, 7), mtUpdate="off")
    for gen in ("C", "D", "diesel"):
        np.testing.assert_allclose(_power(plain, gen), _power(off, gen), rtol=0, atol=0)
    assert plain[mt_update.UPDATES_KEY] is None and off[mt_update.UPDATES_KEY] is None and not any("MT plans" in n for n in plain["narrative"])


def test_the_run_says_when_and_why() -> None:
    res = _solve(_eight_days(5), mtUpdate="deviation")
    first = res[mt_update.UPDATES_KEY][0]
    assert (first["window"], first["time"], first["plans"], first["problem"]) == (5, "2030-01-05 00:00:00", ["C-e_sum_max"], None)
    assert first["reason"] == "99 MW more out in this window than the plan assumed" and first["seconds"] > 0
    assert any(n.startswith("MT plans made again") and "before window 5 (2030-01-05 00:00:00" in n for n in res["narrative"])
    every = _solve(_eight_days(), mtUpdate="every", mtUpdateWindows=3)[mt_update.UPDATES_KEY]
    assert [u["window"] for u in every] == [4, 7]


def test_the_report_compares_the_past_with_the_plan_it_followed() -> None:
    """Up to day 5 ST followed the straight line exactly; the new plan starts where ST was."""
    (seen,) = _solve(_eight_days(5), mtUpdate="every", mtUpdateWindows=4)[paths.FOLLOW_KEY]
    assert seen["plannedEnd"] == pytest.approx(9_600) and seen["end"] == pytest.approx(9_600)
    kept = _solve(_eight_days(5))[paths.FOLLOW_KEY][0]
    assert seen["above"] <= 1_200 + 1e-3 and kept["above"] <= 1_200 + 1e-3


@pytest.mark.parametrize("limit,sense", [
    ({"name": "cap", "measure": "energy", "generator": "C", "sense": "<=", "value": 9_600}, "<="),
    ({"name": "exact", "measure": "energy", "generator": "C", "sense": "==", "value": 9_600}, "=="),
])
def test_a_limit_of_the_budget_sheet_is_carried_as_what_is_left(limit: dict[str, Any], sense: str) -> None:
    res = _solve(_eight_days(5, limit=limit), mtUpdate="every", mtUpdateWindows=4)
    assert res[mt_update.UPDATES_KEY][0]["plans"] == [limit["name"]]
    assert (_cost(res), _power(res, "C").sum()) == pytest.approx((AGAIN, 9_600), rel=1e-6)


def test_a_floor_already_met_asks_for_nothing_more() -> None:
    """Diesel must give 1,200 MWh. The plan has them on the first four days; the new plan then needs none."""
    model = _eight_days(limit={"name": "floor", "measure": "energy", "generator": "diesel", "sense": ">=", "value": 1_200})
    model[paths.SHEET] = [{"kind": "yearly_limits", "name": "floor", "time": str(t), "value": v, "price": 170.0, "method": "hard"}
                          for t, v in ((HOURS[0], 0.0), (HOURS[96], 1_200.0), (LAST, 1_200.0))]
    res = _solve(model, mtUpdate="every", mtUpdateWindows=4)
    assert res[mt_update.UPDATES_KEY][0]["problem"] is None
    assert _power(res, "diesel")[96:].sum() == pytest.approx(0, abs=1e-6) and _power(res, "diesel").sum() == pytest.approx(1_200)


def test_a_storage_plan_starts_at_the_level_st_has() -> None:
    """Model B of test_chain_paths with a wrong plan that keeps half of the reservoir to the end: 10,000 MWh for a need of 10,000 MWh in window 2."""
    plan = _storage_plan(None, method="hard")
    plan[-1]["value"] = 5_000.0
    kept = _run(_model(reservoir=True, plan=plan), hours=50)
    again = _run(_model(reservoir=True, plan=plan), hours=50, chainSettings={"mtUpdate": "every", "mtUpdateWindows": 1, "stepHours": 2})
    cost = {name: sum(float(r["D"]) * 30 + float(r["diesel"]) * 200 for r in res["outputs"]["series"]["generators-p"]) for name, res in (("kept", kept), ("again", again))}
    assert cost["kept"] == pytest.approx(600_000 + 5_000 * 200, rel=1e-6)
    # Plans have one point a day: the line from midnight to midnight around hour 100 lets some water go before it is needed, for D at 30.
    assert 600_000 <= cost["again"] < 800_000
    assert [u["plans"] for u in again[mt_update.UPDATES_KEY]] == [["R"]] * 3


def test_a_failed_update_keeps_the_plan_and_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(data: dict[str, Any]) -> dict[str, Any]:
        raise HTTPException(status_code=400, detail="no solution")

    monkeypatch.setattr(mt_update.stages, "prepare", fail)
    res = _solve(_eight_days(5), mtUpdate="every", mtUpdateWindows=4)
    assert _cost(res) == pytest.approx(KEEP, rel=1e-6)
    assert [(u["window"], u["plans"], u["problem"]) for u in res[mt_update.UPDATES_KEY]] == [(5, [], "no solution")]
    assert any("the plan before it stayed: window 5: no solution" in n for n in res["narrative"])


# ── what the new MT may know ─────────────────────────────────────────────────


def _seen_by_mt(monkeypatch: pytest.MonkeyPatch, model: dict[str, Any], overlap: int = 0) -> dict[str, Any]:
    """The first update's MT request."""
    asked: list[dict[str, Any]] = []
    real = mt_update.stages.prepare
    monkeypatch.setattr(mt_update.stages, "prepare", lambda data: asked.append(data) or real(data))
    _solve(model, overlap, mtUpdate="every", mtUpdateWindows=4)
    monkeypatch.undo()
    return asked[0]


def test_an_outage_after_the_window_is_not_given_away(monkeypatch: pytest.MonkeyPatch) -> None:
    none, later = (_seen_by_mt(monkeypatch, _eight_days(*days)) for days in ((), (7, 8)))
    assert none["model"][outages.SHEET] == later["model"][outages.SHEET] and none["options"]["chainStage"] == later["options"]["chainStage"]
    ahead = _seen_by_mt(monkeypatch, _eight_days(6), overlap=24)["model"][outages.SHEET]  # the window of day 5 looks at day 6
    first = ahead[0]
    assert (first["name"], pd.Timestamp(first["start"]), pd.Timestamp(first["end"]), first["share_out"]) == ("D", HOURS[120], HOURS[144], 1.0)
    # After it the unit is still out with a chance that falls towards its rate; three-hour means of 0.01 + 0.99 * (1 - 0.1/0.99)^k.
    keep = 1 - 0.1 / 0.99
    chance = 0.01 + 0.99 * keep ** np.arange(1, 49)
    np.testing.assert_allclose([r["share_out"] for r in ahead[1:3]], [chance[:3].mean(), chance[3:6].mean()], rtol=1e-9)
    assert ahead[-1]["share_out"] == pytest.approx(chance[45:].mean(), rel=1e-9) and pd.Timestamp(ahead[-1]["end"]) == LAST


def test_the_chance_of_being_out_follows_the_chain_of_states() -> None:
    """Two states: E[o_t] = f + (o_0 - f) (1 - p_rep - p_fail)^t. Three states: tends to f + q (1 - a), as the powers of the matrix do."""
    two = outages.Unit("generators", "A", 0.2, 10.0)
    three = outages.Unit("generators", "B", 0.1, 20.0, 2, 0.15, 0.4, 5.0)
    hours = np.ones(400)
    states = np.array([[0.0, 1.0, 0.0], [0.5, 0.0, 0.5]])
    seen = outages.expected_shares([two, three], states, hours)
    np.testing.assert_allclose(seen[0], 0.2 + 0.8 * (1 - 0.1 - 0.025) ** np.arange(1, 401), rtol=1e-9)
    rep_o, rep_q = 1 / 20, 1 / 5
    fail_o, fail_q = rep_o * 0.1 / 0.75, rep_q * 0.15 / 0.75
    step = np.array([[1 - fail_o - fail_q, fail_o, fail_q], [rep_o, 1 - rep_o, 0], [rep_q, 0, 1 - rep_q]])
    by_matrix = [states[1] @ np.linalg.matrix_power(step, t) @ [0, 1, 0.6] for t in (1, 2, 50)]
    np.testing.assert_allclose(seen[1, [0, 1, 49]], by_matrix, rtol=1e-9)
    assert seen[1, -1] == pytest.approx(three.mean_out, abs=1e-6)


def test_the_state_of_a_unit_is_read_from_its_events() -> None:
    unit = outages.Unit("generators", "B", 0.1, 20.0, 2, 0.15, 0.4, 5.0)  # two units of a half each; partly out = 0.6 of one
    full, partly = (Outage("generators", "B", HOURS[a], HOURS[b], share, "") for a, b, share in ((0, 10, 0.5), (5, 20, 0.3)))
    events = {("generators", "B"): [full, partly]}
    seen = [outages.states_at([unit], events, HOURS[t])[0].tolist() for t in (0, 7, 15, 20)]
    assert seen == [[0.5, 0.5, 0.0], [0.0, 0.5, 0.5], [0.5, 0.0, 0.5], [1.0, 0.0, 0.0]]


def test_a_custom_share_of_the_run_counts_only_the_rest() -> None:
    """A limit that is spread by hours, not tracked: MT over half of the run gets half of it."""
    from backend.market.policy.constraints.custom_constraints import META_RUN_HOURS, build_model_context
    from backend.run.engine.network import build_network

    n, _ = build_network(_eight_days(), SCENARIO, {"snapshotStart": 96, "snapshotCount": 96, "snapshotWeight": 1.0})
    n.optimize.create_model()
    assert build_model_context(n, {}).window_fraction == 1.0
    n.meta[META_RUN_HOURS] = 192.0
    assert build_model_context(n, {}).window_fraction == 0.5


def test_a_renewed_plan_keeps_its_past() -> None:
    plan = paths.read_paths(_eight_days())[0]
    plan.renew(HOURS[96], [{"time": str(HOURS[96]), "value": 0.0, "price": 7.0}, {"time": str(LAST), "value": 100.0, "price": 7.0}], used=3_000.0)
    assert plan.value(HOURS[48]) == pytest.approx(2_400) and plan.value(HOURS[96]) == pytest.approx(4_800)
    assert plan.value(HOURS[97]) == pytest.approx(3_000 + 100 / 96, rel=1e-6) and plan.value(LAST) == 3_100
    assert (plan.price(HOURS[96]), plan.price(HOURS[97])) == pytest.approx((20.0, 7.0))


# ── the chain ────────────────────────────────────────────────────────────────


def test_run_chain_shows_the_updates_and_st_can_be_solved_again_without_them(store: Path) -> None:  # noqa: F811
    model = _system(e_sum_min=0)
    chain = {**ON, "outageSamples": 2, "mtUpdate": "every", "mtUpdateWindows": 1}
    signal, outcome = _work(store, model, chainSettings=chain)
    assert signal == "ok", outcome
    assert len(run_store.list_runs()) == 2  # MT and ST; an MT solve of an update is not kept
    seen = report.compare(outcome["runName"], settings.to_settings({}))
    assert "plans made again every 1 window(s)" in seen["about"]
    assert [s["planUpdates"] for s in seen["outages"]["samples"]] == [len(seen["updates"])] * 2
    off = report.compare(_solve_again(store, outcome["runName"], mtUpdate="off"), settings.to_settings({}))
    assert off["updates"] is None and "planUpdates" not in off["outages"]["samples"][0] and "made again" not in off["about"]
    stored = run_store.get_run(outcome["runName"])
    assert stored["options"]["chainSettings"]["mtUpdate"] == "every"


def test_progress_goes_on_after_a_run_of_its_own(tmp_path: Path) -> None:
    solve_progress.activate(tmp_path)
    try:
        solve_progress.part("ST")
        solve_progress.set_solve_count(8)
        assert solve_progress._active is not None
        solve_progress._active.solve_started()
        with solve_progress.aside("plans made again"):
            solve_progress.set_solve_count(3)  # of the run inside: not counted
            assert json.loads((tmp_path / "progress.json").read_text())["part"] == "ST, plans made again"
        state = json.loads((tmp_path / "progress.json").read_text())
        assert (state["part"], state["solveIndex"], state["solveCount"]) == ("ST", 1, 8)
    finally:
        solve_progress.activate(None)


@pytest.mark.parametrize("values", [{"mtUpdate": "sometimes"}, {"mtUpdateWindows": 0}, {"mtUpdateWindows": 1.5}, {"mtUpdatePct": -1}])
def test_settings_are_checked(values: dict[str, Any]) -> None:
    with pytest.raises(HTTPException, match="Chain setting mtUpdate"):
        settings.clean(values)
