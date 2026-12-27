"""Edge combination and boundary tests across SCLOPF, rolling horizon, start-cost tiers, Force-LP, and 8,760h scale.

Covers three areas:
1. **SCLOPF (N-1) + Rolling Horizon**: meshed 3-bus triangle with binding L3->L1 contingency across
   12 snapshots / 3 rolling windows (horizon=6, overlap=2). Verifies the explicit HTTP 400 refusal
   of combining SCLOPF with rolling horizon, and independently verifies both single-solve SCLOPF
   (exact N-1 redispatch and post-contingency feasibility on every snapshot) and unconstrained rolling
   horizon (window coverage, no NaN line flows, N-1 insecurity at peak).
2. **Hot / Warm / Cold Start-Up Cost Tiers (`RAGNAROK_StartCosts`)**: exact multi-tier pricing within
   a single window against hand calculation, rolling-horizon HTTP 400 refusal (including when paired
   with Force-LP and month windows), pre-horizon offline carry-over via ``down_time_before``, and
   Force-LP relaxation behavior under both ``forceLp=True`` and ``linearizedUnitCommitment=True``.
3. **Full-Year 8,760-Hour Solve Benchmark & Scale Regression**: deterministic multi-carrier 3-bus
   network (``solar``, ``wind``, ``gas``, ``coal``, ``battery``) solved with HiGHS under
   ``OMP_NUM_THREADS=1``, asserting runtime < 45.0 s, exact snapshot/hour counts, exact hourly
   energy balance across all 8,760 hours, and clean SQLite run-store save/load + KPI computation
   under ``tmp_path``.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from numpy.testing import assert_allclose

from backend.app.composites import results as plant_results_mod
from backend.component.generation.plants import startcosts as sc
from backend.results.results.analytics.kpis.kpis import (
    _converted_carriers,
    _storage_carriers,
    compute_kpis,
    electricity_load_mw,
)
from backend.results.results.history import run_store
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.statistics_query import network_from_outputs
from backend.run.engine.run_modes import mode_conflicts, read_run_modes
from backend.tests._plants_fixtures import SCENARIO as PLANT_SCENARIO
from backend.tests._plants_fixtures import add_plant, grid, stamps
from backend.tests._plants_fixtures import bundle as plant_bundle

# ── Shared deterministic helpers ────────────────────────────────────────────────────────────────


def _three_bus_n1_model(n_snapshots: int = 12, seed: int = 42) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
    """Build a meshed 3-bus triangle where an L3 outage binds L1 at 110 MW.

    Algorithm (equal reactance x = 0.1 on L1, L2, L3; gA at A costs 20, gB at B costs 40):
        With loads LB_t at B and LC_t at C (LB_t + LC_t > 110 and LC_t <= 150):
        $$ P_{A,t}^{\\text{uncon}} = L_{B,t} + L_{C,t}, \\qquad P_{A,t}^{\\text{N-1}} = \\min(110,\\, L_{B,t} + L_{C,t}) $$
        ASCII: unconstrained puts all load on gA; under L3 outage all of gA flows on L1 (s_nom=110),
        forcing P_B = max(0, D_t - 110) at cost +20 EUR/MWh over gA.
    """
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2025-01-01T00:00:00", periods=n_snapshots, freq="h")
    stamps_iso = [ts.isoformat() for ts in idx]

    # Every snapshot has total demand > 110 MW and LC <= 150 MW, so L3 outage binds L1 on every window.
    lb = np.round(rng.uniform(35.0, 50.0, size=n_snapshots), 2)
    lc = np.round(rng.uniform(95.0, 125.0, size=n_snapshots), 2)
    # Guarantee a clear peak snapshot in the second window.
    lb[5] = 50.0
    lc[5] = 125.0

    model: dict[str, Any] = {
        "buses": [
            {"name": "A", "v_nom": 380.0, "carrier": "AC"},
            {"name": "B", "v_nom": 380.0, "carrier": "AC"},
            {"name": "C", "v_nom": 380.0, "carrier": "AC"},
        ],
        "snapshots": [{"snapshot": s} for s in stamps_iso],
        "carriers": [
            {"name": "gas", "co2_emissions": 0.4, "renewable": False},
            {"name": "peaker", "co2_emissions": 0.55, "renewable": False},
        ],
        "generators": [
            {"name": "gA", "bus": "A", "carrier": "gas", "p_nom": 300.0, "marginal_cost": 20.0},
            {"name": "gB", "bus": "B", "carrier": "peaker", "p_nom": 300.0, "marginal_cost": 40.0},
        ],
        "lines": [
            {"name": "L1", "bus0": "A", "bus1": "B", "x": 0.1, "s_nom": 110.0},
            {"name": "L2", "bus0": "B", "bus1": "C", "x": 0.1, "s_nom": 200.0},
            {"name": "L3", "bus0": "A", "bus1": "C", "x": 0.1, "s_nom": 200.0},
        ],
        "loads": [
            {"name": "LB", "bus": "B", "p_set": float(lb[0])},
            {"name": "LC", "bus": "C", "p_set": float(lc[0])},
        ],
        "loads-p_set": [
            {"snapshot": s, "LB": float(b), "LC": float(c)} for s, b, c in zip(stamps_iso, lb, lc, strict=True)
        ],
    }
    return model, lb, lc


def _ccgt_tiers_model(
    load: list[float],
    spec: dict[str, Any],
    *,
    step_hours: float = 1.0,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Create a committable CCGT plant model using the real composite builder."""
    base_spec = {
        "pNom": 58.0,
        "committable": True,
        "gasPrice": 30.0,
        "params": {"ccgt.min_up_time": 1, "ccgt.min_down_time": 1, "ccgt.vom": 0},
    }
    m = grid(len(load))
    ts = stamps(len(load))
    m["snapshots"] = [
        {"snapshot": s, "objective": step_hours, "stores": step_hours, "generators": step_hours} for s in ts
    ]
    m["loads-p_set"] = [{"snapshot": s, "demand": float(v)} for s, v in zip(ts, load, strict=True)]
    return add_plant(m, "ccgt", {**base_spec, **spec})


