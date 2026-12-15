"""The path rule: a rolling run that follows a plan for yearly limits and storage (``RAGNAROK_ChainPaths``).

Models A and B of docs/optimisation-chain.md, worked by hand. Two windows of 100 h, load 100 then 200 MW, D at 30/MWh
(100 MW), diesel at 200/MWh.

A: C at 10/MWh (100 MW) with at most 10,000 MWh. Best: all of C in window 2,
   100*100*30 + 100*100*(10 + 30) = 700,000. Spread by hours: 1,550,000. All in window 1: 2,400,000.
B: a 100 MW reservoir with 10,000 MWh and no inflow instead of C. Best: 600,000. Emptied in window 1: 2,300,000.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.pypsa.chain import handoff, paths
from backend.pypsa.network import build_network
from backend.pypsa.results import run_pypsa

STAMPS = pd.date_range("2030-01-01", periods=200, freq="h")
MID, END = STAMPS[100].isoformat(), (STAMPS[-1] + pd.Timedelta(hours=1)).isoformat()
SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def _model(*, limit: bool = False, reservoir: bool = False, plan: list[dict[str, Any]] | None = None, **sheets: Any) -> dict[str, Any]:
    gens = [
        {"name": "D", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 30.0},
        {"name": "diesel", "bus": "b", "carrier": "oil", "p_nom": 1000.0, "marginal_cost": 200.0},
    ]
    if limit:
        gens.append({"name": "C", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0, "e_sum_max": 10_000.0})
    model: dict[str, Any] = {
        "buses": [{"name": "b"}],
        "carriers": [{"name": c} for c in ("gas", "oil", "coal", "water")],
        "snapshots": [{"snapshot": s.isoformat()} for s in STAMPS],
        "loads": [{"name": "L", "bus": "b", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": s.isoformat(), "L": 100.0 if i < 100 else 200.0} for i, s in enumerate(STAMPS)],
        "generators": gens,
        **sheets,
    }
    if reservoir:
        model["storage_units"] = [{
            "name": "R", "bus": "b", "carrier": "water", "p_nom": 100.0, "max_hours": 200.0, "p_min_pu": 0.0,
            "state_of_charge_initial": 10_000.0, "cyclic_state_of_charge": False,
        }]
    if plan is not None:
        model[paths.SHEET] = plan
    return model


def _limit_plan(price: float | None, *, name: str = "C-e_sum_max", **extra: Any) -> list[dict[str, Any]]:
    points = ((STAMPS[0].isoformat(), 0.0), (MID, 0.0), (END, 10_000.0))
    return [{"kind": "yearly_limits", "name": name, "time": t, "value": v, "price": price, **extra} for t, v in points]


def _storage_plan(price: float | None, **extra: Any) -> list[dict[str, Any]]:
    points = ((STAMPS[0].isoformat(), 10_000.0), (MID, 10_000.0), (END, 0.0))
    return [{"kind": "storage_level", "name": "R", "time": t, "value": v, "price": price, **extra} for t, v in points]


def _run(model: dict[str, Any], *, rolling: bool = True, hours: int = 100, overlap: int = 0, scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return run_pypsa(model, {**SCENARIO, **(scenario or {})}, {
        "snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": False,
        "rollingConfig": {"enabled": rolling, "horizonHours": hours, "overlapHours": overlap}, **options,
    })


def _energy(res: dict[str, Any], gen: str, rows: slice = slice(None)) -> float:
    return sum(float(r.get(gen, 0.0)) for r in res["outputs"]["series"]["generators-p"][rows])


def _cost(res: dict[str, Any]) -> float:
    return sum(_energy(res, g) * c for g, c in (("C", 10.0), ("D", 30.0), ("diesel", 200.0)))


# ── models A and B ───────────────────────────────────────────────────────────


def test_without_a_plan_the_limit_is_spread_by_hours() -> None:
    assert _cost(_run(_model(limit=True))) == pytest.approx(1_550_000, rel=1e-6)
    assert _cost(_run(_model(limit=True), rolling=False)) == pytest.approx(700_000, rel=1e-6)


@pytest.mark.parametrize("method,price,cost", [
    ("hard", None, 700_000),
    ("target", 20.0, 700_000),
    ("target", 190.0, 700_000),
    ("target", 18.0, 700_000),  # leaving the plan costs 22.5, C saves 20
    ("price", 18.0, 2_400_000),  # the bare price is below what C saves: all of it goes in window 1
    ("target", 5.0, 2_400_000),
])
def test_limit_plan_on_model_a(method: str, price: float | None, cost: float) -> None:
    res = _run(_model(limit=True, plan=_limit_plan(price, method=method)))
    assert _cost(res) == pytest.approx(cost, rel=1e-6)
    assert _energy(res, "C") == pytest.approx(10_000, rel=1e-6)  # never above the limit, with any method


@pytest.mark.parametrize("method,price,cost", [
    ("hard", None, 600_000), ("target", 30.0, 600_000), ("target", 25.0, 600_000), ("price", 25.0, 2_300_000),
])
def test_storage_plan_on_model_b(method: str, price: float | None, cost: float) -> None:
    assert _cost(_run(_model(reservoir=True, plan=_storage_plan(price, method=method)))) == pytest.approx(cost, rel=1e-6)


def test_a_straight_plan_gives_the_hour_share() -> None:
    plan = [r for r in _limit_plan(None, method="hard") if r["time"] != MID]
    assert _cost(_run(_model(limit=True, plan=plan))) == pytest.approx(1_550_000, rel=1e-6)


def test_look_ahead_windows_keep_the_limit_and_the_plan() -> None:
    res = _run(_model(limit=True, plan=_limit_plan(20.0)), hours=60, overlap=20)
    assert _cost(res) == pytest.approx(700_000, rel=1e-6)


def test_the_run_says_how_far_it_left_the_plan() -> None:
    res = _run(_model(limit=True, plan=_limit_plan(5.0)))
    note = next(n for n in res["narrative"] if n.startswith("Plan for limit 'C-e_sum_max' (target)"))
    assert "ends at 10,000 MWh, planned 10,000" in note and "most above the plan 10,000 (2030-01-05 04:00:00)" in note


# ── the other kinds of limit ─────────────────────────────────────────────────


def _budget(**row: Any) -> dict[str, Any]:
    return {"RAGNAROK_PeriodBudgets": [{"name": "lim", "measure": "energy", **row}]}


def test_a_floor_is_met_where_the_plan_puts_it() -> None:
    """Take-or-pay: diesel must burn 5,000 MWh. D is enough in window 1; in window 2 diesel runs for 10,000 MWh anyway."""
    plan = [{"kind": "yearly_limits", "name": "lim", "time": t, "value": v, "price": 1.0} for t, v in ((MID, 0.0), (END, 5_000.0))]
    sheets = _budget(generator="diesel", sense=">=", value=5_000)
    spread, planned = _run(_model(**sheets)), _run(_model(plan=plan, **sheets))
    assert _energy(spread, "diesel", slice(0, 100)) == pytest.approx(2_500, rel=1e-6)
    assert _energy(planned, "diesel", slice(0, 100)) == pytest.approx(0, abs=1e-6)
    assert _energy(planned, "diesel") == pytest.approx(10_000, rel=1e-6)


def test_an_equality_ends_exactly_at_its_total() -> None:
    plan = [{"kind": "yearly_limits", "name": "lim", "time": t, "value": v, "price": 1.0} for t, v in ((MID, 2_000.0), (END, 15_000.0))]
    res = _run(_model(plan=plan, **_budget(generator="diesel", sense="==", value=15_000)))
    assert _energy(res, "diesel") == pytest.approx(15_000, rel=1e-6)


def test_an_emission_limit_takes_its_price_per_tonne() -> None:
    """C emits 2 t/MWh, so 20,000 t = 10,000 MWh and the saving of 20/MWh is 10/t: a plan at 9/t holds (11.25 > 10)."""
    model = _model(
        limit=True, plan=[{**r, "value": 2 * r["value"], "unit": "tCO2"} for r in _limit_plan(9.0, name="co2")],
        global_constraints=[{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 20_000.0}],
    )
    model["generators"][-1].pop("e_sum_max")
    model["carriers"] = [{"name": c, "co2_emissions": 2.0 if c == "coal" else 0.0} for c in ("gas", "oil", "coal")]
    assert _cost(_run(model)) == pytest.approx(700_000, rel=1e-6)


def test_a_custom_energy_cap_carries_over_and_can_follow_a_plan() -> None:
    """Coal capped at 12,000 MWh, but with 40 MW available in window 1 only 4,000 MWh can be used there. A flat share
    per window gave 4,000 + 6,000; carried over it is 4,000 + 8,000."""
    cap = {"constraints": [{"enabled": True, "metric": "carrier_max_gen", "carrier": "coal", "label": "coal cap", "value": 12_000}]}
    model = _model(limit=True)
    model["generators"][-1].pop("e_sum_max")
    model["generators-p_max_pu"] = [{"snapshot": s.isoformat(), "C": 0.4 if i < 100 else 1.0} for i, s in enumerate(STAMPS)]
    assert _energy(_run(model, scenario=cap), "C") == pytest.approx(12_000, rel=1e-6)
    model[paths.SHEET] = _limit_plan(None, name="coal cap", method="hard")
    planned = _run(model, scenario=cap)
    assert _energy(planned, "C", slice(0, 100)) == pytest.approx(0, abs=1e-6)
    assert _energy(planned, "C") == pytest.approx(10_000, rel=1e-6)


# ── prices never shed load ───────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["limit", "reservoir"])
def test_no_plan_is_worth_shedding_load(kind: str) -> None:
    """A price far above the value of lost load. D has 50 MW, so C or the reservoir is needed in window 1 and the plan
    gives way."""
    plan = _limit_plan(1e6) if kind == "limit" else _storage_plan(1e6)
    model = _model(plan=plan, limit=kind == "limit", reservoir=kind == "reservoir")
    model["generators"] = [g for g in model["generators"] if g["name"] != "diesel"]
    model["generators"][0]["p_nom"] = 50.0
    res = _run(model, enableLoadShedding=True, loadSheddingCost=1_000.0)
    rows = res["outputs"]["series"]["generators-p"]
    lost = [sum(float(v) for k, v in r.items() if "load shedding" in k) for r in rows]
    assert sum(lost[:100]) == pytest.approx(0, abs=1e-4)
    assert sum(lost) > 0  # the energy is short overall, so the check above is not empty


def test_a_planned_storage_is_left_out_of_the_end_target() -> None:
    rolling = {"enabled": True, "horizonHours": 100, "overlapHours": 0, "terminalSoc": True}
    res = _run(_model(reservoir=True, plan=_storage_plan(30.0)), rollingConfig=rolling)
    assert _cost(res) == pytest.approx(600_000, rel=1e-6)
    assert not any("soft terminal SOC target = initial" in n for n in res["narrative"])


# ── what is refused ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("plan,message", [
    (_limit_plan(20.0, name="nope"), "0 limits are named 'nope'"),
    (_limit_plan(20.0, unit="tCO2"), "in MWh"),
    (_limit_plan(20.0, method="soft"), "method must be one of"),
    (_limit_plan(20.0, band=1.5), "0 <= band < 1"),
    (_limit_plan(None), "needs a price"),
    (_limit_plan(-1.0), "price must be >= 0"),
    (_limit_plan(20.0)[:2], "before the end"),
    ([{**r, "value": 2 * r["value"]} for r in _limit_plan(20.0)], "above the limit"),
    ([{**r, "value": max(r["value"], 5.0)} for r in _limit_plan(20.0)], "already used 5"),
    ([{**r, "name": "X"} for r in _storage_plan(20.0)], "no storage unit or store"),
    ([{"kind": "level", "name": "R", "time": MID, "value": 1}], "kind must be"),
])
def test_a_plan_that_does_not_fit_is_a_400(plan: list[dict[str, Any]], message: str) -> None:
    with pytest.raises(HTTPException) as err:
        _run(_model(limit=True, plan=plan))
    assert err.value.status_code == 400 and message in str(err.value.detail)


def test_a_level_above_the_capacity_is_a_400() -> None:
    with pytest.raises(HTTPException) as err:
        _run(_model(reservoir=True, plan=[{**r, "value": 30_000.0} for r in _storage_plan(20.0)]))
    assert "above the capacity" in str(err.value.detail)


def test_a_single_solve_ignores_the_plan_and_says_so() -> None:
    res = _run(_model(limit=True, plan=_limit_plan(5.0)), rolling=False)
    assert _cost(res) == pytest.approx(700_000, rel=1e-6)
    assert any("not used" in n and paths.SHEET in n for n in res["narrative"])


# ── a plan from a solved network ─────────────────────────────────────────────


def _solved(model: dict[str, Any]) -> Any:
    n, _ = build_network(model, SCENARIO, {"snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": False})
    n.optimize(solver_name="highs", include_objective_constant=False, assign_all_duals=True, log_to_console=False)
    return n


def test_the_water_value_is_what_a_stored_mwh_saves() -> None:
    """12,000 MWh in the reservoir: 10,000 replace diesel in window 2, the other 2,000 replace D in window 1. One more
    MWh saves 30 in window 1."""
    model = _model(reservoir=True)
    model["storage_units"][0]["state_of_charge_initial"] = 12_000.0
    rows = handoff.storage_path_rows(_solved(model), "R")
    assert rows[0]["price"] == pytest.approx(30.0, rel=1e-6)
    assert rows[-1]["price"] == 0.0 and rows[-1]["time"] == END


def _system_s() -> dict[str, Any]:
    """Model S: 3 buses, 60 days hourly, thermal units, wind, solar, a reservoir with inflow, a battery and a CO2 cap."""
    rng = np.random.default_rng(7)
    t = pd.date_range("2030-01-01", periods=60 * 24, freq="h")
    h, day, labels = t.hour.to_numpy(), np.arange(len(t)) / 24.0, [s.isoformat() for s in t]
    season = 1.0 + 0.25 * np.sin(2 * np.pi * (day - 20) / 60)
    load = {b: s * season * (1 + 0.2 * np.sin(2 * np.pi * (h - 9) / 24)) for b, s in (("n", 300.0), ("m", 200.0), ("s", 250.0))}
    wind = np.clip(0.35 + 0.25 * np.repeat(rng.standard_normal(60), 24) + 0.05 * rng.standard_normal(len(t)), 0, 1)
    solar = np.clip(np.sin(np.pi * (h - 6) / 12), 0, 1) * 0.7
    inflow = np.where(day < 30, 70.0, 20.0)
    carriers = (("coal", 0.34), ("gas", 0.2), ("oil", 0.27), ("wind", 0.0), ("solar", 0.0), ("water", 0.0), ("bat", 0.0))
    return {
        "buses": [{"name": b} for b in "nms"],
        "snapshots": [{"snapshot": s} for s in labels],
        "carriers": [{"name": c, "co2_emissions": e} for c, e in carriers],
        "loads": [{"name": f"L{b}", "bus": b, "p_set": 0.0} for b in "nms"],
        "loads-p_set": [{"snapshot": s, **{f"L{b}": float(load[b][i]) for b in "nms"}} for i, s in enumerate(labels)],
        "generators": [
            {"name": "coal", "bus": "n", "carrier": "coal", "p_nom": 400.0, "marginal_cost": 25.0, "efficiency": 0.4},
            {"name": "gas", "bus": "s", "carrier": "gas", "p_nom": 500.0, "marginal_cost": 60.0, "efficiency": 0.55},
            {"name": "oil", "bus": "m", "carrier": "oil", "p_nom": 600.0, "marginal_cost": 180.0, "efficiency": 0.35},
            {"name": "wind", "bus": "m", "carrier": "wind", "p_nom": 300.0, "marginal_cost": 0.0},
            {"name": "solar", "bus": "s", "carrier": "solar", "p_nom": 250.0, "marginal_cost": 0.0},
        ],
        "generators-p_max_pu": [{"snapshot": s, "wind": float(wind[i]), "solar": float(solar[i])} for i, s in enumerate(labels)],
        "lines": [{"name": f"{a}{b}", "bus0": a, "bus1": b, "s_nom": 300.0, "x": 0.1, "r": 0.01} for a, b in ("nm", "ms", "ns")],
        "storage_units": [
            {"name": "res", "bus": "n", "carrier": "water", "p_nom": 150.0, "max_hours": 400.0, "p_min_pu": 0.0,
             "state_of_charge_initial": 20_000.0, "cyclic_state_of_charge": False},
            {"name": "bat", "bus": "s", "carrier": "bat", "p_nom": 80.0, "max_hours": 4.0, "efficiency_store": 0.95,
             "efficiency_dispatch": 0.95, "cyclic_state_of_charge": False},
        ],
        "storage_units-inflow": [{"snapshot": s, "res": float(inflow[i])} for i, s in enumerate(labels)],
        "global_constraints": [{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": S_CAP}],
    }


S_CAP = 350_000.0
S_VOLL = 3_000.0


def test_a_rolling_run_on_its_own_full_solve_plan_comes_close_to_the_full_solve() -> None:
    model = _system_s()
    n = _solved(model)
    price = pd.Series({"coal": 25.0, "gas": 60.0, "oil": 180.0, "wind": 0.0, "solar": 0.0})
    best = float((n.generators_t.p[price.index] * price).to_numpy().sum())
    factors = pd.Series({"coal": 0.34 / 0.4, "gas": 0.2 / 0.55, "oil": 0.27 / 0.35})
    mu = float(n.global_constraints.at["co2", "mu"])
    assert mu < -1.0, "the cap must bind for this test to mean anything"
    plan = handoff.limit_path_rows(n, "co2", factors, S_CAP, mu, unit="tCO2") + handoff.storage_path_rows(n, "res")

    def gap(res: dict[str, Any]) -> float:
        assert all(w["status"] == "solved" for w in res["runMeta"]["rolling"]["windows"])
        lost = sum(float(v) for r in res["outputs"]["series"]["generators-p"] for k, v in r.items() if "load shedding" in k)
        return (sum(_energy(res, g) * c for g, c in price.items()) + lost * S_VOLL) / best - 1

    shed = {"enableLoadShedding": True, "loadSheddingCost": S_VOLL}  # the plain run uses the cap up and cannot end without it
    plain = _run(model, hours=240, overlap=72, **shed)
    followed = _run({**model, paths.SHEET: plan}, hours=240, overlap=72, **shed)
    print(f"gap plain {gap(plain):.5%}, with plan {gap(followed):.5%}, CO2 price {-mu:.2f}")
    assert -1e-6 < gap(followed) < 0.005 < gap(plain)
    assert sum(_energy(followed, g) * f for g, f in factors.items()) <= S_CAP * (1 + 1e-6)
