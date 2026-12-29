"""Weather profiles and hydro inflow on the log: attached again they replace themselves, and taking them out brings back the series and the snapshots of before."""
from __future__ import annotations

import asyncio
import copy
import io
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.tools import importers
from backend.tests._base_model import SHEETS, TIMES
from backend.tools.data import routes_profiles
from backend.tools.data.databases.openmeteo_renewable import inflow

S = "profiles-log"
WIND, INFLOW = "generators-p_max_pu", "storage_units-inflow"
OWN = [0.5, 0.6, 0.7, 0.8]  # the user's own series
PART = {WIND: "renewables", INFLOW: "storage"}
ASSET = {WIND: "wind", INFLOW: "dam"}
MODEL = {
    **SHEETS,
    "generators": [*SHEETS["generators"], {"name": "wind", "bus": "grid", "carrier": "wind", "p_nom": 50}],
    "storage_units": [{"name": "dam", "bus": "grid", "carrier": "hydro", "p_nom": 10}],
}
Attach = Callable[..., dict[str, Any]]


def fetched(day: str) -> list[str]:
    """The snapshots of the model at its own date; two others elsewhere."""
    return [t[:16] for t in TIMES] if day == TIMES[0][:10] else [f"{day} 00:00", f"{day} 02:00"]


async def weather(_http: Any, _lat: float, _lon: float, day: str, _to: str, source: str) -> dict[str, Any]:
    times = fetched(day)
    return {"time": times, "ghi": [500.0] * len(times), "wind_ms": [40.0 if source == "pvgis" else 12.0] * len(times)}  # above cut-out: 0; rated: 1


async def discharge(_http: Any, _lat: float, _lon: float, day: str, _to: str) -> dict[str, Any]:
    return {"time": [day], "discharge": [5.0]}


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(routes_profiles, "fetch_point", weather)
    monkeypatch.setattr(inflow, "fetch_discharge", discharge)
    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://test", session_id=S, timeout=60.0), transport=httpx.ASGITransport(app=app)))
    client = TestClient(app)
    put(client, MODEL)
    yield client


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


def put(api: TestClient, model: dict[str, Any]) -> None:
    ok(api.post("/api/session/model", json={"model": copy.deepcopy(model), "sessionId": S}))


#: What the two transforms ask for besides their window.
STATED = {
    "transform/renewable-profiles": {"source": "open-meteo", "windCarriers": ["wind"], "cutIn": 3, "ratedSpeed": 12, "cutOut": 25},
    "transform/hydro-inflow": {"targetCapacityFactor": 0.4, "hydroCarriers": ["hydro"]},
}


def post(api: TestClient, path: str, **body: Any) -> dict[str, Any]:
    body = {**STATED.get(path, {}), **body}
    return ok(api.post(f"/api/{path}", json={"sessionId": S, **body}))


@pytest.fixture(params=["route", "mcp"])
def attach(request: pytest.FixtureRequest, api: TestClient) -> Attach:
    """``attach(sheet, day, level)``: ``level`` is another weather or another capacity factor, so other values. ``picked``: the carriers of the project."""
    def by_route(sheet: str, day: str = TIMES[0][:10], level: int = 0, picked: bool = False) -> dict[str, Any]:
        if sheet == WIND:
            return post(api, "transform/renewable-profiles", dateFrom=day, dateTo=day, source=["open-meteo", "pvgis"][level], **({"windCarriers": None} if picked else {}))
        return post(api, "transform/hydro-inflow", dateFrom=day, dateTo=day, targetCapacityFactor=[0.4, 0.2][level], **({"hydroCarriers": None} if picked else {}))

    def by_mcp(sheet: str, day: str = TIMES[0][:10], level: int = 0, picked: bool = False) -> dict[str, Any]:
        if sheet == WIND:
            out = asyncio.run(importers.attach_renewable_profiles(
                date_from=day, date_to=day, source=["open-meteo", "pvgis"][level], wind_carriers=None if picked else ["wind"],
                cut_in=3, rated_speed=12, cut_out=25, snapshots="window", confirm=True))
        else:
            out = asyncio.run(importers.attach_hydro_inflow(
                date_from=day, date_to=day, target_capacity_factor=[0.4, 0.2][level], hydro_carriers=None if picked else ["hydro"], snapshots="window", confirm=True))
        assert out["status"] == "applied"
        return out

    return by_route if request.param == "route" else by_mcp


def model() -> dict[str, Any]:
    """The model without the log; 00:00 and 00:00:00 are the same, and so are a space and a T before the hour."""
    return {s: [{k: v[:16].replace("T", " ") if k == "snapshot" else v for k, v in r.items()} for r in rows] for s, rows in (model_store.load_full_model(S) or {}).items() if rows and not s.startswith("RAGNAROK_Log")}


def values(sheet: str) -> list[Any]:
    return [r.get(ASSET[sheet]) for r in model()[sheet]]


def lines(api: TestClient, sheet: str) -> list[dict[str, Any]]:
    return ok(api.get("/api/function-log", params={"session_id": S, "function": PART[sheet]}))["entries"]


