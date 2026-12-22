"""The mago connector: the project goes to the power pack as Ragnarok's project file, its run file comes back.

How a market clears is the pack's to test. Here: that everything the project and the run say arrives there, that what
comes back is stored and read like any run, and that a project without a market is given one it can show.

The case: one bus, four hourly snapshots. A 100 MW generator at 10 and a 1 000 MW peaker at 100 serve a load of
50, 50, 150, 150 MW. Merit order clears at 10, 10, 100, 100, which is also PyPSA's optimum.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

pytest.importorskip("mago_ragnarok")

from backend.app.core.settings import app_state, run_settings  # noqa: E402
from backend.app.core.session import model_store, session_store  # noqa: E402
from backend.app.run.store import run_store  # noqa: E402
from backend.app.core.engines.registry import available_backends, get_backend  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.mago import market_sheets  # noqa: E402
from backend.mcp import server  # noqa: E402
from backend.mcp.client import Config, RagnarokClient  # noqa: E402
from backend.mcp.tools.core import engines as engines_tools  # noqa: E402
from backend.mcp.tools.core import session as session_tools  # noqa: E402  # noqa: E402
from backend.mcp.tools.model import workbook as workbook_tools  # noqa: E402
from backend.pypsa.results import run_pypsa  # noqa: E402

SNAPS = [f"2030-01-01T0{h}:00:00" for h in range(4)]
LOAD = [50.0, 50.0, 150.0, 150.0]
SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}
OPTIONS: dict[str, Any] = {"backend": "mago", "snapshotStart": 0, "snapshotCount": 4, "snapshotWeight": 1}


def _model(market: bool = True) -> dict[str, list[dict[str, Any]]]:
    model = {
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "buses": [{"name": "b", "carrier": "AC"}],
        "carriers": [{"name": "cheap", "co2_emissions": 0.5}, {"name": "peaker"}, {"name": "AC"}],
        "loads": [{"name": "수요", "bus": "b"}],
        "loads-p_set": [{"snapshot": s, "수요": v} for s, v in zip(SNAPS, LOAD)],
        "generators": [
            {"name": "석탄 1", "bus": "b", "carrier": "cheap", "p_nom": 100.0, "marginal_cost": 10.0, "company": "A"},
            {"name": "peak", "bus": "b", "carrier": "peaker", "p_nom": 1000.0, "marginal_cost": 100.0, "company": "B"},
        ],
    }
    return {**model, **market_sheets.missing(model)} if market else model


def _run(model: dict[str, Any], scenario: dict[str, Any] = SCENARIO, **options: Any) -> dict[str, Any]:
    return get_backend("mago").run(model, scenario, {**OPTIONS, **options})


def _price(res: dict[str, Any]) -> list[float]:
    return [r["value"] for r in res["systemPriceSeries"]]


def test_registered_next_to_pypsa() -> None:
    assert {"pypsa", "mago"} <= {b["name"] for b in available_backends()}


def test_dispatch_and_price_are_pypsas_optimum() -> None:
    mago, lp = _run(_model()), run_pypsa(_model(), SCENARIO, {**OPTIONS, "backend": "pypsa"})
    assert _price(mago) == pytest.approx([10.0, 10.0, 100.0, 100.0]) == _price(lp)
    for a, b in zip(mago["outputs"]["series"]["generators-p"], lp["outputs"]["series"]["generators-p"]):
        assert [a[n] for n in ("석탄 1", "peak")] == pytest.approx([b[n] for n in ("석탄 1", "peak")], abs=1e-6)


def test_what_the_run_states_reaches_the_pack() -> None:
    """Window, carbon price (0.5 t/MWh x 20 = 10 on the cheap unit), currency and owner column are the run's."""
    res = _run(_model(), {"carbonPrice": 20.0}, snapshotStart=1, snapshotCount=2, currencySymbol="₩", ownerColumn="company")
    assert _price(res) == pytest.approx([20.0, 100.0])
    assert "₩" in res["summary"][0]["value"]
    assert {r["name"] for r in res["mago"]["totals"] if r["kind"] == "unit"} == {"A", "B"}


def test_the_projects_market_is_used() -> None:
    model = _model()
    next(r for r in model["RAGNAROK_MarketParameters"] if r["name"] == "price_cap")["value"] = 500
    model["loads-p_set"][2]["수요"] = 1200.0  # 100 MW more than there is
    assert _price(_run(model))[2] == pytest.approx(500.0)


@pytest.mark.parametrize(("scenario", "options", "said"), [
    (SCENARIO, {"rollingConfig": {"enabled": True}}, None),  # cuts an optimisation: no matter to a market
    (SCENARIO, {"pathwayConfig": {"enabled": True}}, "pathwayConfig"),
    (SCENARIO, {"transmissionLosses": True}, "transmissionLosses"),
    ({**SCENARIO, "constraintSpecs": [{"label": "cap"}]}, {}, "constraints"),
    ({**SCENARIO, "constraints": [{"label": "cap", "enabled": True}]}, {}, "constraints"),
])
def test_what_the_pack_does_not_run_stops_the_run_by_name(scenario, options, said) -> None:
    if said is None:
        assert _run(_model(), scenario, **options)
        return
    with pytest.raises(ValueError, match=said):
        _run(_model(), scenario, **options)


