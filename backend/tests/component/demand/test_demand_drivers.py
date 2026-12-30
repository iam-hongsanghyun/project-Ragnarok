"""I3 driver-based demand forecast — analytical shape + energy checks."""
from __future__ import annotations

import numpy as np
import pytest

from backend.component.demand.forecast.drivers import driver_demand_forecast

NIGHT = [1.0 if h >= 22 or h < 6 else 0.5 if 10 <= h <= 16 else 0.15 for h in range(24)]
HEAT: dict = {"heat_profile": [1.0 if 6 <= h <= 9 or 17 <= h <= 22 else 0.4 for h in range(24)], "heat_peak_month": 1}


def _rows(days: tuple[str, ...] = ("2023-06-10",), hours: range = range(24), loads: dict[str, float] | None = None) -> list[dict]:
    """Flat demand per column in ``hours`` of ``days``."""
    return [{"snapshot": f"{d}T{h:02d}:00:00", **(loads or {"L": 100.0})} for d in days for h in hours]


def _added(out: list[dict], rows: list[dict], column: str = "L") -> np.ndarray:
    return np.array([o[column] - r[column] for o, r in zip(out, rows)])


def _window_mwh(gwh_a_year: float, hours: float = 24) -> float:
    return gwh_a_year * 1000 * hours / 8760


def test_zero_drivers_is_a_pure_year_shift() -> None:
    rows = _rows()
    out, meta = driver_demand_forecast(rows, from_year=2023, to_year=2030)
    assert meta["macroFactor"] == pytest.approx(1.0)
    assert out[0]["snapshot"].startswith("2030-")
    assert all(o["L"] == pytest.approx(r["L"]) for o, r in zip(out, rows))


def test_macro_growth_scales_every_hour_alike() -> None:
    """1 % a year of population and 2 % of GDP at an elasticity of 0.5, over 7 years."""
    rows = _rows()
    out, meta = driver_demand_forecast(rows, from_year=2023, to_year=2030, pop_growth_pct=1.0, gdp_growth_pct=2.0, gdp_elasticity=0.5)
    g = 1.01**7 * 1.01**7
    assert meta["macroFactor"] == pytest.approx(g, rel=1e-6)
    np.testing.assert_allclose([o["L"] for o in out], 100.0 * g, rtol=1e-8)


def test_heat_electrification_adds_exact_energy_winter_weighted() -> None:
    """Twelve hours in January, the peak month (season 1), and in April (0.5): the energy lies by season x hour weight, and the peak is a winter evening."""
    rows = _rows(("2023-01-15", "2023-04-15"), range(12, 24))
    out, meta = driver_demand_forecast(rows, from_year=2023, to_year=2023, heat_added_gwh=100.0, **HEAT)
    weight = np.array([s * HEAT["heat_profile"][h] for s in (1.0, 0.5) for h in range(12, 24)])
    np.testing.assert_allclose(_added(out, rows), _window_mwh(100.0) * weight / weight.sum(), rtol=1e-6)
    assert meta["heatAddedMwh"] == pytest.approx(_window_mwh(100.0), abs=5e-4)  # kept to 1e-3 MWh
    assert max(out, key=lambda o: o["L"])["snapshot"] == "2023-01-15T17:00:00"


def test_ev_charging_follows_the_hours_of_its_profile() -> None:
    rows = _rows()
    out, _ = driver_demand_forecast(rows, from_year=2023, to_year=2023, ev_added_gwh=50.0, ev_profile=NIGHT)
    np.testing.assert_allclose(_added(out, rows), _window_mwh(50.0) * np.array(NIGHT) / sum(NIGHT), rtol=1e-6)


def test_added_load_splits_by_column_share() -> None:
    rows = _rows(loads={"big": 300.0, "small": 100.0})
    out, _ = driver_demand_forecast(rows, from_year=2023, to_year=2023, ev_added_gwh=40.0, ev_profile=NIGHT)
    np.testing.assert_allclose(_added(out, rows, "big"), 3 * _added(out, rows, "small"), rtol=1e-5)  # 75 % / 25 %, on values kept to 1e-6 MW


def test_partial_window_scales_annual_energy() -> None:
    """87.6 GWh a year x 12 h / 8760 h = 120 MWh in half a day."""
    rows = _rows(hours=range(12))
    out, meta = driver_demand_forecast(rows, from_year=2023, to_year=2023, ev_added_gwh=87.6, ev_profile=NIGHT)
    assert meta["evAddedMwh"] == pytest.approx(120.0, rel=1e-6)
    assert _added(out, rows).sum() == pytest.approx(120.0, rel=1e-6)


def test_endpoint_via_session() -> None:
    from fastapi.testclient import TestClient

    from backend.app.main import app

    c = TestClient(app)
    sid = "test_i3_drivers"
    rows = _rows()
    model = {
        "loads": [{"name": "L", "bus": "b"}],
        "loads-p_set": rows,
        "snapshots": [{"snapshot": r["snapshot"]} for r in rows],
    }
    assert c.post("/api/session/model", json={"model": model, "sessionId": sid}).status_code == 200
    r = c.post("/api/session/snapshots/driver-forecast", json={
        "fromYear": 2023, "toYear": 2035, "popGrowthPct": 1.0,
        "heatAddedGWh": 10.0, "evAddedGWh": 5.0, "heatProfile": HEAT["heat_profile"], "heatPeakMonth": 1, "evProfile": NIGHT, "sessionId": sid,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["snapshots"] == len(rows)
    assert body["macroFactor"] == pytest.approx(1.01 ** 12, rel=1e-6)
    page = c.get(f"/api/session/sheet/loads-p_set?session_id={sid}&limit=5").json()
    assert page["rows"][0]["snapshot"].startswith("2035-")
    c.post(f"/api/session/clear?session_id={sid}")


@pytest.mark.parametrize(("stated", "name"), [
    ({"gdp_growth_pct": 2}, "gdpElasticity"), ({"ev_added_gwh": 1}, "evProfile"), ({"heat_added_gwh": 1, "heat_peak_month": 1}, "heatProfile"),
    ({"heat_added_gwh": 1, "heat_profile": HEAT["heat_profile"]}, "heatPeakMonth"),
])
def test_an_input_that_a_driver_needs_is_named(stated: dict, name: str) -> None:
    with pytest.raises(ValueError, match=f"Demand drivers: {name} .* is required"):
        driver_demand_forecast(_rows(), from_year=2023, to_year=2024, **stated)


def test_non_unit_snapshot_weight_delivers_exact_energy() -> None:
    """Regression: at 3-hourly resolution the added MW must integrate
    (MW × snapshot_weight) to the window-scaled MWh — the weight used to be
    divided out twice, under-delivering by exactly that factor."""
    rows = _rows(hours=range(0, 24, 3))
    out, meta = driver_demand_forecast(
        rows, from_year=2023, to_year=2023,
        heat_added_gwh=87.6, ev_added_gwh=43.8, snapshot_weight=3.0, ev_profile=NIGHT, **HEAT,
    )
    assert (meta["heatAddedMwh"], meta["evAddedMwh"]) == pytest.approx((240.0, 120.0), rel=1e-6)  # 8 rows of 3 h: one day of 8760 h
    assert _added(out, rows).sum() * 3.0 == pytest.approx(360.0, rel=1e-6)
