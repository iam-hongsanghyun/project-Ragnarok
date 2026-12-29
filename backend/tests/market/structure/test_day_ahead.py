"""Day-ahead and real-time runs (``backend/run/engine/day_ahead.py``), on cases worked by hand.

One bus, one day of 6 h. Coal: 100 MW at 10/MWh, 40 MW at least when on, 1000 per start, on for at least 4 h (slow). Gas: 100 MW at 50/MWh.
"""
from __future__ import annotations

import itertools
import json
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.run.engine import day_ahead
from backend.run.engine.results import run_pypsa

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}
VOLL = 3000.0


def _stamps(hours: int) -> pd.DatetimeIndex:
    return pd.date_range("2030-01-01", periods=hours, freq="h")


def _model(load: list[float], *, forecast: list[float] | None = None, coal: dict[str, Any] | None = None, gas: dict[str, Any] | None = None, **sheets: Any) -> dict[str, Any]:
    at = [s.isoformat() for s in _stamps(len(load))]
    model: dict[str, Any] = {
        "buses": [{"name": "b"}],
        "carriers": [{"name": c} for c in ("coal", "gas", "wind", "battery")],
        "snapshots": [{"snapshot": s} for s in at],
        "loads": [{"name": "L", "bus": "b", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(at, load)],
        "generators": [
            {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0, "p_min_pu": 0.4, "committable": True,
             "start_up_cost": 1000.0, "min_up_time": 4, "up_time_before": 0, **(coal or {})},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 50.0, **(gas or {})},
        ],
        **sheets,
    }
    if forecast is not None:
        model[day_ahead.LOAD_SHEET] = [{"snapshot": s, "L": v} for s, v in zip(at, forecast)]
    return model


def _run(model: dict[str, Any], day: dict[str, Any] | None = None, *, hours: int = 6, overlap: int = 0, **options: Any) -> dict[str, Any]:
    return run_pypsa(model, SCENARIO, {
        "snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": True, "loadSheddingCost": VOLL,
        "rollingConfig": {"enabled": True, "horizonHours": hours, "overlapHours": overlap},
        **({"dayAheadConfig": {"enabled": True, **day}} if day is not None else {}), **options,
    })


def _p(res: dict[str, Any], name: str, sheet: str = "generators-p") -> list[float]:
    return [float(r.get(name, 0.0)) for r in res["outputs"]["series"].get(sheet, [])]


def _cost(res: dict[str, Any]) -> float:
    """Energy, starts and lost load of the operation."""
    on = [0.0, *_p(res, "coal", "generators-status")]
    starts = sum(max(0.0, b - a) for a, b in itertools.pairwise(on))
    shed = sum(v for r in res["outputs"]["series"]["generators-p"] for k, v in r.items() if "shedding" in k)
    return 10 * sum(_p(res, "coal")) + 50 * sum(_p(res, "gas")) + 1000 * starts + VOLL * shed


# ── what the day-ahead state binds ───────────────────────────────────────────


def test_a_slow_unit_left_off_day_ahead_stays_off() -> None:
    """Forecast 20 MW is below the 40 MW coal needs, so gas serves the real 60 MW: 6 h * 60 * 50 = 18,000. Known in full: 4,600."""
    model = _model([60.0] * 6, forecast=[20.0] * 6)
    res = _run(model, {})
    assert _p(res, "coal") == pytest.approx([0.0] * 6, abs=1e-6)
    assert _p(res, "gas") == pytest.approx([60.0] * 6)
    cost = res["dayAhead"]["cost"]
    assert cost["dayAhead"] == pytest.approx(20 * 50 * 6)
    assert cost["realTime"] == pytest.approx(18_000)
    assert _cost(_run(model)) == pytest.approx(4_600)


def test_a_unit_that_is_not_slow_starts_in_real_time() -> None:
    model = _model([60.0] * 6, forecast=[20.0] * 6)
    model["generators"][0][day_ahead.SLOW_COLUMN] = False
    res = _run(model, {"knownHours": 5})
    assert _cost(res) == pytest.approx(4_600)
    assert res["dayAhead"]["slowUnits"] == [] and res["dayAhead"]["fastUnits"] == [{"component": "generators", "name": "coal"}]
    assert _cost(_run(_model([60.0] * 6, forecast=[20.0] * 6), {"knownHours": 5, "slowMinUpHours": 5})) == pytest.approx(4_600)