# Exact CCGT parameters matching backend/tests/component/generation/test_plants_extras.py
_P_EL = 58.0
_TIERS = {
    "startCostHot": 60.0,
    "startCostWarm": 120.0,
    "startWarmAfterHours": 2.0,
    "startCostCold": 200.0,
    "startColdAfterHours": 4.0,
}
_NO_START = {"startCostHot": 0.0}


def _series_df(result: dict[str, Any], sheet: str) -> pd.DataFrame:
    rows = result["outputs"]["series"][sheet]
    df = pd.DataFrame(rows).set_index("snapshot")
    return df.apply(pd.to_numeric, errors="coerce")


def _total_dispatch_cost(result: dict[str, Any], prices: dict[str, float]) -> float:
    gen_p = _series_df(result, "generators-p")
    return float(sum(gen_p[name].sum() * mc for name, mc in prices.items()))


# ── 1. SCLOPF (N-1) + Rolling Horizon ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "rolling_cfg",
    [
        {"enabled": True, "horizonSnapshots": 6, "overlapSnapshots": 2},
        {"enabled": True, "window": "month", "lookaheadDays": 1},
    ],
)
def test_sclopf_plus_rolling_horizon_refused_cleanly(rolling_cfg: dict[str, Any]) -> None:
    """SCLOPF + rolling horizon is explicitly refused with HTTP 400 in both fixed and month window modes."""
    model, _, _ = _three_bus_n1_model(n_snapshots=12, seed=42)
    options = {
        "securityConstrainedConfig": {"enabled": True},
        "rollingConfig": rolling_cfg,
    }

    conflicts = mode_conflicts(read_run_modes(options))
    assert any("sclopf" in c.lower() and "rolling" in c.lower() for c in conflicts)

    with pytest.raises(HTTPException) as exc:
        run_pypsa(model, {"discountRate": 0.05}, options)
    assert exc.value.status_code == 400
    detail = exc.value.detail.lower()
    assert "sclopf" in detail and "rolling horizon" in detail


