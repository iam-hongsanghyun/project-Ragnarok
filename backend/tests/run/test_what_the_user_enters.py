"""Choices that used to be fixed in the engine: each is a setting now, checked against a value worked out by hand."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
from fastapi import HTTPException

from backend.run.engine import day_ahead, day_ahead_config
from backend.run.engine.emission_charges import pollutants
from backend.run.engine.network import build_network
from backend.run.engine.network.time_units import ramp_config_rows
from backend.run.engine.option_problems import option_problems
from backend.run.engine.pathway import parse_pathway_config
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.dispatch import electricity_bus_scope
from backend.run.engine.results.mga import _mga_dimensions
from backend.run.engine.rolling import (
    fixed_windows,
    month_windows,
    parse_rolling_config,
    resolve_rolling,
    rolling_windows,
)

SNAPS = [f"2030-01-01T0{h}:00:00" for h in range(4)]


def _model(**sheets: Any) -> dict[str, Any]:
    return {"snapshots": [{"snapshot": s} for s in SNAPS], "buses": [{"name": "b"}], "carriers": [{"name": "gas"}],
            "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 100, "marginal_cost": 10}],
            "loads": [{"name": "L", "bus": "b", "p_set": 150}], **sheets}


# ── periods ──────────────────────────────────────────────────────────────────


def test_a_social_discount_rate_sets_the_weights_of_the_periods() -> None:
    periods = [{"period": 2032, "yearsWeight": 3, "objectiveWeight": 9}, {"period": 2030, "yearsWeight": 2, "objectiveWeight": 9}]
    cfg = parse_pathway_config({"enabled": True, "periods": periods, "socialDiscountRate": 0.1})
    by_hand = [1 + 1 / 1.1, 1 / 1.1**2 + 1 / 1.1**3 + 1 / 1.1**4]
    np.testing.assert_allclose([p.objective_weight for p in cfg.periods], by_hand, rtol=1e-12)
    zero = parse_pathway_config({"enabled": True, "periods": periods, "socialDiscountRate": 0})
    assert [p.objective_weight for p in zero.periods] == [2.0, 3.0]
    below = parse_pathway_config({"enabled": True, "periods": periods, "socialDiscountRate": -0.5})
    np.testing.assert_allclose([p.objective_weight for p in below.periods], [1 + 2, 4 + 8 + 16], rtol=1e-12)
    typed = parse_pathway_config({"enabled": True, "periods": periods})
    assert [p.objective_weight for p in typed.periods] == [9.0, 9.0] and typed.social_discount_rate is None


def test_options_that_cannot_be_read_are_named() -> None:
    said = option_problems({
        "pathwayConfig": {"enabled": True, "periods": [{"period": "soon"}, {"period": 2030, "yearsWeight": "x"}], "socialDiscountRate": -1},
        "samplingConfig": {"enabled": True, "mode": "randomly", "blockSize": 0}, "solverType": "fast",
    })
    assert len(said) == 6
    assert option_problems({"pathwayConfig": {"enabled": False, "periods": [{"period": "soon"}]}, "samplingConfig": {"mode": "randomly"}}) == []


# ── windows ──────────────────────────────────────────────────────────────────


def test_windows_start_at_the_anchor_and_settle_every_row_once() -> None:
    """72 hourly rows from Wednesday 00:00, 24 h step and 6 h overlap, anchor on another day at 06:00: starts 0, 6, 30, 54."""
    snaps = pd.date_range("2030-01-02", periods=72, freq="h")
    cfg = resolve_rolling(parse_rolling_config({"enabled": True, "horizonHours": 30, "overlapHours": 6, "windowAnchor": "2030-02-10T06:00"}), 1.0, start=snaps[0])
    assert rolling_windows(cfg, snaps) == [(0, 6, 12), (6, 30, 36), (30, 54, 60), (54, 72, 72)]
    plain = resolve_rolling(parse_rolling_config({"enabled": True, "horizonHours": 30, "overlapHours": 6}), 1.0, start=snaps[0])
    assert rolling_windows(plain, snaps) == fixed_windows(72, 30, 6) == [(0, 24, 30), (24, 48, 54), (48, 72, 72)]


def test_a_month_may_start_on_another_day() -> None:
    days = pd.date_range("2030-01-01", periods=90, freq="D")  # to 31 March
    assert month_windows(days, 2, 6) == [(0, 5, 7), (5, 36, 38), (36, 64, 66), (64, 90, 90)]  # 6 Jan, 6 Feb, 6 Mar
    with pytest.raises(HTTPException, match="1 to 28"):
        parse_rolling_config({"window": "month", "monthStartDay": 29})
    with pytest.raises(HTTPException, match="not a date"):
        parse_rolling_config({"windowAnchor": "monday"})


def test_an_anchored_run_solves_the_windows_it_reports() -> None:
    out = run_pypsa(_model(generators=[{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 200, "marginal_cost": 10}]), {}, {
        "rollingConfig": {"enabled": True, "horizonHours": 2, "overlapHours": 0, "windowAnchor": "2030-01-01T01:00"}})
    windows = out["runMeta"]["rolling"]["windows"]
    assert [w["acceptedCount"] for w in windows] == [1, 2, 1] and all(w["status"] == "solved" for w in windows)
    np.testing.assert_allclose(out["runMeta"]["totalCost"], 4 * 150 * 10, rtol=1e-9)


# ── lost load by bus ─────────────────────────────────────────────────────────


def test_lost_load_has_the_cost_and_the_permission_of_its_bus() -> None:
    """Three buses of 150 MW with 100 MW each: 50 MW are lost at a (500) and at b (the 2000 of the run); c has a dear unit instead."""
    model = _model(
        buses=[{"name": "a", "load_shedding_cost": 500}, {"name": "b"}, {"name": "c", "load_shedding": False}],
        generators=[{"name": f"g{x}", "bus": x, "carrier": "gas", "p_nom": 100, "marginal_cost": 10} for x in "abc"]
        + [{"name": "dear", "bus": "c", "carrier": "gas", "p_nom": 100, "marginal_cost": 9000}],
        loads=[{"name": f"L{x}", "bus": x, "p_set": 150} for x in "abc"])
    n, notes = build_network(model, {}, {"enableLoadShedding": True, "loadSheddingCost": 2000})
    n.optimize(solver_name="highs")
    np.testing.assert_allclose(n.objective, 4 * (3 * 100 * 10 + 50 * (500 + 2000 + 9000)), rtol=1e-9)
    assert any("a 500" in x for x in notes) and any("load_shedding is false): c" in x for x in notes)


def test_a_water_bus_sheds_only_when_it_says_so() -> None:
    for flag, count in ((None, 1), (True, 2)):
        n, _ = build_network(_model(buses=[{"name": "b"}, {"name": "w", "unit": "m3/h", "load_shedding": flag}]), {}, {"enableLoadShedding": True})
        assert int(n.generators["carrier"].eq("LoadShedding").sum()) == count


# ── by carrier ───────────────────────────────────────────────────────────────


def test_a_default_ramp_applies_to_the_carriers_that_are_named() -> None:
    model = {"generators": [{"name": n, "carrier": n} for n in ("coal", "gas", "wind")]}
    cfg = {"enabled": True, "rampLimitUp": 1.5, "rampLimitDown": 2, "appliesTo": "thermal"}
    assert [r["name"] for r in ramp_config_rows(model, cfg) if r["attribute"] == "ramp_limit_up"] == ["coal", "gas"]
    assert [(r["name"], r["value"]) for r in ramp_config_rows(model, {**cfg, "carriers": ["wind", "coal"]}) if r["attribute"] == "ramp_limit_up"] == [("coal", 1.5), ("wind", 1.5)]


def test_a_forecast_error_for_any_carrier() -> None:
    n = pypsa.Network()
    n.set_snapshots(pd.DatetimeIndex(SNAPS))
    n.add("Bus", "b")
    n.add("Generator", ["w", "s", "tide", "coal"], bus="b", carrier=["wind", "solar", "tidal", "coal"], p_nom=100.0)
    for name in ("w", "s", "tide"):
        n.generators_t.p_max_pu[name] = 0.5
    cfg = day_ahead_config.parse({"enabled": True, "windErrorPct": 10, "solarErrorPct": 20, "carrierErrorPct": {"tidal": 5, "solar": 0}, "errorPersistence": 0.9, "errorCorrelation": 0.5})
    assert day_ahead.error_groups(n, cfg) == [("wind", 0.1, ["w"]), ("solar", 0.0, ["s"]), ("tidal", 0.05, ["tide"])]
    _load, share = day_ahead.forecasts(n, {}, cfg)
    hours = np.ones(4)
    np.testing.assert_allclose(share["tide"], 0.5 * (1 + 0.05 * day_ahead.errors("tidal", ["tide"], hours, cfg)[:, 0]), rtol=1e-12)
    np.testing.assert_allclose(share["s"], 0.5, rtol=0)
    assert "coal" not in share
    with pytest.raises(ValueError, match="carrierErrorPct of tidal"):
        day_ahead_config.parse({"enabled": True, "carrierErrorPct": {"tidal": -5}})


def test_a_carrier_says_that_its_buses_are_electric() -> None:
    model = _model(buses=[{"name": "b", "carrier": "HVAC"}, {"name": "h", "carrier": "heat"}], carriers=[{"name": "gas"}, {"name": "HVAC", "electricity": True}, {"name": "heat"}])
    n, _ = build_network(model, {}, {})
    assert electricity_bus_scope(n) == {"b"}
    model["carriers"][1].pop("electricity")
    assert electricity_bus_scope(build_network(model, {}, {})[0]) is None  # by name none of them is


def test_pollutant_factors_per_gigajoule_and_mmbtu() -> None:
    """1 GJ is 1/3.6 MWh and 1 MMBtu 0.29307107 MWh: 100 g/GJ = 360 g/MWh, 1 lb/MMBtu = 0.45359237 / 0.29307107 kg/MWh."""
    np.testing.assert_allclose(100 * pollutants.UNITS["g/GJ_fuel"][1], 360e-6, rtol=1e-12)
    np.testing.assert_allclose(pollutants.UNITS["lb/MMBtu_fuel"][1], 0.45359237e-3 / 0.29307107, rtol=1e-7)
    assert pollutants.UNITS["kg/MWh_electric"] == ("electric", 1e-3)


def test_alternatives_can_be_sought_over_processes() -> None:
    n = pypsa.Network()
    n.add("Bus", ["a", "b"])
    n.add("Process", "p", bus0="a", bus1="b", rate0=-1.0, rate1=0.5, p_nom_extendable=True)
    dims = _mga_dimensions(n, {"conversion": {"component": "Process"}}, [])
    assert dims["conversion"]["Process"]["p_nom"].to_dict() == {"p": 1.0}
