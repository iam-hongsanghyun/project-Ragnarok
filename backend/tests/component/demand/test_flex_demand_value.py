"""The value of flexible demand for a buyer and for the system, solved by hand.

Prices are 10, 60, 90 and 40 per MWh in the four hours; the load is 100 MW.
"""
from __future__ import annotations

from typing import Any

import pytest

from backend.component.demand.flexible import flex, flex_alone
from backend.component.demand.flexible import flexibility as study
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa
from backend.tests.component.demand.test_flex_demand import (
    CUT,
    JOB,
    LOAD_COST,
    MOVE,
    OPTIONS,
    PRICES,
    SNAPS,
    _model,
)

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def _run(model: dict[str, Any], **options: Any) -> dict[str, Any]:
    options = {**OPTIONS, **options}
    return {"model": model, "scenario": SCENARIO, "options": options, "result": run_pypsa(model, SCENARIO, options)}


def _case(out: dict[str, Any], price: str = "lmp", form: str = "spot") -> dict[str, Any]:
    return next(c for c in out["cases"] if (c["price"], c["form"]) == (price, form))


def _reference(*resources: dict[str, Any], **sheets: Any) -> flex_alone.Schedule:
    model = _model(*resources, **sheets)
    n, _ = build_network({k: v for k, v in model.items() if not k.startswith("RAGNAROK_Flex")}, SCENARIO, OPTIONS)
    return flex_alone.reference(n, flex.read(model))


def _two_nodes(*resources: dict[str, Any]) -> dict[str, Any]:
    """b costs 10, 60, 90, 40; c costs 50 in every hour. No line. A load of 300 MW at c."""
    m = _model(*resources, buses=[{"name": "b"}, {"name": "c"}], loads=[{"name": "L", "bus": "b"}, {"name": "M", "bus": "c", "p_set": 300.0}])
    m["generators"].append({"name": "H", "bus": "c", "carrier": "gas", "p_nom": 1000.0, "marginal_cost": 50.0})
    return m


SITES = [{"name": "at_b", "kind": "site", "load": "L", "bus": "b", "p_max_mw": 100}, {"name": "at_c", "kind": "site", "load": "L", "bus": "c", "p_max_mw": 60}]


# ── the reference ───────────────────────────────────────────────────────────────

def test_the_reference_moves_and_reduces_nothing_and_works_as_soon_as_it_can() -> None:
    s = _reference(MOVE, CUT, JOB)
    assert s.draw["L"]["b"] == pytest.approx([100] * 4)
    assert s.draw["job"]["b"] == pytest.approx([0, 20, 20, 10])  # window from hour 1, 20 MW at most, 5 at least
    assert (s.given_up_mwh, s.moved_mwh, s.own_cost) == (0, 0, 0)


def test_the_reference_keeps_the_limits() -> None:
    """A reduction that always happens, an upper limit below the load in hour 2, and a site at another bus listed first."""
    always = {**CUT, "p_min_mw": 5}
    s = _reference(always, {**MOVE, "p_max_mw": 110}, **{flex.SHEET_MAX: [{"snapshot": SNAPS[2], "move": 92.0}]})
    assert s.draw["L"]["b"].sum() == pytest.approx(380) and s.draw["L"]["b"][2] == pytest.approx(92) and s.given_up_mwh == pytest.approx(20)
    assert s.moved_mwh == pytest.approx(3)
    model = _two_nodes(SITES[1], SITES[0])
    n, _ = build_network({k: v for k, v in model.items() if k != flex.SHEET}, SCENARIO, OPTIONS)
    assert flex_alone.reference(n, flex.read(model)).draw["L"]["b"] == pytest.approx([100] * 4)


# ── the buyer ───────────────────────────────────────────────────────────────────

