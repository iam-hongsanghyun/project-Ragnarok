r"""The chain on model S against one full solve (docs/optimisation-chain.md §5.1), one block per built step.

$$ g_{true} = 100\,\frac{C_{chain} - C^*}{C^*}, \qquad g_{rep} = 100\,\frac{C_{chain} - C_{coarse}}{C_{coarse}} $$
ASCII: true = 100*(C_chain - C_full)/C_full; reported = 100*(C_chain - C_coarse)/C_coarse

:math:`C^*`: cost of one full hourly solve, :math:`C_{coarse}`: cost of LT, or of MT without LT (currency, 60 days). In every check the true gap
is not above the reported one and the CO2 cap holds. The figures are captured: a change that makes one of them worse fails here.

Each check alone: ``pytest backend/tests/market/structure/test_chain_model_s.py -k a2`` (``b``, ``c1``, ``c2``, ``c3``, ``test_d``). All others without them: ``-m "not model_s"``.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.results.results.history import run_store
from backend.market.structure.stages.chain import adequacy_loop, figures
from backend.app.outages import units as outages
from backend.market.structure.stages.chain import report
from backend.app.outages import samples
from backend.market.structure.stages.chain import settings
from backend.run.engine.network import build_network
from backend.run.engine.network.snapshots import run_times
from backend.run.engine.results import run_pypsa
from backend.tests._chain_model_s import PathwayS, SizeS, model_s, pathway_s
from backend.tests.market.structure.test_chain_paths import SCENARIO
from backend.tests.market.structure.test_chain_run import _work, store  # noqa: F401 - store is a fixture
from backend.tests.market.structure.test_chain_stages import _mt

pytestmark = pytest.mark.model_s

SHED = {"enableLoadShedding": True, "loadSheddingCost": 3_000.0}
WINDOWS = {"rollingConfig": {"enabled": True, "horizonHours": 240, "overlapHours": 72}}
GAP_ATOL = 0.05  # percentage points
ROUNDING = 1e-5  # percentage points; costs are stored in whole currency units


def _full(size: SizeS, model: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    """One solve of all 60 days with everything free that the model leaves free."""
    return run_pypsa(model or model_s(size), dict(SCENARIO), {**size.options, **SHED, "rollingConfig": {"enabled": False}, **options})


def _chain(folder: Path, size: SizeS, **chain_settings: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(report, stored ST run)`` of Run chain, with the settings the test does not state at their starting values."""
    signal, outcome = _work(folder, model_s(size), **size.options, **SHED, **WINDOWS, chainSettings=chain_settings)
    assert signal == "ok", outcome
    return report.compare(outcome["runName"], settings.to_settings({})), run_store.get_run(outcome["runName"])


def _percent(cost: float, base: float) -> float:
    return 100.0 * (cost / base - 1.0)


def _close(measured: Any, captured: Any, *, rtol: float = 0.0, atol: float = GAP_ATOL) -> None:
    np.testing.assert_allclose(measured, captured, rtol=rtol, atol=atol)


def _within_cap(seen: dict[str, Any], size: SizeS) -> None:
    runs = (seen["outages"] or {}).get("samples") or [seen["st"]]
    assert size.co2_cap is not None and all(r["emissionsTco2"] <= size.co2_cap * (1 + 1e-6) for r in runs)


# ── a2: MT to ST ─────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def best() -> float:
    """``C*`` of S with fixed capacities."""
    cost = figures.of_result(_full(SizeS()))["cost"]
    _close(cost, 42_296_397, rtol=1e-5, atol=0)
    return cost


@pytest.mark.parametrize("method,step,gap,shed", [
    ("target", 1, 0.0, 0.0), ("target", 3, 3.431, 498.0), ("target", 6, 9.094, 1_320.0),
    ("hard", 3, 0.0089, 0.0), ("hard", 6, 0.0236, 0.0),
])
def test_a2_gap_of_mt_to_st(store: Path, best: float, method: str, step: int, gap: float, shed: float) -> None:  # noqa: F811
    """With ``target`` at its starting band the run uses the CO2 cap up too early and sheds load at the end; ``hard`` does not.

    True and reported gap are equal here: no limit on power binds in MT or in the full solve, so only total energy and CO2 set the cost.
    """
    seen, _ = _chain(store, SizeS(), stepHours=step, method=method)
    true, reported = _percent(seen["st"]["cost"], best), seen["gapPercent"]
    assert seen["mt"]["cost"] <= best * (1 + 1e-6) and -ROUNDING <= true <= reported + ROUNDING
    _close([true, reported], [gap, gap])
    _close(seen["st"]["shedMwh"], shed, rtol=0.02, atol=1.0)
    _within_cap(seen, SizeS())


