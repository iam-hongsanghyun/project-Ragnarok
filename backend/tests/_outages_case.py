"""One small model on which every outage figure is captured: 3 buses (one of them a tank), one week of hours, all numbers assumed for the test.

``fixtures/outages_baseline.json`` holds :func:`figures` as they were before the outage calculation was put in one place
(docs/structure-map.md, section 4.4), but for the figures of :data:`CHANGED`, which were captured again on 2026-12-24 when the user asked for one sampler and
for an outage rate that acts once. A change of any draw, date or reliability figure shows there.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np
import pandas as pd

from backend.tests._outage_data import with_outages

HOURS = 168
TIMES = pd.date_range("2030-01-01", periods=HOURS, freq="h")
STAMPS = [t.isoformat() for t in TIMES]
CHAIN = {"outages": "samples", "outageSamples": 3, "outageSeed": 5, "loleSamples": 40, "loleSeed": 3}
#: What the one sampler and the rate that acts once changed: the LOLE of PASA and the three outage studies. The rest is as it was before both.
CHANGED = {("chain partial", "lole"), ("chain full", "lole"), ("study draws partial",), ("study draws full",)} | {
    (run, study) for run in ("run partial, no outage", "run partial, sample 1", "run full, no outage") for study in ("outageMc", "convergenceSampling", "elcc")
}
STUDY = {"enabled": True, "seed": 7, "forcedOutageRate": 0.06, "mttrHours": 12.0}
OPTIONS = {
    "snapshotCount": HOURS, "snapshotWeight": 1.0, "enableLoadShedding": True,
    "outageMcConfig": {**STUDY, "nMembers": 60}, "elccConfig": {**STUDY, "nMembers": 60, "carriers": ["gas"]},
    "convergenceConfig": {**STUDY, "targetMetric": "eue", "tolerance": 1e-9, "batchSize": 30, "maxMembers": 90, "maintenanceEnabled": True, "maintenanceWeeks": 0.25},
}


def model(partial: bool = True) -> dict[str, Any]:
    """Two dispatchable generators (one of three units), solar, a battery, a DC link that states a rate, a line, and a store behind two links."""
    third = {"partial_outage_rate": 0.1, "partial_outage_capacity_pu": 0.6, "partial_outage_repair_hours": 6.0} if partial else {}
    need = {"maintainable": True, "maintenance_duration": 24.0}
    return {
        "buses": [{"name": n, "carrier": "AC"} for n in ("b1", "b2")] + [{"name": "tank", "carrier": "H2"}],
        "carriers": [{"name": c} for c in ("AC", "H2", "gas", "coal", "solar", "battery")],
        "snapshots": [{"snapshot": s} for s in STAMPS],
        "loads": [{"name": "L", "bus": "b2", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": s, "L": 330.0 + 60.0 * np.sin(2 * np.pi * i / 24) + i // 24 * 5.0} for i, s in enumerate(STAMPS)],
        "generators": [
            {"name": "gas", "bus": "b1", "carrier": "gas", "p_nom": 150.0, "marginal_cost": 60.0, "forced_outage_rate": 0.1, "mean_time_to_repair": 8.0, **need, **third},
            {"name": "coal", "bus": "b2", "carrier": "coal", "p_nom": 300.0, "marginal_cost": 30.0, "outage_unit_mw": 100.0, **need, "maintenance_pu": 0.5, "maintenance_events": 2},
            {"name": "sun", "bus": "b2", "carrier": "solar", "p_nom": 80.0, "marginal_cost": 0.0},
        ],
        "generators-p_max_pu": [{"snapshot": s, "sun": max(0.0, float(np.sin(2 * np.pi * (i % 24 - 6) / 24)))} for i, s in enumerate(STAMPS)],
        "storage_units": [{"name": "battery", "bus": "b2", "carrier": "battery", "p_nom": 30.0, "max_hours": 4.0, "cyclic_state_of_charge": True}],
        "stores": [{"name": "h2", "bus": "tank", "carrier": "H2", "e_nom": 100.0, "e_cyclic": True}],
        "links": [
            {"name": "dc", "bus0": "b1", "bus1": "b2", "carrier": "AC", "p_nom": 200.0, "p_min_pu": -1.0, "forced_outage_rate": 0.03},
            {"name": "make", "bus0": "b2", "bus1": "tank", "carrier": "H2", "p_nom": 10.0, "efficiency": 0.7},
            {"name": "use", "bus0": "tank", "bus1": "b2", "carrier": "H2", "p_nom": 10.0, "efficiency": 0.5},
        ],
        "lines": [{"name": "ac", "bus0": "b1", "bus1": "b2", "x": 0.1, "s_nom": 200.0}],
    }


def _digest(values: Any) -> str:
    """Of an array whose every value must stay: the draws themselves."""
    a = np.ascontiguousarray(np.asarray(values, dtype=float))
    return f"{a.shape} {hashlib.sha256(a.tobytes()).hexdigest()}"


def figures() -> dict[str, Any]:
    """Every outage figure of the case, as JSON data."""
    from backend.app.outages import maintenance, samples, units
    from backend.app.outages.placement_study import place_maintenance
    from backend.app.outages.sampler import sample_outage_masks
    from backend.market.structure.stages.chain import adequacy_loop, settings
    from backend.results.analysis.reliability import convergence, elcc, outage_mc  # noqa: F401 - the studies the run below asks for
    from backend.run.engine.results import run_pypsa

    out: dict[str, Any] = {}
    chosen = settings.to_settings(settings.clean(CHAIN))
    for label, partial in (("partial", True), ("full", False)):
        m = with_outages(model(partial), 0.08, 10)  # the rate and the hours the captured figures were made with
        found = units.units(m)
        draws = [samples.shares_out(found, TIMES, seed=5, sample=k) for k in (1, 2, 3)]
        out[f"chain {label}"] = {
            "units": units.table(found), "average": samples.average_rows(found), "events": samples.draw(found, TIMES, seed=5, sample=1),
            "draws": [{"/".join(key): _digest(v) for key, v in one.items()} for one in draws],
            "too large": units.too_large(m, OPTIONS, found, chosen),
            "lole": adequacy_loop.System(m, OPTIONS, chosen).lole(),
        }
        for method in ("rule", "exact"):
            out[f"maintenance {label} {method}"] = maintenance.make(m, settings.to_settings(settings.clean({**CHAIN, "placeMethod": method})), options=OPTIONS)
        rates, repairs, weights = np.array([0.1, 0.05, 0.3]), np.array([8.0, 24.0, 2.0]), np.where(np.arange(HOURS) % 5 == 0, 3.0, 1.0)
        third = {"partial": units.partial_of(samples.Unit("generators", "x", 0.1, 8.0, 1, 0.1, 0.6, 6.0))} if partial else {}
        n = 1 if partial else 3
        out[f"study draws {label}"] = _digest(sample_outage_masks(["a", "b", "c"][:n], rates[:n], repairs[:n], weights, n_members=20, seed=11, **third))
        own = model(partial)  # the studies have a rate of their own for a unit that states none
        run_model = {**own, "generators": [{k: v for k, v in g.items() if not k.startswith("maint")} for g in own["generators"]]}
        runs = {"no outage": {}, "sample 1": {"outageSample": 1}} if partial else {"no outage": {}}
        for name, more in runs.items():
            given = {**run_model, samples.SHEET: samples.draw(found, TIMES, seed=5, sample=1)}
            res = run_pypsa(given, {"discountRate": 0.0, "carbonPrice": 0.0}, {**OPTIONS, **more})
            series = pd.DataFrame(res["outputs"]["series"]["generators-p"]).select_dtypes("number").sum()
            out[f"run {label}, {name}"] = {
                "MWh": {k: float(v) for k, v in series.items()},
                **{k: {a: b for a, b in (res[k] or {}).items() if a not in ("lolpSeries",)} for k in ("outageMc", "convergenceSampling", "elcc")},
            }
    mask, schedule = place_maintenance(["a", "b"], np.array([50.0, 80.0]), 300.0 + 40.0 * np.cos(np.arange(HOURS) / 9.0), np.ones(HOURS), maintenance_weeks=0.2)
    out["study placement"] = {"mask": _digest(mask), "schedule": schedule}
    return json.loads(json.dumps(out, default=float))
