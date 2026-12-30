"""In-process tests for the Bifrost MCP physical-risk + analytics tools.

Unlike ``test_mcp_server.py`` (which swaps in a recording ``FakeClient``), these
drive the REAL :class:`RagnarokClient` against the REAL FastAPI app mounted
in-process via ``httpx.ASGITransport`` — no network, no running uvicorn. The
client's httpx layer now accepts a ``transport`` (see ``client.py``), so the
same code path an agent uses in production runs here against the ASGI app.

The physical-risk store and the session store are redirected to temp dirs and
runs are answered by a fake CLIMADA worker — mirrors ``test_physical_risk.py``.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from backend.app.main import app
from backend.app.session import session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokAPIError, RagnarokClient
from backend.mcp.tools.analysis import physical_risk as physical_risk_tools
from backend.mcp.tools.results import results as results_tools
from backend.results.analysis.climate_risk import store as physical_risk_store
from backend.tests import _fake_climada


@pytest.fixture(autouse=True)
def _fake_climada_and_isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs answer from the fake worker; the store writes to a temp dir."""
    _fake_climada.install(monkeypatch)
    monkeypatch.setattr(physical_risk_store, "DATA_DIR", tmp_path / "physical_risk")
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")


@pytest.fixture()
def in_process_client(monkeypatch: pytest.MonkeyPatch) -> RagnarokClient:
    """A RagnarokClient whose httpx layer targets the FastAPI app in-process.

    Installed as the MCP server's shared client, so the ``@mcp.tool`` coroutines
    (called directly below) exercise the real REST endpoints via ASGI.
    """
    transport = httpx.ASGITransport(app=app)
    client = RagnarokClient(
        Config(api_base="http://testserver", session_id="default", timeout=30.0),
        transport=transport,
    )
    monkeypatch.setattr(server, "_client", client)
    # Guided autonomy is irrelevant here (physical_risk tools aren't gated), but
    # keep the env deterministic.
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    return client


def _load_model(client: RagnarokClient) -> None:
    """Load a 2-bus model (one generator, one storage unit) into the session."""
    model = {
        "buses": [
            {"name": "B1", "x": 127.0, "y": 37.5},
            {"name": "B2", "x": 129.0, "y": 35.2},
        ],
        "generators": [
            {"name": "gasCC", "bus": "B1", "carrier": "gas", "p_nom": 400.0, "capital_cost": 800.0},
        ],
        "storage_units": [
            {"name": "battery1", "bus": "B2", "carrier": "battery", "p_nom": 100.0},
        ],
        "snapshots": [{"snapshot": "2030-01-01T00:00:00"}],
    }
    resp = asyncio.run(
        client._post(  # save via the same endpoint the frontend uses
            "/api/session/model",
            {"sessionId": "default", "model": model, "filename": "case.xlsx", "scenarioName": "ref"},
        )
    )
    assert resp is not None


def _seed_stated() -> None:
    """Seed the portfolio and state through the tools what the runs need."""
    out = asyncio.run(physical_risk_tools.physical_risk_seed(default_value_per_mw=1_000_000.0))
    assert out.get("sessionId"), out
    curves = {"gas": _fake_climada.CURVES, "battery": _fake_climada.CURVES}
    asyncio.run(physical_risk_tools.physical_risk_set_scenario(
        perils=["tropical_cyclone"], climate="rcp45", horizon_year=2050, discount_rate=0.05, sector="utilities", supplier_country="KOR",
        vulnerability_overrides=curves, hazard={"wfSteepness": 0.02, "wfMidpointK": 400.0},
    ))


# ── seed caches the session + returns assets ─────────────────────────────────
def test_seed_caches_session_and_returns_assets(in_process_client: RagnarokClient) -> None:
    _load_model(in_process_client)
    out = asyncio.run(physical_risk_tools.physical_risk_seed(default_value_per_mw=1_000_000.0))
    assert out["sessionId"], out
    assert out["assetCount"] == 2
    names = {a["name"] for a in out["sampleAssets"]}
    assert names == {"gasCC", "battery1"}
    # The seed cached its session id on the shared client (defaulting works).
    assert in_process_client.physical_risk_session_id == out["sessionId"]

    # A tool with no session_id argument now resolves to the cached session.
    pf = asyncio.run(physical_risk_tools.physical_risk_get_portfolio())
    assert pf["sessionId"] == out["sessionId"]
    assert len(pf["assets"]) == 2


def test_get_portfolio_without_seed_errors(in_process_client: RagnarokClient) -> None:
    out = asyncio.run(physical_risk_tools.physical_risk_get_portfolio())
    assert "error" in out
    assert "physical_risk_seed" in out["error"]