def test_load_is_lost_when_the_fast_units_do_not_suffice() -> None:
    res = _run(_model([60.0] * 6, forecast=[20.0] * 6, gas={"p_nom": 50.0}), {})
    assert res["dayAhead"]["shedMwh"] == pytest.approx({"dayAhead": 0.0, "realTime": 60.0})
    assert res["dayAhead"]["cost"]["sheddingRealTime"] == pytest.approx(60 * VOLL)


def test_the_state_is_given_up_when_nothing_else_has_a_solution() -> None:
    """Coal is planned for 60 MW and the load is 20 MW: on, it makes at least 40. It is switched off, and gas serves 20 MW."""
    res = _run(_model([20.0] * 6, forecast=[60.0] * 6), {})
    assert _p(res, "coal") == pytest.approx([0.0] * 6, abs=1e-6)
    assert [r["name"] for r in res["dayAhead"]["released"]] == ["coal"]
    assert _cost(res) == pytest.approx(6_000)
    assert any("no solution kept the day-ahead state of coal" in n for n in res["narrative"])


def test_a_real_time_step_without_a_solution_says_why() -> None:
    """The last hour needs 250 MW of 200 and nothing may be shed. The hours before it are settled, and the message names the shortage."""
    with pytest.raises(HTTPException) as stop:
        _run(_model([60.0] * 5 + [250.0], forecast=[60.0] * 6), {}, enableLoadShedding=False)
    assert "Copying" not in str(stop.value.detail) and "infeasible" in str(stop.value.detail)


def _flexible(resource: dict[str, Any], load: list[float], forecast: list[float], **options: Any) -> dict[str, Any]:
    model = _model(load, forecast=forecast, RAGNAROK_FlexDemand=[{"load": "L", **resource}])
    return _run(model, {}, hours=3, enableLoadShedding=False, **options)


def test_a_shift_that_a_forecast_error_leaves_behind_loses_only_the_rest() -> None:
    """60 MW drawn at 50 to 70 MW. Gas is dear in the first three hours, so the plan is 30 MWh behind and makes it up with 70 MW.
    The last two hours use 62 MW instead: 70 MW leave the 4 MWh that nobody foresaw. They are lost load; without load shedding the run stops."""
    shift = {"name": "move", "kind": "shift", "p_min_mw": 50, "p_max_mw": 70, "energy_mwh": 40}
    load, forecast = [60.0] * 4 + [62.0, 62.0], [60.0] * 6
    model = _model(load, forecast=forecast, coal={"p_nom": 1.0, "p_min_pu": 0.0, "committable": False}, RAGNAROK_FlexDemand=[{"load": "L", **shift}])
    model["generators-marginal_cost"] = [{"snapshot": s["snapshot"], "gas": p} for s, p in zip(model["snapshots"], [90.0, 90.0, 90.0, 20.0, 20.0, 20.0])]
    res = _run(model, {}, enableLoadShedding=True, loadSheddingCost=3000.0)
    draw, level = _p(res, "drlink_L", "links-p0"), _p(res, "drstore_L", "stores-e")
    assert draw == pytest.approx([50, 50, 50, 70, 70, 70])
    assert level[-1] == pytest.approx(0.0, abs=1e-6)
    shed = {k: sum(_p(res, k)) for k in res["outputs"]["series"]["generators-p"][0] if "shedding" in k}
    assert sum(shed.values()) == pytest.approx(4.0), shed
    with pytest.raises(HTTPException) as stop:
        _run(model, {}, enableLoadShedding=False)
    assert "turn on load shedding" in str(stop.value.detail)


def test_a_reducible_load_may_be_forecast_above_its_peak() -> None:
    """The link of the load is built for its actual peak of 60 MW; the forecast is 80 MW."""
    res = _flexible({"name": "cut", "kind": "reduce", "p_max_mw": 10, "cost": 500}, [60.0] * 6, [80.0] * 6)
    assert _p(res, "drlink_L", "links-p0") == pytest.approx([60.0] * 6)


# ── the same as the rolling run, or dearer ───────────────────────────────────

_RNG = np.random.default_rng(3)
_LOAD = [float(x) for x in 60 + 30 * np.sin(np.arange(12) / 12 * 2 * np.pi) + _RNG.uniform(-8, 8, 12)]
_WIND = [float(x) for x in np.clip(0.5 + 0.3 * np.cos(np.arange(12) / 5) + _RNG.uniform(-0.1, 0.1, 12), 0, 1)]


