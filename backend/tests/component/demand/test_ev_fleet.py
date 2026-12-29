"""EV fleets at a fixed bus as storage units (smart charging, vehicle-to-grid), checked against hand-worked optima.

The case: one bus, four hourly snapshots (00:00 to 03:00). A 100 MW generator at 10 and a peaker at 100 serve a load
of 50, 50, 150, 150 MW, so the price is 10 in the first two hours and 100 in the last two, and the system costs
2 x 50 x 10 + 2 x (100 x 10 + 50 x 100) = 13 000 without a fleet.

The fleet: 1 000 vehicles x 40 kWh = 40 MWh, chargers 1 000 x 10 kW = 10 MW, always plugged in, 4 kWh per vehicle per
day of driving (4 MWh) all taken in hour 3, cyclic battery. It is one StorageUnit: p_nom 10, max_hours 4.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.session import model_store, session_store
from backend.component.demand import ev
from backend.component.demand.ev import fleet as ev_rows
from backend.component.demand.ev import routes as ev_api
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}
SNAPS = [f"2030-01-01T0{h}:00:00" for h in range(4)]
OPTIONS = {"snapshotStart": 0, "snapshotCount": len(SNAPS), "snapshotWeight": 1.0}
ALWAYS = [1.0] * 24
HOUR3 = [1.0 if h == 3 else 0.0 for h in range(24)]

FLEET: dict[str, Any] = {
    "name": "city", "bus": "b", "vehicles": 1000, "batteryKWh": 40, "chargerKW": 10, "dailyKWh": 4,
    "chargeEfficiency": 1.0, "dischargeEfficiency": 1.0, "v2gShare": 1.0, "initialSoc": 0.0,
    "degradationCost": 0.0, "cyclic": True, "availability": ALWAYS, "driving": HOUR3,
}


def _model(snaps: list[str] = SNAPS) -> dict[str, list[dict[str, Any]]]:
    load = [50.0, 50.0, 150.0, 150.0]
    return {
        "buses": [{"name": "b", "carrier": "AC"}],
        "carriers": [{"name": "cheap"}, {"name": "peaker"}, {"name": "AC"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b"}],
        "loads-p_set": [{"snapshot": s, "L": load[i % 4]} for i, s in enumerate(snaps)],
        "generators": [
            {"name": "G_cheap", "bus": "b", "carrier": "cheap", "p_nom": 100.0, "marginal_cost": 10.0},
            {"name": "G_peak", "bus": "b", "carrier": "peaker", "p_nom": 1000.0, "marginal_cost": 100.0},
        ],
    }


def _solved(fleet: dict[str, Any] | None) -> tuple[Any, dict[str, Any] | None]:
    model = ev.compute_rows(_model(), {"fleets": [fleet]})["model"] if fleet else _model()
    n, _notes = build_network(model, SCENARIO, OPTIONS)
    n.optimize(solver_name="highs")
    return n, ev.build_ev_fleets(n)


def test_the_case_costs_13000_without_a_fleet() -> None:
    n, result = _solved(None)
    assert n.objective == pytest.approx(13000.0, rel=1e-9)
    assert result is None


def test_v2g_charges_in_the_cheap_hours_and_sells_in_the_dear_ones() -> None:
    """Charge 10 MW in both cheap hours (20 MWh); 4 MWh goes to driving, 16 MWh back to the grid at 100:
    cost = 2 x 60 x 10 + 2 x 100 x 10 + (100 - 16) x 100 = 11 600."""
    n, result = _solved(FLEET)
    assert n.objective == pytest.approx(11600.0, rel=1e-9)
    assert result is not None
    row = result["fleets"][0]
    assert row["chargedMWh"] == pytest.approx(20.0, abs=1e-6)
    assert row["v2gMWh"] == pytest.approx(16.0, abs=1e-6)
    assert row["drivingMWh"] == pytest.approx(4.0, abs=1e-6)
    assert row["peakChargeMW"] == pytest.approx(10.0, abs=1e-6)
    assert row["chargingCost"] == pytest.approx(200.0, abs=1e-4) and row["avgChargePrice"] == pytest.approx(10.0, abs=1e-4)
    assert row["v2gRevenue"] == pytest.approx(1600.0, abs=1e-4) and row["avgV2gPrice"] == pytest.approx(100.0, abs=1e-4)
    assert row["v2gCycles"] == pytest.approx(16.0 / 40.0, abs=1e-6)
    assert result["totalChargedMWh"] == pytest.approx(20.0, abs=1e-6)


def test_efficiencies_are_applied_on_each_side() -> None:
    """eta_c = 0.9, eta_d = 0.8: 20 MWh from the grid is 18 MWh in the battery, 4 MWh drives, 14 MWh leaves the battery
    and 11.2 MWh reaches the grid: cost = 1 200 + 2 000 + (100 - 11.2) x 100 = 12 080."""
    n, result = _solved({**FLEET, "chargeEfficiency": 0.9, "dischargeEfficiency": 0.8})
    assert n.objective == pytest.approx(12080.0, rel=1e-9)
    row = result["fleets"][0]  # type: ignore[index]
    assert row["chargedMWh"] == pytest.approx(20.0, abs=1e-6)
    assert row["v2gMWh"] == pytest.approx(11.2, abs=1e-6)
    assert row["v2gCycles"] == pytest.approx(14.0 / 40.0, abs=1e-6)
    unit = n.storage_units.loc["ev_city"]
    assert (unit["efficiency_store"], unit["efficiency_dispatch"]) == (0.9, 0.8)


def test_a_degradation_cost_above_the_spread_stops_v2g() -> None:
    """Spread 100 - 10 = 90 per MWh; a degradation cost of 95 per MWh delivered makes V2G lose 5, so the fleet only charges its
    driving energy in a cheap hour: cost = 13 000 + 4 x 10 = 13 040."""
    n, result = _solved({**FLEET, "degradationCost": 95.0})
    assert n.objective == pytest.approx(13040.0, rel=1e-9)
    row = result["fleets"][0]  # type: ignore[index]
    assert row["v2gMWh"] == pytest.approx(0.0, abs=1e-6) and row["chargedMWh"] == pytest.approx(4.0, abs=1e-6)
    assert row["degradationCost"] == pytest.approx(0.0, abs=1e-6)


def test_one_way_smart_charging_cannot_discharge() -> None:
    """v2gShare 0: p_max_pu 0, the 4 MWh of driving is charged at 10: cost = 13 040."""
    out = ev.compute_rows(_model(), {"fleets": [{**FLEET, "v2gShare": 0.0}]})
    assert all(r["ev_city"] == 0.0 for r in out["model"]["storage_units-p_max_pu"])
    n, _ = build_network(out["model"], SCENARIO, OPTIONS)
    n.optimize(solver_name="highs")
    assert n.objective == pytest.approx(13040.0, rel=1e-9)
    assert ev.build_ev_fleets(n)["fleets"][0]["peakV2gMW"] == 0.0  # type: ignore[index]


def test_rows_and_series_written_for_a_fleet() -> None:
    out = ev.compute_rows(_model(), {"fleets": [{**FLEET, "v2gShare": 0.5, "initialSoc": 0.5, "degradationCost": 20.0}]})
    model = out["model"]
    unit = next(r for r in model["storage_units"] if r["name"] == "ev_city")
    assert unit == {"name": "ev_city", "bus": "b", "carrier": "EV", "p_nom": 10.0, "max_hours": 4.0, "efficiency_store": 1.0,
                    "efficiency_dispatch": 1.0, "marginal_cost": 20.0, "cyclic_state_of_charge": True, "state_of_charge_initial": 20.0}
    assert [r["ev_city"] for r in model["storage_units-p_min_pu"]] == [-1.0] * 4
    assert [r["ev_city"] for r in model["storage_units-p_max_pu"]] == [0.5] * 4
    assert [r["ev_city"] for r in model["storage_units-inflow"]] == [-0.0, -0.0, -0.0, -4.0]
    assert {"name": "EV"} in model["carriers"]
    assert model["loads-p_set"] == _model()["loads-p_set"]  # the demand is untouched
    assert out["sheets"] == ["carriers", "storage_units", "storage_units-inflow", "storage_units-p_max_pu", "storage_units-p_min_pu"]
    assert out["fleets"] == [{"name": "city", "bus": "b", "batteryMWh": 40.0, "chargeMW": 10.0, "v2gMW": 5.0, "dailyDrivingMWh": 4.0}]
    assert ev.fleet_names(model) == ["city"]


def test_longer_snapshots_average_the_hour_of_day_profiles() -> None:
    """Two 2-hourly snapshots (00:00, 02:00): the second covers hours 2 and 3, so the 4 MWh of hour 3 is a 2 MW drain
    over two hours and a plugged-in share of 1 then 0 averages to 0.5."""
    snaps = ["2030-01-01T00:00:00", "2030-01-01T02:00:00"]
    assert ev_rows.covered_hours([{"snapshot": s} for s in snaps]) == [[24, 25], [26, 27]]  # hours of the week from Monday; 1 January 2030 is a Tuesday
    availability = [1.0 if h != 3 else 0.0 for h in range(24)]
    out = ev.compute_rows(_model(snaps), {"fleets": [{**FLEET, "availability": availability}]})
    assert [r["ev_city"] for r in out["model"]["storage_units-inflow"]] == [-0.0, -2.0]
    assert [r["ev_city"] for r in out["model"]["storage_units-p_min_pu"]] == [-1.0, -0.5]
    assert any("averaged" in note for note in out["notes"])


def test_reapply_replaces_and_an_empty_config_removes_everything() -> None:
    first = ev.compute_rows(_model(), {"fleets": [FLEET]})["model"]
    again = ev.compute_rows(first, {"fleets": [{**FLEET, "name": "depot", "v2gShare": 0.0}]})
    assert ev.fleet_names(again["model"]) == ["depot"]
    assert again["removed"]["storage_units"] == ["ev_city"]
    assert set(again["model"]["storage_units-p_max_pu"][0]) == {"snapshot", "ev_depot"}

    off = ev.compute_rows(again["model"], {"fleets": []})
    assert ev.workbook_rows(off["model"]) == {}
    assert not any(s.startswith("storage_units-") for s in off["model"])  # the series sheets held only the module's columns
    assert off["model"]["storage_units"] == []


def test_a_users_own_ev_named_storage_unit_is_not_the_modules() -> None:
    model = _model()
    model["storage_units"] = [{"name": "ev_hub", "bus": "b", "carrier": "battery", "p_nom": 5.0}]
    assert ev.workbook_rows(model) == {}
    assert [r["name"] for r in ev.remove_rows(model)[0]["storage_units"]] == ["ev_hub"]
    with pytest.raises(ValueError, match="already has a row named 'ev_hub'"):
        ev.compute_rows(model, {"fleets": [{**FLEET, "name": "hub"}]})


@pytest.mark.parametrize(("patch", "message"), [
    ({"bus": "nowhere"}, "not in the buses sheet"),
    ({"vehicles": 0}, "vehicles must be > 0"),
    ({"v2gShare": 1.5}, "v2gShare"),
    ({"availability": [1.0] * 23}, "24 values"),
    ({"driving": [1.0] * 100}, "168, one per hour of the week"),
    ({"chargeEfficiency": 0.0}, "chargeEfficiency must be > 0"),
])
def test_an_invalid_fleet_is_refused_with_the_reason(patch: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        ev.compute_rows(_model(), {"fleets": [{**FLEET, **patch}]})


REQUIRED: dict[str, Any] = {k: FLEET[k] for k in ("name", "bus", "vehicles", "batteryKWh", "chargerKW", "dailyKWh", "cyclic", "driving")}


@pytest.mark.parametrize(("patch", "message"), [
    *(({k: None}, f"{k} is required") for k in ("vehicles", "batteryKWh", "chargerKW", "dailyKWh", "cyclic")),
    ({"driving": None}, "driving is required when dailyKWh is above 0"), ({"cyclic": False}, "initialSoc is required when the battery is not cyclic"),
])
def test_a_required_value_that_is_missing_stops_with_its_name(patch: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=f"EV fleet 'city': {message}.*Enter it"):
        ev.compute_rows(_model(), {"fleets": [{**REQUIRED, **patch}]})


def test_what_is_blank_has_no_effect() -> None:
    fleet = ev.normalise_fleet(REQUIRED, {"b"})
    assert (fleet["chargeEfficiency"], fleet["dischargeEfficiency"], fleet["v2gShare"], fleet["degradationCost"]) == (1, 1, 0, 0)
    assert fleet["availability"] == ALWAYS
    model = ev.compute_rows(_model(), {"fleets": [{**REQUIRED, "dailyKWh": 0, "driving": None}]})["model"]
    assert "state_of_charge_initial" not in model["storage_units"][0]
    assert [r["ev_city"] for r in model["storage_units-inflow"]] == [0.0] * 4


def test_the_example_data_come_only_when_asked_for_and_as_fields_of_a_fleet() -> None:
    assert ev_api.ev_fleet_defaults("no-such-session") == {"buses": [], "fleets": []}
    example = ev_api.ev_fleet_defaults("no-such-session", load=True)["example"]
    assert len(example["availability"]) == 24 and sum(example["driving"]) == pytest.approx(1.0)
    assert ev.normalise_fleet({**{k: v for k, v in REQUIRED.items() if k not in ("cyclic", "driving")}, **example}, {"b"})["chargeEfficiency"] == example["chargeEfficiency"]


def test_run_pypsa_reports_the_fleet_in_a_single_solve_and_a_rolling_run() -> None:
    """The same rows through the whole run path. Rolling needs a non-cyclic battery; it starts and may end empty, so
    the result is the hand-worked one (20 MWh charged, 16 MWh to the grid) in both."""
    model = ev.compute_rows(_model(), {"fleets": [{**FLEET, "cyclic": False}]})["model"]
    for rolling in (None, {"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 0}):
        options = {**OPTIONS, **({"rollingConfig": rolling} if rolling else {})}
        res = run_pypsa(model, {"carbonPrice": 0.0, "discountRate": 0.0}, options)
        row = res["evFleets"]["fleets"][0]
        assert row["chargedMWh"] == pytest.approx(20.0, abs=1e-6)
        assert row["v2gMWh"] == pytest.approx(16.0, abs=1e-6)
        assert any("EV fleets: 1 fleet(s)" in note for note in res["narrative"])


def test_apply_endpoint_writes_the_workbook_and_preview_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path)
    model_store.save_model("ev", _model())
    before = model_store.load_full_model("ev")
    body = ev_api.EvFleetBody(sessionId="ev", config={"fleets": [FLEET]})
    prev = ev_api.ev_fleet_preview(body)
    assert prev["existing"] == {} and [r["name"] for r in prev["rows"]["storage_units"]] == ["ev_city"]
    assert prev["series"]["storage_units-inflow"] == ["ev_city"]
    assert model_store.load_full_model("ev") == before
    out = ev_api.ev_fleet_apply(body)
    assert "storage_units" in out["sheetsWritten"] and ev.fleet_names(model_store.load_full_model("ev")) == ["city"]
    again = ev_api.ev_fleet_apply(body)  # the same config again changes nothing
    assert again["sheetsWritten"] == []
