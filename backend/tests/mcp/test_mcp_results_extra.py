"""MCP ``compare_run_statistics`` forwards to GET /api/results/compare?topics=statistics;
``get_metric_options`` to GET /api/runs/{name}/metrics; ``get_period_results`` to
GET /api/runs/{name}/period/{period}, and ``get_kpis`` / ``compare_companies`` forward ``period``."""
from __future__ import annotations

import asyncio
from typing import Any

from backend.mcp import server
from backend.mcp.tools.analysis import company as company_tools
from backend.mcp.tools.results import results as results_tools


class _Stub:
    session_id = "s"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self.calls.append((path, params or {}))
        return {"ok": True}


def test_compare_run_statistics_builds_the_request(monkeypatch) -> None:
    stub = _Stub()
    monkeypatch.setattr(results_tools, "get_client", lambda: stub)
    out = asyncio.run(results_tools.compare_run_statistics(["a", "b"], ["supply", "capex"], "bus_carrier"))
    assert out == {"ok": True}
    assert stub.calls == [("/api/results/compare", {
        "session_id": "s", "runs": "a,b", "topics": "statistics", "metrics": "supply,capex", "groupby": "bus_carrier"})]
    asyncio.run(results_tools.compare_run_statistics(["a", "b"]))
    assert stub.calls[-1][1]["metrics"] is None and stub.calls[-1][1]["groupby"] == "carrier"


def test_tool_is_registered_read_only() -> None:
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    assert tools["compare_run_statistics"].annotations.readOnlyHint is True
    assert tools["get_metric_options"].annotations.readOnlyHint is True
    assert tools["get_period_results"].annotations.readOnlyHint is True
    assert tools["get_run_analysis"].annotations.readOnlyHint is True


def test_get_metric_options_builds_the_request(monkeypatch) -> None:
    import httpx

    from backend.mcp.client import Config, RagnarokClient

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"run": "r1", "focus": "generator", "items": [], "total": 0})

    client = RagnarokClient(Config(api_base="http://x", session_id="s1", timeout=5), transport=httpx.MockTransport(handler))
    monkeypatch.setattr(results_tools, "get_client", lambda: client)

    async def run() -> Any:
        out = await results_tools.get_metric_options(
            "r1", "generator", keys=["g1", "g2"], group_by="asset", carrier_filter=["wind"], period=2030, end=24, start=12, timeframe="daily",
        )
        await results_tools.get_metric_options("r1", "bus")
        await client.aclose()
        return out

    assert asyncio.run(run())["total"] == 0
    first, second = seen[0].url, seen[1].url
    assert first.path == "/api/runs/r1/metrics"
    assert dict(first.params) == {
        "focus": "generator", "keys": "g1,g2", "groupBy": "asset", "carrierFilter": "wind", "period": "2030", "end": "24",
        "start": "12", "timeframe": "daily",
    }
    assert dict(second.params) == {"focus": "bus"}


def test_period_results_kpis_and_companies_forward_the_period(monkeypatch) -> None:
    import httpx

    from backend.mcp.client import Config, RagnarokClient

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    client = RagnarokClient(Config(api_base="http://x", session_id="s1", timeout=5), transport=httpx.MockTransport(handler))
    monkeypatch.setattr(results_tools, "get_client", lambda: client)
    monkeypatch.setattr(company_tools, "get_client", lambda: client)

    async def run() -> None:
        await results_tools.get_period_results("r1", 2040)
        await results_tools.get_period_results("r1", 2030, fields=["dispatchSeries"])
        await results_tools.get_kpis("r1", period=2040)
        await company_tools.compare_companies("r1", period=2040)
        await results_tools.get_kpis("r1")
        await client.aclose()

    asyncio.run(run())
    compact, custom, kpis, companies, whole = (r.url for r in seen)
    assert compact.path == "/api/runs/r1/period/2040"
    # The default asks for the compact sections, not the per-snapshot series.
    assert set(dict(compact.params)["fields"].split(",")) == set(results_tools._PERIOD_DEFAULT_FIELDS)
    assert dict(custom.params) == {"fields": "dispatchSeries"}
    assert (kpis.path, dict(kpis.params)) == ("/api/runs/r1/kpis", {"period": "2040"})
    assert (companies.path, dict(companies.params)) == ("/api/runs/r1/companies", {"period": "2040"})
    assert dict(whole.params) == {}


def test_get_run_analysis_forwards_the_topic_and_its_parameters(monkeypatch) -> None:
    import httpx

    from backend.mcp.client import Config, RagnarokClient

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"run": "r1", "topic": "transition-risk"})

    client = RagnarokClient(Config(api_base="http://x", session_id="s1", timeout=5), transport=httpx.MockTransport(handler))
    monkeypatch.setattr(results_tools, "get_client", lambda: client)

    async def run() -> None:
        await results_tools.get_run_analysis("r1", "transition-risk", period=2040, base_price=80.0, years=10)
        await client.aclose()

    asyncio.run(run())
    assert seen[0].url.path == "/api/runs/r1/analysis/transition-risk"
    query = dict(seen[0].url.params)
    assert query == {"period": "2040", "basePrice": "80.0", "years": "10"}  # unset arguments are not sent


