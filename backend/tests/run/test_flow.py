"""Unit and API tests for Flow (schema, branch resolution, yearly loops, dual extraction, social-WACC evaluation, Import/Export)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.run.flow import engine, schema, store


def test_normalize_flow_rejects_cycles_and_broken_refs() -> None:
    good = schema.normalize_flow(schema.track_b_template_flow())
    assert len(good["groups"]) == 7
    assert len(good["nodes"]) == 12

    cyclic = {
        "groups": [{"id": "g1", "name": "G1"}],
        "nodes": [
            {"id": "a", "groupId": "g1", "parentId": "b", "name": "A", "kind": "edit"},
            {"id": "b", "groupId": "g1", "parentId": "a", "name": "B", "kind": "edit"},
        ],
    }
    with pytest.raises(schema.FlowValidationError, match="Cycle"):
        schema.normalize_flow(cyclic)

    bad_ref = {
        "groups": [{"id": "g1", "name": "G1"}],
        "nodes": [{"id": "a", "groupId": "nope", "parentId": None, "name": "A", "kind": "base"}],
    }
    with pytest.raises(schema.FlowValidationError, match="unknown groupId"):
        schema.normalize_flow(bad_ref)


def test_resolve_branch_applies_inheritance_side_feeds_and_model_edits() -> None:
    flow = schema.track_b_template_flow()
    resolved = engine.resolve_branch(
        flow,
        "n-solve-k3",
        iteration="2035",
        variables={"common_carbon_price": 246.231},
    )
    assert resolved["co2Cap"] is None  # disabled on n-common-carbon
    assert resolved["scenario"]["carbonPrice"] == pytest.approx(246.231)
    assert resolved["adjustments"][0]["column"] == "discount_rate"
    assert resolved["adjustments"][0]["value"] == pytest.approx(0.055)

    model = {
        "generators": [
            {"name": "pv_1", "carrier": "solar", "discount_rate": 0.08},
            {"name": "gas_1", "carrier": "gas", "discount_rate": 0.06},
        ],
        "global_constraints": [],
    }
    patched = engine.apply_adjustments_to_model(model, resolved["adjustments"], co2_cap=78_000_000)
    assert patched["generators"][0]["discount_rate"] == pytest.approx(0.055)
    assert patched["generators"][1]["discount_rate"] == pytest.approx(0.06)
    assert patched["global_constraints"][0]["name"] == "flow_co2_cap"
    assert patched["global_constraints"][0]["constant"] == pytest.approx(78_000_000)


def test_plan_unrolls_yearly_loop_and_respects_cache() -> None:
    flow = schema.track_b_template_flow()
    plan = engine.plan_flow(flow)
    # Loop nodes (6 nodes in grp-wacc/grp-solve/grp-feedback) × 3 years = 18 steps + 6 outside = 24 steps.
    assert plan["totalSteps"] == 24
    assert plan["cachedCount"] == 0
    assert plan["staleCount"] == 24

    # Mark 2027 solve of K0 cached with its exact inputHash -> only that step becomes cached.
    k0_2027 = next(s for s in plan["steps"] if s["nodeId"] == "n-solve-k0" and s["iteration"] == "2027")
    k0_node = next(n for n in flow["nodes"] if n["id"] == "n-solve-k0")
    k0_node["cache"]["2027"] = {"inputHash": k0_2027["inputHash"], "status": "done", "runName": "run_k0_2027"}

    plan2 = engine.plan_flow(flow)
    assert plan2["cachedCount"] == 1
    assert plan2["staleCount"] == 23


def test_social_wacc_reannuitisation_and_checks() -> None:
    flow = schema.track_b_template_flow()
    k0 = next(n for n in flow["nodes"] if n["id"] == "n-solve-k0")
    k3 = next(n for n in flow["nodes"] if n["id"] == "n-solve-k3")
    k0["cache"]["2035"] = {
        "status": "done",
        "runName": "r_k0",
        "summary": {
            "total_cost": 1000.0,
            "capital_cost": 400.0,
            "investor_wacc": 0.0652,
            "lifetime": 25.0,
            "co2_emissions": 78.0,
            "unserved_mwh": 0.0,
        },
    }
    k3["cache"]["2035"] = {
        "status": "done",
        "runName": "r_k3",
        "summary": {
            "total_cost": 980.0,
            "capital_cost": 420.0,
            "investor_wacc": 0.055,
            "lifetime": 25.0,
            "co2_emissions": 70.0,
            "unserved_mwh": 0.0,
        },
    }
    eval_node = next(n for n in flow["nodes"] if n["id"] == "n-eval")
    ev = engine.evaluate_collect(flow, eval_node, variables={"common_carbon_price": 200.0})
    assert ev["allChecksPassed"] is True
    assert len(ev["rows"]) == 2
    by_id = {r["nodeId"]: r for r in ev["rows"]}
    # K3 investor_wacc == socialWacc (0.055) -> socialCost equals totalCost.
    assert by_id["n-solve-k3"]["socialCost"] == pytest.approx(980.0)
    assert by_id["n-solve-k3"]["emissionValue"] == pytest.approx(14000.0)
    # K0 investor_wacc (6.52%) > socialWacc (5.5%) -> re-annuitised capital cost drops.
    assert by_id["n-solve-k0"]["socialCost"] < 1000.0


def test_flow_rest_api_roundtrip_and_import_export(monkeypatch: pytest.MonkeyPatch) -> None:
    # Isolate session state in memory for a fast, hermetic API test.
    mem_state: dict[str, dict[str, str]] = {}
    mem_models: dict[str, dict] = {}

    monkeypatch.setattr(store.model_store, "get_app_state", lambda sid: dict(mem_state.get(sid, {})))
    monkeypatch.setattr(
        store.model_store,
        "set_app_state",
        lambda sid, patch, replace=False: mem_state.__setitem__(
            sid, dict(patch) if replace else {**mem_state.get(sid, {}), **patch}
        ),
    )
    monkeypatch.setattr(store.model_store, "load_full_model", lambda sid: mem_models.get(sid))
    monkeypatch.setattr(store.model_store, "save_model", lambda sid, m, **kw: mem_models.__setitem__(sid, m))
    monkeypatch.setattr(engine.model_store, "load_full_model", lambda sid: mem_models.get(sid))

    client = TestClient(app)
    sid = "flow-test-session"

    r0 = client.get(f"/api/flow?session_id={sid}")
    assert r0.status_code == 200
    assert r0.json()["saved"] is False

    track_b = schema.track_b_template_flow()
    r1 = client.put("/api/flow", json={"sessionId": sid, "flow": track_b})
    assert r1.status_code == 200
    assert r1.json()["saved"] is True
    assert r1.json()["plan"]["totalSteps"] == 24

    # Dry-run executes cleanly without queueing real solves.
    r_run = client.post("/api/flow/run", json={"sessionId": sid, "dryRun": True})
    assert r_run.status_code == 200
    assert r_run.json()["dryRun"] is True
    assert r_run.json()["submittedJobs"] == []

    # Export template strips cache; import into another session restores the Flow cleanly.
    r_exp = client.post("/api/flow/export", json={"sessionId": sid, "includeModel": False})
    assert r_exp.status_code == 200
    pkg = r_exp.json()
    assert pkg["format"] == "ragnarok-flow"
    assert pkg["mode"] == "template"
    assert all(n["cache"] == {} for n in pkg["flow"]["nodes"])

    sid2 = "flow-import-session"
    r_imp = client.post("/api/flow/import", json={"sessionId": sid2, "package": pkg, "loadModel": False})
    assert r_imp.status_code == 200
    assert r_imp.json()["flow"]["name"] == track_b["name"]
    assert r_imp.json()["plan"]["totalSteps"] == 24