# ── libraries ────────────────────────────────────────────────────────────────
def test_libraries_list_what_the_inputs_can_name_and_hold_no_values(in_process_client: RagnarokClient) -> None:
    libs = asyncio.run(physical_risk_tools.physical_risk_libraries())
    peril_ids = {p["id"] for p in libs["perils"]}
    assert {"tropical_cyclone", "river_flood", "wildfire", "earthquake"} <= peril_ids
    assert set(libs) == {"perils", "scenarios", "sectors", "impactFunctions", "dataSources"}  # classes and curves are entered with physical_risk_set_scenario
    assert libs["sectors"] and libs["impactFunctions"]["floodDepthM"] == sorted(libs["impactFunctions"]["floodDepthM"])


# ── set_scenario round-trips through GET + PUT ───────────────────────────────
def test_set_scenario_round_trips(in_process_client: RagnarokClient) -> None:
    _load_model(in_process_client)
    _seed_stated()

    out = asyncio.run(
        physical_risk_tools.physical_risk_set_scenario(
            perils=["river_flood", "wildfire"],
            climate="rcp85",
            horizon_year=2040,
            sector="utilities",
        )
    )
    scen = out["scenario"]
    assert scen["perils"] == ["river_flood", "wildfire"]
    assert scen["climate"] == "rcp85"
    assert scen["horizonYear"] == 2040

    # The change persisted: a fresh GET sees it.
    pf = asyncio.run(physical_risk_tools.physical_risk_get_portfolio())
    assert pf["scenario"]["perils"] == ["river_flood", "wildfire"]
    assert pf["scenario"]["climate"] == "rcp85"
    assert pf["scenario"]["horizonYear"] == 2040


def test_set_scenario_reaches_every_field_and_finance_runs(in_process_client: RagnarokClient) -> None:
    _load_model(in_process_client)
    _seed_stated()
    asyncio.run(physical_risk_tools.physical_risk_set_scenario(
        perils=["tropical_cyclone"], anchor_years=[2030, 2050], discount_rate=0.08,
        vulnerability_overrides={"gas": {"tcVHalf": 60.0}, "grid": {"wfMaxMdd": 0.4}},
        financial_profile={"capex": 1e9, "annualEbitda": 1.2e8, "debtFraction": 0.6},
    ))
    with pytest.raises(RagnarokAPIError, match="The carbon price by year is not given"):
        asyncio.run(physical_risk_tools.physical_risk_transition())
    asyncio.run(physical_risk_tools.physical_risk_set_scenario(
        transition="mine", carbon_prices={"2030": 100.0, "2050": 200.0}, sector_factors={"utilities": 1.0},
        financial_profile={"horizonYears": 25, "debtTenorYears": 18, "riskFreeRate": 0.03, "baselineSpreadBps": 150, "baselineEquityRate": 0.12,
                           "customRatingThresholds": [{"dscrMin": 1.3, "rating": "A"}, {"dscrMin": 0.0, "rating": "B"}], "ratingSpreads": {"A": 100, "B": 400}},
    ))
    scen = asyncio.run(physical_risk_tools.physical_risk_set_scenario(
        vulnerability_overrides={"grid": None}, financial_profile={"horizonYears": 25, "taxRate": None},
    ))["scenario"]
    assert (scen["transition"], scen["anchorYears"], scen["discountRate"]) == ("mine", [2030, 2050], 0.08)
    assert set(scen["vulnerabilityOverrides"]) == {"gas", "battery"} and scen["vulnerabilityOverrides"]["gas"]["tcVHalf"] == 60.0
    profile = scen["financialProfile"]
    assert (profile["capex"], profile["horizonYears"], profile["taxRate"]) == (1e9, 25, None)

    cost = asyncio.run(physical_risk_tools.physical_risk_transition(discount_rate=0.03))
    assert cost["years"] and cost != asyncio.run(physical_risk_tools.physical_risk_transition())
    run = asyncio.run(physical_risk_tools.physical_risk_run(poll_seconds=30.0))
    calm = asyncio.run(physical_risk_tools.physical_risk_finance(run["runId"]))
    hit = asyncio.run(physical_risk_tools.physical_risk_finance(run["runId"], transition_cost=5e7))
    assert calm != hit


