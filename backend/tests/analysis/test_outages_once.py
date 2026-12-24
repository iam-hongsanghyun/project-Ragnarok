"""The outage rate acts once in the outage studies, also when the run they read already obeys an outage sample or the mean loss (docs/structure-map.md, section 4.4).

Case, assumed for the test only: one week (168 h), load 100 MW flat, one gas unit ``G`` of 100 MW, forced outage rate f = 0.2, 5 h to repair, unserved load allowed.
Every MW that ``G`` lacks is missing, so for each study: effective availability of G = 1 - EUE / (100 MW * 8760 h) = 1 - LOLE / 8760 = 1 - f.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.analysis.reliability.adequacy import maintenance_available_pmax
from backend.app.outages import maintenance_schedule, samples
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa

F, REPAIR, HOURS, MEMBERS = 0.2, 5.0, 168, 400
TIMES = pd.date_range("2030-01-01", periods=HOURS, freq="h")
UNIT = samples.Unit("generators", "G", F, REPAIR)
SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}
WINDOW = {"snapshotCount": HOURS, "snapshotWeight": 1.0, "enableLoadShedding": True}
COMMON = {"enabled": True, "seed": 7}
STUDIES = {
    "outageMcConfig": {**COMMON, "nMembers": MEMBERS}, "elccConfig": {**COMMON, "nMembers": MEMBERS, "carriers": ["gas"]},
    "convergenceConfig": {**COMMON, "targetMetric": "eue", "tolerance": 1e-9, "batchSize": 200, "maxMembers": MEMBERS},
}
SHEETS = {0: samples.average_rows([UNIT]), 1: samples.draw([UNIT], TIMES, seed=5, sample=1)}


def _model(**sheets: Any) -> dict[str, Any]:
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "gas"}], "snapshots": [{"snapshot": t.isoformat()} for t in TIMES],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [{"name": "G", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0, "forced_outage_rate": F, "mean_time_to_repair": REPAIR}],
        **sheets,
    }


def _studies(res: dict[str, Any]) -> dict[str, Any]:
    return {k: res[k] for k in ("outageMc", "elcc", "convergenceSampling")}


@pytest.mark.parametrize("sample", [0, 1])
def test_a_run_with_outages_gives_the_studies_of_a_run_without(sample: int) -> None:
    clean = run_pypsa(_model(), SCENARIO, {**WINDOW, **STUDIES})
    res = run_pypsa(_model(**{samples.SHEET: SHEETS[sample]}), SCENARIO, {**WINDOW, **STUDIES, samples.OPTION_KEY: sample})
    served = sum(float(r["G"]) for r in res["outputs"]["series"]["generators-p"]) / (100 * HOURS)
    lost = SHEETS[sample][0]["share_out"] if sample == 0 else sum((pd.Timestamp(r["end"]) - pd.Timestamp(r["start"])) / pd.Timedelta(hours=1) for r in SHEETS[1]) / HOURS
    assert lost > 0 and served == pytest.approx(1 - lost, abs=1e-6)  # the run itself still has its outages
    assert _studies(res) == _studies(clean)
    seen = (res["outageMc"]["eueDistribution"]["mean"] / 100, res["convergenceSampling"]["estimate"] / 100, res["elcc"]["baselineLoleHrs"])
    # 400 members of 168 h with outages of 5 h: the standard error of a mean share is near 0.4 % points. The seed is fixed.
    np.testing.assert_allclose([1 - x / 8760 for x in seen], 1 - F, rtol=0, atol=0.015)


def test_planned_outages_stay_and_only_the_units_that_are_drawn_are_taken_back() -> None:
    planned = {maintenance_schedule.SHEET: [{"component": "generators", "name": "G", "start": "2030-01-05", "end": "2030-01-06", "share_out": 1.0}]}
    n, _ = build_network(_model(**planned, **{samples.SHEET: SHEETS[0]}), SCENARIO, {**WINDOW, samples.OPTION_KEY: 0})
    dated = np.where((np.arange(HOURS) >= 96) & (np.arange(HOURS) < 144), 0.0, 1.0)
    np.testing.assert_allclose(maintenance_available_pmax(n)["G"], dated * (1 - F))
    np.testing.assert_allclose(maintenance_available_pmax(n, draws=["G"])["G"], dated)
    np.testing.assert_allclose(maintenance_available_pmax(n, draws=["other"])["G"], dated * (1 - F))


def test_an_availability_written_after_the_outages_is_not_taken_back() -> None:
    n, _ = build_network(_model(**{samples.SHEET: SHEETS[0]}), SCENARIO, {**WINDOW, samples.OPTION_KEY: 0})
    n.generators_t.p_max_pu["G"] = 0.5
    assert (maintenance_available_pmax(n, draws=["G"])["G"] == 0.5).all()
