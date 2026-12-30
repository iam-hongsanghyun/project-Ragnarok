r"""The chain against one full solve (docs/optimisation-chain.md §5.1), one block per built step, on a system of 24 snapshots.

$$ g_{true} = 100\,\frac{C_{chain} - C^*}{C^*}, \qquad g_{rep} = 100\,\frac{C_{chain} - C_{coarse}}{C_{coarse}} $$
ASCII: true = 100*(C_chain - C_full)/C_full; reported = 100*(C_chain - C_coarse)/C_coarse

:math:`C^*`: cost of one full solve, :math:`C_{coarse}`: cost of LT, or of MT without LT (currency, 24 snapshots). In every check the true gap is not above the
reported one and the CO2 cap holds. No figure is captured: every check is a relation that holds for any numbers of the system.

The system: one bus, load that changes by the hour, coal, gas, oil and wind, and a CO2 cap that binds. Coal is cheap and dirty, so the cap decides how much of it runs.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.outages import samples
from backend.app.outages import units as outages
from backend.market.structure.stages.chain import adequacy_loop, figures, report, settings
from backend.results.results.history import run_store
from backend.run.engine.network import build_network
from backend.run.engine.network.snapshots import run_times
from backend.run.engine.results import run_pypsa
from backend.tests._chain_small import SCENARIO, STAMPS, START, TWO, _mt, _work, _years, store  # noqa: F401 - store is a fixture

pytestmark = pytest.mark.model_s

SHED = {"enableLoadShedding": True, "loadSheddingCost": 3_000.0}
WINDOWS = {"rollingConfig": {"enabled": True, "horizonHours": 12, "overlapHours": 3}}
WHOLE = {"snapshotStart": 0, "snapshotCount": 24, "snapshotWeight": 1.0}
CAP = 1_100.0  # tCO2 in the 24 snapshots
ROUNDING = 1e-3  # percentage points; costs are stored in whole currency units


def _system(*, free: bool = False, failing: bool = False, cap: float = CAP, oil: float = 100.0, step: int = 1) -> dict[str, Any]:
    """``free``: gas and wind are sized from 0. ``failing``: coal, gas and oil have an outage rate. ``step``: hours of a snapshot."""
    times = pd.date_range(STAMPS[0], periods=24, freq=f"{step}h")
    i = np.arange(24)
    load, wind = 110.0 + 25.0 * np.sin(i / 24 * 2 * np.pi) + 15.0 * np.sin(i / 8 * 2 * np.pi) + 0.5 * i, 0.4 + 0.3 * np.cos(i / 10 * 2 * np.pi)
    plants = [("coal", 100.0, 25.0, 0.4), ("gas", 80.0, 60.0, 0.55), ("oil", oil, 180.0, 0.35), ("wind", 40.0, 0.0, 1.0)]
    generators: list[dict[str, Any]] = [{"name": k, "bus": "b", "carrier": k, "p_nom": mw, "marginal_cost": cost, "efficiency": eff} for k, mw, cost, eff in plants]
    for g in generators:
        if free and g["name"] in ("gas", "wind"):
            g |= {"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 100.0 if g["name"] == "gas" else 400.0}
        if failing and g["name"] != "wind":
            g |= {"forced_outage_rate": 0.1, "mean_time_to_repair": 4.0, "outage_unit_mw": 20.0}
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": c, "co2_emissions": e} for c, e in (("coal", 0.34), ("gas", 0.2), ("oil", 0.27), ("wind", 0.0))],
        "snapshots": [{"snapshot": t.isoformat(), "objective": step, "generators": step, "stores": step} for t in times], "loads": [{"name": "L", "bus": "b", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": t.isoformat(), "L": float(v)} for t, v in zip(times, load)],
        "generators": generators, "generators-p_max_pu": [{"snapshot": t.isoformat(), "wind": float(v)} for t, v in zip(times, wind)],
        "global_constraints": [{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": cap}],
    }


def _full(model: dict[str, Any], **options: Any) -> dict[str, Any]:
    """One solve of the 24 snapshots with everything free that the model leaves free."""
    return run_pypsa(model, dict(SCENARIO), {**WHOLE, **SHED, "rollingConfig": {"enabled": False}, **options})


def _chain(folder: Path, model: dict[str, Any], options: dict[str, Any] | None = None, **chain_settings: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(report, stored ST run)`` of Run chain, with the settings the test does not state at their starting values."""
    signal, outcome = _work(folder, model, **{**SHED, **WINDOWS, **(options or {})}, chainSettings=chain_settings)
    assert signal == "ok", outcome
    return report.compare(outcome["runName"], START), run_store.get_run(outcome["runName"])