def reopen(api: TestClient) -> None:
    saved = api.get("/api/project-file", params={"session_id": S})
    ok(api.post("/api/project-file", params={"session_id": S}, files={"file": ("p.db", io.BytesIO(saved.content))}))


def own(sheet: str) -> dict[str, Any]:
    """The model with a series of the user for the asset, and one for another asset."""
    return {**MODEL, sheet: [{"snapshot": t, ASSET[sheet]: v, "other": 0.9} for t, v in zip(TIMES, OWN)]}


@pytest.mark.parametrize("before", ["blank", "own"])
@pytest.mark.parametrize("opened_again", [False, True])
@pytest.mark.parametrize("sheet", [WIND, INFLOW])
def test_attached_twice_is_once_and_the_first_original_comes_back(api: TestClient, attach: Attach, sheet: str, opened_again: bool, before: str) -> None:
    put(api, own(sheet) if before == "own" else MODEL)
    first = model()
    attach(sheet)
    once = model()
    attach(sheet, level=1)
    other = values(sheet)
    assert set(other) == {0.0 if sheet == WIND else 2.0}
    attach(sheet)
    assert model() == once and set(values(sheet)) == {1.0 if sheet == WIND else 4.0}
    if opened_again:
        reopen(api)
        attach(sheet, level=1)
        assert values(sheet) == other
    entry, = lines(api, sheet)
    assert entry["function"] == PART[sheet] and [c["name"] for c in entry["cells"]] == [ASSET[sheet]] and not entry["typed"]
    if opened_again:
        post(api, "function-log/back", function=PART[sheet])
    else:
        post(api, "function-log/remove", function=PART[sheet], entry=entry["id"])
    assert lines(api, sheet) == [] and model() == first


@pytest.mark.parametrize("opened_again", [False, True])
@pytest.mark.parametrize("before", ["blank", "own"])
def test_another_period_goes_with_its_entry(api: TestClient, attach: Attach, before: str, opened_again: bool, request: pytest.FixtureRequest) -> None:
    """The period is added to the snapshots, or (the MCP calls here) put in their place; both are taken back, weightings and the log of these included."""
    put(api, own(WIND) if before == "own" else MODEL)
    first = model()
    post(api, "forge/adjust", adjustments=[{"sheet": "snapshots", "attribute": "objective", "action": "multiply", "amount": 300, "filters": []}], apply=True)
    assert [r["objective"] for r in model()["snapshots"]] == [6.0] * 4
    window = "mcp" in request.node.callspec.id
    attach(WIND, "2019-01-01")
    attach(WIND, "2020-01-01")
    labels = [r["snapshot"] for r in model()["snapshots"]]
    assert labels == [*fetched("2020-01-01"), *([] if window else fetched(TIMES[0][:10]))]
    assert model()["loads-p_set"] == first["loads-p_set"]
    assert values(WIND)[:2] == [1.0, 1.0] and values(WIND)[2:] == (OWN if before == "own" else [] if window else [1.0] * 4)
    if opened_again:
        reopen(api)
    post(api, "function-log/back", function="renewables")
    assert [r["objective"] for r in model()["snapshots"]] == [6.0] * 4
    post(api, "function-log/back", function="model")
    assert model() == first


@pytest.mark.parametrize("gone", [[WIND, INFLOW], [INFLOW, WIND]])
def test_profiles_and_inflow_share_the_snapshots(api: TestClient, attach: Attach, gone: list[str]) -> None:
    first = model()
    attach(WIND, "2019-01-01")
    alone = model()
    attach(INFLOW, "2020-01-01")
    assert set(values(INFLOW)) >= {4.0}
    post(api, "function-log/back", function=PART[gone[0]])
    if gone[0] == INFLOW:
        assert model() == alone
    post(api, "function-log/back", function=PART[gone[1]])
    assert model() == first


def test_only_some_of_the_assets_again(api: TestClient) -> None:
    """Wind alone is attached again: the entry of before still acts on gas, whose period stays until it is taken out too."""
    first = model()
    post(api, "transform/renewable-profiles", dateFrom="2019-01-01", dateTo="2019-01-01", windCarriers=["wind", "gas"])
    post(api, "transform/renewable-profiles", dateFrom="2020-01-01", dateTo="2020-01-01", source="pvgis")
    assert values(WIND) == [1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0]
    post(api, "function-log/back", function="generation")
    assert values(WIND) == [0.0, 0.0, 1.0, 1.0, 1.0, 1.0]
    post(api, "function-log/back", function="renewables")
    assert model() == first


def test_a_carrier_of_another_part_is_one_operation(api: TestClient) -> None:
    """Gas called wind stands in the log of generation; both entries go together."""
    first = model()
    out = post(api, "transform/renewable-profiles", dateFrom=TIMES[0][:10], dateTo=TIMES[0][:10], windCarriers=["wind", "gas"])
    assert sorted(e["function"] for e in out["log"]) == ["generation", "renewables"] and out["sheets"][WIND][0]["gas"] == 1.0
    post(api, "function-log/back", function="generation")
    assert model() == first