def test_a_project_without_a_market_is_refused_by_the_pack() -> None:
    with pytest.raises(ValueError, match="no market"):
        _run(_model(market=False))


def test_overrides_already_in_the_sheets_are_not_sent_again() -> None:
    assert _run(_model(), modelOverrides=[{"sheet": "generators", "name": "peak", "column": "p_nom", "value": 900}])


def test_the_run_is_stored_and_read_like_any_other(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path)
    model = _model()
    meta = run_store.store_run(model, SCENARIO, OPTIONS, _run(model))
    assert meta
    stored = run_store.get_run(meta["name"])
    assert stored["model"]["RAGNAROK_MarketRules"] == model["RAGNAROK_MarketRules"]
    assert [r["peak"] for r in stored["result"]["outputs"]["series"]["generators-p"]] == pytest.approx([0, 0, 50, 50], abs=1e-6)
    assert run_store.get_run_analytics(meta["name"])


# ── the market written into the project ──────────────────────────────────────


@pytest.fixture()
def session(tmp_path, monkeypatch) -> str:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model_store.save_model("mago-test", _model(market=False), filename="case")
    return "mago-test"


def _sheet(session: str, name: str) -> list[dict[str, Any]]:
    return (model_store.load_full_model(session, static_only=True) or {}).get(name) or []


def test_assumed_market_is_written_once_and_says_it_is_assumed(session: str) -> None:
    client = TestClient(app)
    sheets = client.post("/api/session/market", json={"sessionId": session}).json()["sheets"]
    assert all(r["source"].startswith("assumed") for rows in sheets.values() for r in rows)
    assert _sheet(session, "RAGNAROK_MarketRules") == sheets["RAGNAROK_MarketRules"]
    own = [{"name": "price_floor", "value": 0}, {"name": "price_cap", "value": 250, "source": "ours"}]
    model_store.merge_static_model(session, {"RAGNAROK_MarketParameters": own})
    assert client.post("/api/session/market", json={"sessionId": session}).json()["sheets"]["RAGNAROK_MarketParameters"] == own


def test_choosing_mago_in_the_run_settings_writes_the_market_and_runs_use_it(session: str) -> None:
    client = TestClient(app)
    assert client.put("/api/session/run-settings", json={"sessionId": session, "values": {"backend": "mago"}}).status_code == 200
    assert _sheet(session, "RAGNAROK_MarketParameters")
    assert run_settings.payload_defaults(model_store.get_app_state(session))[1]["backend"] == "mago"


def test_a_queued_run_carries_the_market_it_writes_into_the_project(session: str, monkeypatch) -> None:
    from backend.app.run.queue import queue as run_queue

    sent: list[Any] = []

    class Item:
        id, status = "x", "queued"

    monkeypatch.setattr(run_queue, "_enqueue_payload", lambda payload: (sent.append(payload), (Item(), 1))[1])
    body = {"sessionId": session, "scenario": SCENARIO, "options": OPTIONS}
    reply = TestClient(app).post("/api/queue", json=body)
    assert reply.status_code == 200, reply.text
    assert sent[0].model["RAGNAROK_MarketRules"] == _sheet(session, "RAGNAROK_MarketRules") != []


def test_a_pypsa_run_leaves_the_project_without_a_market(session: str) -> None:
    body = {"sessionId": session, "scenario": SCENARIO, "options": {**OPTIONS, "backend": "pypsa"}}
    TestClient(app).post("/api/validate", json=body)
    assert not _sheet(session, "RAGNAROK_MarketRules")


def test_settings_that_are_no_run_option_stay_as_the_project_has_them() -> None:
    from backend.mago.project_run import settings_in_force

    model = {**_model(), app_state.SHEET: app_state.to_rows({"ui:x": "1", run_settings.CONTROLS_KEY: '{"carbonPrice": 99}'})}
    state = settings_in_force(model, {"carbonPrice": 5.0}, OPTIONS)
    controls = json.loads(state[run_settings.CONTROLS_KEY])
    assert state["ui:x"] == "1" and controls["carbonPrice"] == 5.0 and controls["snapshotEnd"] == 4


def test_an_agent_writes_reads_and_edits_the_market(session: str, monkeypatch) -> None:
    client = RagnarokClient(Config("http://test", session, 30.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", client)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
    run = asyncio.run
    assert run(engines_tools.ensure_market())["status"] == "preview"
    assert not _sheet(session, "RAGNAROK_MarketRules")  # a preview writes nothing
    sheets = run(engines_tools.ensure_market(confirm=True))["sheets"]
    assert tuple(sheets) == market_sheets.SHEETS

    name = "RAGNAROK_MarketParameters"
    page = run(session_tools.get_sheet_page(name))
    assert "price_cap" in json.dumps(page)
    row = next(i for i, r in enumerate(sheets[name]) if r["name"] == "price_cap")
    run(workbook_tools.edit_sheet(name, [{"op": "set", "row": row, "column": "value", "value": 60}], confirm=True))
    after = run(engines_tools.ensure_market(confirm=True))["sheets"][name]
    assert next(r["value"] for r in after if r["name"] == "price_cap") == 60  # ours stays

    # the peaker offers at 100, above the cap of 60: the edited value is the one the run clears with
    result = _run(model_store.load_full_model(session))
    assert max(p["value"] for p in result["systemPriceSeries"]) <= 60
