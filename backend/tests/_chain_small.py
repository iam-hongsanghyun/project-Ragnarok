r"""The models of the chain in 24 hours, from noon to noon: two windows of 12 h, parted at midnight, where a plan of the chain has its point.

They are the models A and B of docs/optimisation-chain.md (test_chain_paths) and the model of test_chain_invest, with 12 h in the place of 100 h: load 100 MW, then
200 MW; D at 30/MWh (100 MW), diesel at 200/MWh. Every energy, and every cost of a MW for the run, is therefore 0.12 of the one stated there.

A: C at 10/MWh (100 MW) with at most 1,200 MWh. Best, all of C after midnight: 12*100*30 + 12*100*(10 + 30) = 84,000. Spread by hours, 600 and 600:
   186,000. All before midnight: 12*100*10 + 12*100*(30 + 200) = 288,000.
B: a 100 MW reservoir with 1,200 MWh and no inflow in the place of C. Best: 12*100*30 + 12*100*30 = 72,000.
Sized: base 480 per MW for the run (or 240) and 10/MWh, peak 60 per MW and 40/MWh.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from backend.run.engine import plan_paths as paths
from backend.run.engine.results import run_pypsa
from backend.structure.stages.chain import settings
from backend.tests.structure import test_chain_run, test_chain_stages
from backend.tests.structure.test_chain_paths import SCENARIO, _energy
from backend.tests.structure.test_chain_run import _chain, store

__all__ = ["BASE", "END", "HALF", "MID", "ROLLING", "SCENARIO", "STAMPS", "START", "STEP4", "TWO", "_built", "_capacity", "_chain", "_cost", "_energy", "_limit_plan", "_lt",
           "_model", "_mt", "_pathway", "_prepared", "_run", "_sized", "_storage_plan", "_total", "_work", "_years", "store"]

HALF = 12  # hours of one window
STAMPS = pd.date_range("2030-01-01T12:00", periods=2 * HALF, freq="h")
MID, END = STAMPS[HALF].isoformat(), (STAMPS[-1] + pd.Timedelta(hours=1)).isoformat()
START = settings.to_settings({})
ROLLING = {"rollingConfig": {"enabled": True, "horizonHours": HALF, "overlapHours": 0}}
STEP4 = {"stepHours": 4}
BASE = {"snapshotStart": 0, "snapshotCount": 2 * HALF, "snapshotWeight": 1.0, "enableLoadShedding": False, **ROLLING, "chainSettings": STEP4}


def _model(*, limit: bool = False, reservoir: bool = False, plan: list[dict[str, Any]] | None = None, **sheets: Any) -> dict[str, Any]:
    """Model A (``limit``), B (``reservoir``) or neither, with a ``plan`` to follow."""
    generators = [{"name": "D", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 30.0}, {"name": "diesel", "bus": "b", "carrier": "oil", "p_nom": 1000.0, "marginal_cost": 200.0}]
    if limit:
        generators.append({"name": "C", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0, "e_sum_max": 1_200.0})
    model: dict[str, Any] = {
        "buses": [{"name": "b"}], "carriers": [{"name": c} for c in ("gas", "oil", "coal", "water")],
        "snapshots": [{"snapshot": s.isoformat()} for s in STAMPS], "loads": [{"name": "L", "bus": "b", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": s.isoformat(), "L": 100.0 if i < HALF else 200.0} for i, s in enumerate(STAMPS)], "generators": generators, **sheets,
    }
    if reservoir:
        model["storage_units"] = [{"name": "R", "bus": "b", "carrier": "water", "p_nom": 100.0, "max_hours": 24.0, "p_min_pu": 0.0, "state_of_charge_initial": 1_200.0,
                                   "cyclic_state_of_charge": False}]
    if plan is not None:
        model[paths.SHEET] = plan
    return model


def _limit_plan(price: float | None, *, name: str = "C-e_sum_max", **extra: Any) -> list[dict[str, Any]]:
    """The best use of C: nothing before midnight, all of it after."""
    return [{"kind": "yearly_limits", "name": name, "time": t, "value": v, "price": price, **extra} for t, v in ((STAMPS[0].isoformat(), 0.0), (MID, 0.0), (END, 1_200.0))]


def _storage_plan(price: float | None, **extra: Any) -> list[dict[str, Any]]:
    """The best level of R: full until midnight, empty at the end."""
    return [{"kind": "storage_level", "name": "R", "time": t, "value": v, "price": price, **extra} for t, v in ((STAMPS[0].isoformat(), 1_200.0), (MID, 1_200.0), (END, 0.0))]


def _run(model: dict[str, Any], *, rolling: bool = True, hours: int = HALF, overlap: int = 0, scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    """An ordinary run, in windows unless ``rolling`` is off."""
    return run_pypsa(model, {**SCENARIO, **(scenario or {})}, {
        "snapshotStart": 0, "snapshotCount": len(model["snapshots"]), "snapshotWeight": 1.0, "enableLoadShedding": False,
        "rollingConfig": {"enabled": rolling, "horizonHours": hours, "overlapHours": overlap}, **options})


def _cost(result: dict[str, Any]) -> float:
    return sum(_energy(result, g) * c for g, c in (("C", 10.0), ("D", 30.0), ("diesel", 200.0)))


def _sized(base: float = 480.0, **sheets: Any) -> dict[str, Any]:
    """``base`` (its cost of a MW for the run) and ``peak``, both sized from 0."""
    model = _model(**sheets)
    extra = {"bus": "b", "p_nom": 0.0, "p_nom_extendable": True}
    model["generators"] = [{"name": "base", "carrier": "coal", "capital_cost": base, "marginal_cost": 10.0, **extra}, {"name": "peak", "carrier": "gas", "capital_cost": 60.0, "marginal_cost": 40.0, **extra}]
    return model


def _work(folder: Path, model: dict[str, Any], chain: Any = True, **options: Any) -> tuple[str, dict[str, Any]]:
    """Submit and let the queue's own worker run it, in this process: ``(signal, outcome.json)``."""
    return test_chain_run._work(folder, model, chain, **{**BASE, **options})