def _system(**sheets: Any) -> dict[str, Any]:
    model = _model(_LOAD, gas={"p_nom": 45.0}, coal={"p_nom": 60.0}, **sheets)
    model["generators"] += [
        {"name": "wind", "bus": "b", "carrier": "wind", "p_nom": 40.0, "marginal_cost": 0.0},
        {"name": "peaker", "bus": "b", "carrier": "gas", "p_nom": 40.0, "marginal_cost": 120.0},
    ]
    model["generators-p_max_pu"] = [{"snapshot": r["snapshot"], "wind": v} for r, v in zip(model["snapshots"], _WIND)]
    model["storage_units"] = [{
        "name": "bat", "bus": "b", "carrier": "battery", "p_nom": 15.0, "max_hours": 4.0, "state_of_charge_initial": 20.0,
        "efficiency_store": 0.9, "efficiency_dispatch": 0.9, "cyclic_state_of_charge": False,
    }]
    return model


def _total(res: dict[str, Any]) -> float:
    return _cost(res) + 120 * sum(_p(res, "peaker"))


RESERVE = {"enabled": True, "requirementType": "fixed", "requirementMw": 12.0, "shortfallPrice": 500.0, "includeStorageUnits": True}


@pytest.mark.parametrize("options", [{}, {"reserveConfig": RESERVE}], ids=["plain", "reserve"])
def test_a_perfect_forecast_costs_what_the_rolling_run_costs(options: dict[str, Any]) -> None:
    rolling = _run(_system(), hours=8, overlap=2, **options)
    res = _run(_system(), {"reserveHeldPct": 100}, hours=8, overlap=2, **options)
    assert _total(res) == pytest.approx(_total(rolling), rel=1e-4)
    cost = res["dayAhead"]["cost"]
    assert cost["realTime"] == pytest.approx(cost["dayAhead"], rel=1e-4)
    assert res["dayAhead"]["realTimeSolves"] == 12


def test_a_limit_over_the_run_gets_the_same_share() -> None:
    """The window's share of an annual limit is used up over the day, not drawn again every hour."""
    limited = _system()
    limited["generators"][1]["e_sum_max"] = 90.0
    assert _total(_run(limited, {}, hours=6)) == pytest.approx(_total(_run(limited, hours=6)), rel=1e-4)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_errors_never_make_one_window_cheaper(seed: int) -> None:
    """One day-ahead window over the run, real time to its end: whatever real time does, the solve that knows everything could do."""
    best = _total(_run(_system(), hours=12))
    res = _run(_system(), {"loadErrorPct": 10, "windErrorPct": 25, "errorPersistence": 0.9, "errorCorrelation": 0.5, "seed": seed}, hours=12)
    assert _total(res) >= best * (1 - 1e-4)
    assert res["dayAhead"]["forecast"]["load"]["meanAbsoluteErrorMw"] > 0
    assert res["dayAhead"]["cost"]["realTime"] == pytest.approx(_total(res), rel=1e-4)
    # the inputs are the actual ones again
    assert sum(_p(res, "L", "loads-p")) == pytest.approx(sum(_LOAD))


def test_a_short_look_ahead_follows_the_day_ahead_storage() -> None:
    res = _run(_system(), {"lookaheadHours": 0}, hours=8, overlap=2)
    full = _run(_system(), {}, hours=8, overlap=2)
    blind = _total(full)
    assert _total(res) == pytest.approx(blind, rel=0.02)
    assert max(_p(res, "bat", "storage_units-state_of_charge")) > 1.0


# ── reserve, outages, settlement ─────────────────────────────────────────────


def test_the_held_reserve_serves_the_error() -> None:
    """No unit is committable. 30 MW of reserve on gas and coal: with 80 of 100 MW firm load 95 is served in real time, reserve or not."""
    model = _model([95.0] * 2, forecast=[80.0] * 2, coal={"committable": False, "p_min_pu": 0.0, "p_nom": 60.0}, gas={"p_nom": 40.0})
    reserve = {"enabled": True, "requirementType": "fixed", "requirementMw": 20.0, "shortfallPrice": 500.0}
    used = _run(model, {}, hours=2, reserveConfig=reserve)
    assert used["dayAhead"]["cost"]["reserveDayAhead"] == pytest.approx(0.0, abs=1e-6)
    assert used["dayAhead"]["cost"]["reserveRealTime"] == pytest.approx(0.0, abs=1e-6)
    held = _run(model, {"reserveHeldPct": 100}, hours=2, reserveConfig=reserve)
    assert held["dayAhead"]["cost"]["reserveRealTime"] == pytest.approx(2 * 15 * 500)  # 5 MW are left of the 20