def test_sclopf_single_solve_vs_unconstrained_rolling_horizon() -> None:
    """Verify single-solve SCLOPF (N-1 secure across all 12 hours) and unconstrained rolling independently.

    Analytical expectation for each snapshot t with total demand D_t = LB_t + LC_t > 110 MW:
        - Unconstrained rolling (3 windows: [0..6), [4..10), [8..12)): gA serves all D_t at 20 EUR/MWh;
          total cost = sum_t 20 * D_t. L3 outage overloads L1 to D_t > 110 MW (N-1 insecure).
        - SCLOPF: L3 outage caps gA at 110 MW, forcing gB = D_t - 110 MW at 40 EUR/MWh;
          total cost = sum_t (20 * 110 + 40 * (D_t - 110)) = unconstrained + 20 * sum_t (D_t - 110).
    """
    model, lb, lc = _three_bus_n1_model(n_snapshots=12, seed=42)
    demand = lb + lc
    expected_uncon_cost = float(np.sum(20.0 * demand))
    expected_sclopf_cost = float(np.sum(20.0 * 110.0 + 40.0 * (demand - 110.0)))
    assert expected_sclopf_cost > expected_uncon_cost

    # 1a. Single-solve SCLOPF over all 12 snapshots.
    sclopf_opts = {"securityConstrainedConfig": {"enabled": True}}
    res_sclopf = run_pypsa(model, {"discountRate": 0.05}, sclopf_opts)
    assert res_sclopf["securityConstrained"]["enabled"] is True
    assert res_sclopf["securityConstrained"]["branchCount"] == 3

    gen_sclopf = _series_df(res_sclopf, "generators-p")
    assert_allclose(gen_sclopf["gA"].to_numpy(), np.full(12, 110.0), rtol=1e-6, atol=1e-5)
    assert_allclose(gen_sclopf["gB"].to_numpy(), demand - 110.0, rtol=1e-6, atol=1e-5)
    sclopf_cost = _total_dispatch_cost(res_sclopf, {"gA": 20.0, "gB": 40.0})
    assert_allclose(sclopf_cost, expected_sclopf_cost, rtol=1e-6, atol=1e-4)

    # Verify N-1 post-contingency thermal feasibility on every single snapshot via PyPSA lpf_contingency.
    # PyPSA's lpf_contingency solves DC power flow from generators_t.p_set, so copy the solved dispatch.
    net_sclopf = network_from_outputs(model, {"discountRate": 0.05}, sclopf_opts, res_sclopf["outputs"])
    net_sclopf.generators_t.p_set = net_sclopf.generators_t.p.copy()
    s_nom = net_sclopf.lines["s_nom"].to_dict()
    for snap in net_sclopf.snapshots:
        df_c = net_sclopf.lpf_contingency(snapshots=snap)
        for col in df_c.columns:
            if col == "base":
                continue
            for (comp, name), flow in df_c[col].items():
                if (comp, name) == col:
                    continue
                assert abs(float(flow)) <= s_nom[name] + 1e-4, (
                    f"SCLOPF violated {name} at {snap} under outage {col}: {flow:.3f} > {s_nom[name]}"
                )

    # 1b. Unconstrained rolling horizon (12 snapshots, horizon=6, overlap=2 -> 3 windows).
    rolling_opts = {"rollingConfig": {"enabled": True, "horizonSnapshots": 6, "overlapSnapshots": 2}}
    res_roll = run_pypsa(model, {"discountRate": 0.05}, rolling_opts)
    roll_meta = res_roll["rolling"]
    assert roll_meta["enabled"] is True
    assert roll_meta["windowCount"] == 3
    assert all(w["status"] == "solved" for w in roll_meta["windows"])

    # Confirm no NaN line flows outside the final window (guards keep_results_outside_window).
    lines_p0 = _series_df(res_roll, "lines-p0")
    assert lines_p0.shape == (12, 3)
    assert not lines_p0.isna().any().any()

    gen_roll = _series_df(res_roll, "generators-p")
    assert_allclose(gen_roll["gA"].to_numpy(), demand, rtol=1e-6, atol=1e-5)
    assert_allclose(gen_roll["gB"].to_numpy(), np.zeros(12), atol=1e-5)
    roll_cost = _total_dispatch_cost(res_roll, {"gA": 20.0, "gB": 40.0})
    assert_allclose(roll_cost, expected_uncon_cost, rtol=1e-6, atol=1e-4)
    assert sclopf_cost > roll_cost

    # Confirm unconstrained rolling dispatch IS N-1 insecure at peak (snapshot 5: D=175 > 110).
    net_roll = network_from_outputs(model, {"discountRate": 0.05}, rolling_opts, res_roll["outputs"])
    net_roll.generators_t.p_set = net_roll.generators_t.p.copy()
    peak_snap = net_roll.snapshots[5]
    df_uncon_peak = net_roll.lpf_contingency(snapshots=peak_snap)
    l1_after_l3 = abs(float(df_uncon_peak[("Line", "L3")].loc[("Line", "L1")]))
    assert l1_after_l3 == pytest.approx(175.0, rel=1e-5)
    assert l1_after_l3 > s_nom["L1"]