def test_the_value_of_each_kind_by_hand() -> None:
    """The work costs 3,400 done at once and 2,900 at its best; the reduction saves 90 - 50 on 30 MWh and 60 - 50 on 10."""
    work = study.value_of_flexibility(_run(_model(JOB)))
    c = _case(work)
    assert c["without"]["totalCost"] == pytest.approx(20 * 60 + 20 * 90 + 10 * 40)
    assert c["with"]["totalCost"] == pytest.approx(20 * 60 + 10 * 90 + 20 * 40) and c["value"] == pytest.approx(500)
    assert work["buys"] == ["job"]
    cut = _case(study.value_of_flexibility(_run(_model(CUT))))
    assert cut["value"] == pytest.approx(30 * 40 + 10 * 10) and cut["with"]["flexibilityCost"] == pytest.approx(2000) and cut["with"]["notServedMWh"] == pytest.approx(40)
    assert cut["without"]["totalCost"] == pytest.approx(LOAD_COST)


@pytest.mark.parametrize("still", [
    [], [{**JOB, "p_min_mw": 20, "energy_mwh": 60}], [{**CUT, "p_min_mw": 10, "p_max_mw": 10}], [{**MOVE, "p_min_mw": 100, "p_max_mw": 100}],
    [{**CUT, "p_max_mw": 0}],
])
def test_no_flexibility_has_a_value_of_zero_in_every_case(still: list[dict[str, Any]]) -> None:
    contract = study.Contract(strike=45, mw=60, excess_share=0.5, unmatched_price=8)
    out = study.value_of_flexibility(_run(_model(*still)), loads=["L", *(r["name"] for r in still if r["kind"] == "serve")], contract=contract)
    assert len(out["cases"]) == 6
    for c in out["cases"]:
        assert c["value"] == 0 and c["without"]["totalCost"] == pytest.approx(c["with"]["totalCost"], abs=1e-4)
    assert out["cases"][0]["valueAtLmp"] == 0


def test_moving_in_space_pays_only_with_local_prices() -> None:
    """Single price: (100 P + 300 * 50) / 400. With LMP, 60 MW go from b to c in hours 1 and 2: 60 * 10 + 60 * 40."""
    out = study.value_of_flexibility(_run(_two_nodes(*SITES), flexDemandFixed=True))
    one, local = _case(out, "single"), _case(out)
    assert [r["singlePrice"] for r in out["series"]] == pytest.approx([(p + 150) / 4 for p in PRICES])
    assert one["value"] == one["valueAtLmp"] == 0
    assert local["value"] == pytest.approx(60 * 10 + 60 * 40)
    assert one["without"]["totalCost"] == pytest.approx(100 * sum((p + 150) / 4 for p in PRICES))
    assert "used the flexibility" not in " ".join(out["notes"])


def test_a_schedule_for_one_price_can_cost_more_where_it_draws() -> None:
    """Bus c costs 200, 50, 10, 50, so the single price is 152.5, 52.5, 30, 47.5 and calls for less in hours 0 (10 MW) and 1 (5) and more in hour 2 (15).
    At bus b, where the load is, those hours cost 10, 60 and 90."""
    model = _two_nodes(MOVE)
    model["generators-marginal_cost"] = [{**r, "H": v} for r, v in zip(model["generators-marginal_cost"], [200, 50, 10, 50])]
    one = _case(study.value_of_flexibility(_run(model, flexDemandFixed=True)), "single")
    assert one["value"] == pytest.approx(10 * 152.5 + 5 * 52.5 - 15 * 30)
    assert one["valueAtLmp"] == pytest.approx(10 * 10 + 5 * 60 - 15 * 90)


def test_a_contract_that_pays_the_full_price_for_excess_changes_no_schedule() -> None:
    bundle = _run(_model(JOB))
    flat = study.value_of_flexibility(bundle, contract=study.Contract(strike=45, mw=15, excess_share=1))
    spot, ppa = _case(flat), _case(flat, form="ppa")
    assert ppa["value"] == pytest.approx(spot["value"])
    assert ppa["without"]["contractCost"] == pytest.approx(15 * sum(45 - p for p in PRICES))
    assert ppa["without"]["matchedByHour"] == pytest.approx((15 + 15 + 10) / 50) and ppa["without"]["matchedOverRun"] == 1