def test_a_load_of_whole_numbers_takes_a_forecast_with_decimals() -> None:
    model = _model([60, 60, 60, 60, 60, 60])
    model["loads-p_set"] = [{**r, "L": 60} for r in model["loads-p_set"]]
    got = _run(model, {"loadErrorPct": 5, "errorPersistence": 0.9, "errorCorrelation": 0.5, "seed": 3})
    assert sum(_p(got, name)[0] for name in got["outputs"]["series"]["generators-p"][0] if name != "snapshot") == pytest.approx(60)


def test_settlement_in_two_stages() -> None:
    """Gas sets both prices (50). Planned 80 MW, real 90 MW: everyone is paid 50 for both parts, and the bus is even."""
    model = _model([90.0] * 2, forecast=[80.0] * 2, coal={"committable": False, "p_min_pu": 0.0, "p_nom": 60.0})
    found = _run(model, {}, hours=2)["dayAhead"]
    by = {a["name"]: a for a in found["assets"]}
    assert by["gas"]["dayAheadRevenue"] == pytest.approx(20 * 50 * 2) and by["gas"]["realTimeRevenue"] == pytest.approx(10 * 50 * 2)
    assert by["gas"]["upMwh"] == pytest.approx(20) and by["coal"]["upMwh"] == pytest.approx(0, abs=1e-6)
    assert by["L"]["revenue"] == pytest.approx(-90 * 50 * 2)
    assert sum(a["revenue"] for a in found["assets"]) == pytest.approx(0.0, abs=1e-6)


def test_commitment_runs_have_prices() -> None:
    """Coal on at 60 of 100 MW is the marginal unit: 10/MWh, day-ahead and in real time."""
    found = _run(_model([60.0] * 6), {})["dayAhead"]
    assert found["priced"] and [s["priceRealTime"] for s in found["series"]] == pytest.approx([10.0] * 6)
    off = _run(_model([60.0] * 6), {"pricing": False})["dayAhead"]
    assert not off["priced"] and off["assets"][0]["revenue"] is None


@pytest.mark.parametrize("mode,coal_planned", [("known", 0.0), ("surprise", 120.0)])
def test_an_outage_is_known_ahead_or_not(mode: str, coal_planned: float) -> None:
    """Coal is out in hours 2 to 4 of 4 (from the start of hour 2). Planned as if it ran when nobody knows."""
    at = [s.isoformat() for s in _stamps(4)]
    model = _model([60.0] * 4, coal={"committable": False, "p_min_pu": 0.0}, **{
        "RAGNAROK_OutageSamples": [{"sample": 1, "component": "generators", "name": "coal", "start": at[2], "end": "2030-01-01T04:00:00", "share_out": 1.0}],
    })
    res = _run(model, {"outages": mode}, hours=4, outageSample=1)
    planned = {a["name"]: a for a in res["dayAhead"]["assets"]}
    assert planned["coal"]["dayAheadMwh"] == pytest.approx(120.0 + coal_planned)
    assert _p(res, "coal") == pytest.approx([60.0, 60.0, 0.0, 0.0], abs=1e-6)
    assert _p(res, "gas") == pytest.approx([0.0, 0.0, 60.0, 60.0], abs=1e-6)


# ── forecasts and settings ───────────────────────────────────────────────────


def test_the_error_model_has_the_stated_spread_and_memory() -> None:
    cfg = day_ahead.parse({"enabled": True, "errorPersistence": 0.8, "errorCorrelation": 0.36, "seed": 5})
    z = day_ahead.errors("load", [f"L{i}" for i in range(6)], np.ones(20_000), cfg)
    assert z.std() == pytest.approx(1.0, abs=0.05)
    assert np.corrcoef(z[1:, 0], z[:-1, 0])[0, 1] == pytest.approx(0.8, abs=0.02)
    assert np.corrcoef(z[:, 0], z[:, 1])[0, 1] == pytest.approx(0.36, abs=0.06)
    again = day_ahead.errors("load", ["L3"], np.ones(20_000), cfg)
    np.testing.assert_allclose(again[:, 0], z[:, 3])


