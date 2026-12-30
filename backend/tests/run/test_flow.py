"""Unit and API tests for Flow (schema, branch resolution, yearly loops, dual extraction, social-WACC evaluation, Import/Export)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.run.flow import engine, schema, store


def _sample_loop_flow() -> dict:
    """Generic multi-stage Flow fixture with a 3-year loop, side-feed, and social-WACC evaluation."""
    return {
        "version": schema.FLOW_VERSION,
        "id": "flow-sample-loop",
        "name": "Sample Cap & Discount-Rate Loop",
        "description": "Generic test Flow for branch resolution, yearly loops, side-feeds, and evaluation.",
        "groups": [
            {"id": "grp-base", "name": "Base model", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {"id": "grp-policy", "name": "Emission policy", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {
                "id": "grp-loop",
                "name": "Yearly loop",
                "kind": "loop",
                "collapsed": False,
                "parentLoopId": None,
                "loop": {"mode": "years", "years": [2030, 2035, 2040], "metric": None, "tolerance": 0.01, "maxIterations": 5},
            },
            {"id": "grp-wacc", "name": "Discount rate", "kind": "group", "collapsed": False, "parentLoopId": "grp-loop", "loop": None},
            {"id": "grp-solve", "name": "Solve", "kind": "group", "collapsed": False, "parentLoopId": "grp-loop", "loop": None},
            {"id": "grp-feedback", "name": "Feedback / Carry", "kind": "group", "collapsed": False, "parentLoopId": "grp-loop", "loop": None},
            {"id": "grp-eval", "name": "Evaluation", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
        ],
        "nodes": [
            {"id": "n-base", "groupId": "grp-base", "parentId": None, "order": 0, "name": "Base workbook", "kind": "base", "params": {}, "sideFeeds": [], "cache": {}},
            {
                "id": "n-cap",
                "groupId": "grp-policy",
                "parentId": "n-base",
                "order": 0,
                "name": "CO₂ cap",
                "kind": "policy",
                "params": {"co2Cap": 1_000_000, "carbonPrice": 10},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-cap-solve",
                "groupId": "grp-policy",
                "parentId": "n-cap",
                "order": 1,
                "name": "Solve cap",
                "kind": "solve",
                "params": {},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-extract",
                "groupId": "grp-policy",
                "parentId": "n-cap-solve",
                "order": 2,
                "name": "Extract CO₂ dual",
                "kind": "extract",
                "params": {"source": "annual_budgets.dual", "targetVar": "common_carbon_price", "offset": 10, "multiplier": 1.0},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-common-price",
                "groupId": "grp-policy",
                "parentId": "n-base",
                "order": 3,
                "name": "Common carbon price",
                "kind": "policy",
                "params": {"disableCo2Cap": True},
                "sideFeeds": [{"fromNodeId": "n-extract", "varName": "common_carbon_price", "targetParam": "carbonPrice", "offset": 0, "multiplier": 1.0}],
                "cache": {},
            },
            {
                "id": "n-branch-a",
                "groupId": "grp-wacc",
                "parentId": "n-common-price",
                "order": 0,
                "name": "Branch A (8%)",
                "kind": "edit",
                "params": {"adjustments": [{"sheet": "generators", "column": "discount_rate", "carrier": "solar,wind", "op": "set", "value": 0.08}]},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-branch-b",
                "groupId": "grp-wacc",
                "parentId": "n-common-price",
                "order": 1,
                "name": "Branch B (5%)",
                "kind": "edit",
                "params": {"adjustments": [{"sheet": "generators", "column": "discount_rate", "carrier": "solar,wind", "op": "set", "value": 0.05}]},
                "sideFeeds": [],
                "cache": {},
            },
            {"id": "n-solve-a", "groupId": "grp-solve", "parentId": "n-branch-a", "order": 0, "name": "Solve A", "kind": "solve", "params": {}, "sideFeeds": [], "cache": {}},
            {"id": "n-solve-b", "groupId": "grp-solve", "parentId": "n-branch-b", "order": 1, "name": "Solve B", "kind": "solve", "params": {}, "sideFeeds": [], "cache": {}},
            {
                "id": "n-carry-a",
                "groupId": "grp-feedback",
                "parentId": "n-solve-a",
                "order": 0,
                "name": "Carry A (t → t+1)",
                "kind": "feedback",
                "params": {"rules": [{"from": "p_nom_opt", "to": "p_nom", "damping": 1.0, "offset": 0}]},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-carry-b",
                "groupId": "grp-feedback",
                "parentId": "n-solve-b",
                "order": 1,
                "name": "Carry B (t → t+1)",
                "kind": "feedback",
                "params": {"rules": [{"from": "p_nom_opt", "to": "p_nom", "damping": 1.0, "offset": 0}]},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-eval",
                "groupId": "grp-eval",
                "parentId": None,
                "order": 0,
                "name": "Social cost compare",
                "kind": "evaluate",
                "params": {
                    "sourceNodeIds": ["n-solve-a", "n-solve-b"],
                    "socialWacc": 0.05,
                    "checks": [{"kind": "optimal"}, {"kind": "zero_unserved"}],
                },
                "sideFeeds": [{"fromNodeId": "n-extract", "varName": "common_carbon_price", "targetParam": "carbonValuationPrice", "offset": 0, "multiplier": 1.0}],
                "cache": {},
            },
        ],
    }


def test_normalize_flow_rejects_cycles_and_broken_refs() -> None:
    good = schema.normalize_flow(_sample_loop_flow())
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
    flow = _sample_loop_flow()
    resolved = engine.resolve_branch(
        flow,
        "n-solve-b",
        iteration="2040",
        variables={"common_carbon_price": 120.0},
    )
    assert resolved["co2Cap"] is None  # disabled on n-common-price
    assert resolved["scenario"]["carbonPrice"] == pytest.approx(120.0)
    assert resolved["adjustments"][0]["column"] == "discount_rate"
    assert resolved["adjustments"][0]["value"] == pytest.approx(0.05)

    model = {
        "generators": [
            {"name": "pv_1", "carrier": "solar", "discount_rate": 0.08},
            {"name": "gas_1", "carrier": "gas", "discount_rate": 0.06},
            {"name": "wind_1", "carrier": "wind", "discount_rate": 0.08},
        ],
        "global_constraints": [],
    }
    patched = engine.apply_adjustments_to_model(model, resolved["adjustments"], co2_cap=1_000_000)
    assert patched["generators"][0]["discount_rate"] == pytest.approx(0.05)
    assert patched["generators"][1]["discount_rate"] == pytest.approx(0.06)
    assert patched["global_constraints"][0]["name"] == "flow_co2_cap"
    assert patched["global_constraints"][0]["constant"] == pytest.approx(1_000_000)


def test_plan_unrolls_yearly_loop_and_respects_cache() -> None:
    flow = _sample_loop_flow()
    plan = engine.plan_flow(flow)
    # Loop nodes (6 nodes in grp-wacc/grp-solve/grp-feedback) × 3 years = 18 steps + 6 outside = 24 steps.
    assert plan["totalSteps"] == 24
    assert plan["cachedCount"] == 0
    assert plan["staleCount"] == 24

    # Each year goes through all boxes of the loop before the next begins, so a year can start from what the one before hands over.
    in_loop = [s["iteration"] for s in plan["steps"] if s["loopId"]]
    assert in_loop == ["2030"] * 6 + ["2035"] * 6 + ["2040"] * 6

    # Mark the solve under the cap cached with its exact inputHash -> only that step becomes cached (the solves of the loop wait for its price).
    cap = next(s for s in plan["steps"] if s["nodeId"] == "n-cap-solve")
    next(n for n in flow["nodes"] if n["id"] == "n-cap-solve")["cache"]["default"] = {"inputHash": cap["inputHash"], "status": "done", "runName": "run_cap"}

    plan2 = engine.plan_flow(flow)
    assert plan2["cachedCount"] == 1
    assert plan2["staleCount"] == 23


def test_social_wacc_reannuitisation_and_checks() -> None:
    flow = _sample_loop_flow()
    a_node = next(n for n in flow["nodes"] if n["id"] == "n-solve-a")
    b_node = next(n for n in flow["nodes"] if n["id"] == "n-solve-b")
    a_node["cache"]["2040"] = {
        "status": "done",
        "runName": "r_a",
        "summary": {
            "total_cost": 1000.0,
            "capital_cost": 400.0,
            "investor_wacc": 0.08,
            "lifetime": 25.0,
            "co2_emissions": 80.0,
            "unserved_mwh": 0.0,
        },
    }
    b_node["cache"]["2040"] = {
        "status": "done",
        "runName": "r_b",
        "summary": {
            "total_cost": 980.0,
            "capital_cost": 420.0,
            "investor_wacc": 0.05,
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
    # Branch B investor_wacc == socialWacc (0.05) -> socialCost equals totalCost.
    assert by_id["n-solve-b"]["socialCost"] == pytest.approx(980.0)
    assert by_id["n-solve-b"]["emissionValue"] == pytest.approx(14000.0)
    # Branch A investor_wacc (8%) > socialWacc (5%) -> re-annuitised capital cost drops.
    assert by_id["n-solve-a"]["socialCost"] < 1000.0


def test_the_status_of_an_old_project_is_ignored_and_missing_inputs_stop_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    flow = _sample_loop_flow()
    next(g for g in flow["groups"] if g["id"] == "grp-loop")["loop"]["years"] = []
    normal = schema.normalize_flow(flow)  # an unfinished Flow can be kept
    missing = schema.missing_inputs(normal, {n["id"] for n in normal["nodes"]})
    assert any("enter the years of the loop" in m for m in missing), missing
    mem: dict[str, dict[str, str]] = {}
    model = {"buses": [{"name": "b"}], "RAGNAROK_Assumptions": [{"key": "k", "value": 1, "status": "verified"}]}
    monkeypatch.setattr(store.model_store, "get_app_state", lambda sid: dict(mem.get(sid, {})))
    monkeypatch.setattr(store.model_store, "set_app_state", lambda sid, patch, replace=False: mem.__setitem__(sid, {**mem.get(sid, {}), **patch}))
    monkeypatch.setattr(store.model_store, "load_full_model", lambda sid: model)
    monkeypatch.setattr(engine.model_store, "load_full_model", lambda sid: model)
    client = TestClient(app)
    assert client.put("/api/flow", json={"sessionId": "f", "flow": flow}).status_code == 200
    assert "verified" not in client.get("/api/flow?session_id=f").text
    r = client.post("/api/flow/run", json={"sessionId": "f", "dryRun": True})
    assert r.status_code == 400 and "Loop years" in r.json()["detail"], r.text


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

    sample = _sample_loop_flow()
    r1 = client.put("/api/flow", json={"sessionId": sid, "flow": sample})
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
    assert r_imp.json()["flow"]["name"] == sample["name"]
    assert r_imp.json()["plan"]["totalSteps"] == 24