def test_snapshots_with_other_values_stay(api: TestClient) -> None:
    """Demand typed for the new period: its snapshots do not go with the profile."""
    post(api, "transform/renewable-profiles", dateFrom="2019-01-01", dateTo="2019-01-01")
    now = model_store.load_full_model(S) or {}
    put(api, {**now, "loads-p_set": [{"snapshot": r["snapshot"], "town": 80.0} for r in now["snapshots"]]})
    post(api, "function-log/back", function="renewables")
    assert len(model()["snapshots"]) == 6 and len(model()["loads-p_set"]) == 6 and WIND not in model()


def test_a_forecast_after_the_profile(api: TestClient) -> None:
    """The snapshots moved since: they stay as they are, the values go; with the forecast taken out first all of it comes back."""
    first = model()
    post(api, "transform/renewable-profiles", dateFrom="2019-01-01", dateTo="2019-01-01")
    post(api, "session/snapshots/forecast", fromYear=2019, toYear=2021, growthPct=0)
    post(api, "function-log/back", function="demand")
    post(api, "function-log/back", function="renewables")
    assert model() == first


def test_to_any_point_with_periods_of_their_own(api: TestClient) -> None:
    """Profiles and inflow, each with its own snapshots: every state comes back, one part at a time or both at once."""
    def go(**places: int) -> None:
        post(api, "function-log/tree/go", places=[{"function": f, "point": p} for f, p in places.items()])

    def state() -> dict[str, Any]:
        """The model with the value of each series at each snapshot: which rows only fill a gap depends on what was attached first."""
        now = model()
        for sheet, fill in ((WIND, 1.0), (INFLOW, None)):
            found = {r["snapshot"]: r.get(ASSET[sheet]) for r in now.pop(sheet, [])}
            now[sheet] = [fill if found.get(r["snapshot"]) is None else found[r["snapshot"]] for r in now["snapshots"]]
        return now

    def here(part: str) -> int:
        return ok(api.get("/api/function-log/tree", params={"session_id": S, "function": part}))["parts"][0]["here"]

    states = {(0, 0): state()}
    post(api, "transform/renewable-profiles", dateFrom="2019-01-01", dateTo="2019-01-01")
    first = here("renewables")
    states[first, 0] = state()
    post(api, "transform/renewable-profiles", dateFrom="2020-01-01", dateTo="2020-01-01", source="pvgis")
    second = here("renewables")
    states[second, 0] = state()
    post(api, "transform/hydro-inflow", dateFrom="2021-01-01", dateTo="2021-01-01")
    dam = here("storage")
    states[second, dam] = state()
    go(renewables=0)
    states[0, dam] = state()
    assert WIND not in model() and any(values(INFLOW))
    for wind, storage in [*states, *list(states)[::-1]]:
        go(renewables=wind)
        go(storage=storage)
        assert state() == states[wind, storage]
    go(renewables=second, storage=dam)
    reopen(api)
    go(renewables=first, storage=0)
    assert state() == states[first, 0]


def test_the_carriers_picked_in_the_project_are_used_and_none_is_guessed(api: TestClient, attach: Attach) -> None:
    for sheet, said in ((WIND, "the solar or the wind carriers"), (INFLOW, "the hydro carriers")):
        with pytest.raises(Exception, match=said):
            attach(sheet, picked=True)
    # The user picked another carrier as solar, no wind and a storage of another name.
    put(api, {**MODEL, "storage_units": [{"name": "dam", "bus": "grid", "carrier": "lake", "p_nom": 10}]})
    carrier = next(g["carrier"] for g in MODEL["generators"] if g["name"] != "wind")
    model_store.set_app_state(S, {"ui:forge:solar-carriers": f'["{carrier}"]', "ui:forge:wind-carriers": "[]", "ui:forge:hydro-carriers": '["lake"]'}, replace=False)
    picked = attach(WIND, picked=True)
    assert "wind" not in picked["attached"] and picked["attached"]
    assert attach(INFLOW, picked=True)["attached"] == ["dam"]


def test_a_missing_input_is_refused_by_name(api: TestClient) -> None:
    for path, given, said in (
        ("renewable-profiles", {}, ["the weather source", "the first day", "the last day", "carriers"]),
        ("renewable-profiles", {"source": "pvgis", "dateFrom": "2019-01-01", "dateTo": "2019-01-01", "windCarriers": ["wind"], "hubHeight": 100}, ["windShear", "cutIn", "ratedSpeed", "cutOut"]),
        ("hydro-inflow", {"hydroCarriers": ["hydro"]}, ["the first day", "the last day", "targetCapacityFactor"]),
    ):
        answer = api.post(f"/api/transform/{path}", json={"sessionId": S, **given})
        assert answer.status_code == 400
        assert all(word in answer.json()["detail"] for word in [*said, "Enter it in Tools > Forge"])