@pytest.mark.parametrize("patch,word", [
    ({"loadErrorPct": -1}, "loadErrorPct"), ({"intervalHours": 0}, "intervalHours"), ({"errorPersistence": 2}, "errorPersistence"),
    ({"outages": "maybe"}, "outages"), ({"reserveHeldPct": 120}, "reserveHeldPct"),
])
def test_a_bad_setting_is_refused(patch: dict[str, Any], word: str) -> None:
    with pytest.raises(HTTPException, match=word) as error:
        _run(_model([60.0] * 6), patch)
    assert error.value.status_code == 400


def test_it_needs_rolling_windows() -> None:
    with pytest.raises(HTTPException, match="need rolling horizon"):
        _run(_model([60.0] * 6), {}, rollingConfig={"enabled": False})


def test_a_forecast_with_a_hole_is_refused() -> None:
    model = _model([60.0] * 6, forecast=[20.0] * 6)
    model[day_ahead.LOAD_SHEET].pop()
    with pytest.raises(HTTPException, match="has no value at"):
        _run(model, {})


def test_mt_is_solved_without_the_two_stages() -> None:
    """LT, MT and an MT made again during ST read the model once, with its own values."""
    from backend.market.structure.stages.chain import stages

    model = _model([60.0] * 48, forecast=[20.0] * 48)
    options = {"snapshotStart": 0, "snapshotCount": 48, "rollingConfig": {"enabled": True, "horizonHours": 24}, "dayAheadConfig": {"enabled": True}}
    prepared = stages.prepare({"model": model, "scenario": SCENARIO, "options": {**options, stages.OPTION_KEY: {"kind": stages.KIND}}})
    assert not prepared["options"]["dayAheadConfig"].get("enabled")


def test_a_plan_of_the_chain_is_followed_in_both_stages() -> None:
    """Perfect forecast: real time follows the plan of the reservoir as the rolling run does. The block is plain JSON."""
    from backend.tests.market.structure import test_chain_paths as chain

    model = chain._model(reservoir=True, plan=chain._storage_plan(170.0, method="target"))
    options = {"snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": True,
               "rollingConfig": {"enabled": True, "horizonHours": 50, "overlapHours": 0}}
    rolling = run_pypsa(model, SCENARIO, options)
    res = run_pypsa(model, SCENARIO, {**options, "dayAheadConfig": {"enabled": True, "intervalHours": 10}})
    assert res["dayAhead"]["cost"]["realTime"] == pytest.approx(res["dayAhead"]["cost"]["dayAhead"], rel=1e-4)
    for sheet in ("generators-p", "storage_units-state_of_charge", "stores-e"):
        old, new = ([sum(v for k, v in r.items() if isinstance(v, float)) for r in x["outputs"]["series"].get(sheet, [])] for x in (rolling, res))
        np.testing.assert_allclose(new, old, rtol=1e-4, atol=1e-3)
    json.dumps(res["dayAhead"], allow_nan=False)


def test_a_link_is_settled_at_each_of_its_buses() -> None:
    """Gas at a second bus reaches the load over a link with 80 % efficiency: 50/MWh there is 62.5/MWh here, and the link earns nothing."""
    model = _model([90.0] * 2, forecast=[80.0] * 2, coal={"committable": False, "p_min_pu": 0.0, "p_nom": 60.0}, gas={"bus": "g"})
    model["buses"].append({"name": "g"})
    model["links"] = [{"name": "pipe", "bus0": "g", "bus1": "b", "p_nom": 200.0, "efficiency": 0.8, "carrier": "gas"}]
    by = {a["name"]: a for a in _run(model, {}, hours=2)["dayAhead"]["assets"]}
    assert by["pipe"]["dayAheadMwh"] == pytest.approx(2 * 20 / 0.8) and by["pipe"]["realTimeMwh"] == pytest.approx(2 * 30 / 0.8)
    assert by["pipe"]["revenue"] == pytest.approx(0.0, abs=1e-6)
    assert by["L"]["revenue"] == pytest.approx(-62.5 * 90 * 2)