# ── b: LT first ──────────────────────────────────────────────────────────────

FREE = SizeS(free=("gas", "wind", "bat"))


@pytest.fixture(scope="module")
def best_build() -> tuple[float, dict[str, float]]:
    """``C*`` of S with free gas, wind and battery, and the capacities of that solve (MW)."""
    result = _full(FREE)
    cost, built = figures.of_result(result)["cost"], {r["name"]: r["p_nom_opt_mw"] for r in result["expansionResults"]}
    _close(cost, 30_309_281, rtol=1e-5, atol=0)
    _close([built[k] for k in FREE.free], [242.2, 1_115.4, 127.5], rtol=0.01, atol=0.5)
    return cost, built


@pytest.mark.parametrize("step,true_gap,reported_gap,mw", [
    (1, 0.015, 0.015, [242.2, 1_115.4, 127.5]), (4, 0.061, 0.378, [255.0, 1_113.8, 107.0]), (6, 0.539, 0.998, [250.6, 1_113.9, 35.1]),
])
def test_b_lt_against_the_full_solve(
    store: Path, best_build: tuple[float, dict[str, float]], step: int, true_gap: float, reported_gap: float, mw: list[float],  # noqa: F811
) -> None:
    cost, _ = best_build
    seen, _ = _chain(store, FREE, ltStepHours=step)
    lt = seen["lt"]
    assert lt["cost"] <= cost * (1 + 1e-6)  # the lower bound of §2.3
    true = _percent(lt["chainCost"], cost)
    assert -ROUNDING <= true <= lt["atMostPercent"] + ROUNDING
    _close([true, lt["atMostPercent"]], [true_gap, reported_gap])
    built = {r["name"]: r["value"] for r in lt["capacities"]}
    _close([built[k] for k in FREE.free], mw, rtol=0.01, atol=0.5)
    assert seen["st"]["shedMwh"] == 0.0
    _within_cap(seen, FREE)


# ── c1: maintenance placed by PASA ───────────────────────────────────────────

#: A looser cap than the other checks: at 350,000 t the outages of coal and gas leave too little CO2, load is shed for that reason alone, and
#: PyPSA's own placement is still 30 % from its bound after ten minutes.
PLANNED = SizeS(maintenance=True, co2_cap=600_000.0)
MIP_GAP = 1e-3


@pytest.fixture(scope="module")
def placed_by_pypsa() -> float:
    """``C*`` with the outages of coal, gas and oil placed by PyPSA (``maintainable``) in the full solve, to ``MIP_GAP``."""
    n, _ = build_network(model_s(PLANNED), SCENARIO, {**PLANNED.options, **SHED})
    status, _ = n.optimize(solver_name="highs", include_objective_constant=False, log_to_console=False, solver_options={"mip_rel_gap": MIP_GAP})
    assert status == "ok"
    _close(n.objective, 30_285_158, rtol=MIP_GAP, atol=0)
    return float(n.objective)


