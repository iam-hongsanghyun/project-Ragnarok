"""Rolling-horizon correctness.

Regression: storage with ``cyclic_state_of_charge=True`` (the default for the
system BESS) is incompatible with rolling horizon — cyclic forces each window to
return to its starting SOC, which makes the (shorter) trailing window infeasible.
PyPSA then silently leaves that window's results at zero, so the run output was
truncated to the earlier windows. The fix forces non-cyclic storage under rolling
so the carried-over ``state_of_charge_initial`` provides continuity.

Core cleanup step 5 (D10, B1): the builder no longer switches the cyclic flags off silently. A cyclic storage under
rolling horizon is REFUSED with the visible workbook step that writes the flags (``rolling.make_noncyclic``); the
terminal-SOC soft target is an explicit rolling option, default OFF, declared in the run notes; the window and the
overlap are given in hours and converted with the weights the run uses.
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

from backend.run.engine.results import run_pypsa
from backend.run.engine.rolling import make_noncyclic, parse_rolling_config, resolve_rolling


def _model_with_cyclic_storage() -> dict[str, list[dict[str, Any]]]:
    """1 bus; load 50 MW for the first window, 150 MW for the second. The gas
    generator caps at 100 MW, so the high second window can only be served by
    discharging storage charged earlier — which cyclic SOC forbids."""
    snaps = [f"2030-01-01T{h:02d}:00:00" for h in range(12)]
    load = [50.0] * 6 + [150.0] * 6
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas"}, {"name": "store"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "loads-p_set": [{"snapshot": snaps[i], "L": load[i]} for i in range(12)],
        "generators": [{"name": "G", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0}],
        "storage_units": [{
            "name": "S", "bus": "b", "carrier": "store", "p_nom": 100.0, "max_hours": 6.0,
            "efficiency_store": 1.0, "efficiency_dispatch": 1.0,
            "state_of_charge_initial": 600.0, "cyclic_state_of_charge": True, "marginal_cost": 0.1,
        }],
    }


def test_cyclic_storage_under_rolling_is_refused_with_the_visible_action() -> None:
    options = {
        "snapshotStart": 0, "snapshotCount": 12, "snapshotWeight": 1.0,
        "rollingConfig": {"enabled": True, "horizonSnapshots": 6, "overlapSnapshots": 0},
    }
    with pytest.raises(HTTPException) as err:
        run_pypsa(_model_with_cyclic_storage(), {"discountRate": 0.0, "carbonPrice": 0.0}, options)
    assert err.value.status_code == 400
    detail = str(err.value.detail)
    assert "cyclic_state_of_charge=true" in detail and "Make non-cyclic for rolling" in detail


def test_make_noncyclic_writes_the_flags_and_the_last_window_is_covered() -> None:
    model, changed = make_noncyclic(_model_with_cyclic_storage())
    assert changed == [{"sheet": "storage_units", "name": "S", "attribute": "cyclic_state_of_charge"}]
    assert model["storage_units"][0]["cyclic_state_of_charge"] is False
    assert _model_with_cyclic_storage()["storage_units"][0]["cyclic_state_of_charge"] is True  # input untouched
    options = {
        "snapshotStart": 0, "snapshotCount": 12, "snapshotWeight": 1.0,
        "rollingConfig": {"enabled": True, "horizonSnapshots": 6, "overlapSnapshots": 0},
    }
    result = run_pypsa(model, {"discountRate": 0.0, "carbonPrice": 0.0}, options)
    series = (result.get("outputs") or {}).get("series") or {}
    gp = series.get("generators-p") or []
    assert len(gp) == 12, "all 12 snapshots should be present"
    # The LAST window (snapshots 6–11, load 150 MW) must be served.
    last_window_gen = [float(gp[i].get("G", 0.0)) for i in range(6, 12)]
    assert all(v > 1e-6 for v in last_window_gen), f"last window was truncated: {last_window_gen}"


def test_horizon_and_overlap_are_hours_converted_with_the_run_weights() -> None:
    cfg = parse_rolling_config({"enabled": True, "horizonHours": 24, "overlapHours": 6})
    assert (cfg.horizon_hours, cfg.overlap_hours) == (24.0, 6.0)
    for step, horizon, overlap in ((1.0, 24, 6), (4.0, 6, 2), (0.5, 48, 12), (3.0, 8, 2)):
        r = resolve_rolling(cfg, step)
        assert (r.horizon_snapshots, r.overlap_snapshots) == (horizon, overlap)  # ceil(hours / step)
        assert r.step_snapshots == horizon - overlap
    # an old preset (counts) is unchanged by the weights
    old = parse_rolling_config({"enabled": True, "horizonSnapshots": 12, "overlapSnapshots": 2})
    assert resolve_rolling(old, 4.0) is old
    with pytest.raises(HTTPException):
        parse_rolling_config({"enabled": True, "horizonHours": 6, "overlapHours": 6})


def test_rolling_in_hours_solves_the_expected_number_of_windows() -> None:
    model, _ = make_noncyclic(_model_with_cyclic_storage())
    result = run_pypsa(model, {"discountRate": 0.0, "carbonPrice": 0.0}, {
        "snapshotStart": 0, "snapshotCount": 12, "rollingConfig": {"enabled": True, "horizonHours": 6, "overlapHours": 0},
    })
    roll = result["runMeta"]["rolling"]
    assert (roll["horizonSnapshots"], roll["horizonHours"], roll["windowCount"]) == (6, 6.0, 2)
    assert any("6 h window / 0 h overlap = 6 / 0 snapshots" in n for n in result["narrative"])


# ── RE7: soft terminal SOC on the last window ────────────────────────────────


def _model_flat_load(soc_initial: float = 200.0) -> dict[str, list[dict[str, Any]]]:
    """Flat 60 MW load, gas 10/MWh (cap 100), storage discharging at 0.1/MWh: with no terminal
    condition the storage dumps its whole 200 MWh because that is cheaper than gas."""
    snaps = [f"2030-01-01T{h:02d}:00:00" for h in range(12)]
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas"}, {"name": "store"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": 60.0}],
        "generators": [{"name": "G", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0}],
        "storage_units": [{
            "name": "S", "bus": "b", "carrier": "store", "p_nom": 50.0, "max_hours": 6.0,
            "efficiency_store": 1.0, "efficiency_dispatch": 1.0,
            "state_of_charge_initial": soc_initial, "cyclic_state_of_charge": False, "marginal_cost": 0.1,
        }],
    }


def _run(model: dict, **rolling: Any) -> dict:
    options = {
        "snapshotStart": 0, "snapshotCount": 12, "snapshotWeight": 1.0,
        "rollingConfig": {"enabled": True, "horizonSnapshots": 6, "overlapSnapshots": 0, **rolling},
    }
    return run_pypsa(model, {"discountRate": 0.0, "carbonPrice": 0.0}, options)


def _soc_series(result: dict) -> list[float]:
    series = (result.get("outputs") or {}).get("series") or {}
    rows = series.get("storage_units-state_of_charge") or []
    return [float(r.get("S", 0.0)) for r in rows]


def test_terminal_soc_is_an_explicit_option_default_off() -> None:
    assert parse_rolling_config({"enabled": True}).terminal_soc is False
    assert parse_rolling_config({"enabled": True, "terminalSoc": True}).terminal_soc is True


def test_terminal_soc_on_keeps_storage_from_draining_and_is_declared() -> None:
    result = _run(_model_flat_load(), terminalSoc=True)
    soc = _soc_series(result)
    assert len(soc) == 12
    assert soc[-1] >= 200.0 - 1e-3, f"storage drained at the end: {soc}"
    assert any("soft terminal SOC target" in n for n in result["narrative"])


def test_terminal_soc_off_by_default_drains_storage_and_says_so() -> None:
    result = _run(_model_flat_load())
    soc = _soc_series(result)
    assert soc[-1] < 1.0, f"expected the drain without a terminal target: {soc}"
    assert any("terminal SOC target off" in n for n in result["narrative"])


def test_terminal_soc_is_soft_when_load_needs_the_energy() -> None:
    """Hard terminal SOC (target 600) is infeasible in the cyclic-storage fixture; the soft one solves."""
    result = _run(make_noncyclic(_model_with_cyclic_storage())[0], terminalSoc=True)
    gp = ((result.get("outputs") or {}).get("series") or {}).get("generators-p") or []
    assert len(gp) == 12
    assert all(float(gp[i].get("G", 0.0)) > 1e-6 for i in range(6, 12))
    soc = _soc_series(result)
    assert soc[-1] < 600.0 - 1.0, "storage must be allowed to fall short of the target when the load needs it"


def test_terminal_soc_options_registered() -> None:
    from backend.run.queue.options import reference as ref
    from backend.run.queue.options import routes  # noqa: F401  (registers the options)

    paths = ref.documented_paths()
    assert {"options.rollingConfig.terminalSoc", "options.rollingConfig.terminalSocPenalty",
            "options.rollingConfig.horizonHours", "options.rollingConfig.overlapHours"} <= paths
    terminal = next(e for e in ref.all_entries() if e.path == "options.rollingConfig.terminalSoc")
    assert "default OFF" in terminal.meaning


# ── Calendar-month windows ───────────────────────────────────────────────────


def test_month_windows_tile_the_year_and_look_ahead() -> None:
    import pandas as pd

    from backend.run.engine.rolling import month_windows

    hours = pd.date_range("2025-01-01", periods=8760, freq="h")
    windows = month_windows(hours, 72)
    assert len(windows) == 12
    assert windows[0] == (0, 744, 816)
    assert windows[1] == (744, 1416, 1488)
    assert windows[-1] == (8016, 8760, 8760)
    assert sum(c - s for s, c, _ in windows) == 8760  # committed rows tile the run exactly once


def test_month_window_config_parses_and_resolves() -> None:
    cfg = resolve_rolling(parse_rolling_config({"enabled": True, "window": "month", "lookaheadDays": 3}), 1.0)
    assert (cfg.window_mode, cfg.lookahead_hours, cfg.lookahead_snapshots) == ("month", 72.0, 72)
    with pytest.raises(HTTPException):
        parse_rolling_config({"enabled": True, "window": "week"})
    with pytest.raises(HTTPException):
        parse_rolling_config({"enabled": True, "window": "month", "lookaheadDays": -1})


# ── Windows: one loop, stops at a failure ────────────────────────────────────


def _hourly(load: list[float], generators: list[dict[str, Any]], storage: dict[str, Any] | None = None) -> dict[str, Any]:
    snaps = [f"2030-01-01T{h:02d}:00:00" for h in range(len(load))]
    model: dict[str, Any] = {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas", "co2_emissions": 0.5}, {"name": "store"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(snaps, load)],
        "generators": [{"bus": "b", "carrier": "gas", **g} for g in generators],
    }
    if storage is not None:
        model["storage_units"] = [{"bus": "b", "carrier": "store", "cyclic_state_of_charge": False, **storage}]
    return model


def _solve(model: dict[str, Any], hours: int, options: dict[str, Any] | None = None, *, carbon: float = 0.0, **rolling: Any) -> dict[str, Any]:
    return run_pypsa(model, {"discountRate": 0.0, "carbonPrice": carbon}, {
        "snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0,
        "rollingConfig": {"enabled": True, "horizonHours": hours, "overlapHours": 0, **rolling}, **(options or {}),
    })


@pytest.mark.parametrize("total,horizon,overlap", [(12, 6, 0), (10, 4, 2), (10, 4, 1), (5, 8, 3)])
def test_fixed_windows_are_pypsas_and_commit_every_row_once(total: int, horizon: int, overlap: int) -> None:
    from backend.run.engine.rolling import fixed_windows

    windows = fixed_windows(total, horizon, overlap)
    assert [(s, e) for s, _, e in windows] == [(s, min(total, s + horizon)) for s in range(0, total, horizon - overlap)]
    assert [r for s, c, _ in windows for r in range(s, c)] == list(range(total))
    with pytest.raises(ValueError):
        fixed_windows(total, horizon, horizon)


def test_the_window_loop_gives_pypsas_rolling_horizon_result() -> None:
    import numpy as np

    from backend.run.engine.network import build_network
    from backend.run.engine.rolling import fixed_windows, optimize_windows

    load = [60, 90, 120, 70, 130, 140, 50, 80, 150, 110]
    model = _hourly(load, [{"name": "G", "p_nom": 100.0, "marginal_cost": 10.0, "ramp_limit_up": 0.4},
                           {"name": "P", "p_nom": 100.0, "marginal_cost": 90.0}],
                    {"name": "S", "p_nom": 30.0, "max_hours": 4.0, "efficiency_store": 0.9, "efficiency_dispatch": 0.9})
    nets = [build_network(model, {"discountRate": 0.0}, {"snapshotStart": 0, "snapshotCount": 10, "snapshotWeight": 1.0,
                                                         "enableLoadShedding": False})[0] for _ in range(2)]
    kw = dict(solver_name="highs", include_objective_constant=False, log_to_console=False)
    nets[0].optimize.optimize_with_rolling_horizon(horizon=4, overlap=2, **kw)
    assert optimize_windows(nets[1], fixed_windows(10, 4, 2), **kw) is None
    np.testing.assert_allclose(nets[1].generators_t.p, nets[0].generators_t.p, rtol=1e-9, atol=1e-7)
    np.testing.assert_allclose(nets[1].storage_units_t.state_of_charge, nets[0].storage_units_t.state_of_charge, rtol=1e-9, atol=1e-7)


_NO_SHED = {"enableLoadShedding": False}


def test_a_failed_window_stops_the_run_and_is_named() -> None:
    """Load 150 MW in the second of three 4 h windows, capacity 100 MW: no solution there, and the third window, which
    could be solved alone, is not solved from a state that never existed."""
    model = _hourly([80.0] * 4 + [150.0] * 4 + [80.0] * 4, [{"name": "G", "p_nom": 100.0, "marginal_cost": 10.0}])
    res = _solve(model, 4, _NO_SHED)
    out = [float(r.get("G", 0.0)) for r in res["outputs"]["series"]["generators-p"]]
    assert out == pytest.approx([80.0] * 4 + [0.0] * 8)
    assert [w["status"] for w in res["runMeta"]["rolling"]["windows"]] == ["solved", "failed", "notSolved"]
    note = next(n for n in res["narrative"] if "stopped at window" in n)
    assert "window 2 of 3 (2030-01-01T04:00:00 to 2030-01-01T07:00:00)" in note and "infeasible" in note
    assert "valid up to 2030-01-01T03:00:00" in note
    with pytest.raises(HTTPException) as err:
        _solve(model, 4, {**_NO_SHED, "solveAcceptance": "strict"})
    assert "stopped at window 2 of 3" in str(err.value.detail)


def test_a_failed_first_window_is_an_error_not_an_empty_run() -> None:
    model = _hourly([150.0] * 4 + [80.0] * 4, [{"name": "G", "p_nom": 100.0, "marginal_cost": 10.0}])
    with pytest.raises(HTTPException) as err:
        _solve(model, 4, _NO_SHED)
    assert "stopped at window 1 of 2" in str(err.value.detail)


def test_a_failed_month_window_stops_the_run() -> None:
    import pandas as pd

    stamps = pd.date_range("2030-01-30", "2030-03-02 23:00", freq="D")
    model = _hourly([80.0], [{"name": "G", "p_nom": 100.0, "marginal_cost": 10.0}])
    labels = [t.isoformat() for t in stamps]
    model["snapshots"] = [{"snapshot": s} for s in labels]
    model["loads-p_set"] = [{"snapshot": s, "L": 150.0 if t.month == 2 else 80.0} for s, t in zip(labels, stamps)]
    res = _solve(model, 4, _NO_SHED, window="month")
    assert [w["status"] for w in res["runMeta"]["rolling"]["windows"]] == ["solved", "failed", "notSolved"]


# ── Maintenance ──────────────────────────────────────────────────────────────


def test_maintainable_units_are_refused_under_rolling() -> None:
    """One 3 h outage a run became one per window: 9 h over three windows."""
    gens = [{"name": "G", "p_nom": 100.0, "marginal_cost": 10.0, "maintainable": True, "maintenance_duration": 3, "maintenance_events": 1},
            {"name": "H", "p_nom": 100.0, "marginal_cost": 50.0}]
    model = _hourly([80.0] * 12, gens)
    with pytest.raises(HTTPException) as err:
        _solve(model, 4, _NO_SHED)
    assert err.value.status_code == 400
    assert "generators G" in str(err.value.detail) and "Relax maintenance" in str(err.value.detail)
    single = _solve(model, 4, _NO_SHED, enabled=False)
    assert single["maintenance"]["units"][0]["hoursInMaintenance"] == pytest.approx(3.0)


# ── Automatic end-of-run penalty ─────────────────────────────────────────────


def _short_of_capacity() -> dict[str, Any]:
    """Load 100 MW, generator 90 MW, 200 MWh stored. The first 6 h window empties the storage (it looks free), so the
    second lacks 6 h x 10 MW = 60 MWh whatever it does."""
    return _hourly([100.0] * 12, [{"name": "G", "p_nom": 90.0, "marginal_cost": 10.0}],
                   {"name": "S", "p_nom": 50.0, "max_hours": 10.0, "efficiency_store": 1.0, "efficiency_dispatch": 1.0,
                    "state_of_charge_initial": 200.0, "marginal_cost": 0.1})


def test_the_auto_penalty_never_sheds_load_to_fill_storage() -> None:
    res = _solve(_short_of_capacity(), 6, {"enableLoadShedding": True, "loadSheddingCost": 10_000.0}, terminalSoc=True)
    shed = sum(float(v) for r in res["outputs"]["series"]["generators-p"] for k, v in r.items() if "load shedding" in k)
    assert shed == pytest.approx(60.0, abs=1e-4)  # it was 260: 200 MWh more, to refill the storage
    assert any("penalty 20/MWh" in n for n in res["narrative"])


@pytest.mark.parametrize("cost,voll,carbon,efficiency,expected", [
    (10.0, 10_000.0, 0.0, 1.0, 20.0),         # 2 x the dearest real cost, shedding left out
    (10.0, 10_000.0, 100.0, 1.0, 120.0),      # 2 x (10 + 100/t x 0.5 t/MWh): the carbon price is part of the cost
    (80.0, 100.0, 0.0, 0.5, 45.0),            # capped at 0.9 x 0.5 x 100: one stored MWh serves half a MWh of load
])
def test_auto_penalty_lies_between_the_dearest_cost_and_lost_load(cost: float, voll: float, carbon: float, efficiency: float, expected: float) -> None:
    from backend.run.engine.network import build_network
    from backend.run.engine.rolling import auto_terminal_penalty

    model = _short_of_capacity()
    model["generators"][0]["marginal_cost"] = cost
    model["storage_units"][0]["efficiency_dispatch"] = efficiency
    n, _ = build_network(model, {"discountRate": 0.0, "carbonPrice": carbon}, {
        "snapshotStart": 0, "snapshotCount": 12, "snapshotWeight": 1.0, "enableLoadShedding": True, "loadSheddingCost": voll})
    assert auto_terminal_penalty(n) == pytest.approx(expected, rel=1e-9)
