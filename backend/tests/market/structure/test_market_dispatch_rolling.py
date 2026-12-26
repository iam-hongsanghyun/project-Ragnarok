"""Days solved in turn are the rolling optimisation, when there are no rules, no grid limit and no forecast error."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend.market.structure.stages.market_dispatch import run
from backend.run.engine.network import build_network
from backend.run.engine.rolling import fixed_windows, optimize_windows
from backend.tests._market_dispatch_case import case, step_of

DAYS, AHEAD = 3, 12


def model(rule: str) -> dict:
    """Two buses and a wide wire, units with starts, minimum times and ramps, wind, and a storage. Costs differ by unit and hour, so there is
    one best answer: two storages could swap their charging at no cost."""
    r = np.random.default_rng(7)
    t = np.arange(24 * DAYS)
    shape = 1 + 0.35 * np.sin((t % 24 - 9) / 24 * 2 * np.pi) + 0.03 * r.random(len(t))
    unit = {"committable": True, "p_min_pu": 0.4, "min_up_time": 5, "min_down_time": 4, "ramp_limit_up": 0.4, "ramp_limit_down": 0.4, "up_time_before": 3}
    generators = [
        {"name": "coal", "bus": "A", "p_nom": 200, "marginal_cost": 31.3, "start_up_cost": 9000, "stand_by_cost": 170, **unit},
        {"name": "ccgt", "bus": "B", "p_nom": 160, "marginal_cost": 52.7, "start_up_cost": 3100, "stand_by_cost": 90, **unit},
        {"name": "steam", "bus": "B", "p_nom": 90, "marginal_cost": 61.9, "ramp_limit_up": 0.2, "ramp_limit_down": 0.2},
        {"name": "peak", "bus": "A", "p_nom": 150, "marginal_cost": 118.1},
        {"name": "wind", "bus": "A", "carrier": "wind", "p_nom": 120, "marginal_cost": 0.4},
    ]
    storage = [
        {"name": "ps", "bus": "A", "p_nom": 40, "max_hours": 6, "efficiency_store": 0.9, "efficiency_dispatch": 0.88, "state_of_charge_initial": 100, "marginal_cost": 0.3},
    ]
    load = {"A": list(np.round(150 * shape, 3)), "B": list(np.round(120 * shape, 3))}
    tables = case(load, generators, {"price_rule": rule, "lookahead_hours": AHEAD, "commitment_in_price": "none", "mip_gap": 0}, storage_units=storage,
                  lines=[{"name": "ab", "bus0": "A", "bus1": "B", "s_nom": 5000, "x": 0.1}])
    wind = np.round(np.clip(0.4 + 0.3 * np.sin(t / 11) + 0.1 * r.random(len(t)), 0, 1), 3)
    tables["generators-p_max_pu"] = [{"snapshot": row["snapshot"], "wind": float(w)} for row, w in zip(tables["snapshots"], wind, strict=True)]
    drift = r.random((len(t), 4)).round(4)
    tables["generators-marginal_cost"] = [
        {"snapshot": row["snapshot"], **{g["name"]: g["marginal_cost"] + float(d) for g, d in zip(generators[:4], drift[i], strict=True)}}
        for i, row in enumerate(tables["snapshots"])
    ]
    return tables


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_days_in_turn_are_the_rolling_run(rule) -> None:
    tables = model(rule)
    n, _ = build_network({k: v for k, v in tables.items() if not k.startswith(("RAGNAROK_Sim", "state_"))}, {}, {})
    windows = fixed_windows(24 * DAYS, 24 + AHEAD, AHEAD)
    assert optimize_windows(n, windows, solver_name="highs", io_api="direct", include_objective_constant=False, output_flag=False, mip_rel_gap=0) is None

    state = None
    for day in range(DAYS):
        out = run({**tables, **({"state_operation": state} if state else {})}, step_of(day))
        state = out["state_operation"]
        got = pd.DataFrame(out["dispatch"]).pivot(index="snapshot", columns="asset", values="mw")
        rows = slice(24 * day, 24 * (day + 1))
        want = pd.concat([n.generators_t.p, n.storage_units_t.p], axis=1).iloc[rows]
        for unit in want:
            np.testing.assert_allclose(got[unit].to_numpy(), want[unit].to_numpy(), atol=2e-5, err_msg=f"{unit}, day {day + 1}")
        held = {r["asset"]: r for r in state}
        assert held["ps"]["mwh"] == pytest.approx(float(n.storage_units_t.state_of_charge["ps"].iloc[rows].iloc[-1]), abs=1e-4)
        assert held["coal"]["on"] == round(float(n.generators_t.status["coal"].iloc[rows].iloc[-1]))
        # with one price area, zonal prices are the marginal cost of the system in every bus alike
        if rule == "zonal":
            zone = pd.DataFrame([r for r in out["prices"] if r["name"] == "zone"]).pivot(index="snapshot", columns="place", values="value")
            np.testing.assert_allclose(zone["A"], zone["B"], atol=1e-6)
    starts = n.generators_t.start_up[["coal", "ccgt"]].to_numpy().sum()
    assert starts >= 1  # the case has starts to get wrong
