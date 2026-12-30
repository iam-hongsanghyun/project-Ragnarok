"""Flow execution planner, branch resolver, loop runner, extractor, and social-cost evaluator."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import math
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from .schema import (
    ASSUMPTION_REF_PATTERN,
    ASSUMPTIONS_SHEET,
    FlowValidationError,
    extract_assumption_key,
    load_assumptions_map,
    missing_inputs,
    summarize_node_delta,
)

model_store = use("session.model_store")
run_store = use("history.run_store")
run_queue = use("queue.queue")
queue_submit = use("queue.submit")
RunPayload = use("session.RunPayload")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _hash_payload(payload: Any) -> str:
    blob = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _group_map(flow: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {g["id"]: g for g in flow["groups"]}


def _node_map(flow: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["id"]: n for n in flow["nodes"]}


def _loop_of_node(flow: dict[str, Any], node: dict[str, Any]) -> dict[str, Any] | None:
    groups = _group_map(flow)
    g = groups.get(node["groupId"])
    if not g:
        return None
    if g["kind"] == "loop":
        return g
    if g.get("parentLoopId"):
        return groups.get(g["parentLoopId"])
    return None


def _iterations_of_loop(loop_group: dict[str, Any] | None) -> list[str]:
    if not loop_group or not isinstance(loop_group.get("loop"), dict):
        return ["default"]
    cfg = loop_group["loop"]
    if cfg.get("mode") == "years":
        return [str(y) for y in cfg["years"]]
    return [f"iter-{i + 1}" for i in range(cfg["maxIterations"])]


def _ancestors(flow: dict[str, Any], node_id: str) -> list[dict[str, Any]]:
    """Return path ``[root, ..., node]`` following ``parentId``."""
    by_id = _node_map(flow)
    chain: list[dict[str, Any]] = []
    cur: str | None = node_id
    while cur is not None:
        node = by_id[cur]
        chain.append(node)
        cur = node.get("parentId")
    chain.reverse()
    return chain


def _topological_nodes(flow: dict[str, Any]) -> list[dict[str, Any]]:
    """Order nodes respecting group order, ``parentId``, ``sideFeeds``, and ``evaluate.sourceNodeIds``."""
    group_pos = {g["id"]: i for i, g in enumerate(flow["groups"])}
    by_id = _node_map(flow)
    deps: dict[str, set[str]] = {nid: set() for nid in by_id}
    for n in flow["nodes"]:
        nid = n["id"]
        if n.get("parentId"):
            deps[nid].add(n["parentId"])
        for sf in n.get("sideFeeds") or []:
            deps[nid].add(sf["fromNodeId"])
        if n["kind"] == "evaluate":
            for sid in (n.get("params") or {}).get("sourceNodeIds") or []:
                if sid in by_id and sid != nid:
                    deps[nid].add(sid)

    ordered: list[dict[str, Any]] = []
    remaining = set(by_id)
    while remaining:
        ready = [nid for nid in remaining if not (deps[nid] & remaining)]
        if not ready:
            # Break unexpected cross-link cycle deterministically by group/node order.
            ready = [min(remaining, key=lambda i: (group_pos.get(by_id[i]["groupId"], 999), by_id[i]["order"], i))]
        ready.sort(key=lambda i: (group_pos.get(by_id[i]["groupId"], 999), by_id[i]["order"], i))
        for nid in ready:
            ordered.append(by_id[nid])
            remaining.remove(nid)
    return ordered


def _resolve_params_with_side_feeds(
    node: dict[str, Any],
    variables: dict[str, Any],
) -> dict[str, Any]:
    """Return a node's effective params after applying any available side-feed bindings."""
    params = copy.deepcopy(node.get("params") or {})
    for sf in node.get("sideFeeds") or []:
        var_name = sf["varName"]
        if var_name not in variables or variables[var_name] is None:
            continue
        val = variables[var_name]
        mult = float(sf.get("multiplier", 1.0))
        off = float(sf.get("offset", 0.0))
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            params[sf["targetParam"]] = val * mult + off
        elif isinstance(val, list) and sf["targetParam"] == "carbonPriceSchedule":
            params[sf["targetParam"]] = [
                {**row, "price": float(row["price"]) * mult + off} if isinstance(row, dict) and "price" in row else row
                for row in val
            ]
        else:
            params[sf["targetParam"]] = val
    return params


