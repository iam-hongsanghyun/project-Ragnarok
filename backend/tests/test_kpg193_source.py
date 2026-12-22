"""KPG193 is read at a fixed commit, and a file that is not there is named (no network).

``fixtures/kpg193_v1_5`` holds buses 1-4 of the real v1.5 files.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.app.core.session.payloads import RunPayload
from backend.app.model.importers import health
from backend.app.model.importers.context import ImportContext
from backend.app.model.importers.databases import (
    kpg193,
    kpg193_demand_profile,
    kpg193_renewable_capacity,
    kpg193_renewable_profile,
)
from backend.app.model.importers.http import AsyncClientWrapper, UpstreamNotFound
from backend.pypsa.network import validate_model

SAMPLE = Path(__file__).parent / "fixtures" / "kpg193_v1_5"
COMMIT = "7d0bc9f5ba588aea2bf0e0fefb1eff134a3d4544"
RAW = f"https://raw.githubusercontent.com/agm-center/kpg-193/{COMMIT}/kpg193_v1_5/"
API = "https://api.github.com/repos/agm-center/kpg-193/contents"
REGION = SimpleNamespace(country_iso="KOR", country_name="South Korea")
ONE_DAY = {"profile_start": "2024-01-01", "profile_days": 1}
DATASETS = {
    "network": kpg193,
    "capacity": kpg193_renewable_capacity,
    "demand": kpg193_demand_profile,
    "renewables": kpg193_renewable_profile,
}


class Source:
    """The pinned source as an httpx transport; every other address answers 404."""

    def __init__(self, missing: str = "", status: int = 404) -> None:
        self.missing, self.status = missing, status
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.asked.append(url)
        if self.missing and self.missing in url:
            return httpx.Response(self.status)
        if url == f"{API}?ref={COMMIT}":
            return httpx.Response(200, json=[{"type": "dir", "name": "kpg193_v1_5"}, {"type": "file", "name": "README.md"}])
        if url == f"{API}/kpg193_v1_5/renewables_capacity?ref={COMMIT}":
            return httpx.Response(200, json=[{"type": "file", "name": p.name} for p in (SAMPLE / "renewables_capacity").iterdir()])
        path = SAMPLE / url.removeprefix(RAW)
        if url.startswith(RAW) and path.is_file():
            return httpx.Response(200, content=path.read_bytes())
        return httpx.Response(404)


def _fetch(source: Source, dataset: str, **filters: Any) -> dict[str, list[dict[str, Any]]]:
    async def go() -> Any:
        http = AsyncClientWrapper()
        await http.aclose()
        http._client = httpx.AsyncClient(transport=httpx.MockTransport(source))
        try:
            return await DATASETS[dataset].build().fetch(REGION, filters, ImportContext(http=http))
        finally:
            await http.aclose()

    return asyncio.run(go()).payload["sheets"]


def test_the_sample_gives_the_four_datasets() -> None:
    source = Source()
    network = _fetch(source, "network")
    assert [b["name"] for b in network["buses"]] == ["1", "2", "3", "4"]
    assert len(network["generators"]) == 4
    assert len(network["loads"]) == 4
    gas = network["generators"][0]
    assert (gas["start_up_cost"], gas["shut_down_cost"]) == (pytest.approx(47398.56), 0)  # $ per start / stop
    assert gas["marginal_cost"] == pytest.approx(50.24290385)
    assert not any("capital_cost" in g for g in network["generators"] + _fetch(source, "capacity")["generators"])
    solar = {g["name"]: g["p_nom"] for g in _fetch(source, "capacity")["generators"] if g["carrier"] == "solar"}
    assert solar["gen_solar_1"] == pytest.approx(187.406)
    demand = _fetch(source, "demand", **ONE_DAY)["loads-p_set"]
    assert len(demand) == 24
    assert demand[0]["load_1"] == pytest.approx(62.588967343)
    assert len(_fetch(source, "renewables", **ONE_DAY)["generators-p_max_pu"]) == 24
    assert all(COMMIT in url for url in source.asked)


@pytest.mark.parametrize(("dataset", "path"), [
    ("network", "network/m/KPG193_ver1_5.m"),
    ("network", "network/location/bus_location.csv"),
    ("capacity", "renewables_capacity/hydro_generators_2022.csv"),
    ("renewables", "renewables_capacity/wind_generators_2022.csv"),
    ("demand", "profile/demand/daily_demand_1.csv"),
    ("renewables", "profile/renewables/renewables_1.csv"),
])
def test_a_missing_file_is_named(dataset: str, path: str) -> None:
    with pytest.raises(UpstreamNotFound, match=f"KPG193: kpg193_v1_5/{path} was not found in github.com/agm-center/kpg-193"):
        _fetch(Source(missing=path), dataset, **ONE_DAY)


def test_a_missing_day_ends_the_import() -> None:
    # The sample has day 1 only.
    with pytest.raises(UpstreamNotFound, match="daily_demand_2.csv"):
        _fetch(Source(), "demand", profile_start="2024-01-01", profile_days=2)


def test_another_failure_is_not_called_missing() -> None:
    with pytest.raises(RuntimeError, match="HTTP 403") as err:
        _fetch(Source(missing="hydro_generators", status=403), "capacity")
    assert not isinstance(err.value, UpstreamNotFound)


def test_a_load_that_feeds_in_does_not_stop_the_run() -> None:
    # KPG193 states demand net of local generation, and reactive power has either sign.
    model = _fetch(Source(), "network")
    model["snapshots"] = [{"snapshot": "2024-01-01 00:00"}]
    model["loads"][0]["p_set"] = -176.4
    assert any(g["q_set"] < 0 for g in model["generators"])
    report = validate_model(RunPayload(model=model, scenario={}, options={}))
    assert report["errors"] == []
    assert any("negative 'p_set'" in w for w in report["warnings"])


def _health(monkeypatch: pytest.MonkeyPatch, source: Source) -> dict[str, Any]:
    real = httpx.AsyncClient
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kw: real(transport=httpx.MockTransport(source)))
    return asyncio.run(health.check_sources(["kpg193"]))["kpg193"]


def test_the_health_check_asks_for_the_files_the_importers_read(monkeypatch: pytest.MonkeyPatch) -> None:
    source = Source()
    for dataset in DATASETS:
        _fetch(source, dataset, **ONE_DAY)
    read = {u for u in source.asked if u.startswith(RAW)}
    assert set(kpg193.required_file_urls()) == read
    assert _health(monkeypatch, source)["ok"] is True


def test_the_health_check_names_a_missing_file(monkeypatch: pytest.MonkeyPatch) -> None:
    out = _health(monkeypatch, Source(missing="bus_location.csv"))
    assert (out["ok"], out["status"]) == (False, 404)
    assert "bus_location.csv" in out["error"]


def test_a_probe_address_that_is_gone_is_not_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "HEALTH_PROBES", {"kpg193": "https://example.org/gone"})
    monkeypatch.setattr(health, "REQUIRED_FILES", {})
    assert _health(monkeypatch, Source())["ok"] is False
