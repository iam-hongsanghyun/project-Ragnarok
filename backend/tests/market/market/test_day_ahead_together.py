"""Day-ahead and real time with the features that carry something from window to window.

The rule of most cases: with a perfect forecast and all of the reserve held, real time has nothing to correct, so the run costs what the rolling run
costs and uses its limits as that one does, with the whole look-ahead or a short one. Whatever a day-ahead solve or an earlier interval has used
twice, or lost, shows as a difference.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.app.outages import samples as outages
from backend.component.demand.flexible import flex
from backend.market.market.fuel import contracts
from backend.market.policy.limits import period_budgets
from backend.run.engine import day_ahead
from backend.run.engine import plan_paths as paths
from backend.run.engine.results import run_pypsa
from backend.run.scenarios import run_modes
from backend.structure.stages.chain import mt_update
from backend.tests._p2x_fixtures import H2_SPEC, night_gas_network, with_chain
from backend.tests.component.generation.test_plants_cofiring import _flows, _network_case

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}
VOLL = 3000.0
#: Price of the dear unit by hour: no two hours of a day are alike, so every schedule below is the only best one.
PRICES = [31.0, 47.0, 83.0, 62.0, 55.0, 91.0, 38.0, 44.0, 72.0, 97.0, 66.0, 35.0]
LOAD = [90.0, 100.0, 110.0, 105.0, 95.0, 100.0, 85.0, 100.0, 115.0, 110.0, 100.0, 90.0]
STAGES = [{"reserveHeldPct": 100, "intervalHours": 2}, {"reserveHeldPct": 100, "intervalHours": 2, "lookaheadHours": 1}]


def _at(hours: int) -> list[str]:
    return [str(t) for t in np.datetime64("2030-01-01T00:00:00") + np.arange(hours) * np.timedelta64(1, "h")]


def _model(*resources: dict[str, Any], forecast: list[float] | None = None, load: list[float] | None = None, **sheets: Any) -> dict[str, Any]:
    """One bus. ``coal``: 60 MW at 20. ``gas``: 200 MW at :data:`PRICES`."""
    at, load = _at(len(load or LOAD)), load or LOAD
    model: dict[str, Any] = {
        "buses": [{"name": "b", "carrier": "AC"}],
        "carriers": [{"name": "AC"}, {"name": "coal", "co2_emissions": 0.9}, {"name": "gas", "co2_emissions": 0.4}],
        "snapshots": [{"snapshot": s} for s in at],
        "loads": [{"name": "L", "bus": "b"}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(at, load)],
        "generators": [
            {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 60.0, "marginal_cost": 20.0},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 200.0},
        ],
        "generators-marginal_cost": [{"snapshot": s, "gas": p} for s, p in zip(at, PRICES)],
        **({flex.SHEET: list(resources)} if resources else {}),
        **sheets,
    }
    if forecast is not None:
        model[day_ahead.LOAD_SHEET] = [{"snapshot": s, "L": v} for s, v in zip(at, forecast)]
    return model


def _run(model: dict[str, Any], day: dict[str, Any] | None = None, *, window: int = 6, overlap: int = 0, scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return run_pypsa(model, {**SCENARIO, **(scenario or {})}, {
        "snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": True, "loadSheddingCost": VOLL,
        "rollingConfig": {"enabled": True, "horizonHours": window, "overlapHours": overlap},
        **({"dayAheadConfig": {"enabled": True, **day}} if day is not None else {}), **options,
    })


def _series(res: dict[str, Any], sheet: str, name: str) -> np.ndarray:
    return np.array([float(r.get(name) or 0.0) for r in res["outputs"]["series"].get(sheet, [])])


def _cost(res: dict[str, Any]) -> float:
    return sum(c["value"] for c in res["costBreakdown"])


def _same(model: dict[str, Any], day: dict[str, Any], series: list[tuple[str, str]], **options: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """The run with both stages does what the rolling run does. Returns ``(both stages, rolling)``."""
    rolling, res = _run(model, **options), _run(model, day, **options)
    for sheet, name in series:
        np.testing.assert_allclose(_series(res, sheet, name), _series(rolling, sheet, name), atol=1e-4, err_msg=f"{sheet} {name}")
    assert _cost(res) == pytest.approx(_cost(rolling), rel=1e-6)
    assert res["dayAhead"]["cost"]["realTime"] == pytest.approx(_cost(res), abs=1)  # the breakdown is in whole currency
    assert res["dayAhead"]["cost"]["difference"] == pytest.approx(0.0, abs=1e-6 * _cost(res))
    return res, rolling


# ── flexible demand ──────────────────────────────────────────────────────────

CUT = {"name": "cut", "kind": "reduce", "load": "L", "p_max_mw": 30, "cost": 40}
MOVE = {"name": "move", "kind": "shift", "load": "L", "p_min_mw": 60, "p_max_mw": 135, "energy_mwh": 40}
WORK = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20}
FLEX = {
    "reduce, a total": ({**CUT, "energy_mwh": 70}, "generators-p", "load_shedding_elastic_cut"),
    "reduce, a total per period": ({**CUT, "energy_mwh": 50, "per": "4h"}, "generators-p", "load_shedding_elastic_cut"),
    "reduce, calls": ({**CUT, "p_min_mw": 10, "max_calls": 3, "min_call_h": 2, "max_call_h": 3, "rest_h": 1}, "generators-p", "load_shedding_elastic_cut"),
    "reduce, calls with a total": ({**CUT, "p_min_mw": 10, "max_calls": 4, "min_call_h": 1, "max_call_h": 2, "energy_mwh": 90}, "generators-p", "load_shedding_elastic_cut"),
    "reduce, levels": ({**CUT, "levels": "10; 25", "max_calls": 2, "min_call_h": 2}, "generators-p", "load_shedding_elastic_cut"),
    "shift, once": (MOVE, "links-p0", "drlink_L"),
    "shift per period, a rate": ({**MOVE, "per": "4h", "ramp_mw_per_h": 30, "cost": 2}, "links-p0", "drlink_L"),
    "serve by a deadline": ({**WORK, "energy_mwh": 130, "end": _at(12)[10]}, "links-p0", "flexlink_job"),
    "serve per period, a rate": ({**WORK, "energy_mwh": 45, "per": "4h", "ramp_mw_per_h": 12}, "links-p0", "flexlink_job"),
}


@pytest.mark.parametrize("name", ["reduce, a total", "shift, once", "serve by a deadline"])
def test_flexible_demand_as_in_the_rolling_run(name: str) -> None:
    day = STAGES[0]
    if name == "shift, once" and "lookaheadHours" in day:
        pytest.skip("the start level of the buffer is a choice, so more than one schedule keeps the rules: see the next test")
    resource, sheet, column = FLEX[name]
    res, rolling = _same(_model(resource), day, [(sheet, column)], overlap=2)
    mine, other = (next(r for r in x["flexDemand"]["resources"]) for x in (res, rolling))
    assert mine["energyMWh"] == pytest.approx(other["energyMWh"], abs=1e-3) and mine.get("calls") == other.get("calls")


def test_a_buffer_keeps_its_swing_with_a_short_look_ahead() -> None:
    model = _model(MOVE)
    moved = _series(_run(model, STAGES[1], overlap=2), "links-p0", "drlink_L") - LOAD
    level = np.append(0.0, moved.cumsum())
    assert level[-1] == pytest.approx(0, abs=1e-4) and np.ptp(level) == pytest.approx(40, abs=1e-4)


def test_calls_without_on_off_variables() -> None:
    _same(_model({**CUT, "p_min_mw": 10, "max_calls": 2, "max_call_h": 2}), STAGES[0], [("generators-p", "load_shedding_elastic_cut")], forceLp=True)


# ── limits of the run ────────────────────────────────────────────────────────

GAS = ("generators-p", "gas")


def _fuel(**row: Any) -> dict[str, Any]:
    model = _model(**{contracts.SHEET: [{"name": "LNG", "carrier": "gas", **row}]})
    model["carriers"][2]["fuel_cost_thermal"] = 45.0
    model["generators"][1]["efficiency"] = 1.0
    del model["generators-marginal_cost"]
    model["generators"].append({"name": "oil", "bus": "b", "carrier": "AC", "p_nom": 200.0})
    model["generators-marginal_cost"] = [{"snapshot": s, "oil": p} for s, p in zip(_at(12), PRICES)]
    return model


YEAR = 8760.0 / 12.0  # quantities are per year, the run has 12 hours


def test_fuel_contracts_as_in_the_rolling_run() -> None:
    day = STAGES[0]
    row = {"price": 10.0, "quantity": 240.0 * YEAR, "beyond": "none"}
    res, rolling = _same(_fuel(**row), day, [GAS])
    mine, other = (x["fuelContracts"]["contracts"][0] for x in (res, rolling))
    for key in ("taken", "unused", "cost"):
        assert mine[key] == pytest.approx(other[key], rel=1e-6, abs=1e-6)


LINES = {
    "intensity": {"scenario": {"constraints": [{"enabled": True, "metric": "co2_cap", "label": "co2", "value": 0.6}]}},
    "share": {"scenario": {"constraints": [{"enabled": True, "metric": "carrier_max_share", "carrier": "coal", "label": "coal", "value": 45}]}},
    "factor": {"scenario": {"constraints": [{"enabled": True, "metric": "carrier_max_cf", "carrier": "coal", "label": "coal", "value": 70}]}},
    "typed total": {"scenario": {"customDsl": "gen(coal) <= 400"}},
    "typed share": {"scenario": {"customDsl": "gen(coal) <= 0.45*gen"}},
    "typed factor": {"scenario": {"customDsl": "cf(coal) <= 0.7"}},
}


@pytest.mark.parametrize("name", ["share", "typed total"])
def test_custom_constraints_as_in_the_rolling_run(name: str) -> None:
    day = STAGES[1]
    _same(_model(), day, [("generators-p", "coal")], overlap=2, **LINES[name])


def test_a_limit_of_the_run_as_in_the_rolling_run() -> None:
    day = STAGES[1]
    model = _model()
    model["generators"][0]["e_sum_max"] = 400.0
    _same(model, day, [("generators-p", "coal")], overlap=2)


def test_real_time_may_leave_a_minimum_for_later_windows() -> None:
    """Wind has to give 120 MWh in two windows, 60 in each. It was forecast at 20 MW and gives 5 in the first window and 40 after it: real time falls
    short by 30 and the second window gives the other 90. The last window has none after it and must keep the minimum."""
    def model(late: float) -> dict[str, Any]:
        at = _at(6)
        out = _model(load=[100.0] * 6)
        out["generators"].append({"name": "wind", "bus": "b", "carrier": "AC", "p_nom": 40.0, "marginal_cost": 90.0})  # dear, so only the minimum uses it
        out["generators-p_max_pu"] = [{"snapshot": s, "wind": v} for s, v in zip(at, [0.25] * 3 + [late] * 3)]
        out[day_ahead.AVAILABILITY_SHEET] = [{"snapshot": s, "wind": v} for s, v in zip(at, [0.5] * 3 + [late] * 3)]
        out["generators-marginal_cost"] = [{"snapshot": s, "gas": 50.0} for s in at]
        out[period_budgets.SHEET] = [{"name": "least", "measure": "energy", "generator": "wind", "sense": ">=", "value": 120.0}]
        return out

    wind = _series(_run(model(1.0), {}, window=3), "generators-p", "wind")
    np.testing.assert_allclose([wind[:3].sum(), wind[3:].sum()], [30.0, 90.0], atol=1e-4)
    assert _run(model(0.5), {}, window=3)["dayAhead"]["rows"] == 3  # the last window has no solution


def _fixed(model: dict[str, Any], mw: float) -> None:
    """Every capacity the run would choose is ``mw``, and no store is cyclic: what a rolling run needs."""
    for sheet, size in (("generators", "p_nom"), ("links", "p_nom"), ("stores", "e_nom")):
        for row in model.get(sheet, []):
            if row.get(f"{size}_extendable"):
                row |= {f"{size}_extendable": False, size: mw}
            row.pop("e_cyclic", None)


def test_a_blend_over_the_run_is_kept_over_the_day() -> None:
    """Hydrogen is cheap and there in 12 of 24 hours only, and may be 11.4 % of the fuel over the run: the use of both fuels is that of the rolling run."""
    day = STAGES[1]
    model, built = _network_case({"blendMax": 0.30, "blendUnit": "vol", "blendScope": "period"})
    _fixed(model, 1000.0)
    burnt = [[f.sum() for f in _flows(_run(model, d, window=24, enableLoadShedding=False), built)[:2]] for d in (None, {**day, "intervalHours": 6})]
    np.testing.assert_allclose(burnt[1], burnt[0], rtol=1e-6)
    assert min(burnt[0]) > 0


def test_monthly_matching_is_kept_over_the_day() -> None:
    """The electrolyser runs at night on gas. The wind of the whole window counts, not that of one real-time solve."""
    day = STAGES[1]
    model, _ = with_chain(night_gas_network(), H2_SPEC)
    _fixed(model, 60.0)
    found = []
    for d in (None, {**day, "intervalHours": 6}):
        res = _run(model, d, window=48, enableLoadShedding=False, rfnboConfig={"enabled": True, "temporal": "monthly"})
        found.append([_series(res, "links-p0", "p2x_electrolyser").sum(), _series(res, "generators-p", "wind").sum()])
    np.testing.assert_allclose(found[1], found[0], rtol=1e-6)
    assert found[0][0] == pytest.approx(found[0][1], rel=1e-6) and found[0][0] > 0


def test_a_limit_that_real_time_can_no_longer_keep() -> None:
    """Coal may give 45 % of the energy. 100 MW were expected in each of three hours and 100, 20 and 20 come. Gas gets cheaper by the hour, so coal gives
    60 and 20 while the forecast still allows it (0.45 x 220 = 99). Then 0.45 x 140 = 63 is left for 80: coal gives nothing more, 17 MWh are missed."""
    line = LINES["share"]
    at = _at(3)
    model = _model(load=[100.0, 20.0, 20.0], forecast=[100.0] * 3)
    model["generators-marginal_cost"] = [{"snapshot": s, "gas": v} for s, v in zip(at, [90.0, 70.0, 50.0])]
    res = _run(model, {}, window=3, **line)
    np.testing.assert_allclose(_series(res, "generators-p", "coal"), [60, 20, 0], atol=1e-4)
    (row,) = res["dayAhead"]["missedLimits"]
    assert row["amount"] == pytest.approx(17, abs=1e-4) and row["time"].startswith("2030-01-01 02:00")
    assert any("no solution kept these limits" in x and f"{row['limit']} missed by 17" in x for x in res["narrative"])
    assert len(res["narrative"]) == len(set(res["narrative"]))  # the note of a constraint once, not once per solve
    with pytest.raises(HTTPException, match="infeasible"):  # no price of lost load, so the run stops where the limit cannot be kept
        _run(model, {}, window=3, enableLoadShedding=False, **line)


# ── a load that comes in away from its forecast ──────────────────────────────


@pytest.mark.parametrize("name", ["reduce, a total", "shift, once", "serve by a deadline"])
def test_the_rules_hold_when_the_forecast_was_wrong(name: str) -> None:
    factor = 0.75
    resource, sheet, column = FLEX[name]
    res = _run(_model(resource, forecast=[v * factor for v in LOAD]), {"intervalHours": 2}, overlap=2)
    power, load = _series(res, sheet, column), np.array(LOAD)
    if resource["kind"] == "shift":
        lost = sum((_series(res, "generators-p", g) for g in ("b load shedding", "dr_L load shedding")), np.zeros(12))
        level = np.append(0.0, (power + lost - load).cumsum())
        for day in (level[k:k + 5] for k in range(0, 12, 4)) if resource.get("per") else (level,):
            assert np.ptp(day) <= 40 + 1e-3
        assert level[-1] == pytest.approx(0, abs=1e-3)
        assert power.max() <= 135 + 1e-4
        if resource.get("per"):
            np.testing.assert_allclose(level[4::4], 0, atol=1e-3)
    elif resource["kind"] == "reduce":
        assert power.max() <= 30 + 1e-4 and power.sum() <= resource.get("energy_mwh", np.inf) * (3 if resource.get("per") else 1) + 1e-3
        if "max_calls" in resource:
            on = np.append(0, power > 1e-3).astype(int)
            assert (np.diff(on) == 1).sum() <= resource["max_calls"] and power[power > 1e-3].min() >= 10 - 1e-3
    else:
        assert power.sum() == pytest.approx(135 if resource.get("per") else 130, abs=1e-3)


def test_what_a_reduction_can_do_depends_on_the_load_that_is_known() -> None:
    """The load may be cut by its whole size. 40 MW were expected and 100 come: day-ahead plans 40, real time cuts 100."""
    at = _at(4)
    model = _model({"name": "cut", "kind": "reduce", "load": "L", "p_max_mw": 150, "cost": 5}, load=[100.0] * 4, forecast=[40.0] * 4)
    res = _run(model, {}, window=4)
    np.testing.assert_allclose(_series(res, "generators-p", "load_shedding_elastic_cut"), 100.0, atol=1e-6)
    assert res["dayAhead"]["cost"]["dayAhead"] == pytest.approx(4 * 40 * 5) and res["dayAhead"]["cost"]["realTime"] == pytest.approx(4 * 100 * 5)
    assert len(at) == len(res["dayAhead"]["series"])


def test_a_buffer_filled_for_the_forecast_gives_way() -> None:
    """The draw must be at least 90 MW and 20 MWh can be stored. 100 MW were expected; 80 come in every hour, so the least draw is 10 above the load.
    After two hours the buffer is full and the draw falls to the load. The run goes on and says so."""
    at = _at(6)
    model = _model({"name": "move", "kind": "shift", "load": "L", "p_min_mw": 90, "p_max_mw": 120, "energy_mwh": 20}, load=[80.0] * 5 + [140.0], forecast=[100.0] * 5 + [140.0])
    model["generators-marginal_cost"] = [{"snapshot": s, "gas": 50.0} for s in at]
    res = _run(model, {}, window=6)
    draw = _series(res, "links-p0", "drlink_L")
    level = np.append(0.0, (draw - np.array([80.0] * 5 + [140.0])).cumsum())
    assert draw.sum() == pytest.approx(540, abs=1e-3) and np.ptp(level) <= 20 + 1e-3
    assert any("the draw fell below its lower limit: move by 30 MWh" in x for x in res["narrative"])


def test_demand_that_keeps_its_own_schedule() -> None:
    """``flexDemandFixed``: the schedule is an input, and the forecast of it is the schedule of the forecast load."""
    held = {"flexDemandFixed": True}
    _same(_model(MOVE), STAGES[0], [GAS], **held)
    res = _run(_model(MOVE, forecast=[v * 1.2 for v in LOAD]), {}, **held)
    assert _cost(res) == pytest.approx(_cost(_run(_model(MOVE), **held)), rel=1e-6)  # nothing is committable, so real time makes the same


# ── reserve held by flexible demand ──────────────────────────────────────────


def test_reserve_of_flexible_demand_as_in_the_rolling_run() -> None:
    name = "reduce, a total"
    resource, _, _ = FLEX[name]
    reserve = {"enabled": True, "requirementType": "fixed", "requirementMw": 25.0, "providerSelector": "carrier=coal", "shortfallPrice": 300.0, "includeFlexDemand": True, "reserveDurationHours": 1}
    rolling, res = (_run(_model(resource), day, overlap=2, reserveConfig=reserve) for day in (None, STAGES[0]))
    assert _cost(res) == pytest.approx(_cost(rolling), rel=1e-6)
    provided = [np.array([r["value"] for r in x["reserve"]["providedMwSeries"]]) for x in (res, rolling)]
    np.testing.assert_allclose(provided[0].sum(), provided[1].sum(), atol=1e-3)


def test_the_reserve_of_flexible_demand_is_settled() -> None:
    """The only provider is a reduction of up to 30 MW: 25 MW are held day-ahead. A MW of it costs nothing until it is used, so the price is 0 with 30
    MW and the shortfall price with 20. Real time holds the share the setting says."""
    held = 40
    def run(most: float) -> dict[str, Any]:
        model = _model({**CUT, "p_max_mw": most, "cost": 500}, load=[100.0] * 4)
        model["generators"].append({"name": "always on", "bus": "b", "carrier": "run", "p_nom": 1.0, "p_min_pu": 1.0})  # no MW of it is free
        reserve = {"enabled": True, "requirementType": "fixed", "requirementMw": 25.0, "providerSelector": "carrier=run", "shortfallPrice": 300.0, "includeFlexDemand": True, "reserveDurationHours": 1}
        return _run(model, {"reserveHeldPct": held}, window=4, reserveConfig=reserve)

    enough, short = run(30), run(20)
    assert enough["dayAhead"]["cost"]["reserveDayAhead"] == pytest.approx(0, abs=1e-6)
    assert min(r["value"] for r in enough["reserve"]["providedMwSeries"]) >= 25.0 * held / 100 - 1e-6
    assert short["dayAhead"]["cost"]["reserveDayAhead"] == pytest.approx(4 * 5 * 300)
    assert short["dayAhead"]["cost"]["reserveRealTime"] == pytest.approx(4 * max(0.0, 25 * held / 100 - 20) * 300, abs=1e-6)
    (cut,) = [a for a in short["dayAhead"]["assets"] if a["name"] == "load_shedding_elastic_cut"]
    assert cut["reserveRevenue"] == pytest.approx(4 * 20 * 300)


# ── MT plans made again ──────────────────────────────────────────────────────


def _four_windows(*out: dict[str, Any]) -> dict[str, Any]:
    """24 hours of 100 MW in windows of 6. C may give half of the energy, on a plan that is a straight line; D gives the rest; ``out``: outages of D."""
    def gen(name: str, carrier: str, cost: float, p_nom: float = 100.0, **more: Any) -> dict[str, Any]:
        return {"name": name, "bus": "b", "carrier": carrier, "p_nom": p_nom, "marginal_cost": cost, "forced_outage_rate": 0.0, **more}

    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "coal"}, {"name": "gas"}, {"name": "oil"}], "snapshots": [{"snapshot": f"2030-01-01 {h:02}:00"} for h in range(24)],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [gen("C", "coal", 10.0, e_sum_max=1_200.0), gen("D", "gas", 30.0, forced_outage_rate=0.01, mean_time_to_repair=10.0), gen("diesel", "oil", 200.0, 1000.0)],
        outages.SHEET: [{"sample": 1, "component": "generators", "name": "D", **r} for r in out],
        paths.SHEET: [{"kind": "yearly_limits", "name": "C-e_sum_max", "time": t, "value": v, "price": 20.0, "method": "hard"}
                      for t, v in (("2030-01-01 00:00", 0.0), ("2030-01-02 00:00", 1_200.0))],
    }


def _both(model: dict[str, Any], day: dict[str, Any] | None, **chain: Any) -> dict[str, Any]:
    return run_pypsa(model, dict(SCENARIO), {
        "snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": True, "loadSheddingCost": VOLL,
        outages.OPTION_KEY: 1, "rollingConfig": {"enabled": True, "horizonHours": 6, "overlapHours": 0}, "chainSettings": {"stepHours": 2, **chain},
        **({"dayAheadConfig": {"enabled": True, "intervalHours": 3, **day}} if day is not None else {}),
    })


def _asked(monkeypatch: pytest.MonkeyPatch, *args: Any, **chain: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(result, what the first new MT was asked)``."""
    asked: list[dict[str, Any]] = []
    real = mt_update.stages.prepare
    monkeypatch.setattr(mt_update.stages, "prepare", lambda data: asked.append(data) or real(data))
    res = _both(*args, **chain)
    monkeypatch.undo()
    return res, asked[0]


