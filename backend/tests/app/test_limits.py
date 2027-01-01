"""Settings -> Limits (:mod:`backend.app.project_settings.limits`): blank lets any size through, a number applies and the message or note
names the setting, and the values travel with the project."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
from fastapi.testclient import TestClient

from backend.app.project_settings import limits
from backend.app.session import model_store, session_store
from backend.app.session.payloads import RunPayload
from backend.paths import REPO_ROOT
from backend.run.engine.results import run_pypsa
from backend.run.scenarios import run_settings

SID = "default"
SNAPS = [f"2030-01-01T{h:02d}:00:00" for h in range(4)]
KEYS = ["limitSitingCandidates", "limitEssSteps", "limitBidSteps", "limitFinanceYears", "limitCompareRuns", "limitDemandYears",
        "limitDatasetSites", "limitMatrixSites", "limitStructureSites", "limitLagHours", "limitMatrixBranches",
        "limitMgaCarriers", "limitResultRows", "limitStatisticsTimes", "limitChartSeries", "limitUploadMb", "limitUnzippedMb",
        "limitRunFileMb", "limitJournalEntries", "limitJournalMb", "limitUndoSteps"]


def _model() -> dict[str, list[dict[str, Any]]]:
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "base"}, {"name": "gas"}, {"name": "peak"}],
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "loads": [{"name": "L", "bus": "b"}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(SNAPS, (80, 180, 90, 200))],
        "generators": [
            {"name": "base1", "bus": "b", "carrier": "base", "p_nom": 100, "marginal_cost": 10},
            {"name": "acme", "bus": "b", "carrier": "gas", "p_nom": 120, "marginal_cost": 40, "owner": "Acme",
             "capital_cost": 100, "lifetime": 400},
            {"name": "peak1", "bus": "b", "carrier": "peak", "p_nom": 200, "marginal_cost": 100},
        ],
    }


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    from backend.app.main import app

    model_store.save_model(SID, _model())
    return TestClient(app)


def _set(client: TestClient, **values: Any) -> None:
    r = client.put("/api/session/run-settings", json={"sessionId": SID, "values": values})
    assert r.status_code == 200, r.text


# ── the settings ─────────────────────────────────────────────────────────────


def test_every_limit_starts_blank_and_the_screen_has_the_same_ones(client: TestClient) -> None:
    assert list(limits.LIMITS) == KEYS
    assert all(limits.of_session(SID, k) is None and limits.of_session("ghost", k) is None for k in KEYS)
    ts = REPO_ROOT / "frontend/Ragnarok_default/src/app/project_settings/logic/limits.ts"
    if ts.is_file():
        screen = dict(re.findall(r"key: '(\w+)', label: '([^']+)'", ts.read_text(encoding="utf-8")))
        assert screen == {k: v[0] for k, v in limits.LIMITS.items()}


def test_a_project_that_still_holds_a_removed_limit_opens(client: TestClient) -> None:
    # limitRiskEvents was removed when the supply-chain run became one solve; old projects keep the number.
    key = "project_ragnarok_settings"
    model_store.set_app_state(SID, {key: json.dumps({"limits": {"limitRiskEvents": 5, "limitCompareRuns": 8}})}, replace=False)
    down = client.get(f"/api/project-file?session_id={SID}")
    opened = client.post("/api/project-file?session_id=again", files={"file": ("x.db", down.content)})
    assert opened.status_code == 200, opened.text
    assert limits.of_session("again", "limitCompareRuns") == 8
    _set(client, limitResultRows=3)
    got = client.get(f"/api/session/run-settings?session_id={SID}")
    assert got.status_code == 200 and "limitRiskEvents" not in got.text


def test_limits_save_open_and_clear(client: TestClient) -> None:
    _set(client, **{k: i + 1 for i, k in enumerate(KEYS)})
    down = client.get(f"/api/project-file?session_id={SID}")
    opened = client.post("/api/project-file?session_id=again", files={"file": ("x.db", down.content)})
    assert opened.status_code == 200, opened.text
    assert [limits.of_session("again", k) for k in KEYS] == list(range(1, len(KEYS) + 1))
    # the workbook's RAGNAROK_RunSettings sheet carries them too
    state = model_store.get_app_state(SID)
    assert run_settings.read(run_settings.apply({}, run_settings.from_rows(run_settings.sheet_rows(state))))["limitLagHours"] == 10
    _set(client, limitLagHours=0)
    assert limits.of_session(SID, "limitLagHours") is None and limits.of_session(SID, "limitEssSteps") == 2
    bad = client.put("/api/session/run-settings", json={"sessionId": SID, "values": {"limitEssSteps": 2.5}})
    assert bad.status_code == 400 and "whole number" in bad.json()["detail"]


# ── studies inside a solve ───────────────────────────────────────────────────


def _solve(options: dict[str, Any]) -> dict[str, Any]:
    from backend.run.queue.submit import _resolve_payload_model

    run = _resolve_payload_model(RunPayload(sessionId=SID, scenario={"discountRate": 0.07}, options=options))
    return run_pypsa(run.model, run.scenario, run.options)


def test_ess_bid_and_finance(client: TestClient) -> None:
    ess = {"essConfig": {"enabled": True, "maxHours": 2, "capitalCostPerMW": 10, "minSizeMW": 1, "maxSizeMW": 15, "steps": 15, "lifetimeYears": 15}}
    bid = {"bidStrategyConfig": {"enabled": True, "mode": "optimal", "owner": "Acme", "markupType": "percent", "maxMarkup": 1.0, "steps": 22}}
    r1, r2 = _solve(ess), _solve(bid)
    assert len(r1["essBusinessCase"]["sizes"]) == 15
    assert len(r2["optimalBid"]["curve"]) == 23 and r2["optimalBid"]["notes"] == []  # markup 0 + 22 steps
    acme = r1["companyFinance"]["companies"][0]
    assert acme["horizonYears"] == 400 and r1["companyFinance"]["notes"] == []

    _set(client, limitEssSteps=3, limitBidSteps=2, limitFinanceYears=5)
    r1, r2 = _solve(ess), _solve(bid)
    assert len(r1["essBusinessCase"]["sizes"]) == 3
    assert any("Settings > Limits > ESS sweep steps" in n for n in r1["essBusinessCase"]["notes"])
    assert len(r2["optimalBid"]["curve"]) == 3 and "Bid sweep steps" in r2["optimalBid"]["notes"][0]
    cut = r1["companyFinance"]
    assert cut["companies"][0]["horizonYears"] == 5 and "Company finance horizon" in cut["notes"][0]
    margin, capex = cut["companies"][0]["annualMargin"], cut["companies"][0]["overnightCapex"]
    np.testing.assert_allclose(cut["companies"][0]["npv"], margin * (1 - 1.07**-5) / 0.07 - capex, rtol=1e-6)


def test_near_optimal_carriers(client: TestClient) -> None:
    model = _model()
    tech = [f"t{i}" for i in range(7)]  # one more than the old cap of 6
    model["carriers"] = [{"name": t} for t in tech]
    model["generators"] = [{"name": t, "bus": "b", "carrier": t, "p_nom_extendable": True, "capital_cost": 100 + i, "marginal_cost": 10 + i}
                           for i, t in enumerate(tech)]
    model_store.save_model(SID, model)
    ask = {"mgaConfig": {"enabled": True, "slack": 0.1}}
    free = _solve(ask)["nearOptimal"]
    assert sorted(free["carriers"]) == tech and free["droppedCarriers"] == []
    _set(client, limitMgaCarriers=2)
    cut = _solve(ask)["nearOptimal"]
    assert len(cut["carriers"]) == 2 and len(cut["droppedCarriers"]) == 5


def test_result_rows_of_a_study(client: TestClient) -> None:
    n = 30  # a ring of 30 lines: more than the old 25
    model = _model()
    model["buses"] = [{"name": f"b{i}", "v_nom": 380} for i in range(n)]
    model["lines"] = [{"name": f"l{i}", "bus0": f"b{i}", "bus1": f"b{(i + 1) % n}", "x": 0.1, "s_nom": 500} for i in range(n)]
    model["generators"] = [{**g, "bus": "b0"} for g in model["generators"]]
    model["loads"] = [{"name": "L", "bus": "b1"}]
    model_store.save_model(SID, model)
    ask = {"lmpDecompositionConfig": {"enabled": True}}
    assert len(_solve(ask)["lmpDecomposition"]["lines"]) == n
    _set(client, limitResultRows=4)
    cut = _solve(ask)["lmpDecomposition"]
    assert len(cut["lines"]) == 4 and "limitResultRows" in cut["note"]


def test_worst_periods_are_all_listed_unless_limited() -> None:
    from backend.results.analysis.reliability.adequacy import build_adequacy

    n = pypsa.Network()
    n._objective = 0.0  # counts as solved
    n.set_snapshots(pd.date_range("2030-01-01", periods=24, freq="h"))
    n.add("Bus", "b")
    n.add("Generator", "g", bus="b", p_nom=100)
    n.add("Generator", "w", bus="b", p_nom=50, p_max_pu=pd.Series(np.linspace(0.3, 0.7, 24), index=n.snapshots))
    n.add("Load", "L", bus="b", p_set=200)  # short in every hour
    n.generators["p_nom_opt"] = n.generators["p_nom"]
    free, cut = build_adequacy(n, members=5), build_adequacy(n, members=5, max_rows=3)
    assert len(free["worstPeriods"]) == 24 and free["notes"] == []
    assert len(cut["worstPeriods"]) == 3 and "limitResultRows" in cut["notes"][0]


def test_finance_takes_a_lifetime_that_never_ends_and_keeps_the_fallback() -> None:
    from backend.app.discounting import (
        capital_recovery_factor,
        payback_years,
        present_value,
    )
    from backend.results.analysis.company.finance import (
        _lifetime,
        project_irr,
    )

    n = pypsa.Network()
    n.add("Bus", "b")
    n.add("Generator", "inf", bus="b")
    n.add("Generator", "long", bus="b", lifetime=10_000.0)
    assert _lifetime(n.generators, "inf") == np.inf and _lifetime(pd.DataFrame(index=["x"]), "x") == np.inf and _lifetime(n.generators, "inf", 30.0) == 30.0
    assert _lifetime(n.generators, "long") == 10_000.0
    flows = [-1000.0] + [150.0] * 10_000  # a perpetuity: NPV = a / r - C, IRR = a / C
    np.testing.assert_allclose(present_value(0.1, flows), 500.0, rtol=1e-9)
    np.testing.assert_allclose(project_irr(flows), 0.15, rtol=1e-6)
    np.testing.assert_allclose(capital_recovery_factor(0.1, 10_000.0), 0.1, rtol=1e-9)
    assert payback_years(flows, 0.1) is not None


# ── requests ─────────────────────────────────────────────────────────────────


def test_compare_runs(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.results.results.analytics.comparison import comparison as run_comparison
    from backend.results.results.analytics.stored_run import stored_run

    monkeypatch.setattr(stored_run, "_analytics", lambda name: {"result": {}})
    monkeypatch.setattr(run_comparison, "run_comparison_entry", lambda name, analytics, topics, max_points: {"name": name})
    q = {"runs": ",".join(f"r{i}" for i in range(7))}
    assert client.get("/api/results/compare", params=q).json()["total"] == 7
    _set(client, limitCompareRuns=3)
    r = client.get("/api/results/compare", params=q)
    assert r.status_code == 400 and "Runs compared side by side" in r.json()["detail"]


def test_demand_db_years(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tools.data.demand_store import store

    monkeypatch.setenv("RAGNAROK_DEMAND_DB_DIR", str(tmp_path / "db"))
    ts = pd.DatetimeIndex(["2000-01-01", "2014-01-01"], tz="UTC")
    store.write_slice("opsd", "DE", pd.DataFrame({"timestamp": ts, "load_mw": [1.0, 2.0], "source_url": "u"}), raw_files=[])
    q = {"series": "opsd/DE", "year_from": 2000, "year_to": 2014}
    free = client.get("/api/demand-db/slice", params=q)
    assert free.status_code == 200 and free.json()["load_mw"] == [1.0, 2.0]
    _set(client, limitDemandYears=12)
    r = client.get("/api/demand-db/slice", params=q)
    assert r.status_code == 400 and "limitDemandYears" in r.json()["detail"]


def test_screening(client: TestClient) -> None:
    n, hours = 410, 48
    names = [f"s{i}" for i in range(n)]
    rng = np.random.default_rng(0)
    frame = pd.DataFrame(rng.random((hours, n)), columns=names, index=pd.date_range("2019-06-01", periods=hours, freq="h", name="timestamp"))
    sites = pd.DataFrame({"name": names, "lat": 36.0, "lon": 127.0, "technology": "wind", "region": ["n", "s"] * (n // 2)})
    files = {"file": ("s.csv", frame.to_csv().encode(), "text/csv"), "sitesFile": ("t.csv", sites.to_csv(index=False).encode(), "text/csv")}
    stated = {"timezone": "UTC", "defaultUnit": "cf"}
    up = client.post("/api/screening/datasets", files=files, data=stated)
    assert up.status_code == 200, up.text
    base = {"datasetId": up.json()["id"], "basis": "hourly"}
    asks = {
        "limitMatrixSites": ("correlation", {**base, "sites": names[:70]}),
        "limitStructureSites": ("regions/structure", base),
        "limitLagHours": ("lagged", {**base, "sites": names[:2], "site": "s0", "others": ["s1"], "maxLagHours": 400}),
    }
    for route, body in asks.values():
        assert client.post(f"/api/screening/{route}", json=body).status_code == 200
    _set(client, limitMatrixSites=69, limitStructureSites=100, limitLagHours=399, limitDatasetSites=400)
    for key, (route, body) in asks.items():
        r = client.post(f"/api/screening/{route}", json=body)
        assert r.status_code == 422 and key in r.json()["detail"]
    refused = client.post("/api/screening/datasets", files=files, data=stated)
    assert refused.status_code == 422 and "limitDatasetSites" in refused.json()["detail"]["message"]
    checked = client.post("/api/screening/validate", files=files, data=stated).json()
    assert checked["ok"] is False and "limitDatasetSites" in checked["message"]


def test_network_matrix_size_and_the_request_wins(client: TestClient) -> None:
    n = 255  # a ring: one more branch set than the old cap of 250
    model = _model()
    model["buses"] = [{"name": f"b{i}", "v_nom": 380} for i in range(n)]
    model["lines"] = [{"name": f"l{i}", "bus0": f"b{i}", "bus1": f"b{(i + 1) % n}", "x": 0.1, "s_nom": 100} for i in range(n)]
    model["generators"] = [{**g, "bus": "b0"} for g in model["generators"]]
    model["loads"] = [{"name": "L", "bus": "b1"}]
    model_store.save_model(SID, model)

    def ask(**extra: Any) -> dict[str, Any]:
        r = client.post("/api/analysis/network", json={"sessionId": SID, "include": ["ptdf", "adjacency", "incidence"], **extra})
        assert r.status_code == 200, r.text
        return r.json()

    free = ask()
    assert len(free["subNetworks"][0]["ptdf"]["rows"]) == n and len(free["adjacency"]["rows"]) == n and len(free["incidence"]["rows"]) == n
    _set(client, limitMatrixBranches=100)
    cut = ask()
    for part in (cut["subNetworks"][0]["ptdf"], cut["adjacency"], cut["incidence"]):
        assert "limitMatrixBranches" in part["omitted"] and "data" not in part
    assert len(ask(maxBranches=300)["adjacency"]["rows"]) == n


def test_procurement_bootstrap_has_no_cap(client: TestClient) -> None:
    r = client.post("/api/procurement/optimize", json={
        "prices": [50.0, 80.0, 60.0, 90.0], "loadMw": 1.0, "bootstrap": 1001, "blockHours": 2, "frontierPoints": 2})
    assert r.status_code == 200, r.text
    assert r.json()["scenarioCount"] == 1002  # observed + 1001


# ── stored runs: the session comes in the request header ─────────────────────


def test_statistics_times_and_the_header_names_the_session(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.results.results.history import run_store

    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    meta = run_store.store_run(_model(), {"discountRate": 0.07}, {}, _solve({}))
    assert meta is not None
    body = {"runName": meta["name"], "metric": "supply", "aggregateTime": False}
    _set(client, limitStatisticsTimes=2)
    cut = client.post("/api/statistics/query", json=body).json()
    assert len(cut["columns"]) == 2 and "limitStatisticsTimes" in cut["notes"][0]
    other = client.post("/api/statistics/query", json=body, headers={"X-Ragnarok-Session": "other"}).json()
    assert len(other["columns"]) == 4 and other["notes"] == []


def test_upload_size(client: TestClient) -> None:
    files = {"file": ("x.zip", b"0" * 1_500_000, "application/zip")}
    for route in ("/api/plugins/install", "/api/modules/install"):  # not a zip: refused for that, not for its size
        assert "limitUploadMb" not in client.post(route, files=files).text
    _set(client, limitUploadMb=1)
    for route in ("/api/plugins/install", "/api/modules/install", "/api/screening/datasets"):
        r = client.post(route, files=files)
        assert r.status_code == 413 and "limitUploadMb" in r.text, route


def test_journal_keeps_every_edit_and_the_whole_diff(client: TestClient) -> None:
    from backend.app.journal import journal

    for i in range(205):  # more than the old 200
        model_store.patch_sheet(SID, "generators", [{"op": "set", "row": 0, "column": "p_nom", "value": float(i)}])
    assert len(journal.list_entries(SID, limit=10_000)) >= 205 and journal.retention_notes(SID) == []
    model_store.save_model(SID, {**_model(), "generators": [{"name": f"n{i}", "bus": "b"} for i in range(400)]})
    model_store.patch_sheet(SID, "generators", [{"op": "set", "row": i, "column": "p_nom", "value": i + 1.0} for i in range(400)])
    last = journal.list_entries(SID, limit=1)[0]["id"]
    detail = journal.entry_diff(SID, last)["detail"]
    assert len(detail["cellDiffs"]) == 400 and "truncated" not in detail
    _set(client, limitJournalEntries=3)
    model_store.patch_sheet(SID, "generators", [{"op": "set", "row": 0, "column": "p_nom", "value": 7.0}])
    body = client.get("/api/session/journal", params={"session_id": SID}).json()
    assert len(body["entries"]) == 3 and "limitJournalEntries" in body["notes"][0]


def test_frontiers_and_columns_have_no_cap(client: TestClient) -> None:
    r = client.post("/api/procurement/optimize", json={
        "prices": [50.0, 80.0, 60.0, 90.0], "hours": [12.0] * 4, "loadMw": 1.0, "frontierPoints": 30, "bootstrap": 20, "blockHours": 12,
        "forward": {"enabled": True, "price": 72, "maxMw": 1}})  # dearer than the mean price of 70, and certain
    assert r.status_code == 200, r.text
    assert len(r.json()["frontier"]) > 24
    model = _model()
    model["buses"] = [{"name": f"b{i}"} for i in range(12)]
    model_store.save_model(SID, model)

    def top() -> dict[str, Any]:
        r = client.get("/api/session/sheet/buses/stats", params={"session_id": SID})
        assert r.status_code == 200, r.text
        return r.json()["columns"][0]

    assert len(top()["top"]) == 12 and "topLimit" not in top()
    _set(client, limitResultRows=5)
    assert len(top()["top"]) == 5 and top()["topLimit"] == 5


def test_climate_risk_run(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.results.analysis.climate_risk import routes as router
    from backend.results.analysis.climate_risk import worker
    from backend.results.analysis.climate_risk.entities import Portfolio, Scenario, ScenarioConfig
    from backend.tests._fake_climada import state

    seen: dict[str, Any] = {}
    real = router.store.submit_run

    def submit(*args: Any, **kw: Any) -> Any:
        seen.update(args[4])
        return real(*args, **kw)

    monkeypatch.setattr(router.store, "submit_run", submit)
    model_store.save_model(SID, {**_model(), "buses": [{"name": "b", "x": 127.0, "y": 37.0}]})
    sid = client.post("/api/physical-risk/seed-from-model", json={"defaultValuePerMw": 1e6}).json()["sessionId"]
    client.put(f"/api/physical-risk/session/{sid}", json=state(client.get(f"/api/physical-risk/session/{sid}").json()))
    _set(client, limitResultRows=9)
    r = client.post(f"/api/physical-risk/session/{sid}/run", json={"kind": "uncertainty", "perils": ["tropical_cyclone"], "nSamples": 300})
    assert r.status_code == 200, r.text
    assert seen["nSamples"] == 300 and seen["limits"] == {"limitResultRows": 9}
    pf = Portfolio(sessionId="s", currency="USD", assets=[], scenario=ScenarioConfig(supplierCountry="KOR", mriotType="WIOD16", mriotYear=2010))
    asked = worker.build_request("supply-chain", pf, ["tropical_cyclone"], Scenario(rcp="rcp45", horizon=2050), seen)
    assert asked["max_sectors"] == 9 and "max_events" not in asked and "Result table rows" in asked["limit_names"]["limitResultRows"]
