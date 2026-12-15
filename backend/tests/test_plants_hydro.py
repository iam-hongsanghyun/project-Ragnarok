"""Hydro cascade against hand-calculated cases (two dams in a line, with and without travel time) and the water balance.

Case: 1 kWh/m3 at both dams, 1 m3/s = 3.6 thousand m3/h. Upper: inflow 10 m3/s = 36 thousand m3/h -> 36 MW; lower has no own inflow.
"""
from __future__ import annotations

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.app.plants import catalog, registry
from backend.pypsa.results import run_pypsa

from ._plants_fixtures import SCENARIO, add_plant, grid, series

RTOL, ATOL = 1e-6, 1e-5


def _case(delay: int = 0, before: float | None = None, inflow=10.0):
    base = grid(8, load_mw=100.0)
    base["generators"] = [{"name": "gas", "bus": "grid", "p_nom": 500, "marginal_cost": 50.0}]
    upper = {"name": "upper", "downstream": "lower", "turbineMw": 50, "energyPerWaterKwhM3": 1.0, "inflowM3s": inflow, "travelTimeH": delay, "releaseBeforeM3s": before}
    return add_plant(base, "hydro_cascade", {"plantId": "c", "dams": [upper, {"name": "lower", "turbineMw": 50, "energyPerWaterKwhM3": 1.0}]})


@pytest.mark.parametrize(("delay", "before", "head"), [(0, None, 36.0), (3, None, 0.0), (3, 5.0, 18.0)])
@pytest.mark.parametrize("rolling", [False, True])
def test_two_run_of_river_dams_in_a_line(delay: int, before: float | None, head: float, rolling: bool) -> None:
    model, _ = _case(delay, before)
    options = {"rollingConfig": {"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 2}} if rolling else {}
    res = run_pypsa(model, SCENARIO, options)
    assert_allclose(series(res, "links-p0", "c_upper_turbine"), np.full(8, 36.0), rtol=RTOL, atol=ATOL)
    want = np.full(8, 36.0)
    want[:delay] = head
    assert_allclose(series(res, "links-p0", "c_lower_turbine"), want, rtol=RTOL, atol=ATOL)
    assert_allclose(-np.array(series(res, "links-p1", "c_upper_river")), want, rtol=RTOL, atol=ATOL)


def test_series_is_stored_once_and_survives_edit_and_remove() -> None:
    model, _ = _case(inflow=[float(i) for i in range(8)])
    change = catalog.edit_plant(model, "c", {"dams": {"upper": {"turbineMw": 40}}})
    edited = registry.apply_change(model, change)
    assert_allclose([r["c_upper_inflow"] for r in edited["generators-p_set"]], np.arange(8) * 3.6, rtol=1e-12)
    assert next(r for r in edited["links"] if r["name"] == "c_upper_turbine")["p_nom"] == pytest.approx(40.0)
    gone = registry.apply_change(edited, registry.delete_change(edited, "c"))
    assert [g["name"] for g in gone["generators"]] == ["gas"] and not gone.get("generators-p_set") and not gone["links"]
