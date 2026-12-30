"""End-to-end full-stack integration test for the Ragnarok user lifecycle.

Covers the complete flow through the live FastAPI app via ``TestClient`` while
keeping every write 100% isolated under ``tmp_path`` (never touching
``backend/data/``):

1. Server health / identity / config bundle and app-state settings roundtrip
   (including toggling ``showExperimental`` off and on).
2. Loading the bundled ``three_bus`` example, validating the model, editing a
   component and carbon price, verifying session persistence, and exercising
   journal undo / redo.
3. Submitting a real PyPSA solve through the run queue API, polling the spawned
   worker to completion, and verifying stored run KPIs, weighted totals, output
   series, derived series, pivot table, perspective report, and xlsx export.
4. Flow end-to-end: verifying MCP ``showExperimental`` gating (refused when
   disabled, runs with warning when enabled), saving a branched Flow, validating
   and previewing its execution plan, dry-running it, and verifying export /
   import roundtrip into another session. (Direct ``/api/flow*`` REST routes do
   not check ``showExperimental``; gating lives in the MCP layer.)
5. Project file (``.db``) export, session clear, re-import, and verification
   that model sheets and app settings (including the saved Flow and
   ``showExperimental``) are restored identically.
6. Security guard check: verifying Bearer token enforcement when
   ``RAGNAROK_AUTH_TOKEN`` is configured (401 without token, 200 with valid
   token, while ``/api/health`` stays accessible).
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import main, security
from backend.app.journal import journal
from backend.app.project_settings import app_state, data_root
from backend.app.session import session_store
from backend.mcp import experimental as mcp_exp
from backend.mcp import server as mcp_server
from backend.mcp.client import Config as McpConfig
from backend.mcp.client import RagnarokClient
from backend.results.results.history import run_store
from backend.run.flow import schema as flow_schema
from backend.run.queue import files as queue_files
from backend.run.queue import queue as run_queue

_SESSION_ID = "e2e-main"
_IMPORT_SESSION_ID = "e2e-flow-import"
#: The worker is a new process: it imports PyPSA and the app first (about 16 s, more on a busy machine). A worker that dies ends the wait at once, with status "error".
_SOLVE_TIMEOUT_SECONDS = 240.0


def _snapshot_data_dir(root: Path) -> dict[str, tuple[int, int]]:
    """Capture ``{relative_path: (mtime_ns, size)}`` for runtime subdirs under ``backend/data``."""
    snap: dict[str, tuple[int, int]] = {}
    for sub in ("session", "runs", "queue", "journal"):
        base = root / sub
        if not base.exists():
            continue
        for entry in base.rglob("*"):
            if entry.is_file():
                stat = entry.stat()
                snap[str(entry.relative_to(root))] = (stat.st_mtime_ns, stat.st_size)
    return snap


def _wait_for_queue_job(client: TestClient, job_id: str, timeout: float = _SOLVE_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Poll ``GET /api/queue`` until ``job_id`` reaches a terminal state."""
    deadline = time.monotonic() + timeout
    last_status = "unknown"
    while time.monotonic() < deadline:
        resp = client.get("/api/queue")
        assert resp.status_code == 200, resp.text
        jobs = resp.json()["jobs"]
        match = next((j for j in jobs if j["id"] == job_id), None)
        assert match is not None, f"Queue job {job_id!r} disappeared from /api/queue"
        last_status = str(match["status"])
        if last_status == "done":
            return match
        if last_status in ("error", "cancelled"):
            pytest.fail(f"Queued solve {job_id!r} ended with status={last_status!r}: {match.get('error')}")
        time.sleep(0.2)
    pytest.fail(f"Timed out after {timeout:.1f}s waiting for queue job {job_id!r} (last status={last_status!r})")


def _run_coro(coro: Any) -> Any:
    """Execute an async MCP tool call synchronously inside a pytest test."""
    return asyncio.run(coro)


def _read_settings(client: TestClient, session_id: str) -> dict[str, Any]:
    """Parse ``project_ragnarok_settings`` from ``GET /api/session/app-state``."""
    resp = client.get(f"/api/session/app-state?session_id={session_id}")
    assert resp.status_code == 200, resp.text
    state = resp.json().get("state") or {}
    raw = state.get(app_state.SETTINGS_KEY)
    return json.loads(raw) if raw else {}


