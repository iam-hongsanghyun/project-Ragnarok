"""The old demand-response settings give the results they gave before the common flexible-demand format (stage F1).

``fixtures/demand_response_baseline.json`` was captured from commit 5f702679, the last one before the format, with::

    python -m backend.tests.component.demand.test_demand_response_baseline

Do not write it again from later code: it is the proof that the results did not move. Each case holds the components the module
makes and the solved objective, dispatch, buffer levels and prices, for the rewiring at build time and for the workbook rows.
"""
from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pytest

from backend.component.demand import flexible as dr
from backend.paths import BACKEND_DIR
from backend.run.engine.network import build_network

STORED = BACKEND_DIR / "tests" / "fixtures" / "demand_response_baseline.json"
SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}
SHIFT = {"enabled": True, "shiftFraction": 0.3, "maxShiftHours": 3.0}
ELASTIC = {"elasticEnabled": True, "elasticFraction": 0.4, "wtpMax": 200.0}
HOURS = 12

CONFIGS: dict[str, dict[str, Any]] = {
    "shift_all": SHIFT,
    "shift_one": {**SHIFT, "loads": ["north"]},
    "elastic_all": ELASTIC,
    "both": {**SHIFT, **ELASTIC},
    "defaults": {"enabled": True, "shiftFraction": 0.2, "maxShiftHours": 4, "elasticEnabled": True, "elasticFraction": 0.2, "wtpMax": 200},
    "over_one": {**SHIFT, "shiftFraction": 1.7},          # clamped to 1
    "zero_hours": {**SHIFT, "maxShiftHours": 0.0},        # nothing to shift
    "unknown_load": {**SHIFT, "loads": ["north", "gone"]},
}


def model(periods: tuple[int, ...] = ()) -> dict[str, list[dict[str, Any]]]:
    """Two buses, a load with a series on each, a constant load and a load that is always zero. Every hour has its own fuel cost."""
    hours = [f"2030-01-01T{h:02d}:00:00" for h in range(HOURS)]
    axis = [{"period": p, "snapshot": s} for p in periods for s in hours] if periods else [{"snapshot": s} for s in hours]
    wave = [math.sin(2 * math.pi * (h - 3) / HOURS) for h in range(HOURS)]
    return {
        "buses": [{"name": "a", "carrier": "AC"}, {"name": "b", "carrier": "AC"}],
        "carriers": [{"name": "AC"}, {"name": "coal", "co2_emissions": 0.9}, {"name": "gas", "co2_emissions": 0.4}],
        "snapshots": axis,
        "loads": [{"name": "north", "bus": "a"}, {"name": "south", "bus": "b"}, {"name": "flat", "bus": "b", "p_set": 20.0},
                  {"name": "empty", "bus": "a"}],
        "loads-p_set": [{**r, "north": 100 + 50 * wave[i % HOURS], "south": 60 - 30 * wave[(i + 2) % HOURS], "empty": 0.0}
                        for i, r in enumerate(axis)],
        "generators": [
            {"name": "coal", "bus": "a", "carrier": "coal", "p_nom": 155.0},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 200.0},
        ],
        "generators-marginal_cost": [{**r, "coal": 10 + 0.37 * (i % HOURS), "gas": 80 + 1.3 * ((5 * i) % HOURS)} for i, r in enumerate(axis)],
        "links": [{"name": "ab", "bus0": "a", "bus1": "b", "p_nom": 40.0, "efficiency": 0.98, "marginal_cost": 0.1}],
    }


def _table(frame: Any) -> dict[str, list[float]]:
    return {str(c): [float(v) for v in frame[c]] for c in sorted(frame.columns, key=str)}


def solve(m: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    n, _ = build_network(m, SCENARIO, options)
    n.optimize(solver_name="highs")
    made = {
        "links": ("bus0", "bus1", "p_nom", "p_min_pu", "p_max_pu", "efficiency", "marginal_cost"),
        "stores": ("bus", "e_nom", "e_initial", "e_cyclic", "marginal_cost"),
        "generators": ("bus", "carrier", "p_nom", "p_min_pu", "marginal_cost"),
        "buses": ("carrier",),
        "loads": ("bus",),
    }
    return {
        "objective": float(n.objective),
        "components": {
            c: {str(i): {k: (v.item() if isinstance(v, np.generic) else v) for k, v in row.items()}
                for i, row in n.components[c].static[list(cols)].to_dict("index").items()}
            for c, cols in made.items()
        },
        "generators": _table(n.generators_t.p),
        "links": _table(n.links_t.p0),
        "stores": _table(n.stores_t.e),
        "prices": _table(n.buses_t.marginal_price),
        "demandResponse": dr.build_demand_response(n),
        "priceElastic": dr.build_price_elastic(n),
    }


def options(weight: float = 1.0, **more: Any) -> dict[str, Any]:
    return {"snapshotStart": 0, "snapshotCount": HOURS, "snapshotWeight": weight, **more}


def capture() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, cfg in CONFIGS.items():
        out[f"{name}/build"] = solve(model(), options(demandResponseConfig=cfg))
        out[f"{name}/rows"] = solve(dr.compute_rows(model(), cfg)["model"], options())
    pathway = {"enabled": True, "snapshotMappingMode": "explicit_period_column",
               "periods": [{"period": 2030, "objectiveWeight": 1.0, "yearsWeight": 1.0}, {"period": 2040, "objectiveWeight": 0.5, "yearsWeight": 1.0}]}
    out["pathway/build"] = solve(model((2030, 2040)), options(demandResponseConfig=CONFIGS["both"], pathwayConfig=pathway))
    return out


def same(now: Any, then: Any, where: str) -> None:
    if isinstance(then, dict):
        assert isinstance(now, dict) and set(now) == set(then), where
        for k in then:
            same(now[k], then[k], f"{where}/{k}")
    elif isinstance(then, list) and then and not isinstance(then[0], (dict, str)):
        np.testing.assert_allclose(now, then, rtol=1e-9, atol=1e-7, err_msg=where)
    elif isinstance(then, list):
        assert len(now) == len(then), where
        for i, (a, b) in enumerate(zip(now, then)):
            same(a, b, f"{where}/{i}")
    elif isinstance(then, float) and not isinstance(then, bool):
        np.testing.assert_allclose(now, then, rtol=1e-9, atol=1e-7, err_msg=where)
    else:
        assert now == then, where


@pytest.fixture(scope="module")
def now() -> dict[str, Any]:
    return json.loads(json.dumps(capture()))


@pytest.mark.parametrize("case", [*(f"{c}/{way}" for c in CONFIGS for way in ("build", "rows")), "pathway/build"])
def test_old_settings_give_the_results_from_before_the_format(now: dict[str, Any], case: str) -> None:
    same(now[case], json.loads(STORED.read_text(encoding="utf-8"))[case], case)


if __name__ == "__main__":
    STORED.write_text(json.dumps(capture(), separators=(",", ":")) + "\n", encoding="utf-8")
