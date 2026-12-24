"""Per-unit outage rates reach every adequacy study (they used to be dropped by the network build)."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from backend.app.outages.outage_rates import unit_outage_rates
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa

OPTIONS = {"snapshotStart": 0, "snapshotCount": 24, "snapshotWeight": 1.0, "enableLoadShedding": False}
SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def _model(**columns: dict[str, Any]) -> dict[str, Any]:
    """Two 100 MW units for a load of 80 MW: load is lost only while both are out."""
    snaps = [f"2030-01-01T{h:02d}:00:00" for h in range(24)]
    gens = [{"name": n, "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": c} for n, c in (("a", 10.0), ("b", 20.0))]
    for column, values in columns.items():
        for g in gens:
            if g["name"] in values:
                g[column] = values[g["name"]]
    return {"buses": [{"name": "b"}], "carriers": [{"name": "gas"}], "snapshots": [{"snapshot": s} for s in snaps],
            "loads": [{"name": "L", "bus": "b", "p_set": 80.0}], "generators": gens}


def _rates(model: dict[str, Any]) -> tuple[list[float], list[float]]:
    n, _ = build_network(model, SCENARIO, OPTIONS)
    f, r = unit_outage_rates(n, model, ["b", "a"], default_rate=0.05, default_repair_hours=48.0)
    return f.tolist(), r.tolist()


def test_columns_are_read_by_name_and_blanks_take_the_default() -> None:
    assert _rates(_model(forced_outage_rate={"a": 0.3, "b": ""}, mean_time_to_repair={"b": "12"})) == ([0.05, 0.3], [12.0, 48.0])
    assert _rates(_model()) == ([0.05, 0.05], [48.0, 48.0])


def test_a_stated_zero_means_the_unit_never_fails() -> None:
    assert _rates(_model(forced_outage_rate={"a": 0}))[0] == [0.05, 0.0]


@pytest.mark.parametrize("column,value", [("forced_outage_rate", 5), ("forced_outage_rate", -0.1), ("forced_outage_rate", "lots"),
                                          ("mean_time_to_repair", 0)])
def test_an_unusable_value_names_the_unit(column: str, value: Any) -> None:
    with pytest.raises(ValueError, match=f"generators a: {column}"):
        _rates(_model(**{column: {"a": value}}))


def _studies(model: dict[str, Any]) -> dict[str, Any]:
    cfg = {"enabled": True, "nMembers": 4000, "seed": 1, "forcedOutageRate": 0.05, "mttrHours": 4.0}
    return run_pypsa(model, SCENARIO, {
        **OPTIONS, "outageMcConfig": cfg, "elccConfig": {**cfg, "carriers": ["gas"]},
        "convergenceConfig": {**cfg, "targetMetric": "lole", "tolerance": 1e-6, "batchSize": 500, "maxMembers": 4000},
    })


def test_every_study_uses_the_units_own_rates() -> None:
    """LOLE = 8760 h x P(both out) = 8760 x 0.4 x 0.2 = 700.8 h/yr; with the 5 % default it would be 21.9."""
    res = _studies(_model(forced_outage_rate={"a": 0.4, "b": 0.2}))
    expected = 8760 * 0.4 * 0.2
    np.testing.assert_allclose(res["outageMc"]["loleDistribution"]["mean"], expected, rtol=0.05)
    np.testing.assert_allclose(res["elcc"]["baselineLoleHrs"], expected, rtol=0.05)
    np.testing.assert_allclose(res["convergenceSampling"]["estimate"], expected, rtol=0.05)


def test_a_unit_that_never_fails_covers_the_load() -> None:
    assert _studies(_model(forced_outage_rate={"a": 0.0, "b": 0.5}))["outageMc"]["loleDistribution"]["mean"] == 0.0


def test_a_bad_rate_is_a_run_note_not_a_lost_run() -> None:
    res = _studies(_model(forced_outage_rate={"a": 5}))
    assert res["outageMc"] is None
    assert any("generators a: forced_outage_rate = 5" in n for n in res["narrative"])