def test_sclopf_branch_outage_subset_l3_matches_full_set() -> None:
    """Restricting SCLOPF branchOutages to only L3 produces the exact same binding redispatch.

    Verifies both ``securityConstrained.branchCount`` and the narrative note report ``1``,
    and that ``include_objective_constant`` is forwarded via ``model_kwargs`` with no FutureWarning.
    """
    import warnings

    model, lb, lc = _three_bus_n1_model(n_snapshots=12, seed=42)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res_sub = run_pypsa(
            model,
            {"discountRate": 0.05},
            {"securityConstrainedConfig": {"enabled": True, "branchOutages": ["L3"]}},
        )
    assert not [
        w for w in caught
        if issubclass(w.category, FutureWarning) and "include_objective_constant" in str(w.message)
    ]
    assert res_sub["securityConstrained"]["enabled"] is True
    assert any("1 passive branch(es)" in note for note in res_sub["narrative"])
    assert res_sub["securityConstrained"]["branchCount"] == 1
    gen_sub = _series_df(res_sub, "generators-p")
    assert_allclose(gen_sub["gA"].to_numpy(), np.full(12, 110.0), rtol=1e-6, atol=1e-5)
    assert_allclose(gen_sub["gB"].to_numpy(), (lb + lc) - 110.0, rtol=1e-6, atol=1e-5)


# ── 2. Hot / Warm / Cold Start-Up Cost Tiers: Single Window, Rolling Refusal & Force-LP ─────────


def test_start_cost_all_three_tiers_in_single_window_match_hand_calc() -> None:
    """Single window containing hot (1h off), warm (2h off), and cold (4h off) starts prices every tier exactly.

    Schedule (13 snapshots, up_time_before=1):
        t=0: on (58), t=1: off, t=2: on [HOT],
        t=3..4: off (2h), t=5: on [WARM],
        t=6..9: off (4h), t=10: on [COLD], t=11..12: on.
    Expected total start cost = (60 + 120 + 200) * 58 = 22,040 EUR.
    Expected native hot cost  = 3 * 60 * 58            = 10,440 EUR.
    Expected tier increment   = (60 + 140) * 58        = 11,600 EUR.
    """
    load = [58.0, 0.0, 58.0, 0.0, 0.0, 58.0, 0.0, 0.0, 0.0, 0.0, 58.0, 58.0, 58.0]
    m_tiers, _ = _ccgt_tiers_model(load, _TIERS)
    m_zero, _ = _ccgt_tiers_model(load, _NO_START)

    res_tiers = run_pypsa(m_tiers, PLANT_SCENARIO, {})
    res_zero = run_pypsa(m_zero, PLANT_SCENARIO, {})

    # Extract total system cost from result summary or objective term comparison.
    net_t, _ = build_network(m_tiers, PLANT_SCENARIO, {})
    net_z, _ = build_network(m_zero, PLANT_SCENARIO, {})
    from backend.app.hook_registry import module_hooks as mh

    extra_t = mh.compose_constraints(mh.RunContext(model=m_tiers, options={}, notes=[], network=net_t))
    extra_z = mh.compose_constraints(mh.RunContext(model=m_zero, options={}, notes=[], network=net_z))
    s_t, c_t = net_t.optimize(solver_name="highs", extra_functionality=extra_t, include_objective_constant=False, log_to_console=False)
    s_z, c_z = net_z.optimize(solver_name="highs", extra_functionality=extra_z, include_objective_constant=False, log_to_console=False)
    assert (s_t, c_t) == ("ok", "optimal") and (s_z, c_z) == ("ok", "optimal")

    assert_allclose(float(net_t.objective) - float(net_z.objective), (60.0 + 120.0 + 200.0) * _P_EL, rtol=1e-7)
    assert_allclose(sc.tier_increment(net_t, sc.read_plans(m_tiers)), (60.0 + 140.0) * _P_EL, rtol=1e-7)

    # Verify reported plant results from the full run_pypsa pipeline.
    plant_out = plant_results_mod.plant_results(plant_bundle(m_tiers, res_tiers))["plants"][0]
    sc_out = plant_out["startCosts"]
    assert sc_out["starts"] == {"hot": 1, "warm": 1, "cold": 1}
    assert_allclose(sc_out["startCost"], 380.0 * _P_EL, rtol=1e-7)
    assert_allclose(sc_out["nativeStartUpCost"], 180.0 * _P_EL, rtol=1e-7)
    assert_allclose(sc_out["tierIncrement"], 200.0 * _P_EL, rtol=1e-7)

    # Cost breakdown in run_pypsa includes the warm/cold surcharge term.
    surcharge_terms = [
        item["value"] for item in res_tiers.get("costBreakdown", []) if "warm / cold" in str(item.get("label", "")).lower()
    ]
    assert len(surcharge_terms) == 1
    assert_allclose(surcharge_terms[0], 200.0 * _P_EL, rtol=1e-7)
    assert res_zero.get("costBreakdown") is not None