class _Run:
    """A stored run of three hours, and what the tools send on from it."""

    def __init__(self) -> None:
        self.sent: Any = None

    async def get_analytics(self, name: str) -> Any:
        return {"name": name, "result": {
            "meritOrder": [{"name": "g1"}, {"name": "g2"}], "summary": {"cost": 1}, "elcc": None,
            "systemPriceSeries": [{"value": 10.0}, {"value": 20.0}, {"value": 30.0}],
            "dispatchSeries": [{"total": 1.0}, {"total": 2.0}, {"total": 3.0}],
        }}

    async def optimize_procurement(self, req: dict[str, Any]) -> Any:
        self.sent = req
        return {"ok": True}

    async def run_plugin_analyze(self, plugin_id: str, config: Any, result: Any, runs: Any) -> Any:
        self.sent = result
        return {"ok": True}


def test_get_analytics_returns_only_the_fields_asked_for(monkeypatch) -> None:
    monkeypatch.setattr(server, "_client", _Run())
    get = results_tools.get_analytics
    assert asyncio.run(get("r"))["name"] == "r"
    assert asyncio.run(get("r", fields=[]))["available"] == {"meritOrder": 2, "summary": None, "systemPriceSeries": 3, "dispatchSeries": 3}
    out = asyncio.run(get("r", fields=["meritOrder"], max_rows=1))
    assert out["result"] == {"meritOrder": [{"name": "g1"}]} and "meritOrder" in out["truncated"]
    assert "elcc" in asyncio.run(get("r", fields=["elcc"]))["error"]


def test_procurement_reads_prices_and_load_shape_from_a_run(monkeypatch) -> None:
    from backend.mcp.tools.analysis import procurement as procurement_tools

    run = _Run()
    monkeypatch.setattr(server, "_client", run)
    optimise = procurement_tools.optimize_procurement
    asyncio.run(optimise(load_mw=100.0, run_name="r", load_shape_from_run=True, growth_pct=10.0))
    assert run.sent["prices"] == [10.0, 20.0, 30.0]
    assert [round(v, 6) for v in run.sent["loadMw"]] == [55.0, 110.0, 165.0]
    hourly, weighted = run.get_analytics, {"snapshotWeights": [2.0, 1.0, 1.0]}

    async def by_weight(name: str) -> Any:
        found = await hourly(name)
        return found | {"result": found["result"] | {"runMeta": weighted}}

    monkeypatch.setattr(run, "get_analytics", by_weight)
    asyncio.run(optimise(load_mw=70.0, run_name="r", load_shape_from_run=True))
    assert run.sent["prices"] == [10.0, 10.0, 20.0, 30.0]
    assert [round(v, 6) for v in run.sent["loadMw"]] == [40.0, 40.0, 80.0, 120.0]
    whole = run.get_analytics

    async def with_gaps(name: str) -> Any:
        found = await whole(name)
        return found | {"result": found["result"] | {"systemPriceSeries": [{"value": 10.0}, {"value": None, "timestamp": "2030-01-01T01:00"}, {"value": 30.0}],
                                                     "dispatchSeries": [{"total": 1.0}, {"total": 0.0}, {"total": 2.0}]}}

    monkeypatch.setattr(run, "get_analytics", with_gaps)
    assert "2030-01-01T01:00" in asyncio.run(optimise(load_mw=70.0, run_name="r"))["error"]  # not left out: the hours of the day would shift
    asyncio.run(optimise([1.0] * 4, 75.0, run_name="r", load_shape_from_run=True))
    assert [round(v, 6) for v in run.sent["loadMw"]] == [75.0, 75.0, 0.0, 150.0]  # an hour without dispatch is an hour without load
    monkeypatch.setattr(run, "get_analytics", whole)
    weighted["snapshotWeights"] = [0.5, 0.5, 0.5]
    assert "whole hours" in asyncio.run(optimise(load_mw=70.0, run_name="r"))["error"]
    asyncio.run(optimise([5.0, 6.0], 100.0))
    assert run.sent["prices"] == [5.0, 6.0] and run.sent["loadMw"] == 100.0
    assert "error" in asyncio.run(optimise(load_mw=1.0))


def test_plugin_analysis_of_one_stored_run(monkeypatch) -> None:
    from backend.mcp.tools.plugins import extensions as extensions_tools

    run = _Run()
    monkeypatch.setattr(server, "_client", run)
    asyncio.run(extensions_tools.run_plugin_analysis("p", run_name="r"))
    assert run.sent["summary"] == {"cost": 1}
