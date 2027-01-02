"""Schema, validation, representative-delta summaries, assumption helpers, and starter templates for Flow."""
from __future__ import annotations

import copy
import re
from typing import Any

FLOW_VERSION = 1
APP_STATE_KEY = "ragnarok:flow:definition"

#: Universal assumptions sheet stored inside ``project.db`` (section ``ragnarok``, table ``config_<i>``).
ASSUMPTIONS_SHEET = "RAGNAROK_Assumptions"
ASSUMPTION_COLUMNS: tuple[str, ...] = ("key", "value", "unit", "category", "source", "notes")

#: Matches ``${assumption:some_key}`` or ``@assumption:some_key`` inside strings.
ASSUMPTION_REF_PATTERN = re.compile(
    r"\$\{assumption:([A-Za-z0-9_.\-]+)\}|@assumption:([A-Za-z0-9_.\-]+)"
)

VALID_GROUP_KINDS = frozenset({"group", "loop"})
VALID_NODE_KINDS = frozenset({"base", "edit", "policy", "case", "solve", "extract", "feedback", "evaluate"})
VALID_LOOP_MODES = frozenset({"years", "convergence"})
#: What the metric of a convergence loop is: a number whose change from one pass to the next has to settle, or a change itself.
VALID_MEASURES = ("change", "value")


def coerce_assumption_value(raw: Any) -> Any:
    """Keep numbers/bools typed; parse numeric strings cleanly for Flow parameter math."""
    if raw is None or isinstance(raw, (bool, int, float)):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return ""
        low = s.lower()
        if low == "true":
            return True
        if low == "false":
            return False
        try:
            if "." in s or "e" in low:
                return float(s)
            return int(s)
        except ValueError:
            return raw
    return raw