def test_the_new_mt_starts_from_real_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Coal has a plan and a limit, and the load has 87.5 MWh of cuts. The forecast load is 100 MW and 90 come: what is left of the limit, of the cuts
    and of the store after two windows is what real time left, not the day-ahead plan."""
    model = _four_windows()
    at = [r["snapshot"] for r in model["snapshots"]]
    model["loads"] = [{"name": "L", "bus": "b", "p_set": 90.0}]
    model[day_ahead.LOAD_SHEET] = [{"snapshot": s, "L": 100.0} for s in at]
    model[flex.SHEET] = [{"name": "cut", "kind": "reduce", "load": "L", "p_max_mw": 20, "cost": 15, "energy_mwh": 87.5}]
    model["stores"] = [{"name": "S", "bus": "b", "e_nom": 50.0, "e_initial": 50.0, "e_cyclic": False}]
    model["carriers"][1]["fuel_cost_thermal"] = 30.0
    model["generators"][1]["efficiency"] = 1.0
    model[contracts.SHEET] = [{"name": "LNG", "carrier": "gas", "price": 25.0, "quantity": 62.5 * 8760 / 24}]
    model[paths.SHEET] = [r | {"method": "target"} for r in model[paths.SHEET]]
    res, asked = _asked(monkeypatch, model, {}, mtUpdate="every", mtUpdateWindows=2)
    state, now = asked["options"]["chainStage"]["state"], 12
    ((_, left),) = state["left"].items()
    assert left == pytest.approx(1_200 - _series(res, "generators-p", "C")[:now].sum(), rel=1e-6)
    assert state["levels"]["stores"]["S"] == pytest.approx(_series(res, "stores-e", "S")[now - 1], abs=1e-6)
    cut = _series(res, "generators-p", "load_shedding_elastic_cut")
    assert cut.sum() <= 87.5 + 1e-3
    (rest,) = [v for v in state["modules"].values() if "cut" in v]
    assert rest["cut"]["energy"] == pytest.approx([87.5 - cut[:now].sum()], abs=1e-3)
    ((_, fuel),) = state["modules"]["fuel-contracts"].items()
    assert _series(res, "generators-p", "D")[:now].sum() > 31.25 and fuel == pytest.approx(31.25, abs=1e-3)  # each of four windows has a quarter of it
    assert res[mt_update.UPDATES_KEY][0]["problem"] is None


def test_the_new_mt_knows_no_outage_that_real_time_does_not_know(monkeypatch: pytest.MonkeyPatch) -> None:
    """D is out in window 3. Known: the MT before that window sees it. Surprise: it sees a unit that is up. Two units of D, one out from window 2 into
    window 3: the MT knows the end of what has begun."""
    chain = {"mtUpdate": "every", "mtUpdateWindows": 2}
    out = {"start": "2030-01-01 12:00", "end": "2030-01-01 18:00", "share_out": 1.0}
    known, surprise = (_asked(monkeypatch, _four_windows(out), {"outages": mode}, **chain)[1]["model"][outages.SHEET] for mode in ("known", "surprise"))
    assert known[0]["share_out"] == 1.0 and max(r["share_out"] for r in surprise) < 0.02
    fail, repair = 0.1 * 0.01 / 0.99, 0.1
    up = 0.01 - 0.01 * (1 - fail - repair) ** np.arange(1, 13)
    np.testing.assert_allclose([r["share_out"] for r in surprise[:2]], [up[:2].mean(), up[2:4].mean()], rtol=1e-9)

    model = _four_windows({"start": "2030-01-01 06:00", "end": "2030-01-01 16:00", "share_out": 0.5})
    model["generators"][1]["outage_unit_mw"] = 50.0
    begun = _asked(monkeypatch, model, {"outages": "surprise"}, **chain)[1]["model"][outages.SHEET]
    assert begun[0]["share_out"] == pytest.approx(0.5 + 0.5 * up[:2].mean(), rel=1e-9)
    assert begun[2]["share_out"] == pytest.approx(0.5 * up[:2].mean() + 0.5 * up[4:6].mean(), rel=1e-9)


# ── the market instead of the solve ──────────────────────────────────────────


def test_market_simulation_is_refused() -> None:
    for engine in [{}, {"engine": "auction"}]:
        market = {"marketSimConfig": {"enabled": True, **engine}}
        with pytest.raises(HTTPException, match="Switch off day-ahead and rolling horizon") as error:
            _run(_model(), {}, **market)
        assert error.value.status_code == 400
        options = {**market, "dayAheadConfig": {"enabled": True}, "rollingConfig": {"enabled": True, "horizonHours": 6, "overlapHours": 0}}
        found = run_modes.problems(dict(SCENARIO), options, None)
        assert {p["setting"] for p in found if "Switch off day-ahead" in p["reason"]} == {"marketSimConfig", "dayAheadConfig"}
