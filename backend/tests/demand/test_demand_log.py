"""The demand functions on the log: applied again they start from the original demand, and taking them out brings back values, dates and rows."""
from __future__ import annotations

import copy
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.tests._base_model import LOAD, SHEETS

S = "demand-log"
RESPONSE = {"enabled": True, "shiftFraction": 0.1, "maxShiftHours": 1, "elasticEnabled": True, "elasticFraction": 0.1, "wtpMax": 200}
FLEETS = {"fleets": [{"name": "cars", "bus": "grid", "vehicles": 1000, "batteryKWh": 60, "chargerKW": 7, "dailyKWh": 7}]}
OFF = {"enabled": False}


def put(api: TestClient, model: dict[str, Any]) -> None:
    ok(api.post("/api/session/model", json={"model": model, "sessionId": S}))


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    client = TestClient(app)
    put(client, copy.deepcopy(SHEETS))
    yield client


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


def post(api: TestClient, path: str, **body: Any) -> dict[str, Any]:
    return ok(api.post(f"/api/{path}", json={"sessionId": S, **body}))


def forecast(api: TestClient, start: int, end: int, growth: float = 0.0, **more: Any) -> dict[str, Any]:
    return post(api, "session/snapshots/forecast", fromYear=start, toYear=end, growthPct=growth, **more)


def drivers(api: TestClient, **more: Any) -> dict[str, Any]:
    return post(api, "session/snapshots/driver-forecast", fromYear=2030, toYear=2031, popGrowthPct=10, gdpGrowthPct=0, evAddedGWh=1, **more)


def cars(api: TestClient, fleet: float = 10000, **more: Any) -> dict[str, Any]:
    return post(api, "session/snapshots/ev-demand", fleetSize=fleet, kwhPerVehicleDay=10, homeChargingShare=0.8, **more)


def back(api: TestClient) -> None:
    post(api, "function-log/back", function="demand")


def model() -> dict[str, Any]:
    """The model without the log. A blank sheet and a missing one are the same, and so are 00:00 and 00:00:00."""
    return {s: [{k: v[:16] if k == "snapshot" else v for k, v in r.items()} for r in rows] for s, rows in (model_store.load_full_model(S) or {}).items() if rows and not s.startswith("RAGNAROK_Log")}


def town() -> list[float]:
    return [r["town"] for r in model()["loads-p_set"]]


def near(values: Any) -> Any:
    return pytest.approx(values, rel=1e-6, abs=1e-6)


def lines(api: TestClient) -> list[dict[str, Any]]:
    return ok(api.get("/api/function-log", params={"session_id": S, "function": "demand"}))["entries"]


def test_a_forecast_again_starts_from_the_original(api: TestClient) -> None:
    before = model()
    forecast(api, 2030, 2032, 10)
    again = forecast(api, 2032, 2035, 20)  # the year reached is the original one
    assert (again["fromYear"], again["toYear"], again["growthFactor"]) == (2030, 2035, near(round(1.2**5, 4)))
    assert town() == near([mw * 1.2**5 for mw in LOAD])
    assert len(lines(api)) == 1
    assert drivers(api)["fromYear"] == 2030  # drivers take the place of a growth rate
    assert len(lines(api)) == 1 and sum(town()) > sum(LOAD) * 1.1
    back(api)
    assert model() == before


def test_forecasts_on_top_of_each_other(api: TestClient) -> None:
    before = model()
    forecast(api, 2030, 2031, 10)
    forecast(api, 2031, 2033, 10, mode="add")
    first, _second = lines(api)
    assert town() == near([mw * 1.1**3 for mw in LOAD]) and model()["snapshots"][0]["snapshot"][:4] == "2033"
    post(api, "function-log/remove", function="demand", entry=first["id"])
    assert town() == near([mw * 1.1**2 for mw in LOAD]) and model()["snapshots"][0]["snapshot"][:4] == "2032"
    back(api)
    assert model() == before