def load_session_assumption_rows(session_id: str) -> list[dict[str, Any]]:
    """Read the ``RAGNAROK_Assumptions`` rows for ``session_id`` (``[]`` when absent). The ``status`` column of an old project is left out."""
    try:
        page = model_store.get_sheet_page(session_id, ASSUMPTIONS_SHEET, offset=0, limit=100_000)
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(page, dict):
        return []
    rows = page.get("rows")
    return [{k: v for k, v in r.items() if k != "status"} for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def load_session_assumptions(session_id: str) -> dict[str, dict[str, Any]]:
    """Return ``{key: normalized_row}`` from ``RAGNAROK_Assumptions`` in ``session_id``."""
    return load_assumptions_map(load_session_assumption_rows(session_id))


def _record_assumption_value(
    key: str,
    assumptions: dict[str, dict[str, Any]],
    used: dict[str, Any],
) -> tuple[bool, Any]:
    """Look up ``key`` in ``assumptions`` and record it in ``used`` for cache hashing."""
    if key in assumptions:
        val = assumptions[key]["value"]
        used[key] = val
        return True, val
    used[key] = {"__missing__": True}
    return False, None


def _resolve_assumption_value(
    raw: Any,
    assumptions: dict[str, dict[str, Any]],
    used: dict[str, Any],
    *,
    is_root_params: bool = False,
) -> Any:
    """Recursively substitute ``${assumption:k}``, ``@assumption:k``, and ``assumptionKey`` refs."""
    if isinstance(raw, str):
        exact = extract_assumption_key(raw)
        if exact is not None:
            found, val = _record_assumption_value(exact, assumptions, used)
            return val if found else raw

        def _repl(match: Any) -> str:
            key = match.group(1) or match.group(2)
            found, val = _record_assumption_value(key, assumptions, used)
            return str(val) if found else match.group(0)

        return ASSUMPTION_REF_PATTERN.sub(_repl, raw)

    if isinstance(raw, list):
        return [_resolve_assumption_value(item, assumptions, used) for item in raw]

    if isinstance(raw, dict):
        out: dict[str, Any] = {}
        for k, v in raw.items():
            if k in ("assumptionKey", "assumptionBindings", "assumptionTarget"):
                out[k] = copy.deepcopy(v)
            else:
                out[k] = _resolve_assumption_value(v, assumptions, used)
        if not is_root_params:
            akey = str(raw.get("assumptionKey") or "").strip()
            if akey:
                found, val = _record_assumption_value(akey, assumptions, used)
                if found:
                    out["value"] = val
        return out

    return raw


def _resolve_params_with_bindings(
    node: dict[str, Any],
    variables: dict[str, Any],
    assumptions: dict[str, dict[str, Any]],
    used_assumptions: dict[str, Any],
) -> dict[str, Any]:
    """Return effective params after applying side-feeds and ``RAGNAROK_Assumptions`` bindings."""
    params = _resolve_params_with_side_feeds(node, variables)
    kind = node.get("kind")

    # Apply nested refs (${assumption:...}, @assumption:..., adjustment.assumptionKey).
    if kind in ("edit", "policy", "solve", "evaluate"):
        params = _resolve_assumption_value(params, assumptions, used_assumptions, is_root_params=True)

        # Explicit map: {targetParam: assumptionKey}
        bindings = params.get("assumptionBindings")
        if isinstance(bindings, dict):
            for target_param, raw_key in bindings.items():
                akey = str(raw_key or "").strip()
                if not akey:
                    continue
                found, val = _record_assumption_value(akey, assumptions, used_assumptions)
                if found:
                    params[str(target_param)] = val

        # Optional top-level assumptionKey convenience field.
        top_key = str(params.get("assumptionKey") or "").strip()
        if top_key:
            default_target = (
                "carbonPrice" if kind == "policy"
                else "socialWacc" if kind == "evaluate"
                else None
            )
            target = str(params.get("assumptionTarget") or default_target or "").strip()
            found, val = _record_assumption_value(top_key, assumptions, used_assumptions)
            if found and target:
                params[target] = val

    return params


def resolve_branch(
    flow: dict[str, Any],
    node_id: str,
    *,
    iteration: str = "default",
    variables: dict[str, Any] | None = None,
    carried_state: dict[str, Any] | None = None,
    assumptions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve effective adjustments, scenario settings, run options, assumptions, and input hash."""
    vars_map = variables or {}
    carry = carried_state or {}
    amap = assumptions or {}
    path = _ancestors(flow, node_id)

    adjustments: list[dict[str, Any]] = list(carry.get("adjustments") or [])
    scenario: dict[str, Any] = {}
    options: dict[str, Any] = {}
    co2_cap: float | None = None
    custom_dsl_parts: list[str] = []
    used_assumptions: dict[str, Any] = {}

    if carry.get("carbonPrice") is not None:
        scenario["carbonPrice"] = carry["carbonPrice"]

    for step in path:
        params = _resolve_params_with_bindings(step, vars_map, amap, used_assumptions)
        kind = step["kind"]
        if kind == "base":
            if params.get("snapshotStart") is not None:
                options["snapshotStart"] = params["snapshotStart"]
            if params.get("snapshotEnd") is not None:
                options["snapshotEnd"] = params["snapshotEnd"]
            if params.get("snapshotWeight") is not None:
                options["snapshotWeight"] = params["snapshotWeight"]
        elif kind == "edit":
            adjustments.extend(params.get("adjustments") or [])
        elif kind == "policy":
            if params.get("disableCo2Cap"):
                co2_cap = None
            if params.get("co2Cap") is not None:
                try:
                    co2_cap = float(params["co2Cap"])
                except (TypeError, ValueError):
                    co2_cap = None
            if params.get("carbonPrice") is not None:
                with contextlib.suppress(TypeError, ValueError):
                    scenario["carbonPrice"] = float(params["carbonPrice"])
            if params.get("carbonPriceSchedule"):
                scenario["carbonPriceSchedule"] = params["carbonPriceSchedule"]
            if params.get("discountRate") is not None:
                with contextlib.suppress(TypeError, ValueError):
                    scenario["discountRate"] = float(params["discountRate"])
            if params.get("customDsl"):
                custom_dsl_parts.append(str(params["customDsl"]).strip())
            if isinstance(params.get("options"), dict):
                options.update(params["options"])
        elif kind == "solve":
            if isinstance(params.get("options"), dict):
                options.update(params["options"])
            if params.get("dryRun") is not None:
                options["dryRun"] = bool(params["dryRun"])
        elif kind == "evaluate":
            # Include assumption-bound evaluation params in inputHash via used_assumptions.
            pass

    if custom_dsl_parts:
        options["customDsl"] = "\n".join(p for p in custom_dsl_parts if p)

    effective: dict[str, Any] = {
        "nodeId": node_id,
        "iteration": iteration,
        "path": [s["name"] for s in path],
        "adjustments": adjustments,
        "co2Cap": co2_cap,
        "scenario": scenario,
        "options": options,
        "carriedState": carry,
    }
    if used_assumptions:
        effective["assumptions"] = used_assumptions
    effective["inputHash"] = _hash_payload(effective)
    return effective


def apply_adjustments_to_model(
    model: dict[str, list[dict[str, Any]]],
    adjustments: list[dict[str, Any]],
    co2_cap: float | None,
) -> dict[str, list[dict[str, Any]]]:
    """Return a deep-copied model with Flow edits and CO₂ cap applied."""
    out = copy.deepcopy(model)
    for adj in adjustments:
        sheet = str(adj.get("sheet") or "").strip()
        col = str(adj.get("column") or "").strip()
        op = str(adj.get("op") or "set").strip().lower()
        val = adj.get("value")
        if not sheet or not col or sheet not in out or not isinstance(out[sheet], list):
            continue
        carriers_raw = str(adj.get("carrier") or "").strip()
        carriers = {c.strip().lower() for c in carriers_raw.split(",") if c.strip()} if carriers_raw else None
        for row in out[sheet]:
            if not isinstance(row, dict):
                continue
            if carriers is not None:
                row_carrier = str(row.get("carrier") or "").strip().lower()
                if row_carrier not in carriers:
                    continue
            if op == "set":
                row[col] = val
            elif op == "multiply":
                cur = row.get(col)
                if isinstance(cur, (int, float)) and isinstance(val, (int, float)):
                    row[col] = cur * val
            elif op == "add":
                cur = row.get(col)
                if isinstance(cur, (int, float)) and isinstance(val, (int, float)):
                    row[col] = cur + val

    if co2_cap is not None:
        gcs = list(out.get("global_constraints") or [])
        gcs = [r for r in gcs if str(r.get("name") or "") != "flow_co2_cap"]
        gcs.append({
            "name": "flow_co2_cap",
            "type": "primary_energy",
            "carrier_attribute": "co2_emissions",
            "sense": "<=",
            "constant": float(co2_cap),
        })
        out["global_constraints"] = gcs
    return out


def annuity_factor(rate: float, lifetime: float) -> float:
    """Capital recovery factor ``r / (1 - (1 + r)^(-n))`` (``1 / n`` when ``r == 0``); ``r`` for a lifetime without end."""
    if lifetime <= 0:
        return 0.0
    if abs(rate) < 1e-12:
        return 1.0 / lifetime
    return rate / (1.0 - math.pow(1.0 + rate, -lifetime))


def extract_from_run(run_name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Extract a scalar or yearly schedule from a stored run for side-feed wiring."""
    source = str(params.get("source") or "")
    offset = float(params.get("offset") or 0.0)
    mult = float(params.get("multiplier") if params.get("multiplier") is not None else 1.0)
    budget_filter = str(params.get("budgetName") or "").strip()

    try:
        stored = run_store.load_run(run_name) or {}
    except Exception:  # noqa: BLE001
        stored = {}
    result = stored.get("result") if isinstance(stored.get("result"), dict) else stored

    raw: Any = None
    if source == "annual_budgets.dual":
        budgets = result.get("annualBudgets") or result.get("annual_budgets") or []
        if isinstance(budgets, dict):
            budgets = budgets.get("rows") or []
        matched = [
            b for b in budgets
            if isinstance(b, dict) and b.get("dual") is not None
            and (not budget_filter or str(b.get("name") or "") == budget_filter)
        ]
        if matched:
            raw = abs(float(matched[0]["dual"]))
    elif source == "total_cost":
        raw = _read_summary_metric(result, ("total_cost", "totalCost", "system_cost", "objective"))
    elif source == "co2_emissions":
        raw = _read_summary_metric(result, ("co2_emissions", "total_emissions", "emissions_tonnes"))
    elif source == "kpi":
        raw = _read_summary_metric(result, (str(params.get("metric") or ""),))

    value = raw * mult + offset if isinstance(raw, (int, float)) else None
    return {
        "source": source,
        "runName": run_name,
        "raw": raw,
        "value": value,
        "targetVar": str(params.get("targetVar") or ""),
    }


def _read_summary_metric(result: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    if not isinstance(result, dict):
        return None
    for key in keys:
        if isinstance(result.get(key), (int, float)):
            return float(result[key])
    kpis = result.get("kpis")
    if isinstance(kpis, dict):
        for key in keys:
            if isinstance(kpis.get(key), (int, float)):
                return float(kpis[key])
    summary = result.get("summary")
    if isinstance(summary, list):
        low_keys = {k.lower() for k in keys}
        for row in summary:
            if isinstance(row, dict):
                name = str(row.get("metric") or row.get("name") or "").lower().replace(" ", "_")
                if name in low_keys and isinstance(row.get("value"), (int, float)):
                    return float(row["value"])
    return None


def apply_feedback_rules(
    prev_summary: dict[str, Any],
    rules: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build carried state for iteration ``t + 1`` from iteration ``t``'s solved summary."""
    carry: dict[str, Any] = {"adjustments": []}
    for rule in rules or []:
        src = str(rule.get("from") or "").strip()
        dst = str(rule.get("to") or "").strip()
        damping = float(rule.get("damping") if rule.get("damping") is not None else 1.0)
        offset = float(rule.get("offset") or 0.0)
        val = prev_summary.get(src)
        if not isinstance(val, (int, float)):
            continue
        next_val = val * damping + offset
        if dst == "carbonPrice":
            carry["carbonPrice"] = next_val
        elif dst:
            carry[dst] = next_val
    return carry


def evaluate_collect(
    flow: dict[str, Any],
    eval_node: dict[str, Any],
    variables: dict[str, Any],
    assumptions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aggregate solved branches, re-annuitise at social WACC when set, and run checks."""
    used_assumptions: dict[str, Any] = {}
    params = _resolve_params_with_bindings(eval_node, variables, assumptions or {}, used_assumptions)
    by_id = _node_map(flow)
    source_ids: list[str] = list(params.get("sourceNodeIds") or [])
    if not source_ids:
        source_ids = [n["id"] for n in flow["nodes"] if n["kind"] == "solve"]

    social_wacc = params.get("socialWacc")
    carbon_val = params.get("carbonValuationPrice")
    checks_cfg = params.get("checks") or []

    rows: list[dict[str, Any]] = []
    for sid in source_ids:
        node = by_id.get(sid)
        if not node:
            continue
        cache = node.get("cache") or {}
        for iter_key, entry in sorted(cache.items()):
            summary = entry.get("summary") or {}
            total_cost = summary.get("total_cost")
            capex = summary.get("capital_cost")
            inv_wacc = summary.get("investor_wacc")
            lifetime = summary.get("lifetime")
            years = math.inf if lifetime is None else float(lifetime)  # not stated = no end of life
            emissions = summary.get("co2_emissions")

            social_cost = total_cost
            if (
                isinstance(social_wacc, (int, float))
                and isinstance(capex, (int, float))
                and isinstance(inv_wacc, (int, float))
                and isinstance(total_cost, (int, float))
            ):
                inv_crf = annuity_factor(float(inv_wacc), years)
                soc_crf = annuity_factor(float(social_wacc), years)
                if inv_crf > 0:
                    re_capex = capex * (soc_crf / inv_crf)
                    social_cost = total_cost - capex + re_capex

            emission_value = (
                float(carbon_val) * float(emissions)
                if isinstance(carbon_val, (int, float)) and isinstance(emissions, (int, float))
                else None
            )
            social_with_emissions = (
                social_cost + emission_value
                if isinstance(social_cost, (int, float)) and isinstance(emission_value, (int, float))
                else social_cost
            )

            check_results: list[dict[str, Any]] = []
            for chk in checks_cfg:
                ckind = chk.get("kind")
                if ckind == "optimal":
                    ok = entry.get("status") in ("done", "cached")
                elif ckind == "zero_unserved":
                    ok = float(summary.get("unserved_mwh") or 0.0) <= 1e-6
                elif ckind == "max_emissions":
                    lim = chk.get("limit")
                    ok = lim is None or (emissions is not None and float(emissions) <= float(lim))
                else:
                    ok = True
                check_results.append({"kind": ckind, "passed": ok})

            rows.append({
                "nodeId": sid,
                "name": node["name"],
                "iteration": iter_key,
                "runName": entry.get("runName"),
                "status": entry.get("status"),
                "totalCost": total_cost,
                "socialCost": social_cost,
                "co2Emissions": emissions,
                "emissionValue": emission_value,
                "socialCostWithEmissions": social_with_emissions,
                "checks": check_results,
            })

    return {
        "nodeId": eval_node["id"],
        "name": eval_node["name"],
        "socialWacc": social_wacc,
        "carbonValuationPrice": carbon_val,
        "rows": rows,
        "allChecksPassed": all(c["passed"] for r in rows for c in r["checks"]) if rows else True,
    }


def _boxes_of(flow: dict[str, Any], target_node_ids: list[str] | None) -> set[str]:
    """The requested boxes with all their ancestors and side-feed dependencies; no target = every box."""
    by_id = _node_map(flow)
    if not target_node_ids:
        return set(by_id)
    needed: set[str] = set()
    stack = list(target_node_ids)
    while stack:
        nid = stack.pop()
        if nid in needed or nid not in by_id:
            continue
        needed.add(nid)
        node = by_id[nid]
        if node.get("parentId"):
            stack.append(node["parentId"])
        stack.extend(sf["fromNodeId"] for sf in node.get("sideFeeds") or [])
        if node["kind"] == "evaluate":
            stack.extend((node.get("params") or {}).get("sourceNodeIds") or [])
    return needed


def plan_flow(
    flow: dict[str, Any],
    *,
    target_node_ids: list[str] | None = None,
    force: bool = False,
    assumptions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute topological execution plan, representative deltas, and cached vs. stale status."""
    amap = assumptions or {}
    needed = _boxes_of(flow, target_node_ids)
    ordered = [n for n in _topological_nodes(flow) if n["id"] in needed]

    variables: dict[str, Any] = {}
    steps: list[dict[str, Any]] = []
    for node in ordered:
        loop_group = _loop_of_node(flow, node)
        iterations = _iterations_of_loop(loop_group)
        for it in iterations:
            resolved = resolve_branch(flow, node["id"], iteration=it, variables=variables, assumptions=amap)
            cached_entry = (node.get("cache") or {}).get(it)
            is_cached = (
                not force
                and isinstance(cached_entry, dict)
                and cached_entry.get("inputHash") == resolved["inputHash"]
                and cached_entry.get("status") in ("done", "cached")
            )
            if node["kind"] == "extract" and isinstance(cached_entry, dict) and cached_entry.get("extracted") is not None:
                variables[str((node.get("params") or {}).get("targetVar") or "")] = cached_entry["extracted"]
            step_entry: dict[str, Any] = {
                "nodeId": node["id"],
                "name": node["name"],
                "groupId": node["groupId"],
                "kind": node["kind"],
                "iteration": it,
                "loopId": loop_group["id"] if loop_group else None,
                "path": resolved["path"],
                "deltas": summarize_node_delta(node, amap),
                "inputHash": resolved["inputHash"],
                "status": "cached" if is_cached else "stale",
                "runName": cached_entry.get("runName") if isinstance(cached_entry, dict) else None,
            }
            if resolved.get("assumptions"):
                step_entry["resolvedAssumptions"] = resolved["assumptions"]
            steps.append(step_entry)

    return {
        "flowId": flow["id"],
        "flowName": flow["name"],
        "totalSteps": len(steps),
        "cachedCount": sum(1 for s in steps if s["status"] == "cached"),
        "staleCount": sum(1 for s in steps if s["status"] == "stale"),
        "variables": variables,
        "steps": steps,
    }


def _solve_payload(session_id: str, base_model: dict[str, Any], resolved: dict[str, Any], label: str) -> RunPayload:
    """The run that a solve box submits. What the boxes do not state is the project's own setting, as in every other run;
    whether it is a dry run is said by the Flow alone."""
    scenario, options = use("scenarios.run_settings").complete(
        model_store.get_app_state(session_id), resolved["scenario"], {"dryRun": False, **resolved["options"], "runLabel": label})
    return queue_submit.resolve_payload_model(RunPayload(
        sessionId=session_id,
        model=apply_adjustments_to_model(base_model, resolved["adjustments"], resolved["co2Cap"]),
        scenario=scenario,
        options=options,
    ))


def _refusal(payload: RunPayload) -> str | None:
    """Why the queue would not take the run of a solve box: the checks of every submitted run."""
    try:
        queue_submit._refuse_invalid_model(payload)
    except HTTPException as exc:
        return str(exc.detail)
    return None


def execute_flow(
    session_id: str,
    flow: dict[str, Any],
    *,
    target_node_ids: list[str] | None = None,
    force: bool = False,
    dry_run: bool = False,
    assumptions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute stale Flow steps (queueing PyPSA solves for ``solve`` nodes, extracting, carrying, evaluating).

    Raises:
        FlowValidationError: a box needs a value that is not entered; the message names the box and the field.
    """
    amap = load_session_assumptions(session_id) if assumptions is None else assumptions
    plan = plan_flow(flow, target_node_ids=target_node_ids, force=force, assumptions=amap)
    problems = missing_inputs(flow, _boxes_of(flow, target_node_ids))
    unknown = sorted({k for s in plan["steps"] for k, v in (s.get("resolvedAssumptions") or {}).items() if v == {"__missing__": True}})
    if unknown:
        problems.append(f"The assumption(s) {', '.join(unknown)} are used, but not in the table: add them in Flow > Assumptions.")
    if problems:
        raise FlowValidationError(" ".join(problems))
    base_model = model_store.load_full_model(session_id) or {}
    by_id = _node_map(flow)
    variables: dict[str, Any] = dict(plan["variables"])
    carried_by_branch: dict[str, dict[str, Any]] = {}
    submitted_jobs: list[dict[str, Any]] = []
    evaluations: list[dict[str, Any]] = []

    for step in plan["steps"]:
        node = by_id[step["nodeId"]]
        it = step["iteration"]
        if step["status"] == "cached" and not force:
            continue

        branch_key = node.get("parentId") or node["id"]
        carry = carried_by_branch.get(branch_key, {})
        resolved = resolve_branch(
            flow, node["id"], iteration=it, variables=variables, carried_state=carry, assumptions=amap
        )
        now = _now_iso()
        resolved_assumptions = resolved.get("assumptions")

        if node["kind"] == "solve":
            label = f"{flow['name']} / {node['name']}" + (f" [{it}]" if it != "default" else "")
            payload = _solve_payload(session_id, base_model, resolved, label) if base_model else None
            refused = _refusal(payload) if payload else None
            if dry_run or not base_model:
                summary_obj: dict[str, Any] = {"dryRun": True, "path": resolved["path"]}
                if resolved_assumptions:
                    summary_obj["resolvedAssumptions"] = resolved_assumptions
                if refused:
                    summary_obj["refused"] = refused
                if resolved["scenario"]:
                    summary_obj["scenario"] = resolved["scenario"]
                if resolved["adjustments"]:
                    summary_obj["adjustments"] = resolved["adjustments"]
                node["cache"][it] = {
                    "inputHash": resolved["inputHash"],
                    "status": "done" if dry_run else "error",
                    "summary": summary_obj,
                    "updatedAt": now,
                    **({} if dry_run else {"error": f"No model loaded in session {session_id!r}."}),
                }
            elif refused:
                node["cache"][it] = {"inputHash": resolved["inputHash"], "status": "error", "error": refused, "updatedAt": now}
            else:
                item, pos = run_queue.enqueue_payload(payload)
                submitted_jobs.append({"nodeId": node["id"], "iteration": it, "jobId": item.id, "position": pos, "label": label})
                node["cache"][it] = {
                    "inputHash": resolved["inputHash"],
                    "status": "queued",
                    "jobId": item.id,
                    "updatedAt": now,
                }
        elif node["kind"] == "extract":
            # Look up most recent upstream solve runName.
            anc = _ancestors(flow, node["id"])
            solve_node = next((a for a in reversed(anc[:-1]) if a["kind"] == "solve"), None)
            run_name = None
            if solve_node:
                c = (solve_node.get("cache") or {}).get(it) or (solve_node.get("cache") or {}).get("default")
                if isinstance(c, dict):
                    run_name = c.get("runName")
            extracted = extract_from_run(run_name, node.get("params") or {}) if run_name else {
                "source": node["params"]["source"],
                "value": None,
                "targetVar": node["params"]["targetVar"],
            }
            if extracted["value"] is not None:
                variables[extracted["targetVar"]] = extracted["value"]
            node["cache"][it] = {
                "inputHash": resolved["inputHash"],
                "status": "done" if extracted["value"] is not None or dry_run else "queued",
                "extracted": extracted["value"],
                "summary": extracted,
                "updatedAt": now,
            }
        elif node["kind"] == "feedback":
            anc = _ancestors(flow, node["id"])
            solve_node = next((a for a in reversed(anc[:-1]) if a["kind"] == "solve"), None)
            prev_summary = {}
            if solve_node:
                c = (solve_node.get("cache") or {}).get(it)
                if isinstance(c, dict) and isinstance(c.get("summary"), dict):
                    prev_summary = c["summary"]
            next_carry = apply_feedback_rules(prev_summary, (node.get("params") or {}).get("rules") or [])
            carried_by_branch[branch_key] = next_carry
            node["cache"][it] = {
                "inputHash": resolved["inputHash"],
                "status": "done",
                "summary": next_carry,
                "updatedAt": now,
            }
        elif node["kind"] == "evaluate":
            ev = evaluate_collect(flow, node, variables, assumptions=amap)
            if resolved_assumptions:
                ev["resolvedAssumptions"] = resolved_assumptions
            evaluations.append(ev)
            node["cache"][it] = {
                "inputHash": resolved["inputHash"],
                "status": "done",
                "summary": ev,
                "updatedAt": now,
            }
        else:
            other_summary: dict[str, Any] = {"deltas": summarize_node_delta(node, amap)}
            if resolved_assumptions:
                other_summary["resolvedAssumptions"] = resolved_assumptions
            node["cache"][it] = {
                "inputHash": resolved["inputHash"],
                "status": "done",
                "summary": other_summary,
                "updatedAt": now,
            }

    return {
        "flow": flow,
        "dryRun": dry_run,
        "submittedJobs": submitted_jobs,
        "variables": variables,
        "evaluations": evaluations,
        "plan": plan,
    }