@pytest.mark.parametrize(
    "extra_opts",
    [
        {"rollingConfig": {"enabled": True, "horizonSnapshots": 6, "overlapSnapshots": 2}},
        {"rollingConfig": {"enabled": True, "window": "month", "lookaheadDays": 1}},
        {
            "rollingConfig": {"enabled": True, "horizonSnapshots": 6, "overlapSnapshots": 2},
            "linearizedUnitCommitment": True,
        },
        {
            "rollingConfig": {"enabled": True, "horizonSnapshots": 6, "overlapSnapshots": 2},
            "forceLp": True,
        },
    ],
)
def test_start_cost_tiers_refused_with_rolling_horizon_in_run_pypsa(extra_opts: dict[str, Any]) -> None:
    """RAGNAROK_StartCosts is refused (HTTP 400) under rolling horizon even when combined with Force-LP."""
    load = [58.0, 0.0, 0.0, 58.0, 0.0, 0.0, 0.0, 0.0, 58.0, 58.0, 58.0, 58.0]
    m_tiers, _ = _ccgt_tiers_model(load, _TIERS)
    # Fix the composite's extendable gas-supply generator so run_pypsa reaches the RAGNAROK_StartCosts guard
    # instead of stopping earlier at the extendable-generator rolling-horizon guard.
    for row in m_tiers.get("generators", []):
        if row.get("p_nom_extendable"):
            row["p_nom_extendable"] = False
            row["p_nom"] = 500.0

    with pytest.raises(HTTPException) as exc:
        run_pypsa(m_tiers, PLANT_SCENARIO, extra_opts)
    assert exc.value.status_code == 400
    assert "RAGNAROK_StartCosts" in exc.value.detail
    assert "rolling horizon" in exc.value.detail.lower()