def _percent(cost: float, base: float) -> float:
    return 100.0 * (cost / base - 1.0)


def _within_cap(seen: dict[str, Any], cap: float = CAP) -> None:
    runs = (seen["outages"] or {}).get("samples") or [seen["st"]]
    assert all(r["emissionsTco2"] <= cap * (1 + 1e-6) for r in runs)


# ── a2: MT to ST ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("method,step", [("target", 3), ("hard", 1), ("hard", 3)])
def test_a2_gap_of_mt_to_st(store: Path, method: str, step: int) -> None:  # noqa: F811
    """MT is a lower bound of the full solve. With hourly steps and ``hard`` the plan is the plan of the full solve at every point it has."""
    full = figures.of_result(_full(_system()))
    np.testing.assert_allclose(full["emissionsTco2"], CAP, rtol=1e-6)  # else the cap would test nothing
    seen, _ = _chain(store, _system(), stepHours=step, method=method)
    true = _percent(seen["st"]["cost"], full["cost"])
    assert seen["mt"]["cost"] <= full["cost"] * (1 + 1e-5) and -ROUNDING <= true <= seen["gapPercent"] + ROUNDING
    _within_cap(seen)
    if method == "hard":
        assert seen["st"]["shedMwh"] == pytest.approx(0.0, abs=1e-6)
    if step == 1:
        np.testing.assert_allclose(seen["mt"]["cost"], full["cost"], rtol=1e-4)


# ── b: LT first ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("step", [1, 4])
def test_b_lt_against_the_full_solve(store: Path, step: int) -> None:  # noqa: F811
    result = _full(_system(free=True))
    cost, built = figures.of_result(result)["cost"], {r["name"]: r["p_nom_opt_mw"] for r in result["expansionResults"]}
    assert min(built[k] for k in ("gas", "wind")) > 1.0  # both are worth building
    seen, _ = _chain(store, _system(free=True), ltStepHours=step)
    lt = seen["lt"]
    assert lt["cost"] <= cost * (1 + 1e-5)  # the lower bound of §2.3
    assert -ROUNDING <= _percent(lt["chainCost"], cost) <= lt["atMostPercent"] + ROUNDING
    if step == 1:
        np.testing.assert_allclose([r["value"] for r in lt["capacities"]], [built[r["name"]] for r in lt["capacities"]], rtol=1e-3)
    _within_cap(seen)


# ── c1: maintenance placed by PASA ───────────────────────────────────────────


@pytest.mark.parametrize("method", ["rule", "exact"])
def test_c1_placed_maintenance_against_pypsa(store: Path, method: str) -> None:  # noqa: F811
    """24 snapshots of 6 hours, so that there are days to choose from. PyPSA places the outages (``maintainable``) for the least cost, so no other dates are cheaper."""
    model = _system(cap=6 * 1_500.0, step=6)
    for g in model["generators"]:
        if g["name"] in ("coal", "gas"):
            g |= {"maintainable": True, "maintenance_duration": 24.0}
    n, _ = build_network(model, SCENARIO, {**WHOLE, **SHED})
    status, _ = n.optimize(solver_name="highs", include_objective_constant=False, log_to_console=False)
    assert status == "ok"
    seen, _ = _chain(store, model, {"rollingConfig": {"enabled": True, "horizonHours": 72, "overlapHours": 24}}, stepHours=6, placeMethod=method)
    assert seen["maintenance"]["placed"] == 2
    assert seen["st"]["cost"] >= float(n.objective) * (1 - 1e-4)
    _within_cap(seen, 6 * 1_500.0)


# ── c2: forced outages in ST ─────────────────────────────────────────────────


@pytest.mark.parametrize("method", ["target", "hard"])
def test_c2_outage_samples_against_full_solves(store: Path, method: str) -> None:  # noqa: F811
    """Each full solve knows its outages in advance, which ST does not, so the mean of ST is not below the mean of the full solves. Three samples: the function is a loop."""
    model, count = _system(failing=True), 3
    units, times = outages.units(model), run_times(model, WHOLE)
    known = [figures.of_result(_full({**model, samples.SHEET: samples.draw(units, times, seed=int(START.outage_seed), sample=k)}, **{samples.OPTION_KEY: k}))["cost"]
             for k in range(1, count + 1)]
    seen, _ = _chain(store, model, outages="samples", outageSamples=count, method=method)
    costs = [r["cost"] for r in seen["outages"]["samples"]]
    assert len(costs) == count and all(st >= full * (1 - 1e-5) for st, full in zip(costs, known))
    np.testing.assert_allclose(seen["outages"]["spread"]["cost"]["mean"], np.mean(costs), rtol=1e-6)
    assert -ROUNDING <= _percent(np.mean(costs), np.mean(known)) <= seen["gapPercent"] + ROUNDING
    _within_cap(seen)