@pytest.mark.parametrize("method,peak,true_gap,reported_gap", [("rule", 1_296.4, 0.037, 0.074), ("exact", 1_210.0, 0.287, 0.043)])
def test_c1_placed_maintenance_against_pypsa(
    store: Path, placed_by_pypsa: float, method: str, peak: float, true_gap: float, reported_gap: float,  # noqa: F811
) -> None:
    """``exact`` has the lower peak ``Z`` and the higher cost: ``Z`` is what is left for reliability, not money.

    ST and MT both keep PASA's dates, so ST against MT does not hold the cost of the dates and is no bound on the true gap. The bound of §2.3 is
    the cost without maintenance.
    """
    without = figures.of_result(_mt(model_s(dataclasses.replace(PLANNED, maintenance=False)), {"stepHours": 3}, **SHED))["cost"]
    seen, _ = _chain(store, PLANNED, placeMethod=method)
    _close(seen["maintenance"]["peakAfter"], peak, atol=0.1)
    true = _percent(seen["st"]["cost"], placed_by_pypsa)
    assert -100 * MIP_GAP <= true <= _percent(seen["st"]["cost"], without)
    _close(true, true_gap, atol=GAP_ATOL + 100 * MIP_GAP)
    _close(seen["gapPercent"], reported_gap)
    assert seen["maintenance"]["placed"] == 3 and seen["st"]["shedMwh"] == 0.0
    _within_cap(seen, PLANNED)


# ── c2: forced outages in ST ─────────────────────────────────────────────────

FAILING = SizeS(outages=True)
K = 10


@pytest.fixture(scope="module")
def best_of_samples() -> float:
    """Mean ``C*`` over the outage samples ST solves. Each full solve knows its outages in advance, which ST does not."""
    start = settings.to_settings({})
    model = model_s(FAILING)
    units, times = outages.units(model, start), run_times(model, FAILING.options)
    seen = []
    for k in range(1, K + 1):
        rows = samples.draw(units, times, seed=int(start.outage_seed), sample=k)
        seen.append(figures.of_result(_full(FAILING, {**model, samples.SHEET: rows}, **{samples.OPTION_KEY: k})))
    assert sum(s["shedMwh"] for s in seen) == 0.0
    mean = float(np.mean([s["cost"] for s in seen]))
    _close(mean, 43_181_668, rtol=1e-4, atol=0)
    return mean


@pytest.mark.parametrize("method,first,mean,error,true_gap,reported_gap", [
    ("target", 51_985_708, 55_872_764, 4_433_021, 29.39, 32.10), ("hard", 44_494_532, 46_115_277, 1_319_637, 6.79, 9.03),
])
def test_c2_outage_samples_against_full_solves(
    store: Path, best_of_samples: float, method: str, first: float, mean: float, error: float, true_gap: float, reported_gap: float,  # noqa: F811
) -> None:
    """The plan comes from the average loss and is not made again when units fail: ``target`` runs out of CO2 in the last days and sheds load."""
    seen, _ = _chain(store, FAILING, outages="samples", outageSamples=K, method=method)
    cost = seen["outages"]["spread"]["cost"]
    true = _percent(cost["mean"], best_of_samples)
    assert 0 <= true <= seen["gapPercent"]
    _close([seen["outages"]["samples"][0]["cost"], cost["mean"], cost["standardError"]], [first, mean, error], rtol=0.01, atol=0)
    _close([true, seen["gapPercent"]], [true_gap, reported_gap], atol=1.0)
    _within_cap(seen, FAILING)


# ── c3: the loop of LT and PASA ──────────────────────────────────────────────

_PLANTS = SizeS().plants
#: With 600 MW of oil S is adequate whatever LT builds (LOLE 0), so the loop would have nothing to do.
SHORT = dataclasses.replace(FREE, outages=True, plants={**_PLANTS, "oil": dataclasses.replace(_PLANTS["oil"], p_nom=100.0)})


def test_c3_lole_after_the_loop_from_a_new_seed(store: Path) -> None:  # noqa: F811
    target = 3.0
    seen, run = _chain(store, SHORT, adequacyLoop="on", loleTarget=target, loleSamples=1_000, method="hard")
    loop = seen["adequacy"]
    assert loop["met"] and loop["status"] == "met" and len(loop["passes"]) == 3
    _close([p["lole"] for p in loop["passes"]], [100.77, 3.30, 2.71], rtol=0.02, atol=0.1)
    again = dataclasses.replace(settings.of_run(run["options"]), lole_seed=loop["seed"] + 1)
    lole, error = adequacy_loop.System(run["model"], run["options"], again).lole()
    print(f"LOLE from a new seed: {lole:.3f} +- {error:.3f} h/yr")
    last = loop["passes"][-1]  # the same build on other samples: the two draws agree within the error of both
    assert error is not None and abs(lole - last["lole"]) <= 2 * (error**2 + last["standardError"]**2) ** 0.5
    _within_cap(seen, SHORT)