def test_start_cost_tiers_pre_horizon_boundary_and_fractional_threshold_rounding() -> None:
    """A unit already down 2 h before a window boundary plus 2 h off in-window pays the COLD cost (4 h total).

    Also verifies non-integer threshold rounding: warmAfter=1.5 h at a 1 h step rounds up to 2 snapshots.
    """
    # 2 h down before + 2 h off in horizon = 4 h offline -> cold tier (200 EUR/MW).
    load = [0.0, 0.0, 58.0, 58.0]
    spec_frac = {
        "startCostHot": 60.0,
        "startCostWarm": 120.0,
        "startWarmAfterHours": 1.5,  # ceil(1.5 / 1.0) = 2 snapshots
        "startCostCold": 200.0,
        "startColdAfterHours": 4.0,
    }
    m_tiers, _ = _ccgt_tiers_model(load, spec_frac)
    m_zero, _ = _ccgt_tiers_model(load, _NO_START)
    for m in (m_tiers, m_zero):
        for r in m["RAGNAROK_TimeUnits"]:
            if r["attribute"] == "up_time_before":
                r["value"] = 0.0
        m["RAGNAROK_TimeUnits"].append(
            {"component": "links", "name": "ccgt", "attribute": "down_time_before", "value": 2.0, "unit": "hours"}
        )

    from backend.app.hook_registry import module_hooks as mh

    results = []
    for m in (m_tiers, m_zero):
        n, notes = build_network(m, PLANT_SCENARIO, {})
        ctx = mh.RunContext(model=m, options={}, notes=notes, network=n)
        extra = mh.compose_constraints(ctx)
        status, cond = n.optimize(solver_name="highs", extra_functionality=extra, include_objective_constant=False, log_to_console=False)
        assert (status, cond) == ("ok", "optimal")
        results.append((float(n.objective), ctx.notes))

    assert_allclose(results[0][0] - results[1][0], 200.0 * _P_EL, rtol=1e-7)
    assert any("2 snapshot(s) off" in note for note in results[0][1])
    assert any("Time units:" in note for note in results[0][1])


@pytest.mark.parametrize(
    "lp_opts",
    [
        {"forceLp": True},
        {"linearizedUnitCommitment": True},
    ],
)
def test_start_cost_tiers_under_force_lp_and_linearized_uc(lp_opts: dict[str, Any]) -> None:
    """Under both forceLp and linearizedUnitCommitment, start-cost tiers remain a valid LP relaxation.

    The relaxed LP cost delta must lie within [0, MIP tier cost]:
        $$ 0 \\le \\Delta C_{\\text{LP}} \\le \\Delta C_{\\text{MIP}} $$
    Also verifies the exact relaxation note behavior emitted by ``startcosts.apply_start_cost_tiers``.
    """
    load = [58.0, 0.0, 0.0, 0.0, 58.0, 58.0]  # 3 h off -> warm tier (120 EUR/MW) in MIP
    m_tiers, _ = _ccgt_tiers_model(load, _TIERS)
    m_zero, _ = _ccgt_tiers_model(load, _NO_START)

    res_lp = run_pypsa(m_tiers, PLANT_SCENARIO, lp_opts)
    assert res_lp["optimiseOptions"]["linearized_unit_commitment"] is True

    # Confirm the exact LP objective relaxation bound directly from the PyPSA model.
    from backend.app.hook_registry import module_hooks as mh

    objs = []
    notes_list = []
    for m in (m_tiers, m_zero):
        n, notes = build_network(m, PLANT_SCENARIO, lp_opts)
        ctx = mh.RunContext(model=m, options=lp_opts, notes=notes, network=n)
        extra = mh.compose_constraints(ctx)
        status, cond = n.optimize(
            solver_name="highs",
            extra_functionality=extra,
            include_objective_constant=False,
            linearized_unit_commitment=True,
            log_to_console=False,
        )
        assert (status, cond) == ("ok", "optimal")
        objs.append(float(n.objective))
        notes_list.append(ctx.notes)

    lp_delta = objs[0] - objs[1]
    mip_warm_cost = 120.0 * _P_EL
    assert 0.0 <= lp_delta <= mip_warm_cost + 1e-6
    assert any("Force-LP" in note for note in notes_list[0])


# ── 3. Full-Year 8,760-Hour Solve Benchmark & Scale Regression ──────────────────────────────────


