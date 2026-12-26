"""Schema, validation, representative-delta summaries, and starter templates for Flow."""
from __future__ import annotations

import copy
from typing import Any

FLOW_VERSION = 1
APP_STATE_KEY = "ragnarok:flow:definition"

VALID_GROUP_KINDS = frozenset({"group", "loop"})
VALID_NODE_KINDS = frozenset({"base", "edit", "policy", "solve", "extract", "feedback", "evaluate"})
VALID_LOOP_MODES = frozenset({"years", "convergence"})


class FlowValidationError(ValueError):
    """Raised when a Flow definition is malformed or has broken references."""


def default_flow() -> dict[str, Any]:
    """Minimal starter Flow: Base model → Policy → Solve."""
    return {
        "version": FLOW_VERSION,
        "id": "flow-default",
        "name": "New Flow",
        "description": "Compose Ragnarok steps into a layered scenario tree.",
        "groups": [
            {"id": "grp-base", "name": "Base model", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {"id": "grp-policy", "name": "Policy & settings", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {"id": "grp-solve", "name": "Solve", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
        ],
        "nodes": [
            {"id": "n-base", "groupId": "grp-base", "parentId": None, "order": 0, "name": "Working model", "kind": "base", "params": {}, "sideFeeds": [], "cache": {}},
            {"id": "n-ref", "groupId": "grp-policy", "parentId": "n-base", "order": 0, "name": "Baseline", "kind": "policy", "params": {"carbonPrice": 0}, "sideFeeds": [], "cache": {}},
            {"id": "n-solve-ref", "groupId": "grp-solve", "parentId": "n-ref", "order": 0, "name": "Solve baseline", "kind": "solve", "params": {}, "sideFeeds": [], "cache": {}},
        ],
    }


def track_b_template_flow() -> dict[str, Any]:
    """Worked example Flow mirroring a Track-B cap → common carbon price → WACC loop → social evaluation study."""
    return {
        "version": FLOW_VERSION,
        "id": "flow-track-b-template",
        "name": "Cap → Common Carbon → WACC Loop",
        "description": "Extract CO₂ cap marginal price from a reference run, branch investor WACC inside a yearly feedback loop, and compare social cost.",
        "groups": [
            {"id": "grp-base", "name": "Base model", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {"id": "grp-policy", "name": "Emission policy", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {
                "id": "grp-loop",
                "name": "Yearly feedback loop",
                "kind": "loop",
                "collapsed": False,
                "parentLoopId": None,
                "loop": {"mode": "years", "years": [2027, 2030, 2035], "metric": None, "tolerance": 0.01, "maxIterations": 5},
            },
            {"id": "grp-wacc", "name": "Contract & WACC", "kind": "group", "collapsed": False, "parentLoopId": "grp-loop", "loop": None},
            {"id": "grp-solve", "name": "Solve", "kind": "group", "collapsed": False, "parentLoopId": "grp-loop", "loop": None},
            {"id": "grp-feedback", "name": "Feedback / Carry", "kind": "group", "collapsed": False, "parentLoopId": "grp-loop", "loop": None},
            {"id": "grp-eval", "name": "Social cost & checks", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
        ],
        "nodes": [
            {"id": "n-base", "groupId": "grp-base", "parentId": None, "order": 0, "name": "Base workbook", "kind": "base", "params": {}, "sideFeeds": [], "cache": {}},
            {
                "id": "n-k0-cap",
                "groupId": "grp-policy",
                "parentId": "n-base",
                "order": 0,
                "name": "K0 (CO₂ cap)",
                "kind": "policy",
                "params": {"co2Cap": 78000000, "carbonPrice": 10},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-k0-cap-solve",
                "groupId": "grp-policy",
                "parentId": "n-k0-cap",
                "order": 1,
                "name": "Solve K0 cap",
                "kind": "solve",
                "params": {},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-extract-dual",
                "groupId": "grp-policy",
                "parentId": "n-k0-cap-solve",
                "order": 2,
                "name": "Extract CO₂ dual",
                "kind": "extract",
                "params": {"source": "annual_budgets.dual", "targetVar": "common_carbon_price", "offset": 10, "multiplier": 1.0},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-common-carbon",
                "groupId": "grp-policy",
                "parentId": "n-base",
                "order": 3,
                "name": "Common carbon price",
                "kind": "policy",
                "params": {"disableCo2Cap": True},
                "sideFeeds": [{"fromNodeId": "n-extract-dual", "varName": "common_carbon_price", "targetParam": "carbonPrice", "offset": 0, "multiplier": 1.0}],
                "cache": {},
            },
            {
                "id": "n-k0",
                "groupId": "grp-wacc",
                "parentId": "n-common-carbon",
                "order": 0,
                "name": "K0 (RPS 6.52%)",
                "kind": "edit",
                "params": {"adjustments": [{"sheet": "generators", "column": "discount_rate", "carrier": "solar,wind", "op": "set", "value": 0.0652}]},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-k3",
                "groupId": "grp-wacc",
                "parentId": "n-common-carbon",
                "order": 1,
                "name": "K3 (Long-term 5.50%)",
                "kind": "edit",
                "params": {"adjustments": [{"sheet": "generators", "column": "discount_rate", "carrier": "solar,wind", "op": "set", "value": 0.055}]},
                "sideFeeds": [],
                "cache": {},
            },
            {"id": "n-solve-k0", "groupId": "grp-solve", "parentId": "n-k0", "order": 0, "name": "Solve K0", "kind": "solve", "params": {}, "sideFeeds": [], "cache": {}},
            {"id": "n-solve-k3", "groupId": "grp-solve", "parentId": "n-k3", "order": 1, "name": "Solve K3", "kind": "solve", "params": {}, "sideFeeds": [], "cache": {}},
            {
                "id": "n-carry-k0",
                "groupId": "grp-feedback",
                "parentId": "n-solve-k0",
                "order": 0,
                "name": "Carry K0 (t → t+1)",
                "kind": "feedback",
                "params": {"rules": [{"from": "p_nom_opt", "to": "p_nom", "damping": 1.0, "offset": 0}]},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-carry-k3",
                "groupId": "grp-feedback",
                "parentId": "n-solve-k3",
                "order": 1,
                "name": "Carry K3 (t → t+1)",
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
                    "sourceNodeIds": ["n-solve-k0", "n-solve-k3"],
                    "socialWacc": 0.055,
                    "checks": [{"kind": "optimal"}, {"kind": "zero_unserved"}],
                },
                "sideFeeds": [{"fromNodeId": "n-extract-dual", "varName": "common_carbon_price", "targetParam": "carbonValuationPrice", "offset": 0, "multiplier": 1.0}],
                "cache": {},
            },
        ],
    }


def normalize_flow(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a Flow definition, returning a clean copy.

    Raises:
        FlowValidationError: If required fields are missing or references are invalid/cyclic.
    """
    if not isinstance(raw, dict):
        raise FlowValidationError("Flow must be a JSON object.")

    groups_raw = raw.get("groups")
    nodes_raw = raw.get("nodes")
    if not isinstance(groups_raw, list):
        raise FlowValidationError("Flow.groups must be a list.")
    if not isinstance(nodes_raw, list):
        raise FlowValidationError("Flow.nodes must be a list.")

    groups: list[dict[str, Any]] = []
    group_ids: set[str] = set()
    loop_ids: set[str] = set()
    for idx, g in enumerate(groups_raw):
        if not isinstance(g, dict):
            raise FlowValidationError(f"groups[{idx}] must be an object.")
        gid = str(g.get("id") or "").strip()
        if not gid:
            raise FlowValidationError(f"groups[{idx}] is missing a non-empty 'id'.")
        if gid in group_ids:
            raise FlowValidationError(f"Duplicate group id {gid!r}.")
        kind = str(g.get("kind") or "group")
        if kind not in VALID_GROUP_KINDS:
            raise FlowValidationError(f"Group {gid!r} has unknown kind {kind!r}.")
        loop_cfg = None
        if kind == "loop":
            loop_ids.add(gid)
            raw_loop = g.get("loop") if isinstance(g.get("loop"), dict) else {}
            mode = str(raw_loop.get("mode") or "years")
            if mode not in VALID_LOOP_MODES:
                raise FlowValidationError(f"Loop group {gid!r} has unknown mode {mode!r}.")
            years_raw = raw_loop.get("years") if isinstance(raw_loop.get("years"), list) else [2027, 2030, 2035]
            years = [int(y) for y in years_raw]
            if mode == "years" and not years:
                raise FlowValidationError(f"Loop group {gid!r} in 'years' mode needs at least one year.")
            max_iter = max(1, int(raw_loop.get("maxIterations") or 5))
            tol = float(raw_loop.get("tolerance") if raw_loop.get("tolerance") is not None else 0.01)
            loop_cfg = {
                "mode": mode,
                "years": years,
                "metric": raw_loop.get("metric"),
                "tolerance": tol,
                "maxIterations": max_iter,
            }
        group_ids.add(gid)
        groups.append({
            "id": gid,
            "name": str(g.get("name") or gid),
            "kind": kind,
            "collapsed": bool(g.get("collapsed", False)),
            "parentLoopId": str(g["parentLoopId"]).strip() if g.get("parentLoopId") else None,
            "loop": loop_cfg,
        })

    for g in groups:
        pid = g["parentLoopId"]
        if pid is not None:
            if pid not in loop_ids:
                raise FlowValidationError(f"Group {g['id']!r} references unknown parentLoopId {pid!r}.")
            if pid == g["id"]:
                raise FlowValidationError(f"Group {g['id']!r} cannot be its own parentLoopId.")

    nodes: list[dict[str, Any]] = []
    node_ids: set[str] = set()
    for idx, n in enumerate(nodes_raw):
        if not isinstance(n, dict):
            raise FlowValidationError(f"nodes[{idx}] must be an object.")
        nid = str(n.get("id") or "").strip()
        if not nid:
            raise FlowValidationError(f"nodes[{idx}] is missing a non-empty 'id'.")
        if nid in node_ids:
            raise FlowValidationError(f"Duplicate node id {nid!r}.")
        gid = str(n.get("groupId") or "").strip()
        if gid not in group_ids:
            raise FlowValidationError(f"Node {nid!r} references unknown groupId {gid!r}.")
        kind = str(n.get("kind") or "edit")
        if kind not in VALID_NODE_KINDS:
            raise FlowValidationError(f"Node {nid!r} has unknown kind {kind!r}.")
        side_feeds: list[dict[str, Any]] = []
        for sf in (n.get("sideFeeds") or []):
            if not isinstance(sf, dict):
                continue
            from_id = str(sf.get("fromNodeId") or "").strip()
            var_name = str(sf.get("varName") or "").strip()
            target_param = str(sf.get("targetParam") or "").strip()
            if from_id and var_name and target_param:
                side_feeds.append({
                    "fromNodeId": from_id,
                    "varName": var_name,
                    "targetParam": target_param,
                    "offset": float(sf.get("offset") or 0.0),
                    "multiplier": float(sf.get("multiplier") if sf.get("multiplier") is not None else 1.0),
                })
        raw_pos = n.get("pos")
        pos = (
            {"x": float(raw_pos["x"]), "y": float(raw_pos["y"])}
            if isinstance(raw_pos, dict) and isinstance(raw_pos.get("x"), (int, float)) and isinstance(raw_pos.get("y"), (int, float))
            else None
        )
        node_ids.add(nid)
        nodes.append({
            "id": nid,
            "groupId": gid,
            "parentId": str(n["parentId"]).strip() if n.get("parentId") else None,
            "order": int(n.get("order") or 0),
            "name": str(n.get("name") or nid),
            "kind": kind,
            "params": copy.deepcopy(n.get("params") if isinstance(n.get("params"), dict) else {}),
            "sideFeeds": side_feeds,
            **({"pos": pos} if pos is not None else {}),
            "cache": copy.deepcopy(n.get("cache") if isinstance(n.get("cache"), dict) else {}),
        })

    by_id = {n["id"]: n for n in nodes}
    for n in nodes:
        pid = n["parentId"]
        if pid is not None and pid not in by_id:
            raise FlowValidationError(f"Node {n['id']!r} references unknown parentId {pid!r}.")
        for sf in n["sideFeeds"]:
            if sf["fromNodeId"] not in by_id:
                raise FlowValidationError(f"Node {n['id']!r} sideFeed references unknown node {sf['fromNodeId']!r}.")
            if sf["fromNodeId"] == n["id"]:
                raise FlowValidationError(f"Node {n['id']!r} cannot sideFeed from itself.")

    # Detect cycles across parentId links.
    for n in nodes:
        seen: set[str] = set()
        cur: str | None = n["id"]
        while cur is not None:
            if cur in seen:
                raise FlowValidationError(f"Cycle detected in parent links involving node {cur!r}.")
            seen.add(cur)
            cur = by_id[cur]["parentId"]

    return {
        "version": FLOW_VERSION,
        "id": str(raw.get("id") or "flow-default"),
        "name": str(raw.get("name") or "Untitled Flow"),
        "description": str(raw.get("description") or ""),
        "groups": groups,
        "nodes": nodes,
    }


def summarize_node_delta(node: dict[str, Any]) -> list[str]:
    """Return short representative-value delta chips for a Flow box."""
    kind = node.get("kind", "")
    params = node.get("params") or {}
    chips: list[str] = []

    if kind == "base":
        if params.get("snapshotStart") is not None or params.get("snapshotEnd") is not None:
            chips.append(f"Snaps {params.get('snapshotStart', 0)}..{params.get('snapshotEnd', 'end')}")
        if params.get("snapshotWeight"):
            chips.append(f"Step {params['snapshotWeight']}h")
        if not chips:
            chips.append("Base model")
    elif kind == "edit":
        for adj in (params.get("adjustments") or [])[:3]:
            col = adj.get("column") or "field"
            op = adj.get("op") or "set"
            val = adj.get("value")
            carrier = f" ({adj['carrier']})" if adj.get("carrier") else ""
            sym = "=" if op == "set" else ("×" if op == "multiply" else "+")
            chips.append(f"{col}{carrier} {sym} {val}")
    elif kind == "policy":
        if params.get("disableCo2Cap"):
            chips.append("CO₂ cap: off")
        if params.get("co2Cap") is not None:
            chips.append(f"CO₂ cap: {params['co2Cap']:,.0f} t")
        if params.get("carbonPrice") is not None:
            chips.append(f"Carbon: {params['carbonPrice']}")
        if params.get("carbonPriceSchedule"):
            chips.append(f"Carbon schedule ({len(params['carbonPriceSchedule'])} yrs)")
        if params.get("discountRate") is not None:
            chips.append(f"Discount: {params['discountRate']}")
        if params.get("customDsl"):
            chips.append("Custom DSL")
    elif kind == "solve":
        chips.append("PyPSA optimise")
        if params.get("dryRun"):
            chips.append("Dry run")
    elif kind == "extract":
        src = params.get("source") or "annual_budgets.dual"
        var = params.get("targetVar") or "var"
        off = params.get("offset") or 0
        off_str = f" + {off}" if off else ""
        chips.append(f"{var} ← {src}{off_str}")
    elif kind == "feedback":
        for rule in (params.get("rules") or [])[:3]:
            damp = rule.get("damping")
            damp_str = f" (ψ={damp})" if damp is not None and damp != 1 else ""
            chips.append(f"{rule.get('from')} → {rule.get('to')}{damp_str}")
    elif kind == "evaluate":
        if params.get("socialWacc") is not None:
            chips.append(f"Social WACC: {params['socialWacc']}")
        if params.get("carbonValuationPrice") is not None:
            chips.append(f"CO₂ value: {params['carbonValuationPrice']}")
        checks = params.get("checks") or []
        if checks:
            chips.append(f"{len(checks)} check(s)")

    for sf in node.get("sideFeeds") or []:
        chips.append(f"⇠ {sf['targetParam']} ← {sf['varName']}")

    return chips or [kind]
