"""MCP tools added with the coverage audit: fuel-costs writes, plants / totals / budget reads, Forge fixes, RFNBO and P2X reads.

Two styles. End-to-end: the real ``RagnarokClient`` talks to the real FastAPI app through an ASGI transport, so a tool's
arguments, the endpoint's validation and the stored sheet are all exercised. Fake client: where only the tool's own shaping
(caps, truncation notices, argument checks) is under test.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.app.main import app
from backend.app.session import model_store
from backend.market.market import fuel as fc
from backend.mcp import server
from backend.mcp.client import Config, RagnarokAPIError, RagnarokClient
from backend.mcp.tools.app import composites as plants_tools
from backend.mcp.tools.demand import p2x as p2x_tools
from backend.mcp.tools.generation import expansion as expansion_tools
from backend.mcp.tools.market import fuel_costs as fuel_costs_tools
from backend.mcp.tools.model import model_check as model_check_tools
from backend.mcp.tools.policy import annual_budgets as annual_budgets_tools
from backend.mcp.tools.results import results as results_tools
from backend.tests.market.market.test_fuel_costs import STAMPS, _model

SID = "test-mcp-module-tools"


@pytest.fixture()
def live(monkeypatch: pytest.MonkeyPatch, tmp_path: Any):
    """The MCP client wired to the in-process app, with a model loaded in session SID."""
    from backend.component.demand.p2x import config_store

    monkeypatch.setattr(config_store, "data_root", lambda: tmp_path)   # the stored RFNBO settings never touch the real data dir
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    client = RagnarokClient(Config("http://test", SID, 30.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", client)
    model_store.save_model(SID, _model(sheets=False))
    try:
        yield client
    finally:
        model_store.clear(SID)
        asyncio.run(client.aclose())


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def sheet(name: str) -> list[dict[str, Any]]:
    return (model_store.get_sheet_page(SID, name, 0, 10_000) or {}).get("rows") or []


# ── fuel costs ──────────────────────────────────────────────────────────────────────

def test_set_fuel_price_constant_in_native_unit_and_read_back(live: RagnarokClient) -> None:
    out = run(fuel_costs_tools.set_fuel_price("gas", price=8.0, unit="MMBtu"))
    assert out["kind"] == "constant" and out["thermalPrice"] == pytest.approx(27.297136)
    inputs = run(fuel_costs_tools.get_fuel_inputs())
    assert inputs["prices"] == [{"carrier": "gas", "source": "flat", "value": pytest.approx(27.297136)}]
    assert inputs["nativeUnits"]["gas"] == "MMBtu" and inputs["active"] is True


def test_set_fuel_price_series_then_remove(live: RagnarokClient) -> None:
    series = [{"snapshot": s, "price": 30.0 + i} for i, s in enumerate(STAMPS)]
    out = run(fuel_costs_tools.set_fuel_price("gas", unit="MWh_th", series=series))
    assert out["kind"] == "series" and out["snapshots"] == 4 and out["mean"] == pytest.approx(31.5)
    assert [r["gas"] for r in sheet(fc.SHEET_PRICES)] == [30.0, 31.0, 32.0, 33.0]
    gone = run(fuel_costs_tools.set_fuel_price("gas", remove=True))
    assert gone["removed"] == {"series": True, "flat": False} and sheet(fc.SHEET_PRICES) == []


def test_set_fuel_price_argument_and_server_errors_are_actionable(live: RagnarokClient) -> None:
    assert "exactly one of price" in run(fuel_costs_tools.set_fuel_price("gas"))["error"]
    assert "give unit" in run(fuel_costs_tools.set_fuel_price("gas", price=1.0))["error"]
    assert "exactly one of price" in run(fuel_costs_tools.set_fuel_price("gas", price=1.0, series=[{"snapshot": STAMPS[0], "price": 1.0}]))["error"]
    with pytest.raises(RagnarokAPIError) as e:
        run(fuel_costs_tools.set_fuel_price("power", price=1.0, unit="MWh_th"))
    assert e.value.status == 400 and "unknown carrier 'power'; valid:" in str(e.value)
    with pytest.raises(RagnarokAPIError, match="valid: MWh_th or MMBtu"):
        run(fuel_costs_tools.set_fuel_price("gas", price=1.0, unit="bbl"))


def test_manual_autonomy_previews_and_a_series_preview_is_not_the_whole_series(live: RagnarokClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
    series = [{"snapshot": f"2030-01-{d:02d}", "price": 1.0} for d in range(1, 29)] * 10
    out = run(fuel_costs_tools.set_fuel_price("gas", unit="MWh_th", series=series))
    assert out["status"] == "preview" and out["wouldSend"]["series"]["points"] == 280
    assert len(out["wouldSend"]["series"]["first"]) == 3
    assert sheet(fc.SHEET_PRICES) == []                                   # nothing written
    done = run(fuel_costs_tools.set_fuel_price("gas", price=5.0, unit="MWh_th", confirm=True))
    assert done["kind"] == "constant"
    assert run(fuel_costs_tools.set_vom("Generator", 3.0, name="coal"))["status"] == "preview"
    assert run(fuel_costs_tools.set_fuel_price_scenario("high", "gas", multiplier=1.2))["status"] == "preview"


def test_set_vom_and_scenario_price_end_to_end(live: RagnarokClient) -> None:
    run(fuel_costs_tools.set_vom("Generator", 3.0, name="coal"))
    run(fuel_costs_tools.set_vom("Link", 2.0, carrier="CCGT"))
    assert sheet(fc.SHEET_VOM) == [{"component": "Generator", "name": "coal", "vom": 3.0}, {"component": "Link", "carrier": "CCGT", "vom": 2.0}]
    run(fuel_costs_tools.set_vom("Link", carrier="CCGT", remove=True))
    assert len(sheet(fc.SHEET_VOM)) == 1
    assert "give vom" in run(fuel_costs_tools.set_vom("Generator", name="coal"))["error"]
    with pytest.raises(RagnarokAPIError, match="no Generator named 'nope'; valid: 'coal'"):
        run(fuel_costs_tools.set_vom("Generator", 1.0, name="nope"))
    run(fuel_costs_tools.set_fuel_price_scenario("high", "gas", multiplier=1.5))
    run(fuel_costs_tools.set_fuel_price_scenario("high", "gas", price=40.0, unit="MWh_th", snapshot=STAMPS[1]))
    assert len(sheet(fc.SHEET_PRICE_SCENARIOS)) == 2
    assert "give a price" in run(fuel_costs_tools.set_fuel_price_scenario("high", "gas"))["error"]
    run(fuel_costs_tools.set_fuel_price_scenario("high", "gas", remove=True))
    assert [r["snapshot"] for r in sheet(fc.SHEET_PRICE_SCENARIOS)] == [STAMPS[1]]


def test_get_fuel_costs_follows_what_the_write_tools_set(live: RagnarokClient) -> None:
    run(fuel_costs_tools.set_fuel_price("coal", price=40.0, unit="MWh_th"))
    run(fuel_costs_tools.set_vom("Generator", 4.0, name="coal"))
    body = run(fuel_costs_tools.get_fuel_costs())
    coal = next(u for u in body["units"] if u["name"] == "coal")
    assert coal["marginalCost"]["newMean"] == pytest.approx(40.0 / 0.4 + 4.0)


# ── Forge fixes ─────────────────────────────────────────────────────────────────────

def _overnight_model() -> dict[str, Any]:
    m = _model(sheets=False)
    m["generators"][0]["overnight_cost"] = 1000.0
    m["generators"][0]["p_nom_max"] = 1e12
    return m


def test_fill_discount_rate_previews_then_writes(live: RagnarokClient) -> None:
    model_store.save_model(SID, _overnight_model())
    out = run(model_check_tools.fill_discount_rate(0.07))             # guided: not cheap -> preview
    assert out["status"] == "preview" and out["wouldChange"]["sheets"] == {"generators": 2}
    assert "discount_rate" not in model_store.load_full_model(SID, static_only=True)["generators"][0]
    done = run(model_check_tools.fill_discount_rate(0.07, confirm=True))
    assert done["applied"] is True
    assert model_store.load_full_model(SID, static_only=True)["generators"][0]["discount_rate"] == 0.07
    again = run(model_check_tools.fill_discount_rate(0.07, confirm=True))
    assert again["status"] == "nothing to change"


def test_clean_placeholder_bounds_previews_then_writes(live: RagnarokClient) -> None:
    model_store.save_model(SID, _overnight_model())
    out = run(model_check_tools.clean_placeholder_bounds())
    assert out["status"] == "preview" and out["wouldChange"]["sheets"] == {"generators": 2}
    run(model_check_tools.clean_placeholder_bounds(confirm=True))
    assert model_store.load_full_model(SID, static_only=True)["generators"][0].get("p_nom_max") in (None, "")


# ── RFNBO and P2X reads ─────────────────────────────────────────────────────────────

def test_rfnbo_config_roundtrip_check_and_defaults(live: RagnarokClient) -> None:
    assert run(p2x_tools.get_rfnbo_config())["config"] is None
    stored = run(p2x_tools.set_rfnbo_config({"enabled": False, "temporal": "monthly"}))
    assert stored["config"]["temporal"] == "monthly"
    assert run(p2x_tools.get_rfnbo_config())["config"]["temporal"] == "monthly"
    checks = run(p2x_tools.check_rfnbo())
    assert checks["regulation"].startswith("Commission Delegated Regulation") and "additionality" in checks
    with pytest.raises(RagnarokAPIError) as e:
        run(p2x_tools.set_rfnbo_config({"temporal": "weekly"}))
    assert e.value.status == 400
    defaults = run(p2x_tools.get_p2x_chain_defaults())
    assert "H2" in defaults["products"] and "spec" in defaults


def test_set_rfnbo_config_manual_preview(live: RagnarokClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
    assert run(p2x_tools.set_rfnbo_config({"enabled": True}))["status"] == "preview"
    assert run(p2x_tools.get_rfnbo_config())["config"] is None


# ── plants, totals, budgets (fake client: only the tool's own shaping) ──────────────

class Fake:
    def __init__(self, replies: dict[str, Any]) -> None:
        self.replies, self.session_id, self.calls = replies, "s", []

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self.calls.append((path, params))
        return self.replies[path]

    async def _post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        self.calls.append((path, body))
        return self.replies[path]


def test_list_plants_is_compact_and_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    plants = [{"plantId": f"p{i}", "type": "ccgt" if i % 2 else "bess", "bus": "b", "spec": {"big": list(range(50))},
               "components": [{"sheet": "generators", "name": f"g{i}"}], "capacityMwEl": 100.0} for i in range(120)]
    monkeypatch.setattr(server, "_client", Fake({"/api/build/plants": {"plants": plants, "total": 120}}))
    out = run(plants_tools.list_plants())
    assert out["total"] == 120 and out["returned"] == 50 and "Showing 50 of 120" in out["truncated"]
    assert "spec" not in out["plants"][0] and out["plants"][0]["componentCount"] == 1
    only = run(plants_tools.list_plants(plant_type="ccgt", include_spec=True, limit=5))
    assert only["total"] == 60 and only["returned"] == 5 and "spec" in only["plants"][0]
    assert "truncated" not in run(plants_tools.list_plants(plant_type="bess", limit=100))


def test_get_run_totals_ranks_caps_and_validates(monkeypatch: pytest.MonkeyPatch) -> None:
    gens = {f"g{i}": {"energyMwh": float(i), "operatingCost": 10.0 - i, "carbonCost": 0.0} for i in range(200)}
    reply = {"run": "r", "period": None, "modeledHours": 8760.0, "weights": [1.0] * 8760, "generators": gens, "buses": {}, "processes": {}}
    monkeypatch.setattr(server, "_client", Fake({"/api/runs/r/derived": reply}))
    out = run(results_tools.get_run_totals("r", sort_by="energyMwh", limit=3))
    assert list(out["items"]) == ["g199", "g198", "g197"] and out["total"] == 200 and out["sortedBy"] == "energyMwh"
    assert "top 3 of 200 generators" in out["truncated"] and "weights" not in out and "8760 values" in out["weightsHint"]
    assert "unknown sort_by" in run(results_tools.get_run_totals("r", sort_by="mwh"))["error"]
    assert "unknown group" in run(results_tools.get_run_totals("r", group="lines"))["error"]
    assert len(run(results_tools.get_run_totals("r", include_weights=True))["weights"]) == 8760


def test_get_annual_budgets_sheet_and_run_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake({
        "/api/annual-budgets": {"sheet": "RAGNAROK_AnnualBudgets", "rows": [{"component": "generators"}]},
        "/api/annual-budgets/preview": {"table": [{"value": 1.0}], "notes": []},
        "/api/runs/r/annual-budgets": {"run": "r", "items": [{"binding": True}], "total": 1},
    })
    monkeypatch.setattr(server, "_client", fake)
    both = run(annual_budgets_tools.get_annual_budgets())
    assert both["rows"] == [{"component": "generators"}] and both["table"] == [{"value": 1.0}]
    assert run(annual_budgets_tools.get_annual_budgets(run_name="r"))["items"] == [{"binding": True}]


def test_an_install_that_fails_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import zipfile

    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.plugins import plugins

    monkeypatch.setattr(plugins, "BACKEND_PLUGINS_DIR", tmp_path / "plugins")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("bad/manifest.json", '{"id": "bad", "name": "Bad"}')
        archive.writestr("bad/plugin.py", "import a_module_that_is_not_there\n")
    answer = TestClient(app).post("/api/plugins/install", files={"file": ("bad.zip", data.getvalue())})
    assert answer.status_code == 400 and "a_module_that_is_not_there" in answer.json()["detail"]


def test_ev_fleets_are_read_back_as_entered_and_growth_limits_can_be_cleared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from backend.app.main import app
    from backend.app.session import session_store
    from backend.mcp import server
    from backend.mcp.client import Config, RagnarokClient
    from backend.mcp.tools.demand import ev_fleet as ev_tools

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    client = RagnarokClient(Config(api_base="http://test", session_id="default", timeout=60.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", client)
    hours = [f"2030-01-01T{h:02d}:00:00" for h in range(24)]
    fleets = {"fleets": [{"name": "ev", "bus": "b", "vehicles": 1000, "batteryKWh": 60, "chargerKW": 7, "dailyKWh": 8, "cyclic": True, "driving": [1] * 24}]}

    async def go() -> None:
        await client.save_model({"snapshots": [{"snapshot": h} for h in hours], "buses": [{"name": "b"}], "carriers": [{"name": "gas"}]}, "m")
        assert (await ev_tools.get_ev_fleets())["config"] == {"fleets": []}
        assert "availability" not in await ev_tools.get_ev_fleets()
        await ev_tools.apply_ev_fleets(config=fleets)
        assert (await ev_tools.get_ev_fleets())["config"] == fleets
        await expansion_tools.set_carrier_growth_limit("gas", max_growth=100)
        assert next(r for r in (await client.get_sheet_page("carriers"))["rows"] if r["name"] == "gas")["max_growth"] == 100
        await expansion_tools.set_carrier_growth_limit("gas", clear=True)
        assert next(r for r in (await client.get_sheet_page("carriers"))["rows"] if r["name"] == "gas").get("max_growth") in (None, "")
        assert "error" in await expansion_tools.set_carrier_growth_limit("none", clear=True)

    asyncio.run(go())