def _full_year_multi_carrier_model(seed: int = 42) -> tuple[dict[str, Any], np.ndarray]:
    """Build a compact, deterministic 8,760-hour 3-bus LP with solar, wind, gas, coal, and battery."""
    rng = np.random.default_rng(seed)
    n_hours = 8760
    idx = pd.date_range("2025-01-01T00:00:00", periods=n_hours, freq="h")
    stamps_iso = [ts.isoformat() for ts in idx]

    hours = np.arange(n_hours, dtype=float)
    hour_of_day = hours % 24.0
    day_of_year = hours / 24.0

    # Seasonal + diurnal load profile across 3 buses (mean ~650 MW, peak < 1,000 MW).
    seasonal = 1.0 + 0.18 * np.cos(2.0 * np.pi * (day_of_year - 15.0) / 365.0)
    diurnal = 0.85 + 0.20 * np.sin(2.0 * np.pi * (hour_of_day - 7.0) / 24.0)
    noise = rng.normal(0.0, 0.02, size=n_hours)
    total_load = np.clip(650.0 * seasonal * diurnal * (1.0 + noise), 350.0, 980.0)
    load_a = np.round(0.45 * total_load, 2)
    load_b = np.round(0.30 * total_load, 2)
    load_c = np.round(0.25 * total_load, 2)
    exact_total_load = load_a + load_b + load_c

    # Solar: zero at night, bell curve during daytime, higher in summer.
    solar_day = np.maximum(0.0, np.sin(np.pi * (hour_of_day - 6.0) / 12.0))
    solar_season = 0.6 + 0.4 * np.sin(2.0 * np.pi * (day_of_year - 80.0) / 365.0)
    solar_pu = np.round(np.clip(solar_day * solar_season * rng.uniform(0.75, 1.0, size=n_hours), 0.0, 1.0), 4)

    # Wind: smooth seasonal + weather oscillation clipped to [0.05, 0.95].
    wind_raw = (
        0.42
        + 0.18 * np.cos(2.0 * np.pi * day_of_year / 365.0)
        + 0.22 * np.sin(2.0 * np.pi * hours / 96.0 + 0.5)
        + rng.normal(0.0, 0.08, size=n_hours)
    )
    wind_pu = np.round(np.clip(wind_raw, 0.05, 0.95), 4)

    model: dict[str, Any] = {
        "buses": [
            {"name": "A", "v_nom": 380.0, "carrier": "AC"},
            {"name": "B", "v_nom": 380.0, "carrier": "AC"},
            {"name": "C", "v_nom": 380.0, "carrier": "AC"},
        ],
        "snapshots": [{"snapshot": s} for s in stamps_iso],
        "carriers": [
            {"name": "solar", "co2_emissions": 0.0, "renewable": True},
            {"name": "wind", "co2_emissions": 0.0, "renewable": True},
            {"name": "gas", "co2_emissions": 0.4, "renewable": False},
            {"name": "coal", "co2_emissions": 0.85, "renewable": False},
            {"name": "battery", "co2_emissions": 0.0},
        ],
        "generators": [
            {"name": "solar_A", "bus": "A", "carrier": "solar", "p_nom": 400.0, "marginal_cost": 0.0},
            {"name": "wind_B", "bus": "B", "carrier": "wind", "p_nom": 450.0, "marginal_cost": 0.5},
            {"name": "coal_C", "bus": "C", "carrier": "coal", "p_nom": 500.0, "marginal_cost": 40.0},
            {"name": "gas_A", "bus": "A", "carrier": "gas", "p_nom": 700.0, "marginal_cost": 65.0},
        ],
        "generators-p_max_pu": [
            {"snapshot": s, "solar_A": float(sp), "wind_B": float(wp)}
            for s, sp, wp in zip(stamps_iso, solar_pu, wind_pu, strict=True)
        ],
        "storage_units": [
            {
                "name": "battery_A",
                "bus": "A",
                "carrier": "battery",
                "p_nom": 150.0,
                "max_hours": 4.0,
                "efficiency_store": 0.92,
                "efficiency_dispatch": 0.92,
                "cyclic_state_of_charge": True,
                "marginal_cost": 0.01,
            }
        ],
        "lines": [
            {"name": "L1", "bus0": "A", "bus1": "B", "x": 0.1, "s_nom": 1000.0},
            {"name": "L2", "bus0": "B", "bus1": "C", "x": 0.1, "s_nom": 1000.0},
            {"name": "L3", "bus0": "A", "bus1": "C", "x": 0.1, "s_nom": 1000.0},
        ],
        "loads": [
            {"name": "LA", "bus": "A", "p_set": float(load_a[0])},
            {"name": "LB", "bus": "B", "p_set": float(load_b[0])},
            {"name": "LC", "bus": "C", "p_set": float(load_c[0])},
        ],
        "loads-p_set": [
            {"snapshot": s, "LA": float(a), "LB": float(b), "LC": float(c)}
            for s, a, b, c in zip(stamps_iso, load_a, load_b, load_c, strict=True)
        ],
    }
    return model, exact_total_load