def test_a_load_with_one_number_grows_with_the_others(api: TestClient) -> None:
    """Its line belongs to the same forecast: replaced and taken out with it. A load with both has its series counted, not the number."""
    sheets = copy.deepcopy(SHEETS)
    sheets["loads"] = [{**sheets["loads"][0], "p_set": 5}, {"name": "port", "bus": "grid", "p_set": 12}, {"name": "empty", "bus": "grid"}]
    put(api, sheets)
    before = model()

    def numbers() -> list[Any]:
        return [r.get("p_set") for r in model()["loads"]]

    assert forecast(api, 2030, 2032, 10)["grown"] == ["loads-p_set", "loads"]
    assert numbers() == [5, near(12 * 1.1**2), None] and town() == near([mw * 1.1**2 for mw in LOAD])
    macro = drivers(api)
    assert numbers() == [5, near(12 * macro["macroFactor"]), None] and len(lines(api)) == 2
    assert sum(town()) * 2 == near(sum(LOAD) * 2 * macro["macroFactor"] + macro["evAddedMwh"])  # what is added has a shape: it goes to the series
    post(api, "function-log/remove", function="demand", entry=lines(api)[-1]["id"])
    assert model() == before and lines(api) == []
    put(api, {**{k: v for k, v in sheets.items() if k != "loads-p_set"}})
    forecast(api, 2030, 2031, 10)
    assert numbers()[:2] == near([5.5, 13.2])  # no series at all


def history(step: str) -> dict[str, Any]:
    times = [f"{year}-02-{day} 12:00" for year in (2026, 2027, 2028) for day in ("28", "29") if day == "28" or year == 2028]
    sheets = copy.deepcopy(SHEETS)
    return {**sheets, "snapshots": [{"snapshot": t} for t in times], step: [{"snapshot": t, "town": 100.0 + i} for i, t in enumerate(times)]}


@pytest.mark.parametrize("opened_again", [False, True])
def test_a_trend_brings_the_history_and_the_leap_day_back(api: TestClient, opened_again: bool) -> None:
    put(api, history("loads-p_set"))
    before = model()
    post(api, "forge/query/apply", target="loads", attribute="p_set", temporal=True, filters=[], edit={"op": "multiply", "amount": 2})
    forecast(api, 2028, 2030, method="regression")
    assert len(town()) == 2
    if opened_again:
        saved = api.get("/api/project-file", params={"session_id": S})
        ok(api.post("/api/project-file", params={"session_id": S}, files={"file": ("p.db", io.BytesIO(saved.content))}))
    post(api, "function-log/remove", function="demand", entry=lines(api)[-1]["id"])
    assert town() == near([2 * r["town"] for r in before["loads-p_set"]])
    back(api)
    assert town() == near([r["town"] for r in before["loads-p_set"]])
    assert model()["snapshots"] == before["snapshots"]


def test_the_charging_load_replaces_itself(api: TestClient) -> None:
    before = model()
    once = cars(api)
    load = town()
    cars(api, 30000)
    cars(api)
    assert town() == near(load) and len(lines(api)) == 1
    cars(api, mode="add")
    assert [b - a for a, b in zip(LOAD, town())] == near([2 * (b - a) for a, b in zip(LOAD, load)])
    assert once["addedMwh"] > 0
    back(api)
    assert model() == before


def test_the_sizes_of_the_response_follow_the_demand(api: TestClient) -> None:
    before = model()
    post(api, "demand-response/apply", config=RESPONSE)
    written = model()

    def sizes() -> list[float]:
        now = model()
        return [now["links"][0]["p_nom"], now["stores"][0]["e_nom"], now["generators"][-1]["p_nom"]]

    first = sizes()
    forecast(api, 2030, 2031, 50)
    assert sizes() == near([1.5 * x for x in first])
    forecast(api, 2030, 2031, 100)
    assert sizes() == near([2 * x for x in first])
    entry = next(e for e in lines(api) if e["kind"] == "forecast")
    post(api, "function-log/remove", function="demand", entry=entry["id"])
    assert model() == written
    forecast(api, 2030, 2031, 50)
    back(api)
    assert model() == before


def test_response_and_fleets_are_one_line_each(api: TestClient) -> None:
    before = model()
    for _ in range(2):
        post(api, "demand-response/apply", config=RESPONSE)
        post(api, "ev-fleet/apply", config=FLEETS)
    assert sorted(e["kind"] for e in lines(api)) == ["demand_response", "ev_fleets"]
    back(api)
    assert model() == before
    post(api, "demand-response/apply", config=RESPONSE)
    post(api, "demand-response/apply", config=OFF)
    assert lines(api) == [] and model() == before
