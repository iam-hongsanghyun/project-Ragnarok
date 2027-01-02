"""Plans made again during ST (``mtUpdate``) start from what flexible demand and fuel contracts have done so far.

24 hours in four parts of 6, one window each. G serves everything at a price by hour, C gives half of its energy at no cost, so the run has a plan to follow. The new MT
solves of each run are solved again on their own and looked at: what the windows before did, plus what the new MT does, has to keep every limit.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.hook_registry import module_hooks
from backend.run.engine import plan_paths as paths
from backend.run.engine.results import run_pypsa
from backend.structure.stages.chain import mt_update, stages
from backend.tests.component.demand.test_flex_demand_time import SCENARIO, _days, _resource, _series
from backend.tests.market.market.test_fuel_contracts import DAY, costs, day, one
from backend.tests.market.policy.test_co2_only_baseline import SCENARIO as OWN_SCENARIO

#: Part 2 is the cheapest, part 4 the dearest; inside a part the price rises by the hour.
PRICES = [base + h for base in (40, 10, 60, 100) for h in range(6)]
JOB = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 150}
CUT = {"name": "cut", "kind": "reduce", "load": "L", "p_max_mw": 30, "cost": 50}
MOVE = {"name": "move", "kind": "shift", "load": "L", "p_max_mw": 120, "energy_mwh": 100}


def _model(*rows: dict[str, Any], prices: list[float] = PRICES, start: str = "2030-01-01") -> dict[str, Any]:
    m = _days(prices, *rows, hours=1, start=start)
    m["generators"].append({"name": "C", "bus": "b", "carrier": "gas", "p_nom": 10, "marginal_cost": 0, "e_sum_max": 5 * len(prices)})
    return m


def _at(t: int) -> str:
    return str(pd.Timestamp("2030-01-01") + pd.Timedelta(hours=t))


def _chain(monkeypatch: pytest.MonkeyPatch, m: dict[str, Any], *, step: int = 1, scenario: dict[str, Any] | None = None, window: int = 6, replay: bool = True,
           options: dict[str, Any] | None = None, **chain: Any) -> tuple[dict[str, Any], list[tuple[int, dict[str, Any]]]]:
    """``(ST, [(first snapshot, result) of each new MT])`` of MT and the ST that follows its plan."""
    scenario = scenario or SCENARIO
    options = {"snapshotStart": 0, "snapshotCount": len(m["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": False,
               "rollingConfig": {"enabled": True, "horizonHours": window, "overlapHours": 0}, "chainSettings": {"stepHours": step, **chain}, **(options or {})}
    mt = module_hooks.run_submit({"model": m, "scenario": dict(scenario), "options": {**options, "chainStage": {"kind": "dispatch"}}})
    plan = run_pypsa(mt["model"], mt["scenario"], mt["options"])["chainPlan"]["rows"]
    asked: list[tuple[int, dict[str, Any]]] = []
    real = stages.prepare
    monkeypatch.setattr(mt_update.stages, "prepare", lambda data: (asked.append((data["options"]["snapshotStart"], out := real(data))), out)[1])
    st = run_pypsa({**m, paths.SHEET: plan}, dict(scenario), options)
    monkeypatch.undo()
    for u in st[mt_update.UPDATES_KEY] or []:
        assert u["problem"] is None, u["problem"]
    return st, [(first, run_pypsa(data["model"], data["scenario"], data["options"]) if replay else {}) for first, data in asked]


EVERY = {"mtUpdate": "every", "mtUpdateWindows": 1}


def _total(result: dict[str, Any]) -> float:
    return sum(c["value"] for c in result["costBreakdown"])


# ── flexible demand ─────────────────────────────────────────────────────────────────

def test_without_surprises_the_new_plans_cost_what_the_old_ones_did(monkeypatch: pytest.MonkeyPatch) -> None:
    """From noon to noon: a plan has a point at midnight, which is where the two windows meet, so ST can follow it without loss."""
    m = _model({**JOB, "start": _at(14), "end": _at(30)}, start="2030-01-01T12:00")
    kept, _ = _chain(monkeypatch, m, window=12)
    again, mts = _chain(monkeypatch, m, window=12, replay=False, **EVERY)
    assert len(mts) == 1 and _total(again) == pytest.approx(_total(kept), rel=1e-6)
    assert _resource(again, "job")["energyMWh"] == pytest.approx(_resource(kept, "job")["energyMWh"], rel=1e-5)


def test_the_new_mt_does_the_work_that_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    st, mts = _chain(monkeypatch, _model({**JOB, "start": _at(2), "end": _at(18)}), **EVERY)
    done = np.array(_series(st, "links-p0", "flexlink_job"))
    total = done.sum()
    assert total == pytest.approx(150)
    for first, mt in mts:
        found = mt["flexDemand"]["resources"] if mt["flexDemand"] else []
        assert sum(r["energyMWh"] for r in found) == pytest.approx(total - done[:first].sum(), abs=1e-2)


def test_the_new_mt_reduces_what_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    st, mts = _chain(monkeypatch, _model({**CUT, "energy_mwh": 175, "cost": 5}), **EVERY)
    done = np.array(_series(st, "generators-p", "load_shedding_elastic_cut"))
    assert mts and done.sum() == pytest.approx(175)
    for first, mt in mts:
        assert _resource(mt, "cut")["energyMWh"] <= 175 - done[:first].sum() + 1e-2


def test_the_new_mt_has_the_calls_that_are_left(monkeypatch: pytest.MonkeyPatch) -> None:
    """3 calls of 2 hours, 4 hours apart, worth it in every hour: 30 MW x 2 h for each call that is left, and the rest of one that lasts."""
    row = {**CUT, "p_min_mw": 30, "cost": 1, "max_calls": 3, "max_call_h": 2, "rest_h": 4}
    prices = [50 + 40 * (h % 6 in (5, 0)) for h in range(24)]  # a call pays most across the end of a window
    st, mts = _chain(monkeypatch, _model(row, prices=prices), **EVERY)
    p = np.array(_series(st, "generators-p", "load_shedding_elastic_cut"))
    on = p > 1
    begun = on & ~np.append(False, on[:-1])
    assert mts and 1 <= begun.sum() <= 3
    for first, mt in mts:
        running = 0
        while first > running and on[first - 1 - running]:
            running += 1
        left = (3 - begun[:first].sum()) * 2 + (2 - running if running else 0)
        assert _resource(mt, "cut")["energyMWh"] <= 30 * left + 1e-2


def test_the_new_mt_gives_back_what_a_load_drew_ahead_of_its_use(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prices rise every 3 hours, so the load draws ahead. The new MT has to serve the rest of the run less that, and may not get the buffer twice."""
    st, mts = _chain(monkeypatch, _model(MOVE, prices=[10.0 * (1 + h // 3) for h in range(24)]), window=8, **EVERY)
    drawn = np.array(_series(st, "links-p0", "drlink_L"))
    ahead = np.cumsum(drawn - 100)
    assert drawn.sum() == pytest.approx(2_400) and ahead.max() - ahead.min() <= 100 + 1e-3
    seen = 0
    for first, mt in mts:
        rest = np.array(_series(mt, "links-p0", "drlink_L"))
        assert rest.sum() == pytest.approx(2_400 - drawn[:first].sum(), abs=1e-2)
        level = ahead[first - 1] + np.cumsum(rest - 100)
        assert max(level.max(), ahead[:first].max()) - min(level.min(), ahead[:first].min()) <= 100 + 1e-2
        seen += abs(ahead[first - 1]) > 1
    assert seen


# ── fuel contracts ──────────────────────────────────────────────────────────────────

def test_a_contract_goes_on_with_what_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    m = day(RAGNAROK_FuelContracts=[{"name": "LNG", "carrier": "gas", "price": 5, "quantity": 1000 / DAY}])
    kept, _ = _chain(monkeypatch, m, scenario=OWN_SCENARIO)
    again, mts = _chain(monkeypatch, m, scenario=OWN_SCENARIO, **EVERY)
    assert mts and all("LNG maximum 2030" in u["plans"] for u in again[mt_update.UPDATES_KEY])
    assert sum(costs(again).values()) == pytest.approx(sum(costs(kept).values()), rel=2e-3)
    np.testing.assert_allclose([one(again)["taken"], one(again)["unused"]], [one(kept)["taken"], one(kept)["unused"]], atol=1e-3)
    for _, mt in mts:
        assert (one(mt)["quantity"] or 0.0) < 1000 - 1