def _write_settings(client: TestClient, session_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    """Merge ``project_ragnarok_settings`` into ``PUT /api/session/app-state``."""
    resp = client.put(
        "/api/session/app-state",
        json={
            "sessionId": session_id,
            "replace": False,
            "source": "browser",
            "state": {app_state.SETTINGS_KEY: json.dumps(settings)},
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["state"]


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate session, run history, queue, journal, and backend registry under ``tmp_path``."""
    checkout_data = data_root.CHECKOUT_DATA
    before_checkout_snap = _snapshot_data_dir(checkout_data)

    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RAGNAROK_JOURNAL_DIR", str(tmp_path / "journal"))
    monkeypatch.setenv("RAGNAROK_REGISTRY_DIR", str(tmp_path / "registry" / "backends"))
    monkeypatch.delenv("RAGNAROK_AUTH_TOKEN", raising=False)

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(queue_files, "_QUEUE_DIR", tmp_path / "queue")
    monkeypatch.setattr(journal, "_DATA_DIR", tmp_path)

    run_queue._run_queue.clear()
    try:
        assert data_root.data_root().resolve() == tmp_path.resolve()
        yield tmp_path
    finally:
        for item in list(run_queue._run_queue):
            proc = item.proc
            if proc is not None and proc.is_alive():
                proc.terminate()
                proc.join(timeout=3)
        run_queue._run_queue.clear()
        after_checkout_snap = _snapshot_data_dir(checkout_data)
        assert after_checkout_snap == before_checkout_snap, (
            "Test leaked writes into real backend/data/: "
            f"changed={set(after_checkout_snap.items()) ^ set(before_checkout_snap.items())}"
        )


def test_full_e2e_user_lifecycle(isolated_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise server info, example load, edits, journal undo/redo, real solve, Flow, and .db roundtrip."""
    with TestClient(main.app) as client:
        # ── 1. Health / server info + empty app-state guard ────────────────────
        health = client.get("/api/health")
        assert health.status_code == 200, health.text
        health_body = health.json()
        assert health_body["status"] in ("ok", "degraded")
        assert health_body["checks"]["store"]["engine"] == "sqlite"
        assert health_body["checks"]["version"]["app"]

        identity = client.get("/api/identity")
        assert identity.status_code == 200, identity.text
        id_body = identity.json()
        assert id_body["app"] == "ragnarok"
        assert Path(id_body["dataDir"]).resolve() == isolated_env.resolve()

        config_resp = client.get("/api/config")
        assert config_resp.status_code == 200, config_resp.text
        cfg = config_resp.json()
        assert "experimental" in cfg
        assert "schema" in cfg
        assert "capabilities" in cfg
        assert cfg["build_id"]

        assert client.get(f"/api/session/app-state?session_id={_SESSION_ID}").json() == {"state": None}
        assert (
            client.put(
                "/api/session/app-state",
                json={"sessionId": _SESSION_ID, "state": {"k": "v"}},
            ).status_code
            == 409
        )

        # ── 2. Load bundled three_bus example, validate, edit, undo/redo ───────
        examples = client.get("/api/examples")
        assert examples.status_code == 200, examples.text
        example_ids = [item["id"] for item in examples.json()["examples"]]
        assert "three_bus" in example_ids

        loaded = client.post(f"/api/examples/three_bus/load?session_id={_SESSION_ID}")
        assert loaded.status_code == 200, loaded.text
        assert loaded.json()["loaded"] is True
        assert loaded.json()["id"] == "three_bus"

        meta_resp = client.get(f"/api/session/meta?session_id={_SESSION_ID}")
        assert meta_resp.status_code == 200, meta_resp.text
        meta = meta_resp.json()
        assert meta["componentCounts"]["buses"] == 3
        assert meta["version"] >= 1

        # App-state settings roundtrip, toggling showExperimental off -> on.
        _write_settings(client, _SESSION_ID, {"showExperimental": False, "currencyCode": "USD"})
        assert _read_settings(client, _SESSION_ID)["showExperimental"] is False
        _write_settings(client, _SESSION_ID, {"showExperimental": True, "currencyCode": "USD"})
        assert _read_settings(client, _SESSION_ID)["showExperimental"] is True
        assert _read_settings(client, _SESSION_ID)["currencyCode"] == "USD"

        # Validate model before edits.
        val = client.post("/api/validate", json={"sessionId": _SESSION_ID, "scenario": {}, "options": {}})
        assert val.status_code == 200, val.text
        val_body = val.json()
        assert val_body["valid"] is True, val_body

        # Edit a generator row's marginal_cost and verify persistence.
        gen_before = client.get(f"/api/session/sheet/generators?session_id={_SESSION_ID}")
        assert gen_before.status_code == 200, gen_before.text
        gen_rows = gen_before.json()["rows"]
        assert gen_rows, "three_bus example must contain generators"
        orig_mc = gen_rows[0]["marginal_cost"]
        edited_mc = float(orig_mc) + 12.5

        patch_resp = client.patch(
            "/api/session/sheet/generators",
            json={
                "sessionId": _SESSION_ID,
                "ops": [{"op": "set", "row": 0, "column": "marginal_cost", "value": edited_mc}],
            },
        )
        assert patch_resp.status_code == 200, patch_resp.text
        gen_after = client.get(f"/api/session/sheet/generators?session_id={_SESSION_ID}").json()["rows"]
        assert gen_after[0]["marginal_cost"] == pytest.approx(edited_mc)

        # Edit carbon price via run-settings and verify persistence.
        rs_put = client.put(
            "/api/session/run-settings",
            json={"sessionId": _SESSION_ID, "values": {"carbonPrice": 75.0}},
        )
        assert rs_put.status_code == 200, rs_put.text
        rs_get = client.get(f"/api/session/run-settings?session_id={_SESSION_ID}")
        assert rs_get.status_code == 200, rs_get.text
        rs_table = {row["setting"]: row["value"] for row in rs_get.json()["settings"]}
        assert rs_table["carbonPrice"] == pytest.approx(75.0)

        # Journal inspection, undo, and redo (undo-the-revert).
        j_list = client.get(f"/api/session/journal?session_id={_SESSION_ID}")
        assert j_list.status_code == 200, j_list.text
        entries = j_list.json()["entries"]
        patch_entry = next(e for e in entries if e.get("kind") == "patch")
        patch_id = patch_entry["id"]

        diff_resp = client.get(f"/api/session/journal/{patch_id}/diff?session_id={_SESSION_ID}")
        assert diff_resp.status_code == 200, diff_resp.text
        assert diff_resp.json()["id"] == patch_id

        undo_resp = client.post(f"/api/session/journal/{patch_id}/undo?session_id={_SESSION_ID}")
        assert undo_resp.status_code == 200, undo_resp.text
        gen_undone = client.get(f"/api/session/sheet/generators?session_id={_SESSION_ID}").json()["rows"]
        assert gen_undone[0]["marginal_cost"] == pytest.approx(orig_mc)

        j_after_undo = client.get(f"/api/session/journal?session_id={_SESSION_ID}").json()["entries"]
        revert_entry = next(e for e in j_after_undo if e.get("kind") == "revert")
        redo_resp = client.post(f"/api/session/journal/{revert_entry['id']}/undo?session_id={_SESSION_ID}")
        assert redo_resp.status_code == 200, redo_resp.text
        gen_redone = client.get(f"/api/session/sheet/generators?session_id={_SESSION_ID}").json()["rows"]
        assert gen_redone[0]["marginal_cost"] == pytest.approx(edited_mc)

        # ── 3. Real PyPSA solve via queue API -> verify stored run artefacts ───
        enqueue = client.post(
            "/api/queue",
            json={
                "sessionId": _SESSION_ID,
                "scenario": {"carbonPrice": 75.0, "label": "e2e-three-bus"},
                "options": {
                    "snapshotStart": 0,
                    "snapshotEnd": 6,
                    "solverThreads": 1,
                    "runLabel": "e2e-three-bus",
                },
            },
        )
        assert enqueue.status_code == 200, enqueue.text
        job_id = enqueue.json()["id"]
        assert job_id
        assert enqueue.json()["status"] == "queued"

        finished = _wait_for_queue_job(client, job_id)
        run_name = finished["runName"]
        assert run_name, f"Finished job did not return runName: {finished}"
        assert (isolated_env / "runs" / f"{run_name}.db").is_file()

        runs_list = client.get("/api/runs")
        assert runs_list.status_code == 200, runs_list.text
        assert any(r["name"] == run_name for r in runs_list.json()["runs"])

        analytics = client.get(f"/api/runs/{run_name}/analytics")
        assert analytics.status_code == 200, analytics.text
        assert "summary" in analytics.json()["result"]

        kpis = client.get(f"/api/runs/{run_name}/kpis")
        assert kpis.status_code == 200, kpis.text
        assert kpis.json()["run"] == run_name
        assert kpis.json()["kpis"]

        totals = client.get(f"/api/runs/{run_name}/derived")
        assert totals.status_code == 200, totals.text
        totals_body = totals.json()
        assert len(totals_body["weights"]) == 6
        assert totals_body["generators"]

        dispatch_series = client.get(f"/api/runs/{run_name}/derived/dispatch_by_carrier")
        assert dispatch_series.status_code == 200, dispatch_series.text
        assert dispatch_series.json()["total"] == 6

        gen_series = client.get(f"/api/runs/{run_name}/series/generators-p?start=0&end=6")
        assert gen_series.status_code == 200, gen_series.text
        assert len(gen_series.json()["rows"]) == 6

        pivot = client.post(
            f"/api/runs/{run_name}/pivot",
            json={
                "sheet": "generators",
                "valueAttribute": "p",
                "groupBy": ["carrier"],
                "aggregate": "sum",
                "chartType": "bar",
            },
        )
        assert pivot.status_code == 200, pivot.text
        assert pivot.json()["run"] == run_name

        perspectives = client.get("/api/reports/perspectives")
        assert perspectives.status_code == 200, perspectives.text
        perspective_list = perspectives.json()["perspectives"]
        assert perspective_list
        first_pid = perspective_list[0]["id"]
        report = client.get(f"/api/reports/{run_name}/{first_pid}")
        assert report.status_code == 200, report.text
        assert report.json()

        xlsx = client.get(f"/api/runs/{run_name}/xlsx?parts=metadata,model,result")
        assert xlsx.status_code == 200, xlsx.text
        assert xlsx.content.startswith(b"PK"), "Exported workbook must be a valid .xlsx (zip) file"
        assert len(xlsx.content) > 1_000

        del_job = client.delete(f"/api/queue/{job_id}")
        assert del_job.status_code == 200, del_job.text
        assert del_job.json()["deleted"] is True

        # ── 4. Flow end-to-end (experimental gating + branched Flow + I/O) ─────
        # Experimental gating lives in the MCP layer (backed by GET /api/session/app-state);
        # direct /api/flow* REST endpoints do not check showExperimental.
        mcp_client = RagnarokClient(
            McpConfig(api_base="http://testserver", session_id=_SESSION_ID, timeout=30.0),
            transport=httpx.ASGITransport(app=main.app),
        )
        monkeypatch.setattr(mcp_server, "_client", mcp_client)

        _write_settings(client, _SESSION_ID, {"showExperimental": False, "currencyCode": "USD"})
        assert _run_coro(mcp_exp.is_experimental_enabled(mcp_client)) is False
        for tool_name, tool_args in (
            ("get_flow", {}),
            ("plan_flow", {}),
            ("run_flow", {"dry_run": True, "confirm": True}),
            ("export_flow", {}),
        ):
            refused = _run_coro(mcp_server.mcp._tool_manager.call_tool(tool_name, tool_args))
            assert refused["status"] == "disabled", f"{tool_name} should be refused when showExperimental=false"
            assert refused["experimental"] is True
            assert "Settings" in refused["howToEnable"]

        _write_settings(client, _SESSION_ID, {"showExperimental": True, "currencyCode": "USD"})
        assert _run_coro(mcp_exp.is_experimental_enabled(mcp_client)) is True
        allowed = _run_coro(mcp_server.mcp._tool_manager.call_tool("get_flow", {}))
        assert allowed["experimental"] is True
        assert "not yet user-confirmed" in allowed["experimentalWarning"]

        branched_flow = flow_schema.default_flow()
        branched_flow["name"] = "E2E Branched Flow"
        branched_flow["nodes"].extend([
            {
                "id": "n-high-carbon",
                "groupId": "grp-policy",
                "parentId": "n-base",
                "order": 1,
                "name": "High carbon",
                "kind": "policy",
                "params": {"carbonPrice": 100},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-solve-high",
                "groupId": "grp-solve",
                "parentId": "n-high-carbon",
                "order": 1,
                "name": "Solve high carbon",
                "kind": "solve",
                "params": {},
                "sideFeeds": [],
                "cache": {},
            },
        ])
        put_flow = client.put("/api/flow", json={"sessionId": _SESSION_ID, "flow": branched_flow})
        assert put_flow.status_code == 200, put_flow.text
        assert put_flow.json()["saved"] is True
        expected_steps = put_flow.json()["plan"]["totalSteps"]
        assert expected_steps == 5

        # Invalid cyclic Flow is rejected by validation.
        cyclic_flow = {
            "groups": [{"id": "g1", "name": "G1"}],
            "nodes": [
                {"id": "a", "groupId": "g1", "parentId": "b", "name": "A", "kind": "edit"},
                {"id": "b", "groupId": "g1", "parentId": "a", "name": "B", "kind": "edit"},
            ],
        }
        assert client.post("/api/flow/plan", json={"sessionId": _SESSION_ID, "flow": cyclic_flow}).status_code == 400

        # Valid saved Flow plan preview and dry-run.
        plan_resp = client.post("/api/flow/plan", json={"sessionId": _SESSION_ID})
        assert plan_resp.status_code == 200, plan_resp.text
        assert plan_resp.json()["totalSteps"] == expected_steps
        assert plan_resp.json()["staleCount"] == expected_steps

        dry_run = client.post("/api/flow/run", json={"sessionId": _SESSION_ID, "dryRun": True})
        assert dry_run.status_code == 200, dry_run.text
        assert dry_run.json()["dryRun"] is True
        assert dry_run.json()["submittedJobs"] == []

        # Export template and import into a second session.
        exported_flow = client.post("/api/flow/export", json={"sessionId": _SESSION_ID, "includeModel": False})
        assert exported_flow.status_code == 200, exported_flow.text
        pkg = exported_flow.json()
        assert pkg["format"] == "ragnarok-flow"
        assert pkg["mode"] == "template"
        assert all(node["cache"] == {} for node in pkg["flow"]["nodes"])

        seed_import = client.post(f"/api/examples/three_bus/load?session_id={_IMPORT_SESSION_ID}")
        assert seed_import.status_code == 200, seed_import.text
        imported_flow = client.post(
            "/api/flow/import",
            json={"sessionId": _IMPORT_SESSION_ID, "package": pkg, "loadModel": False},
        )
        assert imported_flow.status_code == 200, imported_flow.text
        assert imported_flow.json()["flow"]["name"] == branched_flow["name"]
        assert len(imported_flow.json()["flow"]["nodes"]) == len(branched_flow["nodes"])
        assert imported_flow.json()["plan"]["totalSteps"] == expected_steps

        # ── 5. Project file (.db) export -> clear -> re-import roundtrip ───────
        pre_model = client.get(f"/api/session/model/full?session_id={_SESSION_ID}&staticOnly=true").json()["model"]
        pre_state = client.get(f"/api/session/app-state?session_id={_SESSION_ID}").json()["state"]
        assert pre_model is not None and pre_state is not None

        db_export = client.get(f"/api/project-file?session_id={_SESSION_ID}")
        assert db_export.status_code == 200, db_export.text
        assert db_export.content.startswith(b"SQLite format 3")

        cleared = client.post(f"/api/session/clear?session_id={_SESSION_ID}")
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["cleared"] is True
        assert client.get(f"/api/session/meta?session_id={_SESSION_ID}").json() == {}

        reimport = client.post(
            f"/api/project-file?session_id={_SESSION_ID}",
            files={"file": ("e2e_roundtrip.db", db_export.content, "application/vnd.sqlite3")},
        )
        assert reimport.status_code == 200, reimport.text
        assert reimport.json()["loaded"] is True

        post_model = client.get(f"/api/session/model/full?session_id={_SESSION_ID}&staticOnly=true").json()["model"]
        post_state = client.get(f"/api/session/app-state?session_id={_SESSION_ID}").json()["state"]
        assert post_model == pre_model
        assert post_state == pre_state
        assert post_model["generators"][0]["marginal_cost"] == pytest.approx(edited_mc)
        assert _read_settings(client, _SESSION_ID)["showExperimental"] is True

        restored_flow = client.get(f"/api/flow?session_id={_SESSION_ID}")
        assert restored_flow.status_code == 200, restored_flow.text
        assert restored_flow.json()["saved"] is True
        assert restored_flow.json()["flow"]["name"] == branched_flow["name"]
        assert restored_flow.json()["plan"]["totalSteps"] == expected_steps


def test_security_bearer_token_enforcement(isolated_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Bearer token middleware protects API routes while keeping /api/health open."""
    token = "e2e-secret-bearer-token-99"
    monkeypatch.setenv("RAGNAROK_AUTH_TOKEN", token)
    client = TestClient(main.app)

    for path in ("/api/identity", "/api/session/meta", "/api/flow"):
        unauth = client.get(path)
        assert unauth.status_code == 401, f"{path} should return 401 without Bearer token"
        assert unauth.json() == {"detail": security.UNAUTHORIZED_DETAIL}
        assert unauth.headers.get("www-authenticate") == "Bearer"

        authed = client.get(path, headers={"Authorization": f"Bearer {token}"})
        assert authed.status_code == 200, f"{path} should return 200 with valid Bearer token"

    assert client.get("/api/health").status_code == 200