# ── c3: the loop of LT and PASA ──────────────────────────────────────────────


def _agrees_from_a_new_seed(run: dict[str, Any], loop: dict[str, Any], lole: float, error: float) -> None:
    """The same build on other samples: the two draws agree within the error of both."""
    again = dataclasses.replace(settings.of_run(run["options"]), lole_seed=loop["seed"] + 1)
    other, spread = adequacy_loop.System(run["model"], run["options"], again).lole()
    assert spread is not None and abs(other - lole) <= 3 * (error**2 + spread**2) ** 0.5


def test_c3_lole_after_the_loop_from_a_new_seed(store: Path) -> None:  # noqa: F811
    seen, run = _chain(store, _system(free=True, failing=True, oil=40.0), adequacyLoop="on", loleTarget=100.0, loleSamples=1_000, method="hard")
    loop = seen["adequacy"]
    first, last = loop["passes"][0], loop["passes"][-1]
    assert loop["met"] and first["lole"] > 100.0 >= last["lole"]
    _agrees_from_a_new_seed(run, loop, last["lole"], last["standardError"])


# ── d: two investment periods ────────────────────────────────────────────────


def _pathway_model(**given: Any) -> dict[str, Any]:
    """2040 has 1.3 times the load; the cap holds for the 10 years of 2030 and the 5 of 2040 together."""
    model = _years(_system(free=True, cap=15 * CAP, **given), {2030: 1.0, 2040: 1.3})
    model["generators-p_max_pu"] = [{**r, "period": p} for p in (2030, 2040) for r in model["generators-p_max_pu"]]
    return model


@pytest.mark.parametrize("step", [1, 4])
def test_d_two_periods_against_the_full_pathway(store: Path, step: int) -> None:  # noqa: F811
    model, options = _pathway_model(), {"pathwayConfig": TWO}
    n, _ = build_network(model, SCENARIO, {**WHOLE, **SHED, **options})
    status, _ = n.optimize(solver_name="highs", multi_investment_periods=True, include_objective_constant=False, log_to_console=False)
    assert status == "ok"
    best = float(n.objective)
    seen, _ = _chain(store, model, options, ltStepHours=step)
    total, rows = seen["periods"], {r["period"]: r for r in seen["periods"]["rows"]}
    assert total["ltCost"] <= best * (1 + 1e-5) and -ROUNDING <= _percent(total["total"], best) <= total["atMostPercent"] + ROUNDING
    np.testing.assert_allclose(total["total"], rows[2030]["yearCost"] + 0.5 * rows[2040]["yearCost"], rtol=1e-6)
    # The parts of the cap add up to the whole, and no year uses more than its part.
    parts = {p: run_store.get_run(r["run"])["model"]["global_constraints"][0]["constant"] for p, r in rows.items()}
    np.testing.assert_allclose(10 * parts[2030] + 5 * parts[2040], 15 * CAP, rtol=1e-6)
    assert all(rows[p]["emissionsTco2"] <= parts[p] * (1 + 1e-6) for p in rows)


def test_d_every_period_meets_the_reliability_target(store: Path) -> None:  # noqa: F811
    target = 100.0
    seen, _ = _chain(store, _pathway_model(failing=True, oil=40.0), {"pathwayConfig": TWO}, adequacyLoop="on", loleTarget=target, loleSamples=1_000)
    loop = seen["adequacy"]
    assert loop["status"] in ("met", "tolerance")  # the loop also ends when less firm capacity than the tolerance is missing
    by_period = {y["period"]: y for y in loop["periods"]}
    for y in by_period.values():
        assert y["lole"] <= target or y["shortfallMw"] < max(START.tolerance_mw, START.tolerance_pct / 100 * y["peakLoadMw"])
    for row in seen["periods"]["rows"]:
        y = by_period[row["period"]]
        _agrees_from_a_new_seed(run_store.get_run(row["run"]), loop, y["lole"], y["standardError"])