def test_excess_without_pay_and_unmatched_energy_pull_the_work_to_the_plant() -> None:
    """The plant makes 20 MW in hours 1 and 2 only. A covered MWh there is free of the price of the hour (0 for excess), so the work fills both hours;
    the last 10 MWh go to hour 3 (40), not covered."""
    model = _model({**JOB, "p_min_mw": 0})
    model["generators"].append({"name": "sun", "bus": "b", "carrier": "gas", "p_nom": 0.0})
    model["generators-p_max_pu"] = [{"snapshot": s, "sun": v} for s, v in zip(SNAPS, [0, 0, 1, 0])]
    contract = study.Contract(strike=30, mw=20, generator="sun", excess_share=0.0, unmatched_price=5)
    out = study.value_of_flexibility(_run(model), contract=contract)
    spot, ppa, matched = _case(out), _case(out, form="ppa"), _case(out, form="matched")
    draws = {k: [r[f"lmp:{k}"] for r in out["series"]] for k in ("spot", "ppa", "matched")}
    assert draws["spot"] == pytest.approx([0, 20, 10, 20]) and draws["ppa"] == pytest.approx([0, 10, 20, 20]) and draws["matched"] == pytest.approx([0, 10, 20, 20])
    assert ppa["with"]["totalCost"] == pytest.approx(10 * 60 + 20 * 40 + 20 * 30)  # hour 2 is covered: it costs the contract only
    assert matched["with"]["totalCost"] == pytest.approx(ppa["with"]["totalCost"] + 5 * 30) and matched["with"]["matchedByHour"] == pytest.approx(0.4)
    assert ppa["without"]["totalCost"] == pytest.approx(20 * 60 + 10 * 40 + 600) and spot["value"] > ppa["value"] == pytest.approx(200)


def test_calls_are_kept_and_what_cannot_be_priced_is_refused() -> None:
    calls = {**CUT, "p_min_mw": 10, "max_calls": 1, "max_call_h": 1}
    bundle = _run(_model(calls), flexDemandFixed=True)
    c = _case(study.value_of_flexibility(bundle))
    assert c["value"] == pytest.approx(30 * 40) and c["with"]["notServedMWh"] == pytest.approx(30)
    with pytest.raises(ValueError, match="no prices"):
        study.value_of_flexibility(_run(_model(calls)))
    for bad, why in (({"loads": ["X"]}, "'X'"), ({"contract": study.Contract(strike=1, mw=1, excess_share=1, generator="X")}, "'X'"), ({"contract": study.Contract(strike=1, mw=1, excess_share=2)}, "0 to 1"),
                     ({"contract": study.Contract(mw=1, excess_share=1)}, "strike .* is required"), ({"contract": study.Contract(strike=1, mw=1)}, "excessShare .* is required"),
                     ({"contract": study.Contract(strike=1)}, "mw .* is required")):
        with pytest.raises(ValueError, match=why):
            study.value_of_flexibility(bundle, **bad)
    with pytest.raises(ValueError, match="no flexible demand"):
        study.value_of_flexibility(_run(_model()))


# ── the system ──────────────────────────────────────────────────────────────────

def test_a_run_without_flexibility_serves_the_reference_and_the_difference_is_the_value() -> None:
    model = _model(JOB, CUT, MOVE)
    still, used = _run(model, flexDemandFixed=True), _run(model)
    loads = still["result"]["outputs"]["series"]["loads-p"]
    assert [r["flexfixed_job"] for r in loads] == pytest.approx([0, 20, 20, 10]) and [r["L"] for r in loads] == pytest.approx([100] * 4)
    assert still["result"]["flexDemand"] is None and any("stands still" in n for n in still["result"]["narrative"])
    out = study.system_value(still, used)
    assert out["without"]["totalCost"] == pytest.approx(LOAD_COST + 3400) and out["value"] > 0
    # Prices do not move here, so the buyer of everything saves what the system does.
    assert _case(study.value_of_flexibility(still))["value"] == pytest.approx(out["value"], abs=0.1)
    assert study.system_value(used, still) == out
    with pytest.raises(ValueError, match="flexDemandFixed"):
        study.system_value(used, used)


