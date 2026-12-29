"""M4 EV demand reshaping — energy conservation + region/time split."""
from __future__ import annotations

import re

import pytest

from backend.component.demand.ev.ev_movement import ev_demand_adjustment

NIGHT = [1.0 if h >= 22 or h < 6 else 0.1 for h in range(24)]
OFFICE = [1.0 if 9 <= h <= 17 else 0.05 for h in range(24)]
CARS: dict = {"kwh_per_vehicle_day": 7.0, "home_charging_share": 0.7, "home_profile": NIGHT, "work_profile": OFFICE}


def _day_rows(loads: dict[str, float]):
    return [{"snapshot": f"2030-01-01T{h:02d}:00:00", **loads} for h in range(24)]


def test_energy_conservation() -> None:
    rows = _day_rows({"L": 100.0})
    # 100k vehicles × 7 kWh/day × 1 day = 700 MWh.
    out, meta = ev_demand_adjustment(rows, fleet_size=100_000, **CARS)
    assert meta["addedMwh"] == pytest.approx(700.0)
    added = sum(o["L"] for o in out) - 2400.0
    assert added == pytest.approx(700.0, rel=1e-5)


def test_home_energy_lands_overnight_work_energy_daytime() -> None:
    # Two regions with opposite roles: suburb = all homes, cbd = all workplaces.
    rows = _day_rows({"suburb": 50.0, "cbd": 50.0})
    out, meta = ev_demand_adjustment(
        rows, fleet_size=10_000, kwh_per_vehicle_day=10.0, home_charging_share=0.6,
        home_shares={"suburb": 1.0, "cbd": 0.0},
        work_shares={"suburb": 0.0, "cbd": 1.0}, home_profile=NIGHT, work_profile=OFFICE,
    )
    by = {o["snapshot"]: o for o in out}
    suburb_night = by["2030-01-01T02:00:00"]["suburb"] - 50.0
    suburb_noon = by["2030-01-01T12:00:00"]["suburb"] - 50.0
    cbd_night = by["2030-01-01T02:00:00"]["cbd"] - 50.0
    cbd_noon = by["2030-01-01T12:00:00"]["cbd"] - 50.0
    # The energy follows the fleet: the home region charges overnight (a small
    # daytime shoulder remains), the work region charges in office hours.
    assert suburb_night > 5 * suburb_noon > 0
    assert cbd_noon > 5 * cbd_night > 0
    # Split honours alpha: 60% home / 40% work.
    added_suburb = sum(o["suburb"] for o in out) - 1200.0
    added_cbd = sum(o["cbd"] for o in out) - 1200.0
    assert added_suburb == pytest.approx(meta["homeMwh"], rel=1e-5)
    assert added_cbd == pytest.approx(meta["workMwh"], rel=1e-5)
    assert added_suburb == pytest.approx(1.5 * added_cbd, rel=1e-5)  # 60/40


def test_default_shares_follow_base_energy() -> None:
    rows = _day_rows({"big": 300.0, "small": 100.0})
    out, _ = ev_demand_adjustment(rows, fleet_size=1000, **CARS)
    added_big = sum(o["big"] for o in out) - 7200.0
    added_small = sum(o["small"] for o in out) - 2400.0
    assert added_big == pytest.approx(3 * added_small, rel=1e-5)


def test_endpoint_via_session() -> None:
    from fastapi.testclient import TestClient

    from backend.app.main import app

    c = TestClient(app)
    sid = "test_m4_ev"
    rows = _day_rows({"L": 100.0})
    model = {"loads": [{"name": "L", "bus": "b"}], "loads-p_set": rows,
             "snapshots": [{"snapshot": r["snapshot"]} for r in rows]}
    assert c.post("/api/session/model", json={"model": model, "sessionId": sid}).status_code == 200
    r = c.post("/api/session/snapshots/ev-demand", json={
        "fleetSize": 50_000, "kwhPerVehicleDay": 7.0, "homeChargingShare": 1, "homeProfile": NIGHT, "sessionId": sid,
    })
    assert r.status_code == 200
    assert r.json()["addedMwh"] == pytest.approx(350.0)
    refused = c.post("/api/session/snapshots/ev-demand", json={"fleetSize": 50_000, "sessionId": sid})
    assert refused.status_code == 400 and "kwhPerVehicleDay" in refused.json()["detail"]
    assert c.post("/api/session/snapshots/ev-demand", json={"fleetSize": 0, "sessionId": sid}).json()["addedMwh"] == 0
    c.post(f"/api/session/clear?session_id={sid}")


@pytest.mark.parametrize("name", ["kwh_per_vehicle_day", "home_charging_share", "home_profile", "work_profile"])
def test_an_input_that_is_missing_is_named(name: str) -> None:
    key = re.sub(r"_(.)", lambda m: m[1].upper(), name)
    with pytest.raises(ValueError, match=f"EV charging load: {key} .* is required"):
        ev_demand_adjustment(_day_rows({"L": 100.0}), fleet_size=10, **{**CARS, name: None})


def test_a_part_without_energy_needs_no_profile() -> None:
    rows = _day_rows({"L": 100.0})
    for share, name in ((1.0, "work_profile"), (0.0, "home_profile")):
        assert ev_demand_adjustment(rows, fleet_size=1000, **{**CARS, "home_charging_share": share, name: None})[1]["addedMwh"] == pytest.approx(7.0)
    assert ev_demand_adjustment(rows, fleet_size=0)[0] == rows


def test_non_unit_snapshot_weight_delivers_exact_energy() -> None:
    """Regression: 3-hourly rows must still integrate (MW × weight) to the
    fleet's daily energy — the weight used to be divided out twice."""
    rows = [r for r in _day_rows({"L": 100.0}) if int(r["snapshot"][11:13]) % 3 == 0]
    out, meta = ev_demand_adjustment(
        rows, fleet_size=100_000, snapshot_weight=3.0, **CARS,
    )
    # 8 rows × 3 h = one full day → 100k vehicles × 7 kWh = 700 MWh.
    assert meta["addedMwh"] == pytest.approx(700.0)
    added_energy = sum((o["L"] - 100.0) * 3.0 for o in out)
    assert added_energy == pytest.approx(700.0, rel=1e-6)