# ── d: two investment periods ────────────────────────────────────────────────

TWO = PathwayS()
LIMITS = ("co2", "coal")


@dataclasses.dataclass(frozen=True)
class FullPathway:
    """One hourly solve of both periods. ``years``: cost of one year per period (currency); ``used``: tCO2 and coal MWh of one year; ``built``: MW."""

    cost: float
    years: dict[int, float]
    used: dict[int, tuple[float, float]]
    built: dict[str, float]


@pytest.fixture(scope="module")
def best_pathway() -> FullPathway:
    n, _ = build_network(pathway_s(TWO), SCENARIO, {**TWO.options, **SHED})
    status, _ = n.optimize(solver_name="highs", multi_investment_periods=True, include_objective_constant=False, log_to_console=False)
    assert status == "ok"
    gens, power = n.generators, n.generators_t.p
    sized = pd.concat([x.loc[x["p_nom_extendable"], ["p_nom_opt", "capital_cost", "build_year"]] for x in (gens, n.storage_units)])
    years, used = {}, {}
    for y in TWO.periods:
        energy = power.loc[y.period].sum()
        there = sized[sized["build_year"] <= y.period]
        years[y.period] = float((energy * gens["marginal_cost"]).sum() + (there["p_nom_opt"] * there["capital_cost"]).sum())
        used[y.period] = float((energy / gens["efficiency"] * gens["carrier"].map(n.carriers["co2_emissions"])).sum()), float(energy["coal"])
        assert energy[gens.index[gens["carrier"] == "LoadShedding"]].sum() == pytest.approx(0, abs=1e-3)
    cost = float(n.objective)
    assert sum(y.weight * years[y.period] for y in TWO.periods) == pytest.approx(cost, rel=1e-9)
    _close(cost, 33_335_961, rtol=1e-5, atol=0)
    return FullPathway(cost, years, used, {k: float(sized.at[k, "p_nom_opt"]) for k in TWO.names})


def test_d_every_limit_binds_in_the_full_solve(best_pathway: FullPathway) -> None:
    """Else the checks of the parts below would pass whatever the parts are. Load grows, so both periods build."""
    _close([best_pathway.used[y.period] for y in TWO.periods], [(123_286.6, 120_000.0), (113_426.8, 80_000.0)], rtol=1e-3, atol=0)
    assert sum(y.years * best_pathway.used[y.period][0] for y in TWO.periods) == pytest.approx(TWO.co2_cap, rel=1e-6)
    _close([best_pathway.built[k] for k in TWO.names], [341.7, 1_599.0, 128.0, 25.6, 563.5, 0.0], rtol=0.01, atol=0.5)