def test_a_run_without_flexibility_in_windows_with_sites_and_old_settings() -> None:
    model = _two_nodes(*SITES, JOB)
    whole, cut = _run(model, flexDemandFixed=True), _run(model, flexDemandFixed=True, rollingConfig={"enabled": True, "horizonHours": 2, "overlapHours": 0})
    assert whole["result"]["outputs"]["series"]["loads-p"] == cut["result"]["outputs"]["series"]["loads-p"]
    old = {"demandResponseConfig": {"enabled": True, "maxShiftHours": 2, "shiftFraction": 0.2}}
    plain = _run(_model(), flexDemandFixed=True, **old)
    assert sum(c["value"] for c in plain["result"]["costBreakdown"]) == pytest.approx(LOAD_COST)


def test_new_plans_during_st_keep_the_schedule_of_the_whole_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """160 MWh of work at 20 MW from hour 6 on: hours 6 to 13, in windows of 6 hours. A new MT that worked it out again would do all of it once more after its start."""
    from backend.tests.market.structure.test_chain_update_state import EVERY, _at, _chain
    from backend.tests.market.structure.test_chain_update_state import PRICES as BY_HOUR
    from backend.tests.market.structure.test_chain_update_state import _model as by_hour

    job = {**JOB, "p_min_mw": 0, "energy_mwh": 160, "start": _at(6), "end": _at(22)}
    st, mts = _chain(monkeypatch, by_hour(job, {**MOVE, "energy_mwh": 100}, prices=BY_HOUR[:24]), step=3, window=6, options={"flexDemandFixed": True}, **EVERY)
    want = [20.0 * (6 <= h < 14) for h in range(24)]
    assert [r["flexfixed_job"] for r in st["outputs"]["series"]["loads-p"]] == pytest.approx(want)
    assert [first for first, _ in mts][:2] == [6, 12]
    for first, mt in mts:
        rows = mt["outputs"]["series"]["loads-p"]
        assert sum(r["flexfixed_job"] for r in rows) * (24 - first) / len(rows) == pytest.approx(sum(want[first:]))


def test_a_run_without_flexibility_over_investment_periods() -> None:
    from backend.tests.component.demand.test_flex_demand_time import SCENARIO as TIMED

    periods = {"enabled": True, "planningMode": "pathway", "snapshotMappingMode": "repeat_dispatch_window",
               "periods": [{"period": y, "objectiveWeight": w, "yearsWeight": 1.0} for y, w in ((2030, 1.0), (2040, 0.5))]}
    out = run_pypsa(_model({**JOB, "start": "", "end": "", "p_min_mw": 0, "per": "4h"}, {**CUT, "energy_mwh": None}), TIMED, {**OPTIONS, "flexDemandFixed": True, "pathwayConfig": periods})
    assert [r["flexfixed_job"] for r in out["outputs"]["series"]["loads-p"]] == pytest.approx([20, 20, 10, 0] * 2)


# ── API and MCP ─────────────────────────────────────────────────────────────────

def test_the_route_and_the_tool_give_the_same_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.mcp.tools.demand import flexibility_value as tools
    from backend.results.results.analytics.stored_run import stored_run

    model = _model(JOB)
    runs = {"still": _run(model, flexDemandFixed=True), "used": _run(model)}
    monkeypatch.setattr(stored_run, "_bundle", runs.__getitem__)
    client = TestClient(app)

    class Client:
        async def flexibility_value(self, req: dict[str, Any]) -> Any:
            return client.post("/api/procurement/flexibility", json=req).json()

    monkeypatch.setattr(tools, "get_client", Client)
    out = asyncio.run(tools.value_flexible_demand("still", compare_run="used", ppa={"strike": 50, "mw": 5, "excessShare": 1}, unmatched_price=3))
    assert out["system"]["value"] == pytest.approx(500) and _case(out)["value"] == pytest.approx(500) and "series" not in out
    assert {c["form"] for c in out["cases"]} == {"spot", "ppa", "matched"}
    assert "no field size" in asyncio.run(tools.value_flexible_demand("still", ppa={"size": 5}))["error"]
    bad = client.post("/api/procurement/flexibility", json={"run": "used", "compareRun": "used"})
    assert bad.status_code == 422 and "Both have it off" in bad.json()["detail"]