def _prepared(model: dict[str, Any], chain: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return test_chain_stages._prepared(model, chain, **{**ROLLING, **options})


def _mt(model: dict[str, Any], chain: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return test_chain_stages._mt(model, chain, scenario, **{**ROLLING, **options})


def _lt(model: dict[str, Any], step: float, **options: Any) -> dict[str, Any]:
    data = _prepared(model, {"ltStepHours": step}, chainStage={"kind": "invest"}, **options)
    return run_pypsa(data["model"], data["scenario"], data["options"])


def _capacity(result: dict[str, Any]) -> dict[str, float]:
    return {r["name"]: r["value"] for r in result["chainCapacities"]["rows"]}


def _total(result: dict[str, Any]) -> float:
    return sum(c["value"] for c in result["costBreakdown"])


# ── two investment periods ───────────────────────────────────────────────────


def _pathway(*rows: tuple[int, float, float], **extra: Any) -> dict[str, Any]:
    """``rows``: period, weight in the objective, years it stands for."""
    return {"enabled": True, "periods": [{"period": p, "objectiveWeight": w, "yearsWeight": y} for p, w, y in rows], **extra}


TWO = _pathway((2030, 1.0, 10.0), (2040, 0.5, 5.0))


def _years(model: dict[str, Any], loads: dict[int, float]) -> dict[str, Any]:
    """``model`` with its 24 snapshots in every period, and its load times a factor."""
    return {**model, "snapshots": [{**r, "period": p} for p in loads for r in model["snapshots"]],
            "loads-p_set": [{**r, "period": p, "L": r["L"] * f} for p, f in loads.items() for r in model["loads-p_set"]]}


def _built() -> dict[str, Any]:
    """``base`` at 240 per MW carries everything: 200 MW in 2030, 400 from 2040. ``late`` is base that can only be built for 2040."""
    model = _sized(240.0)
    model["generators"].append({**model["generators"][0], "name": "late", "build_year": 2040})
    return _years(model, {2030: 1.0, 2040: 2.0})