def normalize_assumption_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize one ``RAGNAROK_Assumptions`` row; returns ``None`` when ``key`` is blank."""
    if not isinstance(row, dict):
        return None
    key = str(row.get("key") or "").strip()
    if not key:
        return None
    return {
        "key": key,
        "value": coerce_assumption_value(row.get("value")),
        "unit": str(row.get("unit") or "").strip(),
        "category": str(row.get("category") or "").strip(),
        "source": str(row.get("source") or "").strip(),
        "notes": str(row.get("notes") or "").strip(),
    }


def load_assumptions_map(rows: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Build ``{key: normalized_row}`` from ``RAGNAROK_Assumptions`` rows."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        norm = normalize_assumption_row(row)
        if norm is not None:
            out[norm["key"]] = norm
    return out


def summarize_assumptions(rows: list[dict[str, Any]] | None) -> dict[str, int]:
    """Count of the assumptions."""
    return {"total": len(load_assumptions_map(rows))}


def extract_assumption_key(raw: Any) -> str | None:
    """Return the key if ``raw`` is an exact ``${assumption:k}`` or ``@assumption:k`` reference."""
    if not isinstance(raw, str):
        return None
    m = ASSUMPTION_REF_PATTERN.fullmatch(raw.strip())
    if not m:
        return None
    return m.group(1) or m.group(2)


class FlowValidationError(ValueError):
    """Raised when a Flow definition is malformed or has broken references."""


def _stated_number(value: Any, what: str, *, blank: float = 0.0, whole: bool = False) -> float:
    """A number as the user states it; ``blank`` where nothing is stated."""
    if value is None or value == "":
        return blank
    try:
        found = float("nan") if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        found = float("nan")
    if not abs(found) < float("inf") or (whole and found != int(found)):
        raise FlowValidationError(f"{what} is {value!r}, not a {'whole ' if whole else ''}number.")
    return found


def _params(nid: str, raw: Any) -> dict[str, Any]:
    """The parameters of a box, with each list of rows a list of objects."""
    if raw is not None and not isinstance(raw, dict):
        raise FlowValidationError(f"Node {nid!r}: params must be an object.")
    params = copy.deepcopy(raw or {})
    for key in ("adjustments", "rules", "checks"):
        if params.get(key) and not (isinstance(params[key], list) and all(isinstance(r, dict) for r in params[key])):
            raise FlowValidationError(f"Node {nid!r}: {key} must be a list of objects.")
    if params.get("sourceNodeIds") and not isinstance(params["sourceNodeIds"], list):
        raise FlowValidationError(f"Node {nid!r}: sourceNodeIds must be a list of node ids.")
    for key in ("options", "assumptionBindings"):
        if params.get(key) and not isinstance(params[key], dict):
            raise FlowValidationError(f"Node {nid!r}: {key} must be an object.")
    return params


def _loop_config(gid: str, raw: dict[str, Any]) -> dict[str, Any]:
    """The loop of a group as the user states it. What is not stated stays ``None``: the Flow is kept, and a run asks for it."""
    mode = str(raw.get("mode") or "years")
    if mode not in VALID_LOOP_MODES:
        raise FlowValidationError(f"Loop group {gid!r} has unknown mode {mode!r}.")

    def stated(key: str, *, lowest: float, whole: bool = False) -> float | None:
        value = raw.get(key)
        if value is None or value == "":
            return None
        try:
            found = float(value)
        except (TypeError, ValueError):
            found = float("nan")
        if not lowest <= found < float("inf") or (whole and found != int(found)):
            raise FlowValidationError(f"Loop group {gid!r}: {key} is {value!r}, not a {'whole ' if whole else ''}number of {lowest:g} or more.")
        return int(found) if whole else found

    measure = str(raw.get("measure") or VALID_MEASURES[0])
    if measure not in VALID_MEASURES:
        raise FlowValidationError(f"Loop group {gid!r}: measure is {measure!r}, which is not one of {', '.join(VALID_MEASURES)}.")
    judged = raw.get("nodeIds") or []
    if not isinstance(judged, list):
        raise FlowValidationError(f"Loop group {gid!r}: nodeIds is {judged!r}, not a list of solve boxes.")
    given = raw.get("years") or []
    if not isinstance(given, list):
        raise FlowValidationError(f"Loop group {gid!r}: years is {given!r}, not a list of years such as [2030, 2035].")
    years = [int(_stated_number(y, f"Loop group {gid!r}: a year", whole=True)) for y in given]
    return {
        "mode": mode,
        "years": years,
        "metric": str(raw.get("metric") or "").strip() or None,
        "measure": measure,
        "nodeIds": [str(i) for i in judged],
        "tolerance": stated("tolerance", lowest=0),
        "maxIterations": stated("maxIterations", lowest=1, whole=True),
    }


#: What a stored change of a case needs beside its sheet, by what it does (``backend/run/flow/cases.py``).
_CHANGE_NEEDS = {"add": ("values",), "change": ("values",), "remove": (), "table": ("rows",)}


def _case_change(where: str, raw: Any) -> dict[str, Any]:
    """One difference of a case, read as it was stored. What cannot be read is refused: passed over, the case would solve something else."""
    op = raw.get("op") if isinstance(raw, dict) else None
    if op not in _CHANGE_NEEDS or not raw.get("sheet"):
        raise FlowValidationError(f"{where}: a change needs a sheet and an op, one of {', '.join(_CHANGE_NEEDS)}; it is {raw!r}.")
    series = "series" in raw
    missing = [k for k in _CHANGE_NEEDS[op] if k not in raw]
    missing += [] if op == "table" or series or isinstance(raw.get("key"), dict) else ["key"]
    missing += ["axis"] if series and op != "remove" and "axis" not in raw else []
    if missing:
        raise FlowValidationError(f"{where}: the change of {raw['sheet']} has no {', '.join(missing)}.")
    if "values" in raw and not isinstance(raw["values"], list if series else dict):
        raise FlowValidationError(f"{where}: the values of {raw['sheet']} must be {'a list' if series else 'an object'}.")
    return copy.deepcopy(raw)


#: How a module was called in a Flow before the modules came from the register -> its id there.
EARLIER_MODULES = {"procurement": "market/procurement"}


def _cases(gid: str, raw: Any) -> list[dict[str, Any]]:
    """The cases of a module box."""
    if not isinstance(raw, list):
        raise FlowValidationError(f"Group {gid!r}: cases must be a list.")
    out: list[dict[str, Any]] = []
    for c in raw:
        cid = str(c.get("id") or "").strip() if isinstance(c, dict) else ""
        where = f"Group {gid!r}, case {cid!r}"
        if not cid or cid in {o["id"] for o in out}:
            raise FlowValidationError(f"{where}: each case needs an id of its own.")
        if not isinstance(c.get("changes") or [], list) or not isinstance(c.get("settings") or {}, dict):
            raise FlowValidationError(f"{where}: changes must be a list, and settings an object.")
        kept = c.get("kept") or None
        if kept is not None and not (isinstance(kept, dict) and all(isinstance(kept.get(k), dict) for k in ("sheets", "rows", "series", "settings"))):
            raise FlowValidationError(f"{where}: kept must hold sheets, rows, series and settings.")
        out.append({
            "id": cid, "name": str(c.get("name") or cid),
            "changes": [_case_change(where, x) for x in c.get("changes") or []],
            "settings": copy.deepcopy(c.get("settings") or {}),
            "kept": None if kept is None else {"at": str(kept.get("at") or ""), **{k: copy.deepcopy(kept[k]) for k in ("sheets", "columns", "rows", "series", "settings") if k in kept}},
        })
    return out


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
            {"id": "n-ref", "groupId": "grp-policy", "parentId": "n-base", "order": 0, "name": "Baseline", "kind": "policy", "params": {}, "sideFeeds": [], "cache": {}},
            {"id": "n-solve-ref", "groupId": "grp-solve", "parentId": "n-ref", "order": 0, "name": "Solve baseline", "kind": "solve", "params": {}, "sideFeeds": [], "cache": {}},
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
            loop_cfg = _loop_config(gid, raw_loop)
        if g.get("cases") and not g.get("module"):
            raise FlowValidationError(f"Group {gid!r} has cases, but names no module.")
        group_ids.add(gid)
        groups.append({
            "id": gid,
            "name": str(g.get("name") or gid),
            "kind": kind,
            "collapsed": bool(g.get("collapsed", False)),
            "parentLoopId": str(g["parentLoopId"]).strip() if g.get("parentLoopId") else None,
            "loop": loop_cfg,
            **({"module": EARLIER_MODULES.get(str(g["module"]), str(g["module"])), "cases": _cases(gid, g.get("cases") or [])} if g.get("module") else {}),
        })

    for g in groups:
        pid = g["parentLoopId"]
        if pid is not None:
            if pid not in loop_ids:
                raise FlowValidationError(f"Group {g['id']!r} references unknown parentLoopId {pid!r}.")
            if pid == g["id"]:
                raise FlowValidationError(f"Group {g['id']!r} cannot be its own parentLoopId.")

    cases_of = {g["id"]: {c["id"] for c in g["cases"]} for g in groups if "cases" in g}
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
        if kind == "case" and str((n.get("params") or {}).get("caseId") or "") not in cases_of.get(gid, ()):
            raise FlowValidationError(f"Node {nid!r} is a case, but its group {gid!r} has no case {(n.get('params') or {}).get('caseId')!r}.")
        side_feeds: list[dict[str, Any]] = []
        for sf in (n.get("sideFeeds") or []):
            if not isinstance(sf, dict):
                raise FlowValidationError(f"Node {nid!r}: each of its sideFeeds must be an object.")
            side_feeds.append({
                "fromNodeId": str(sf.get("fromNodeId") or "").strip(),
                "varName": str(sf.get("varName") or "").strip(),
                "targetParam": str(sf.get("targetParam") or "").strip(),
                "offset": _stated_number(sf.get("offset"), f"Node {nid!r}: the offset of a sideFeed"),
                "multiplier": _stated_number(sf.get("multiplier"), f"Node {nid!r}: the multiplier of a sideFeed", blank=1.0),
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
            "order": int(_stated_number(n.get("order"), f"Node {nid!r}: order", whole=True)),
            "name": str(n.get("name") or nid),
            "kind": kind,
            "params": _params(nid, n.get("params")),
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


def missing_inputs(flow: dict[str, Any], node_ids: set[str]) -> list[str]:
    """What the boxes ``node_ids`` still need before they can run: one sentence each, with the box and the field."""
    out: list[str] = []
    groups = {g["id"]: g for g in flow["groups"]}
    by_id = {n["id"]: n for n in flow["nodes"]}
    asked: set[str] = set()

    def need(node: dict[str, Any], fields: list[tuple[str, Any]], where: str) -> None:
        if blank := [name for name, value in fields if value is None or value == ""]:
            out.append(f"{node['name']}: enter {', '.join(blank)} ({where}).")

    for node in flow["nodes"]:
        if node["id"] not in node_ids:
            continue
        group = groups[node["groupId"]]
        loop = group if group["kind"] == "loop" else groups.get(group.get("parentLoopId") or "")
        if loop and loop["id"] not in asked:
            asked.add(loop["id"])
            stop = loop["loop"]
            if stop["mode"] == "years" and not stop["years"]:
                out.append(f"{loop['name']}: enter the years of the loop (Flow > process list > Loop years).")
            elif stop["mode"] == "convergence":
                need(loop, [("the metric that has to settle", stop["metric"]), ("the tolerance (largest relative change from one pass to the next)", stop["tolerance"]),
                            ("the highest number of passes", stop["maxIterations"])], "Flow > process list > Loop stop rule: metric, tolerance, maxIterations")
                if not any(n["kind"] == "solve" and loop["id"] in (n["groupId"], groups[n["groupId"]].get("parentLoopId")) for n in flow["nodes"]):
                    out.append(f"{loop['name']}: add a solve box to the loop. Without one there is no result that can settle.")
        params = node.get("params") or {}
        for sf in node.get("sideFeeds") or []:
            box = by_id[sf["fromNodeId"]]
            if not (sf["varName"] and sf["targetParam"]):
                need(node, [("the variable name", sf["varName"]), ("the field it sets", sf["targetParam"])], "Box editor > Dashed value references")
            elif box["kind"] != "extract" or str((box.get("params") or {}).get("targetVar") or "") != sf["varName"]:
                out.append(f"{node['name']}: the arrow from {box['name']} brings {sf['varName']!r}, which that box does not give. Correct the variable name (Box editor > Extract).")
        if node["kind"] == "edit":
            for i, adj in enumerate(params.get("adjustments") or [], start=1):
                value = adj.get("assumptionKey") or adj.get("value")
                need(node, [("sheet", adj.get("sheet")), ("column", adj.get("column")), ("value", value)], f"Box editor > override {i}")
        elif node["kind"] == "extract":
            fields = [("the source metric", params.get("source")), ("the variable name", params.get("targetVar"))]
            if params.get("source") == "kpi":
                fields.append(("the KPI name", params.get("metric")))
            need(node, fields, "Box editor > Extract")
        elif node["kind"] == "feedback":
            for i, rule in enumerate(params.get("rules") or [], start=1):
                need(node, [("from", rule.get("from")), ("to", rule.get("to"))], f"Box editor > carry rule {i}")
        elif node["kind"] == "evaluate":
            for chk in params.get("checks") or []:
                if not chk.get("kind") or chk["kind"] == "max_emissions":
                    need(node, [("the kind of check", chk.get("kind"))] if not chk.get("kind") else [("the limit in t", chk.get("limit"))], "Box editor > Automated checks")
    return out


def summarize_node_delta(node: dict[str, Any], assumptions: dict[str, dict[str, Any]] | None = None) -> list[str]:
    """Return short representative-value delta chips for a Flow box."""
    kind = node.get("kind", "")
    params = node.get("params") or {}
    amap = assumptions or {}
    bindings = params.get("assumptionBindings") if isinstance(params.get("assumptionBindings"), dict) else {}
    chips: list[str] = []

    def fmt_val(target_param: str, raw: Any) -> str:
        bkey = bindings.get(target_param) if isinstance(bindings.get(target_param), str) else None
        rkey = bkey or extract_assumption_key(raw)
        if rkey:
            if rkey in amap:
                return f"@{rkey} ({amap[rkey]['value']})"
            return f"@{rkey} (missing)"
        return str(raw)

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
            akey = str(adj.get("assumptionKey") or "").strip() if isinstance(adj, dict) else ""
            if akey:
                val_str = f"@{akey} ({amap[akey]['value']})" if akey in amap else f"@{akey} (missing)"
            else:
                val_str = fmt_val("value", adj.get("value"))
            carrier = f" ({adj['carrier']})" if adj.get("carrier") else ""
            sym = "=" if op == "set" else ("×" if op == "multiply" else "+")
            year = f" in {adj['year']}" if adj.get("year") not in (None, "") else ""
            chips.append(f"{col}{carrier} {sym} {val_str}{year}")
    elif kind == "policy":
        if params.get("disableCo2Cap"):
            chips.append("CO₂ cap: off")
        if params.get("co2Cap") is not None or "co2Cap" in bindings:
            raw_cap = params.get("co2Cap")
            if isinstance(raw_cap, (int, float)) and "co2Cap" not in bindings:
                chips.append(f"CO₂ cap: {raw_cap:,.0f} t")
            else:
                chips.append(f"CO₂ cap: {fmt_val('co2Cap', raw_cap)} t")
        if params.get("carbonPrice") is not None or "carbonPrice" in bindings:
            chips.append(f"Carbon: {fmt_val('carbonPrice', params.get('carbonPrice'))}")
        if params.get("carbonPriceSchedule"):
            chips.append(f"Carbon schedule ({len(params['carbonPriceSchedule'])} yrs)")
        if params.get("discountRate") is not None or "discountRate" in bindings:
            chips.append(f"Discount: {fmt_val('discountRate', params.get('discountRate'))}")
        if params.get("customDsl"):
            chips.append("Custom DSL")
    elif kind == "solve":
        chips.append(f"Solves: {params['solves']}" if params.get("solves") else "PyPSA optimise")
        if params.get("dryRun"):
            chips.append("Dry run")
        for tk, ak in list(bindings.items())[:2]:
            if isinstance(ak, str) and ak.strip():
                chips.append(f"{tk}: {fmt_val(tk, None)}")
    elif kind == "extract":
        src = params.get("source") or "?"
        var = params.get("targetVar") or "?"
        off = params.get("offset") or 0
        off_str = f" + {off}" if off else ""
        chips.append(f"{var} ← {src}{off_str}")
    elif kind == "feedback":
        for rule in (params.get("rules") or [])[:3]:
            damp = rule.get("damping")
            damp_str = f" (ψ={damp})" if damp is not None and damp != 1 else ""
            chips.append(f"{rule.get('from')} → {rule.get('to')}{damp_str}")
    elif kind == "evaluate":
        if params.get("socialWacc") is not None or "socialWacc" in bindings:
            chips.append(f"Social WACC: {fmt_val('socialWacc', params.get('socialWacc'))}")
        if params.get("carbonValuationPrice") is not None or "carbonValuationPrice" in bindings:
            chips.append(f"CO₂ value: {fmt_val('carbonValuationPrice', params.get('carbonValuationPrice'))}")
        checks = params.get("checks") or []
        if checks:
            chips.append(f"{len(checks)} check(s)")

    if isinstance(params.get("assumptionKey"), str) and params["assumptionKey"].strip():
        rk = params["assumptionKey"].strip()
        if not any(rk in c for c in chips):
            chips.append(f"@{rk} ({amap[rk]['value']})" if rk in amap else f"@{rk} (missing)")

    for sf in node.get("sideFeeds") or []:
        chips.append(f"⇠ {sf['targetParam']} ← {sf['varName']}")

    return chips or [kind]