def test_edit_assets_previews_then_changes_adds_and_removes(in_process_client: RagnarokClient) -> None:
    _load_model(in_process_client)
    _seed_stated()
    edit = physical_risk_tools.physical_risk_edit_assets
    wanted = {"assets": [{"name": "gasCC", "value": 5.0, "annualEmissionsTco2e": 10.0}, {"name": "sub", "lat": 36.0, "lon": 128.0, "value": 7.0}],
              "remove": ["battery1"]}
    assert asyncio.run(edit(**wanted))["status"] == "preview"
    assert len(asyncio.run(physical_risk_tools.physical_risk_get_portfolio())["assets"]) == 2
    out = asyncio.run(edit(**wanted, confirm=True))
    assert (out["changed"], out["added"], out["removed"]) == (["gasCC"], ["sub"], ["battery1"])
    assets = {a["name"]: a for a in asyncio.run(physical_risk_tools.physical_risk_get_portfolio())["assets"]}
    assert set(assets) == {"gasCC", "sub"} and assets["gasCC"]["value"] == 5.0 and assets["gasCC"]["lat"] == 37.5
    assert "error" in asyncio.run(edit(assets=[{"name": "typo", "value": 1.0}], confirm=True))
    assert "error" in asyncio.run(edit(remove=["nobody"], confirm=True))


def test_run_sends_the_options_of_each_kind(in_process_client: RagnarokClient) -> None:
    _load_model(in_process_client)
    _seed_stated()
    measure = {"name": "Sea wall", "cost": 100.0, "damageReduction": 0.5}
    out = asyncio.run(physical_risk_tools.physical_risk_run(
        kind="cost-benefit", measures=[measure], peril="tropical_cyclone", discount_rate=0.02, poll_seconds=30.0))
    assert out["status"] == "done" and "Sea wall" in str(out["result"])
    out = asyncio.run(physical_risk_tools.physical_risk_run(
        kind="supply-chain", perils=["tropical_cyclone"], mriot_type="WIOD16", mriot_year=2011, poll_seconds=30.0))
    assert out["status"] == "done", out


# ── run polls to done and returns a result (fake worker) ─────────────────────
def test_run_polls_to_done(in_process_client: RagnarokClient) -> None:
    _load_model(in_process_client)
    _seed_stated()
    asyncio.run(physical_risk_tools.physical_risk_set_scenario(perils=["tropical_cyclone", "river_flood"]))

    out = asyncio.run(physical_risk_tools.physical_risk_run(poll_seconds=30.0))
    assert out["status"] == "done", out
    assert out["runId"]
    result = out["result"]
    assert result is not None
    assert result["currency"]
    result_perils = {block["peril"] for block in result["perils"]}
    assert result_perils == {"tropical_cyclone", "river_flood"}

    # The run is pollable by id via the dedicated tool.
    again = asyncio.run(physical_risk_tools.physical_risk_get_run(out["runId"]))
    assert again["status"] == "done"


def test_run_perils_override_scenario(in_process_client: RagnarokClient) -> None:
    _load_model(in_process_client)
    _seed_stated()
    asyncio.run(physical_risk_tools.physical_risk_set_scenario(perils=["tropical_cyclone"]))

    out = asyncio.run(physical_risk_tools.physical_risk_run(perils=["wildfire"], poll_seconds=30.0))
    assert out["status"] == "done", out
    result_perils = {block["peril"] for block in out["result"]["perils"]}
    assert result_perils == {"wildfire"}


def test_run_climada_cannot_do_returns_error_and_reason(
    in_process_client: RagnarokClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_climada.install(monkeypatch, failing=("tropical_cyclone",))
    _load_model(in_process_client)
    _seed_stated()
    out = asyncio.run(physical_risk_tools.physical_risk_run(perils=["tropical_cyclone"], poll_seconds=30.0))
    assert out["status"] == "error" and "result" not in out
    assert "hazard file missing" in out["error"]
    again = asyncio.run(physical_risk_tools.physical_risk_get_run(out["runId"]))
    assert again["status"] == "error" and again["result"] is None
    report = asyncio.run(physical_risk_tools.physical_risk_report())
    assert report["results"]["physical"] is None
    assert "hazard file missing" in report["errors"]["physical"]


# ── describe_analytics lists all seven optionKey -> resultKey pairs ──────────
def test_describe_analytics_lists_all_seven() -> None:
    out = asyncio.run(results_tools.describe_analytics())
    assert "options.<optionKey>" in out["note"]
    pairs = {a["optionKey"]: a["resultKey"] for a in out["analytics"]}
    assert pairs == {
        "reserveConfig": "reserve",
        "outageMcConfig": "outageMc",
        "rampConfig": "ramp",
        "correlatedSamplingConfig": "correlatedSampling",
        "elccConfig": "elcc",
        "convergenceConfig": "convergenceSampling",
        "lmpDecompositionConfig": "lmpDecomposition",
    }
    # outageMc carries the physical-risk uplift bridge fields.
    outage = next(a for a in out["analytics"] if a["optionKey"] == "outageMcConfig")
    assert "physicalRiskUplift" in outage["config"]
    assert "physicalRiskSessionId" in outage["config"]
    # Every entry has a purpose and non-empty config.
    for a in out["analytics"]:
        assert a["purpose"]
        assert a["config"]