@pytest.mark.parametrize("step,true_gap,reported_gap,year_gaps,mw,co2", [
    (1, 0.019, 0.019, (0.013, 0.027), (341.7, 1_599.0, 128.0, 25.6, 563.5, 0.0), (123_286.6, 113_426.8)),
    (4, 0.316, 0.967, (0.510, 0.074), (330.8, 1_608.5, 87.7, 41.7, 515.9, 0.0), (123_028.9, 113_942.2)),
    (6, 0.501, 1.397, (0.817, 0.104), (357.1, 1_590.9, 55.2, 7.5, 569.3, 9.2), (123_528.0, 112_944.1)),
])
def test_d_two_periods_against_the_full_pathway(
    store: Path, best_pathway: FullPathway, step: int, true_gap: float, reported_gap: float, year_gaps: tuple[float, ...],  # noqa: F811
    mw: tuple[float, ...], co2: tuple[float, ...],
) -> None:
    """``year_gaps``: cost of each year against the same year of the full solve. A year may be cheaper there than in the chain, and the other way
    round: only the weighted total is bounded. ``mw`` in the order of ``TWO.names``; ``co2``: the part of one year (t)."""
    signal, outcome = _work(store, pathway_s(TWO), **TWO.options, **SHED, **WINDOWS, chainSettings={"ltStepHours": step})
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], settings.to_settings({}))
    total, rows = seen["periods"], {r["period"]: r for r in seen["periods"]["rows"]}

    # Cost: LT is the lower bound, and the true gap is not above the reported one.
    true = _percent(total["total"], best_pathway.cost)
    assert total["ltCost"] <= best_pathway.cost * (1 + 1e-6) and -ROUNDING <= true <= total["atMostPercent"] + ROUNDING
    years = [_percent(rows[y.period]["yearCost"], best_pathway.years[y.period]) for y in TWO.periods]
    print(f"step {step}: true {true:.4f} reported {total['atMostPercent']:.4f} years {years}")
    _close([true, total["atMostPercent"]], [true_gap, reported_gap])
    _close(years, year_gaps)

    # Capacities: what LT chose, and what each single year runs with.
    built = {r["name"]: r["value"] for r in seen["lt"]["capacities"]}
    _close([built[k] for k in TWO.names], mw, rtol=0.01, atol=0.5)
    runs = {p: run_store.get_run(r["run"]) for p, r in rows.items()}
    for p, run in runs.items():
        have = {r["name"]: r["p_nom"] for sheet in ("generators", "storage_units") for r in run["model"][sheet]}
        _close([have[k] for k in TWO.names], [0.0 if k.endswith("2040") and p < 2040 else built[k] for k in TWO.names], rtol=1e-6, atol=1e-2)

    # Limits: the parts add up to the whole, and no year uses more than its part. No load is shed.
    parts = {p: {r["name"].removesuffix(str(p)): r["constant"] for r in run["model"]["global_constraints"]} for p, run in runs.items()}
    assert all(set(part) == set(LIMITS) for part in parts.values())
    assert sum(y.years * parts[y.period]["co2"] for y in TWO.periods) == pytest.approx(TWO.co2_cap, rel=1e-6)
    _close([parts[y.period]["co2"] for y in TWO.periods], co2, rtol=2e-3, atol=0)
    for y in TWO.periods:
        assert y.coal_cap is not None and y.years * parts[y.period]["coal"] == pytest.approx(y.coal_cap, rel=1e-9)
        coal = sum(g["coal"] for g in runs[y.period]["result"]["outputs"]["series"]["generators-p"])
        for use, limit in ((rows[y.period]["emissionsTco2"], "co2"), (coal, "coal")):
            assert use <= parts[y.period][limit] * (1 + 1e-6)
        assert rows[y.period]["shedMwh"] == 0.0


def test_d_every_period_meets_the_reliability_target(store: Path) -> None:  # noqa: F811
    """S over two periods with 100 MW of oil, as in c3. From a new seed each period is at the target within the error of both draws."""
    target = 3.0
    short = dataclasses.replace(TWO, year=dataclasses.replace(
        TWO.year, outages=True, plants={**TWO.year.plants, "oil": dataclasses.replace(TWO.year.plants["oil"], p_nom=100.0)}))
    signal, outcome = _work(store, pathway_s(short), **short.options, **SHED, **WINDOWS, chainSettings={
        "adequacyLoop": "on", "loleTarget": target, "loleSamples": 1_000})
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], settings.to_settings({}))
    loop = seen["adequacy"]
    for p in loop["passes"]:
        print(p["pass"], [(y["period"], y["requiredMw"], y["firmMw"], round(y["lole"], 2), y["standardError"], y["shortfallMw"]) for y in p["periods"]])
    enough = settings.to_settings({})  # the loop also ends when less firm capacity than this is missing
    assert loop["status"] in ("met", "tolerance")
    for y in loop["periods"]:
        assert y["lole"] <= target or y["shortfallMw"] < max(enough.tolerance_mw, enough.tolerance_pct / 100 * y["peakLoadMw"])
    for y in seen["periods"]["rows"]:
        run = run_store.get_run(y["run"])
        again = dataclasses.replace(settings.of_run(run["options"]), lole_seed=loop["seed"] + 1)
        lole, error = adequacy_loop.System(run["model"], run["options"], again).lole()
        print(f"{y['period']}: LOLE from a new seed {lole:.3f} +- {error:.3f} h/yr")
        first = next(x["standardError"] for x in loop["periods"] if x["period"] == y["period"])
        assert error is not None and lole <= target + 2 * (error**2 + first**2) ** 0.5