def test_full_year_8760h_solve_balance_run_store_and_kpis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Solve a full-year 8,760h multi-carrier 3-bus LP, check energy balance, and persist to SQLite + KPIs."""
    runs_dir = tmp_path / "runs"
    monkeypatch.setattr(run_store, "RUNS_DIR", runs_dir)

    model, exact_total_load = _full_year_multi_carrier_model(seed=42)
    scenario = {"discountRate": 0.05, "label": "year-8760-benchmark"}
    options: dict[str, Any] = {"runLabel": "year-8760-benchmark", "solverThreads": 1}

    t0 = time.perf_counter()
    result = run_pypsa(model, scenario, options)
    solve_wall_s = time.perf_counter() - t0
    print(f"\n[8760h benchmark] run_pypsa wall time: {solve_wall_s:.2f}s")

    assert solve_wall_s < 45.0, f"8,760h LP solve exceeded 45.0s budget: {solve_wall_s:.2f}s"
    assert result["runMeta"]["snapshotCount"] == 8760
    assert result["runMeta"]["modeledHours"] == pytest.approx(8760.0)

    # Exact hourly energy balance across all 8,760 snapshots (generators + battery net dispatch == total load).
    gen_p = _series_df(result, "generators-p")
    su_p = _series_df(result, "storage_units-p")
    loads_p = _series_df(result, "loads-p")
    assert gen_p.shape == (8760, 4)
    assert su_p.shape == (8760, 1)
    assert loads_p.shape == (8760, 3)

    net_supply = gen_p.sum(axis=1).to_numpy() + su_p["battery_A"].to_numpy()
    load_sum = loads_p.sum(axis=1).to_numpy()
    assert_allclose(load_sum, exact_total_load, rtol=1e-6, atol=1e-3)
    assert_allclose(net_supply - load_sum, np.zeros(8760), atol=1e-3)

    # Persist to SQLite run_store under tmp_path and verify analytics + windowed read + KPIs.
    meta = run_store.store_run(model, scenario, options, result)
    assert meta is not None
    run_name = meta["name"]
    db_file = runs_dir / f"{run_name}.db"
    assert db_file.exists() and db_file.stat().st_size > 0
    assert any(r["name"] == run_name for r in run_store.list_runs())
    assert_allclose(meta["totalDemandMwh"], float(np.sum(exact_total_load)), rtol=1e-6)

    analytics = run_store.get_run_analytics(run_name)
    assert analytics is not None
    stored_result = analytics["result"]
    assert stored_result["runMeta"]["snapshotCount"] == 8760
    assert stored_result["runMeta"]["modeledHours"] == pytest.approx(8760.0)

    window = run_store.run_series_window(run_name, "generators-p", start=0, end=24, max_points=24)
    assert window is not None
    assert window["total"] == 8760
    assert window["returned"] == 24

    load_rows = [(row, 1.0) for row in result["outputs"]["series"]["loads-p"]]
    elec_load = electricity_load_mw(load_rows, model)
    kpis = compute_kpis(
        stored_result,
        model["carriers"],
        _storage_carriers(model),
        "$",
        converted_carriers=_converted_carriers(model),
        electricity_load=elec_load,
    )
    assert kpis["snapshotCount"] == 8760
    assert kpis["dispatchMwh"] > 0.0
    assert kpis["renewableSharePct"] is not None and 0.0 < kpis["renewableSharePct"] < 100.0
    assert kpis["notClassifiedSharePct"] == pytest.approx(0.0, abs=1e-6)
    assert kpis["loadFactor"] is not None and 0.0 < kpis["loadFactor"] <= 1.0
    assert_allclose(kpis["peakLoadMw"], float(np.max(exact_total_load)), rtol=1e-5)
