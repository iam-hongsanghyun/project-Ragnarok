"""Flow execution planner, branch resolver, loop runner, extractor, and social-cost evaluator."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import math
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from . import boxes, cases, modules
from .checks import CARRY_SETTINGS, OPTIONS, RUN, circle, refuse_column, wrong_values
from .schema import (
    ASSUMPTION_REF_PATTERN,
    ASSUMPTIONS_SHEET,
    FlowValidationError,
    extract_assumption_key,
    load_assumptions_map,
    missing_inputs,
    summarize_node_delta,
)
from .year import in_year

model_store = use("session.model_store")
run_store = use("history.run_store")
run_choices = use("scenarios.run_choices")
run_queue = use("queue.queue")
queue_submit = use("queue.submit")
RunPayload = use("session.RunPayload")
number = use("utils.number")

ADJUST_OPS = ("set", "multiply", "add")
#: Stands for the name of a run in a check before any run is there. What takes a name of a run checks all the rest then, and refuses to be solved with it.
RUN_TO_COME = use("session.RUN_TO_COME")

#: The same value under its name in the run settings and in the options of a run, where the two differ.
_OPTION_OF = {"loadShedding": ("enableLoadShedding",), "windowStart": ("snapshotStart",), "windowEnd": ("snapshotEnd",), "carbonPrice": ("carbonPrice", "carbonPriceSchedule")}

#: Sheets that are no part of what a solve reads, by the start of their name: an assumption counts where a box uses it, and the log and the copy of the
#: settings change with every action; a library of scenarios is no input of a run.
NO_MODEL_SHEETS = (ASSUMPTIONS_SHEET, "RAGNAROK_Log", "RAGNAROK_AppState", "RAGNAROK_RunSettings", "RAGNAROK_Scenarios", "RAGNAROK_CarbonSchedules")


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
    return [f"iter-{i + 1}" for i in range(cfg["maxIterations"] or 0)]  # not stated: no pass, and a run asks for the number


def _solves_of_loop(flow: dict[str, Any], loop: dict[str, Any]) -> list[dict[str, Any]]:
    return [n for n in flow["nodes"] if n["kind"] == "solve" and (_loop_of_node(flow, n) or {}).get("id") == loop["id"]]


def _judged_of_loop(flow: dict[str, Any], loop: dict[str, Any]) -> list[dict[str, Any]]:
    """The solve boxes whose metric decides when a convergence loop ends: those that are stated, else all of it."""
    return [n for n in _solves_of_loop(flow, loop) if n["id"] in loop["loop"]["nodeIds"] or not loop["loop"]["nodeIds"]]


def relative_change(before: float, now: float) -> float:
    """How far a number moved from one pass to the next.

    Algorithm:
        $$ d_t = \\frac{|m_t - m_{t-1}|}{\\max(|m_t|, |m_{t-1}|)} $$
        ASCII: d_t = |m_t - m_(t-1)| / max(|m_t|, |m_(t-1)|), and 0 when both are 0

        Symbols: m_t the metric of pass t [its own unit]; d_t the change [-], from 0 (the same) to 2 (the sign turned).
    """
    size = max(abs(before), abs(now))
    return abs(now - before) / size if size else 0.0


def _year_of(flow: dict[str, Any], node: dict[str, Any], iteration: str) -> int | None:
    """The year a box is solved for; ``None`` outside a yearly loop."""
    loop = _loop_of_node(flow, node)
    return int(iteration) if loop and loop["loop"]["mode"] == "years" and iteration in _iterations_of_loop(loop) else None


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


def _solve_above(flow: dict[str, Any], node: dict[str, Any]) -> dict[str, Any] | None:
    """The nearest solve box above ``node``: the one whose result an extract or a carry box reads."""
    return next((a for a in reversed(_ancestors(flow, node["id"])[:-1]) if a["kind"] == "solve"), None)


def _taker(flow: dict[str, Any], carry: dict[str, Any]) -> dict[str, Any] | None:
    """The solve box whose next pass takes over what a carry box reads: ``toNodeId``, else the one it reads."""
    stated = str((carry.get("params") or {}).get("toNodeId") or "")
    return _node_map(flow).get(stated) if stated else _solve_above(flow, carry)


def _carries_of(flow: dict[str, Any], solve: dict[str, Any]) -> list[dict[str, Any]]:
    """The carry boxes that hand something to the next pass of ``solve``."""
    return [n for n in flow["nodes"] if n["kind"] == "feedback" and _loop_of_node(flow, n) and (_taker(flow, n) or {}).get("id") == solve["id"]]


def _sources_of(flow: dict[str, Any], node: dict[str, Any]) -> list[str]:
    """The solve boxes an evaluate box compares; none stated = all of them."""
    stated = (node.get("params") or {}).get("sourceNodeIds") or []
    by_id = _node_map(flow)
    return [i for i in stated if i in by_id] if stated else [n["id"] for n in flow["nodes"] if n["kind"] == "solve"]


def _needs(flow: dict[str, Any], node: dict[str, Any]) -> set[str]:
    """The boxes that run before ``node`` in the same pass."""
    out = {node["parentId"]} if node.get("parentId") else set()
    out |= {sf["fromNodeId"] for sf in node.get("sideFeeds") or []}
    if node["kind"] == "evaluate":
        out |= set(_sources_of(flow, node))
    return out - {node["id"]}


def _topological_nodes(flow: dict[str, Any]) -> list[dict[str, Any]]:
    """Order nodes respecting group order, ``parentId``, ``sideFeeds``, and the sources of ``evaluate``."""
    group_pos = {g["id"]: i for i, g in enumerate(flow["groups"])}
    by_id = _node_map(flow)
    deps = {nid: _needs(flow, n) for nid, n in by_id.items()}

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


def _passes(flow: dict[str, Any], needed: set[str]) -> list[tuple[dict[str, Any], str]]:
    """Every ``(box, pass)`` in the order it runs: all boxes of a loop go through one pass before the next pass begins, so that a
    carry box has read pass ``t`` when pass ``t + 1`` is solved."""
    ordered = [n for n in _topological_nodes(flow) if n["id"] in needed]
    unit_of = {n["id"]: ("loop", loop["id"]) if (loop := _loop_of_node(flow, n)) else ("box", n["id"]) for n in ordered}
    boxes: dict[tuple[str, str], list[dict[str, Any]]] = {}
    before: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for n in ordered:
        unit = unit_of[n["id"]]
        boxes.setdefault(unit, []).append(n)
        before.setdefault(unit, set()).update({unit_of[d] for d in _needs(flow, n) if d in unit_of} - {unit})
    out: list[tuple[dict[str, Any], str]] = []
    left = list(boxes)
    while left:
        unit = next((u for u in left if not before[u] & set(left)), left[0])
        left.remove(unit)
        out += [(n, it) for it in _iterations_of_loop(_loop_of_node(flow, boxes[unit][0])) for n in boxes[unit]]
    return out


def _put(params: dict[str, Any], path: str, value: Any) -> None:
    """Set a field; a name with dots is a field inside another one (``options.loadSheddingCost``)."""
    *parents, last = path.split(".")
    for name in parents:
        params = params[name] if isinstance(params.get(name), dict) else params.setdefault(name, {})
    params[last] = value


def _resolve_params_with_side_feeds(
    node: dict[str, Any],
    variables: dict[str, Any],
) -> dict[str, Any]:
    """Return a node's effective params after applying any available side-feed bindings."""
    params = copy.deepcopy(node.get("params") or {})
    for sf in node.get("sideFeeds") or []:
        val = variables.get((sf["fromNodeId"], sf["varName"]), variables.get(sf["varName"]))  # of that box, as two boxes may use one name
        if val is None:
            continue
        mult = float(sf.get("multiplier", 1.0))
        off = float(sf.get("offset", 0.0))
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            _put(params, sf["targetParam"], val * mult + off)
        elif isinstance(val, list) and sf["targetParam"] == "carbonPriceSchedule":
            params[sf["targetParam"]] = [
                {**row, "price": float(row["price"]) * mult + off} if isinstance(row, dict) and "price" in row else row
                for row in val
            ]
        else:
            _put(params, sf["targetParam"], val)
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


def _whole(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def years_without_a_pass(flow: dict[str, Any], node_ids: set[str]) -> list[str]:
    """The overrides that state a year in which no solve below their box is made: they would never be used."""
    out: list[str] = []
    for node in (n for n in flow["nodes"] if n["id"] in node_ids and n["kind"] == "edit"):
        below = [n for n in flow["nodes"] if n["kind"] == "solve" and node["id"] in {a["id"] for a in _ancestors(flow, n["id"])}]
        solved = sorted({y for n in below for i in _iterations_of_loop(_loop_of_node(flow, n)) if (y := _year_of(flow, n, i)) is not None})
        for i, adj in enumerate(node["params"].get("adjustments") or [], start=1):
            if adj.get("year") not in (None, "") and _whole(adj["year"]) not in solved:
                what = f"the years of the loop below it are {', '.join(map(str, solved))}" if solved else "no solve box below it is in a yearly loop"
                out.append(f"{node['name']}: override {i} is for {adj['year']}, but {what}. Correct the year (Box editor > override {i}).")
    return out


def resolve_branch(
    flow: dict[str, Any],
    node_id: str,
    *,
    iteration: str = "default",
    variables: dict[str, Any] | None = None,
    carried_state: dict[str, Any] | None = None,
    assumptions: dict[str, dict[str, Any]] | None = None,
    runs: list[Any] | None = None,
    project: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve effective adjustments, scenario settings, run options, assumptions, and input hash.

    ``carried_state`` is what the pass before hands over; it replaces what the boxes state. ``runs``: the results the box reads, which
    are inputs of it like its parameters. ``project``: what a solve takes from the project beside what the boxes state (:func:`project_inputs`).
    """
    vars_map = variables or {}
    carry = carried_state or {}
    amap = assumptions or {}
    path = _ancestors(flow, node_id)

    adjustments: list[dict[str, Any]] = []
    scenario: dict[str, Any] = {}
    options: dict[str, Any] = {}
    co2_cap: float | None = None
    custom_dsl_parts: list[str] = []
    used_assumptions: dict[str, Any] = {}

    solves = ""
    case_settings: list[Any] = []
    case_names: list[str] = []

    params: dict[str, Any] = {}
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
            year = _year_of(flow, path[-1], iteration)
            adjustments.extend(
                {**{k: v for k, v in adj.items() if k != "year"}, "box": step["name"]} for adj in params.get("adjustments") or [] if adj.get("year") in (None, "") or _whole(adj["year"]) == year
            )
        elif kind == "case":
            box, case = boxes.case_of_node(flow, step)
            case_names.append(case["name"])
            if case["changes"] or case["kept"]:
                adjustments.append({"module": box["module"], "case": case})
            for values, reset in cases.setting_steps(case):  # the lower box wins, also over what a box above it states
                case_settings.append([values, reset])
                for key in [*values, *reset]:
                    for name in (key, *_OPTION_OF.get(key, ()), *(("rollingConfig",) if key.startswith("rolling") else ())):
                        scenario.pop(name, None)
                        options.pop(name, None)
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
                options["carbonPriceSchedule"] = params["carbonPriceSchedule"]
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
            stated = {k: v for k, v in params.items() if k not in ("options", "solves", "dryRun", "assumptionKey", "assumptionTarget", "assumptionBindings")}
            for key in ("carbonPrice", "discountRate"):
                if (value := number(stated.pop(key, None), None)) is not None:
                    scenario[key] = value
            options.update(stated)  # every other field of a solve box is an option of its run
            if params.get("dryRun") is not None:
                options["dryRun"] = bool(params["dryRun"])
            solves = str(params.get("solves") or solves)

    if custom_dsl_parts:
        scenario["customDsl"] = "\n".join(p for p in custom_dsl_parts if p)
    adjustments.extend(carry.get("adjustments") or [])
    for key in ("carbonPrice", "discountRate"):
        if carry.get(key) is not None:
            scenario[key] = carry[key]
    for name, value in (carry.get(OPTIONS) or {}).items():
        _put(options, name, value)
    if carry.get("carbonPrice") is not None:
        options.pop("carbonPriceSchedule", None)
    if carry.get("co2Cap") is not None:
        co2_cap = float(carry["co2Cap"])

    effective: dict[str, Any] = {
        "nodeId": node_id,
        "iteration": iteration,
        "path": [s["name"] for s in path],
        "adjustments": adjustments,
        "co2Cap": co2_cap,
        "scenario": scenario,
        "options": options,
        "carriedState": carry,
        **({"solves": solves} if solves else {}),
        **({"caseSettings": case_settings} if case_settings else {}),
        **({"cases": case_names} if case_names else {}),
    }
    if path[-1]["kind"] in ("extract", "feedback", "evaluate"):
        effective["reads"] = {"params": params, "runs": runs or []}
    if used_assumptions:
        effective["assumptions"] = used_assumptions
    if project is not None and path[-1]["kind"] == "solve":
        effective["project"] = project(effective)
    effective["inputHash"] = _hash_payload(effective)
    return effective


def _state_in_case(state: dict[str, str] | None, resolved: dict[str, Any], model: Callable[[], dict[str, Any]]) -> dict[str, str] | None:
    """The settings of the project with those of the cases above a box in place."""
    steps = resolved.get("caseSettings")
    return boxes.put_settings(state, steps, model(), who=" / ".join(resolved["path"])) if steps else state


def _completed(state: dict[str, str] | None, resolved: dict[str, Any], model: Callable[[], dict[str, Any]], **more: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """What the boxes state, and for the rest the project's own settings with those of the cases above in place. ``model``: the model of the project."""
    scenario, options = resolved["scenario"], {**resolved["options"], **more}
    steps = resolved.get("caseSettings")
    state = _state_in_case(state, resolved, model)
    full, all_options = use("scenarios.run_settings").complete(state, scenario, options)
    if "carbonPrice" in scenario and "carbonPriceSchedule" not in options:
        all_options["carbonPriceSchedule"] = []  # the price of the box, not the schedule of the project
    solves = resolved.get("solves")
    if steps:  # what a run reads from the project itself is named for it, as the case has it
        named = {k for values, reset in steps for k in [*values, *reset]}
        all_options = {**modules.options_of_kept(state or {}, named, solves or modules.GRID), **all_options}
    if solves:
        modules.solve_named(solves, state)
        all_options = run_choices.into_options(state, options, {**all_options, run_choices.OPTION_KEY: {"solve": solves}})
    return full, all_options


def project_inputs(session_id: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """What a solve of this project depends on beside its boxes: the content of the model, and the Settings it is solved with. A setting that a box
    states is that of the box, so a change of it in the project is no change of that solve."""
    state = model_store.get_app_state(session_id)
    model = model_store.model_fingerprint(session_id, NO_MODEL_SHEETS)

    def time_axis() -> dict[str, Any]:
        page = model_store.get_sheet_page(session_id, "snapshots", offset=0, limit=10_000_000)
        return {"snapshots": (page or {}).get("rows") or []}

    def inputs(resolved: dict[str, Any]) -> dict[str, Any]:
        try:
            settings = _hash_payload(_completed(state, resolved, time_axis))
        except (HTTPException, FlowValidationError) as exc:  # the run is refused with this message
            settings = str(getattr(exc, "detail", exc))
        return {"model": model, "settings": settings}

    return inputs


def _apply_adjustment(model: dict[str, list[dict[str, Any]]], adj: dict[str, Any]) -> None:
    """Change the cells that one override names; an override that would change nothing is an error, never passed over."""
    sheet, col = str(adj.get("sheet") or "").strip(), str(adj.get("column") or "").strip()
    op, val = str(adj.get("op") or "set").strip().lower(), adj.get("value")
    where = f"{adj['box']}: " if adj.get("box") else ""
    if op not in ADJUST_OPS:
        raise FlowValidationError(f"{where}the operation on {sheet}.{col} is {op!r}, which is not one of {', '.join(ADJUST_OPS)}.")
    if not isinstance(model.get(sheet), list):
        raise FlowValidationError(f"{where}the model has no sheet {sheet!r}, so {col} cannot be changed.")
    rows = [r for r in model[sheet] if isinstance(r, dict)]
    if not rows:
        raise FlowValidationError(f"{where}the sheet {sheet} has no row, so there is no {col} to change.")
    if adj.get("name") not in (None, ""):
        rows = [r for r in rows if str(r.get("name")) == str(adj["name"])]
        if not rows:
            raise FlowValidationError(f"{where}the sheet {sheet} has no row {str(adj['name'])!r}, so its {col} cannot be changed.")
    carriers = {c.strip().lower(): c.strip() for c in str(adj.get("carrier") or "").split(",") if c.strip()}
    if carriers:
        found = {str(r.get("carrier") or "").strip().lower() for r in rows}
        if missing := [name for key, name in carriers.items() if key not in found]:
            raise FlowValidationError(f"{where}the sheet {sheet} has no row with the carrier {', '.join(missing)}, so its {col} cannot be changed.")
        rows = [r for r in rows if str(r.get("carrier") or "").strip().lower() in carriers]
    if why := refuse_column(sheet, col, rows, val if op == "set" else None):
        raise FlowValidationError(f"{where}{why}")
    if op == "set":
        for row in rows:
            row[col] = val
        return
    by = number(val, None)
    if by is None:
        raise FlowValidationError(f"{where}{val!r} is no number to {op} {sheet}.{col} by.")
    if blank := [str(r.get("name") or r.get("snapshot") or i) for i, r in enumerate(rows, start=1) if number(r.get(col), None) is None]:
        raise FlowValidationError(f"{where}{sheet}.{col} has no number to {op} in the row(s) {', '.join(blank)}. Enter it in the model, or use 'set'.")
    for row in rows:
        row[col] = number(row[col]) * by if op == "multiply" else number(row[col]) + by


def apply_adjustments_to_model(
    model: dict[str, list[dict[str, Any]]],
    adjustments: list[dict[str, Any]],
    co2_cap: float | None,
    notes: list[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Return a deep-copied model with Flow edits, the cases of modules and the CO₂ cap applied. ``notes`` takes what a case says without being stopped by it.

    Raises:
        FlowValidationError: an edit has nothing it can change: no such sheet, unit or carrier, or no number to multiply or add to.
    """
    out = copy.deepcopy(model)
    for adj in adjustments:
        if "case" not in adj:
            _apply_adjustment(out, adj)
            continue
        module = modules.registered().get(adj["module"])
        if module is None:
            raise FlowValidationError(f"{adj['case']['name']}: {boxes.gone_module(adj)}")
        done = cases.on(module, out, adj["case"])
        if done.problems:
            raise FlowValidationError(" ".join(f"{adj['case']['name']}: {p['text']}" for p in done.problems))
        out = copy.deepcopy(done.model)
        if notes is not None:
            notes += [f"{adj['case']['name']}: {n}" for n in done.notes]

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


def _plain(name: Any) -> str:
    """A metric's name without case, spaces and signs: ``Total cost``, ``total_cost`` and ``totalCost`` are one."""
    return "".join(c for c in str(name).lower() if c.isalnum())


def _capital(bundle: dict[str, Any]) -> list[dict[str, Any]] | None:
    """What the run charged for capital, by the rate and the lifetime it was annuitised with; ``None`` when the run has no network to read it from.

    A unit without a ``discount_rate`` of its own has that of the project, and one without a lifetime has no end of life (``None``).
    """
    result = bundle.get("result") or {}
    outputs = result.get("outputs") or {}
    if not outputs.get("series"):
        return None
    scenario, options = use("scenarios.presets").fill_unset(bundle.get("scenario"), bundle.get("options"))
    network = use("results_engine.network_from_outputs")(bundle.get("model") or {}, scenario, options, outputs)
    groups: dict[tuple[float, float | None], float] = {}
    for (component, name), capex in use("results_engine.fixed_cost_table")(network)["capex_horizon"].items():
        row = network.components[component].static.loc[name]
        own, life = row.get("discount_rate"), row.get("lifetime")
        rate = float(own) if own is not None and math.isfinite(own) else float(scenario.get("discountRate") or 0.0)
        years = float(life) if life is not None and math.isfinite(life) else None
        if capex:
            groups[rate, years] = groups.get((rate, years), 0.0) + float(capex)
    return [{"capex": capex, "rate": rate, "lifetime": years} for (rate, years), capex in groups.items()]


def _unserved_mwh(result: dict[str, Any]) -> float | None:
    """Energy of the shedding generators; ``None`` when the run stores no dispatch."""
    is_shedding = use("utils.is_shedding")
    outputs, meta = result.get("outputs") or {}, result.get("runMeta") or {}
    if not outputs.get("series"):
        return None
    rows = outputs["series"].get("generators-p") or []
    hours = meta.get("snapshotWeights") or [1.0] * len(rows)
    return sum(float(v or 0.0) * w for row, w in zip(rows, hours, strict=True) for k, v in row.items() if k not in ("snapshot", "period") and is_shedding(k))


def run_summary(run_name: str) -> dict[str, Any]:
    """The numbers of a stored run that extract, carry and evaluate boxes read.

    ``total_cost`` and ``capital_cost`` are over the modelled horizon, as the objective charges them.
    """
    bundle = run_store.get_run(run_name)
    if bundle is None:
        return {}
    result = bundle.get("result") or {}
    scenario = bundle.get("scenario") or {}
    capital = _capital(bundle)
    return {
        "total_cost": (result.get("runMeta") or {}).get("totalCost"),
        "co2_emissions": (result.get("emissionsBreakdown") or {}).get("totalTco2"),
        "capital_cost": None if capital is None else sum(c["capex"] for c in capital),
        "capital": capital,
        "unserved_mwh": _unserved_mwh(result),
        "carbonPrice": scenario.get("carbonPrice"),
        "discountRate": scenario.get("discountRate"),
    }


def _co2_dual(result: dict[str, Any], name: str) -> float | None:
    """The marginal price of a CO2 budget: the budget called ``name``, else the first with a dual; the cap of a policy box is one of them."""
    budgets = result.get("annualBudgets") or result.get("annual_budgets") or []
    rows = list((budgets.get("rows") or []) if isinstance(budgets, dict) else budgets)
    solved = ((result.get("outputs") or {}).get("static") or {}).get("global_constraints") or {}
    rows += [{"name": k, "dual": v.get("mu")} for k, v in solved.items() if k in (name, "flow_co2_cap")]
    return next((abs(float(b["dual"])) for b in rows if isinstance(b, dict) and b.get("dual") is not None and name in ("", str(b.get("name") or ""))), None)


def _metric(run_name: str, source: str, *, budget: str = "") -> float | None:
    """One number of a stored run by its name; ``None`` when the run has no such number."""
    bundle = run_store.get_run(run_name) or {}
    result = bundle.get("result") or {}
    if source == "annual_budgets.dual":
        return _co2_dual(result, budget)
    if "." in source:  # a number of the result by its path, such as ``procurement.total``
        found: Any = result
        for part in source.split("."):
            found = found.get(part) if isinstance(found, dict) else None
        return float(found) if isinstance(found, (int, float)) and not isinstance(found, bool) else None
    known = {_plain(k): v for k, v in (result.get("runMeta") or {}).items()}
    if bundle and _plain(source) not in known:
        known |= {_plain(k): v for k, v in use("kpis.routes").get_run_kpis(run_name)["kpis"].items()}
    known |= {_plain(k): v for k, v in run_summary(run_name).items()}
    found = known.get(_plain(source))
    return float(found) if isinstance(found, (int, float)) and not isinstance(found, bool) else None


def _metric_of_entry(entry: dict[str, Any], source: str) -> float | None:
    """:func:`_metric` of the run of a cache entry, read once and kept with the entry."""
    kept = entry.setdefault("metrics", {})
    if kept.get(source) is None:
        kept[source] = _metric(entry["runName"], source)
    return kept[source]


def extract_from_run(run_name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Extract a number from a stored run for side-feed wiring; ``value`` is ``None`` when the run does not have it."""
    source = str(params.get("source") or "")
    if source == RUN:
        return {"source": source, "runName": run_name, "raw": run_name, "value": run_name, "targetVar": str(params.get("targetVar") or "")}
    offset = float(params.get("offset") or 0.0)
    mult = float(params.get("multiplier") if params.get("multiplier") is not None else 1.0)
    raw = _metric(run_name, str(params.get("metric") or "") if source == "kpi" else source, budget=str(params.get("budgetName") or "").strip())
    return {
        "source": source,
        "runName": run_name,
        "raw": raw,
        "value": raw * mult + offset if raw is not None else None,
        "targetVar": str(params.get("targetVar") or ""),
    }


def apply_feedback_rules(run_name: str, rules: list[dict[str, Any]]) -> dict[str, Any]:
    """What pass ``t + 1`` takes over from the run of pass ``t``.

    A rule to one of :data:`CARRY_SETTINGS` or to an option of the run (``options.<name>``) carries a number of the run (``total_cost``,
    ``annual_budgets.dual``, ``carbonPrice``, a KPI), and ``run`` to an option the name of the run, for an option that reads a stored run. Any other
    carries a result column of the units into an input column of the same units (``p_nom_opt`` to ``p_nom``).

    Raises:
        ValueError: the run does not have what a rule carries.
    """
    carry: dict[str, Any] = {"adjustments": []}
    bundle = run_store.get_run(run_name) or {}
    static = ((bundle.get("result") or {}).get("outputs") or {}).get("static") or {}
    # The units of the model that took part in the run: not those that the run itself added (lost load), nor those that were switched off.
    own = {sheet: {str(r.get("name")) for r in rows if isinstance(r, dict) and r.get("active") is not False} for sheet, rows in (bundle.get("model") or {}).items()}
    for rule in rules or []:
        src, dst = str(rule.get("from") or "").strip(), str(rule.get("to") or "").strip()
        damping = float(rule.get("damping") if rule.get("damping") is not None else 1.0)
        offset = float(rule.get("offset") or 0.0)
        option = dst.removeprefix(f"{OPTIONS}.") if dst.startswith(f"{OPTIONS}.") else ""
        if option and src == RUN:
            carry.setdefault(OPTIONS, {})[option] = run_name
            continue
        if option or dst in CARRY_SETTINGS:
            if (value := _metric(run_name, src)) is None:
                raise ValueError(f"the run {run_name!r} has no {src!r} to carry into {dst}")
            (carry.setdefault(OPTIONS, {}) if option else carry)[option or dst] = value * damping + offset
            continue
        units = [(sheet, name, row[src]) for sheet, rows in static.items() for name, row in rows.items() if name in own.get(sheet, ()) and isinstance(row.get(src), (int, float))]
        if not units:
            raise ValueError(f"no unit of the run {run_name!r} has a result {src!r} to carry into {dst}")
        carry["adjustments"] += [{"sheet": sheet, "name": name, "column": dst, "op": "set", "value": value * damping + offset} for sheet, name, value in units]
    return carry


def refresh_results(flow: dict[str, Any]) -> dict[str, Any]:
    """Read back what became of the queued solves: a finished one gets the name of its stored run and its numbers. Changes and returns ``flow``."""
    for node in flow["nodes"]:
        for entry in (node.get("cache") or {}).values() if node["kind"] == "solve" else ():
            if not entry.get("jobId") or entry.get("status") not in ("queued", "running", "error"):
                continue
            item = run_queue.find_queue_item(entry["jobId"])
            if item is None:
                if entry["status"] != "error":
                    entry.update(status="error", error="The job is no longer in the queue, so its result is not known. Run the Flow again.")
            elif item.status == "done" and item.run_name:
                entry.pop("error", None)
                entry.update(status="done", runName=item.run_name, summary=run_summary(item.run_name), updatedAt=_now_iso())
            elif item.status in ("done", "error", "cancelled"):
                why = "The run was solved, but could not be stored." if item.status == "done" else f"The run was {'cancelled' if item.status == 'cancelled' else 'not solved'}."
                entry.update(status="error", error=item.error or why)
            else:
                entry.pop("error", None)
                entry["status"] = "running" if item.status == "running" else "queued"
    return flow


def _at_social_rate(summary: dict[str, Any], social_wacc: float) -> float | None:
    """The total cost with every capital charge annuitised at the social rate instead of the investor's; ``None`` when the run does not say its capital.

    Algorithm:
        $$ C^{soc} = C + \\sum_g K_g \\left( \\frac{c(r^{soc}, n_g)}{c(r_g, n_g)} - 1 \\right) $$
        ASCII: C_soc = C + sum_g K_g * (crf(r_soc, n_g) / crf(r_g, n_g) - 1)

        Symbols: C total cost [currency]; K_g capital charge of the units with rate r_g [1/yr] and lifetime n_g [yr]; crf the capital recovery
        factor (:func:`annuity_factor`).
    """
    total = summary.get("total_cost")
    groups = summary.get("capital")
    if groups is None and isinstance(summary.get("capital_cost"), (int, float)) and isinstance(summary.get("investor_wacc"), (int, float)):
        groups = [{"capex": summary["capital_cost"], "rate": summary["investor_wacc"], "lifetime": summary.get("lifetime")}]
    if groups is None or not isinstance(total, (int, float)):
        return None
    for group in groups:
        if group["rate"] == social_wacc:
            continue
        years = math.inf if group["lifetime"] is None else float(group["lifetime"])  # not stated = no end of life
        charged = annuity_factor(float(group["rate"]), years)
        if charged <= 0:
            return None
        total += group["capex"] * (annuity_factor(social_wacc, years) / charged - 1.0)
    return total


def evaluate_collect(
    flow: dict[str, Any],
    eval_node: dict[str, Any],
    variables: dict[str, Any],
    assumptions: dict[str, dict[str, Any]] | None = None,
    passes_of: Callable[[dict[str, Any]], list[str]] | None = None,
) -> dict[str, Any]:
    """Aggregate solved branches, re-annuitise at social WACC when set, and run checks. ``passes_of``: the passes a box went through; not given = all of its loop."""
    used_assumptions: dict[str, Any] = {}
    params = _resolve_params_with_bindings(eval_node, variables, assumptions or {}, used_assumptions)
    by_id = _node_map(flow)
    source_ids = _sources_of(flow, eval_node)

    social_wacc = number(params.get("socialWacc"), None)
    carbon_val = number(params.get("carbonValuationPrice"), None)
    checks_cfg = params.get("checks") or []

    rows: list[dict[str, Any]] = []
    for sid in source_ids:
        node = by_id[sid]
        cache = node.get("cache") or {}
        for iter_key in passes_of(node) if passes_of else _iterations_of_loop(_loop_of_node(flow, node)):
            if not (entry := cache.get(iter_key)):
                continue
            summary = entry.get("summary") or {}
            total_cost = summary.get("total_cost")
            emissions = summary.get("co2_emissions")
            social_cost = _at_social_rate(summary, float(social_wacc)) if isinstance(social_wacc, (int, float)) else total_cost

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
                    ok = entry.get("status") in ("done", "cached") and not summary.get("dryRun")
                elif ckind == "zero_unserved":
                    ok = summary.get("unserved_mwh") is not None and float(summary["unserved_mwh"]) <= 1e-6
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


class _Walk:
    """The boxes of a Flow in the order they run, with what the finished ones have handed on. Planning and running walk the same way."""

    def __init__(self, flow: dict[str, Any], assumptions: dict[str, dict[str, Any]], session_id: str | None) -> None:
        self.flow, self.assumptions = flow, assumptions
        self.project = project_inputs(session_id) if session_id is not None else None
        self.by_id = _node_map(flow)
        self.variables: dict[str, Any] = {}
        #: The same by ``(box, name)``.
        self.given: dict[tuple[str, str], Any] = {}
        self.finished: set[tuple[str, str]] = set()
        self.carried: dict[tuple[str, str], dict[str, Any]] = {}
        #: What the stop rule of each convergence loop found so far: ``passes`` solved, the last ``change``, ``converged``, ``problem``.
        self.judged: dict[str, dict[str, Any]] = {}

    def passes(self, box: dict[str, Any]) -> list[str]:
        """The passes ``box`` goes through: those of its loop, up to the one in which the loop converged."""
        loop = _loop_of_node(self.flow, box)
        found = _iterations_of_loop(loop)
        state = self.judged.get(loop["id"]) if loop else None
        return found[:state["passes"]] if state and state["converged"] else found

    def pass_seen(self, box: dict[str, Any], iteration: str) -> str:
        """The pass of ``box`` that a reader in ``iteration`` sees: the same one, or the last one for a reader outside the loop."""
        found = self.passes(box) or ["default"]
        return iteration if iteration in found else found[-1]

    def entry(self, box: dict[str, Any], iteration: str) -> dict[str, Any]:
        return (box.get("cache") or {}).get(self.pass_seen(box, iteration)) or {}

    def _judge(self, loop: dict[str, Any], iteration: str) -> None:
        """Compare a pass whose solves are all done with the one before: the loop has converged when the metric of every solve box it is judged by moved by no
        more than the tolerance (:func:`relative_change`), or, where the metric is a change itself (``measure`` = value), is no more than the tolerance."""
        name, passes, solves = loop["loop"]["metric"], _iterations_of_loop(loop), _judged_of_loop(self.flow, loop)
        itself = loop["loop"]["measure"] == "value"
        at = passes.index(iteration)
        state = self.judged[loop["id"]] = {"passes": at + 1, "change": None, "converged": False, "problem": None, "dry": False}
        values: list[list[float | None]] = []
        for solve in solves:
            entries = [solve["cache"][i] for i in passes[max(at - (not itself), 0): at + 1]]
            if any(not e.get("runName") for e in entries):
                state["dry"] = True
                return
            if itself and not at:
                continue  # the first pass has none before it
            values.append([_metric_of_entry(e, name) for e in entries])
            if None in values[-1]:
                state["problem"] = f"{loop['name']}: the run of {solve['name']} has no {name!r} to settle on. Correct the metric (Flow > process list > Loop stop rule)."
                return
        if at:
            state["change"] = max(abs(v[0]) if itself else relative_change(*v) for v in values)
            state["converged"] = state["change"] <= loop["loop"]["tolerance"]

    def loops(self, needed: set[str]) -> list[dict[str, Any]]:
        """For each loop with a box among ``needed``: how a convergence loop ended or how far it is, and what the years of a yearly one changed."""
        inside = {loop["id"] for i in needed if (loop := _loop_of_node(self.flow, self.by_id[i]))}
        return [self._ended(g) if g["loop"]["mode"] == "convergence" else self._years(g) for g in self.flow["groups"] if g["id"] in inside]

    def _years(self, loop: dict[str, Any]) -> dict[str, Any]:
        entries = [(s.get("cache") or {}).get(i) or {} for i in _iterations_of_loop(loop) for s in _solves_of_loop(self.flow, loop)]
        return {"loopId": loop["id"], "name": loop["name"], "years": loop["loop"]["years"], "notes": list(dict.fromkeys(n for e in entries for n in e.get("yearNotes") or [])), "problem": None}

    def _ended(self, loop: dict[str, Any]) -> dict[str, Any]:
        stop, most = loop["loop"], loop["loop"]["maxIterations"]
        state = self.judged.get(loop["id"]) or {"passes": 0, "change": None, "converged": False, "problem": None, "dry": False}
        passes, change = state["passes"], state["change"]
        moved = "one pass has none before it to compare with" if change is None else f"{stop['metric']} is {change:.3g} in the last pass" if stop["measure"] == "value" \
            else f"{stop['metric']} changed by {change:.3g} of its size in the last pass"
        converged: bool | None = state["converged"]
        if state["problem"]:
            converged, message = None, state["problem"]
        elif state["dry"]:
            converged, message = None, "Not judged: a dry run has no result."
        elif converged:
            message = f"Converged after {passes} passes: {moved}, within the tolerance of {stop['tolerance']:g}."
        elif passes and passes == most:
            message = f"Not converged after {passes} pass(es), the highest number allowed: {moved}; the tolerance is {stop['tolerance']:g}. The results are those of the last pass."
        else:
            converged, message = None, f"{passes} pass(es) solved" + (f" of at most {most}" if most else "") + ": not decided yet."
        return {"loopId": loop["id"], "name": loop["name"], **{k: stop[k] for k in ("metric", "measure", "tolerance", "maxIterations")},
                "passes": passes, "change": change, "converged": converged, "problem": state["problem"], "message": message}

    def reads(self, node: dict[str, Any], iteration: str) -> list[tuple[dict[str, Any], str]]:
        """The solves ``node`` reads the result of."""
        if node["kind"] == "evaluate":
            return [(b, i) for sid in _sources_of(self.flow, node) for b in [self.by_id[sid]] for i in self.passes(b)]
        solve = _solve_above(self.flow, node) if node["kind"] in ("extract", "feedback") else None
        return [(solve, self.pass_seen(solve, iteration))] if solve else []

    def waits_for(self, node: dict[str, Any], iteration: str) -> list[str]:
        """The names of the boxes that ``node`` needs a result of and that have none yet."""
        path = _ancestors(self.flow, node["id"])
        need = [*self.reads(node, iteration), *((b, self.pass_seen(b, iteration)) for n in path for sf in n.get("sideFeeds") or [] for b in [self.by_id[sf["fromNodeId"]]])]
        for solve in (n for n in path if n["kind"] == "solve"):
            for box in _carries_of(self.flow, solve):
                passes = _iterations_of_loop(_loop_of_node(self.flow, box))
                if iteration in passes[1:]:
                    need.append((box, passes[passes.index(iteration) - 1]))
        loop = _loop_of_node(self.flow, node)
        if loop and loop["loop"]["mode"] == "convergence" and (at := _iterations_of_loop(loop).index(iteration)):
            need += [(s, _iterations_of_loop(loop)[at - 1]) for s in _solves_of_loop(self.flow, loop)]  # whether there is another pass is not known before
        return list(dict.fromkeys(b["name"] for b, i in need if (b["id"], i) not in self.finished))

    def resolve(self, node: dict[str, Any], iteration: str) -> dict[str, Any]:
        carry: dict[str, Any] = {}
        for step in _ancestors(self.flow, node["id"]):
            for key, value in self.carried.get((step["id"], iteration), {}).items():
                carry[key] = [*carry.get(key, []), *value] if key == "adjustments" else {**carry.get(key, {}), **value} if key == OPTIONS else value
        runs = [[b["id"], i, e.get("runName"), e.get("inputHash")] for b, i in self.reads(node, iteration) for e in [self.entry(b, i)]]
        return resolve_branch(self.flow, node["id"], iteration=iteration, variables={**self.variables, **self.given}, carried_state=carry, assumptions=self.assumptions, runs=runs, project=self.project)

    def is_cached(self, node: dict[str, Any], iteration: str, resolved: dict[str, Any]) -> bool:
        """Whether the box ran with these inputs. A check without a solve (dry run) is no result, unless the box itself asks for no more."""
        entry = (node.get("cache") or {}).get(iteration)
        return (
            isinstance(entry, dict) and entry.get("inputHash") == resolved["inputHash"] and entry.get("status") in ("done", "cached")
            and (not (entry.get("summary") or {}).get("dryRun") or bool(resolved["options"].get("dryRun")))
        )

    def finish(self, node: dict[str, Any], iteration: str) -> None:
        """Note that the box has its result, and hand on what it gives."""
        self.finished.add((node["id"], iteration))
        entry = (node.get("cache") or {}).get(iteration) or {}
        if node["kind"] == "extract" and entry.get("extracted") is not None:
            name = str(node["params"]["targetVar"])
            self.variables[name] = self.given[node["id"], name] = entry["extracted"]
        elif node["kind"] == "solve" and (loop := _loop_of_node(self.flow, node)) and loop["loop"]["mode"] == "convergence":
            if all((s["id"], iteration) in self.finished for s in _solves_of_loop(self.flow, loop)):
                self._judge(loop, iteration)
        elif node["kind"] == "feedback" and (solve := _taker(self.flow, node)):
            passes = _iterations_of_loop(_loop_of_node(self.flow, node))
            for later in passes[passes.index(iteration) + 1:][:1]:
                here = self.carried.setdefault((solve["id"], later), {"adjustments": []})
                given = entry.get("summary") or {}
                here["adjustments"] += [{**a, "box": node["name"]} for a in given.get("adjustments") or []]
                here.update({k: v for k, v in given.items() if k in CARRY_SETTINGS})
                if given.get(OPTIONS):
                    here[OPTIONS] = {**here.get(OPTIONS, {}), **given[OPTIONS]}


def _boxes_of(flow: dict[str, Any], target_node_ids: list[str] | None) -> set[str]:
    """The requested boxes with all their ancestors and side-feed dependencies; no target = every box.

    Raises:
        FlowValidationError: a requested box is not in the Flow.
    """
    by_id = _node_map(flow)
    if unknown := [str(i) for i in target_node_ids or [] if i not in by_id]:
        raise FlowValidationError(f"The Flow has no box {', '.join(unknown)}. Its boxes: {', '.join(by_id)}.")
    if not target_node_ids:
        return set(by_id)
    needed: set[str] = set()
    stack = list(target_node_ids)
    while stack:
        nid = stack.pop()
        if nid in needed:
            continue
        needed.add(nid)
        node = by_id[nid]
        stack.extend(_needs(flow, node))
        if node["kind"] == "solve":  # the next pass of a loop starts from what these hand over
            stack.extend(n["id"] for n in _carries_of(flow, node))
        if (loop := _loop_of_node(flow, node)) and loop["loop"]["mode"] == "convergence":  # the stop rule looks at all of them
            stack.extend(n["id"] for n in _solves_of_loop(flow, loop))
    return needed


def _waiting_in_a_circle(flow: dict[str, Any], needed: set[str]) -> list[str]:
    """The boxes that wait for one another and so would never run. All boxes of a convergence loop go through a pass together, so they count as one."""
    by_id = _node_map(flow)
    unit = {i: loop["id"] if (loop := _loop_of_node(flow, by_id[i])) and loop["loop"]["mode"] == "convergence" else i for i in needed}
    for of in ({i: i for i in needed}, unit):
        links: dict[str, set[str]] = {}
        for i in needed:
            links.setdefault(of[i], set()).update({of[d] for d in _needs(flow, by_id[i]) if d in of} - ({of[i]} if of[i] != i else set()))
        if found := circle(links):
            return [f"{', '.join(by_id[i]['name'] if i in by_id else _group_map(flow)[i]['name'] for i in found)} wait for one another, so none of them can run. "
                    "Remove one of the arrows between them (Box editor > Dashed value references)."]
    return []


def _deltas(flow: dict[str, Any], node: dict[str, Any], assumptions: dict[str, dict[str, Any]]) -> list[str]:
    if node["kind"] == "case":
        return cases.summary(boxes.case_of_node(flow, node)[1])
    return summarize_node_delta(node, assumptions)


def plan_flow(
    flow: dict[str, Any],
    *,
    target_node_ids: list[str] | None = None,
    force: bool = False,
    assumptions: dict[str, dict[str, Any]] | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Compute topological execution plan, representative deltas, and cached vs. stale status. ``waitsFor`` of a step names the boxes whose result it needs
    and that have none; ``waiting`` lists the boxes that the last run left for later because of it. With ``session_id``, a solve is stale also when the model
    or the Settings of that project changed since."""
    amap = assumptions or {}
    walk = _Walk(flow, amap, session_id)
    steps: list[dict[str, Any]] = []
    waiting: list[dict[str, Any]] = []
    needed = _boxes_of(flow, target_node_ids)
    for node, it in _passes(flow, needed):
        if it not in walk.passes(node):
            continue  # the loop converged before this pass
        loop_group = _loop_of_node(flow, node)
        resolved = walk.resolve(node, it)
        entry = (node.get("cache") or {}).get(it)
        waits = walk.waits_for(node, it)
        is_cached = not force and not waits and walk.is_cached(node, it, resolved)
        if waits and ((entry or {}).get("summary") or {}).get("waitsFor"):  # a run came to this box and left it for later
            waiting.append({"nodeId": node["id"], "name": node["name"], "iteration": it, "waitsFor": waits})
        if is_cached:
            walk.finish(node, it)
        step_entry: dict[str, Any] = {
            "nodeId": node["id"],
            "name": node["name"],
            "groupId": node["groupId"],
            "kind": node["kind"],
            "iteration": it,
            "loopId": loop_group["id"] if loop_group else None,
            "path": resolved["path"],
            "deltas": _deltas(flow, node, amap),
            "inputHash": resolved["inputHash"],
            "status": "cached" if is_cached else "stale",
            "waitsFor": waits,
            "runName": entry.get("runName") if isinstance(entry, dict) else None,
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
        "solves": {"total": sum(s["kind"] == "solve" for s in steps), "toRun": sum(s["kind"] == "solve" and s["status"] == "stale" for s in steps)},
        "cases": boxes.states(session_id, flow) if session_id is not None and any(n["kind"] == "case" for n in flow["nodes"]) else [],
        "variables": walk.variables,
        "loops": walk.loops(needed),
        "waiting": waiting,
        "steps": steps,
    }


def _payload_of(session_id: str, model: dict[str, Any], node: dict[str, Any], resolved: dict[str, Any], label: str, year: int | None) -> tuple[Any, dict[str, list[str]]]:
    """What a solve box submits: the edited model, as it is in ``year`` where the pass has one, and the project's own settings for all that no box
    states, checked as any submitted run is. With it, what the year changed (``yearNotes``) and what the cases have to say (``caseNotes``).

    Raises:
        FlowValidationError: the run would be refused; the message names the box and says why.
    """
    state = model_store.get_app_state(session_id)
    in_case = _state_in_case(state, resolved, lambda: model)
    scenario, options = _completed(state, resolved, lambda: model, runLabel=label)
    said: list[str] = []
    patched = apply_adjustments_to_model(model, resolved["adjustments"], resolved["co2Cap"], said)
    notes: list[str] = []
    if year is not None:
        try:
            patched, options, notes = in_year(patched, options, year)
        except ValueError as exc:
            raise FlowValidationError(f"{node['name']}: {exc}.") from exc
    try:
        payload = queue_submit.resolve_payload_model(RunPayload(sessionId=session_id, model=patched, scenario=scenario, options=options), in_case)
        queue_submit.refuse_invalid_model(payload)
    except HTTPException as exc:
        raise FlowValidationError(f"{node['name']}: {exc.detail}") from exc
    return payload, {k: v for k, v in (("yearNotes", notes), ("caseNotes", said)) if v}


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

    A solve is queued and takes its time, so one call goes as far as the results reach: a box that needs one that is not there yet is
    named in ``waiting``, and the next call goes on from there.

    Raises:
        FlowValidationError: a box needs a value that is not entered, or a solve would be refused; the message names the box. Nothing is queued then,
            and a dry run gives the same message.
    """
    amap = load_session_assumptions(session_id) if assumptions is None else assumptions
    refresh_results(flow)
    needed = _boxes_of(flow, target_node_ids)
    plan = plan_flow(flow, target_node_ids=target_node_ids, force=force, assumptions=amap, session_id=session_id)
    base_model = model_store.load_full_model(session_id) or {}
    stated = {i: _resolve_params_with_bindings(n, {}, amap, {}) for i, n in _node_map(flow).items() if i in needed}
    for node in flow["nodes"]:
        if node["kind"] == "case" and node["id"] in needed:
            modules.named(boxes.case_of_node(flow, node)[0]["module"], model_store.get_app_state(session_id))
    problems = missing_inputs(flow, needed) + years_without_a_pass(flow, needed)
    unknown = sorted({k for s in plan["steps"] for k, v in (s.get("resolvedAssumptions") or {}).items() if v == {"__missing__": True}})
    if unknown:
        problems.append(f"The assumption(s) {', '.join(unknown)} are used, but not in the table: add them in Flow > Assumptions.")
    else:
        problems += wrong_values(flow, needed, stated, base_model)
    problems += _waiting_in_a_circle(flow, needed)
    problems += [loop["problem"] for loop in plan["loops"] if loop["problem"]]
    if problems:
        raise FlowValidationError(" ".join(problems))
    if not dry_run and base_model:  # every solve is checked before the first one is queued
        _run_boxes(session_id, copy.deepcopy(flow), base_model, needed, amap, force=force, dry_run=True)
    return {"flow": flow, "dryRun": dry_run, **_run_boxes(session_id, flow, base_model, needed, amap, force=force, dry_run=dry_run), "plan": plan}


def _run_boxes(
    session_id: str, flow: dict[str, Any], base_model: dict[str, Any], needed: set[str], assumptions: dict[str, dict[str, Any]], *, force: bool, dry_run: bool,
) -> dict[str, Any]:
    """Walk through the boxes and write each one's outcome into its ``cache``."""
    walk = _Walk(flow, assumptions, session_id)
    submitted_jobs: list[dict[str, Any]] = []
    evaluations: list[dict[str, Any]] = []
    waiting: list[dict[str, Any]] = []

    for node, it in _passes(flow, needed):
        if it not in walk.passes(node):
            node["cache"].pop(it, None)  # the loop converged before this pass
            continue
        resolved = walk.resolve(node, it)
        waits = walk.waits_for(node, it)
        before = node["cache"].get(it) or {}
        if not force and not waits and walk.is_cached(node, it, resolved):
            walk.finish(node, it)
            continue
        noted: dict[str, Any] = {"inputHash": resolved["inputHash"], "updatedAt": _now_iso()}
        if waits and not dry_run:
            waiting.append({"nodeId": node["id"], "name": node["name"], "iteration": it, "waitsFor": waits})
            node["cache"][it] = {**noted, "status": "queued", "summary": {"waitsFor": waits}}
            continue
        if node["kind"] == "solve" and not force and before.get("jobId") and before.get("status") in ("queued", "running") and before.get("inputHash") == resolved["inputHash"]:
            continue  # already in the queue
        noted |= {"status": "done", "summary": _outcome(session_id, flow, base_model, walk, node, it, resolved, dry_run=dry_run)}
        summary = noted["summary"]
        if resolved.get("assumptions") and node["kind"] in ("solve", "evaluate", "base", "edit", "policy"):
            summary["resolvedAssumptions"] = resolved["assumptions"]
        if node["kind"] == "evaluate":
            evaluations.append(summary)
        if node["kind"] == "extract":
            noted["extracted"] = summary["value"]
        noted |= {k: said for k in ("yearNotes", "caseNotes") if (said := summary.pop(k, None))}
        if payload := summary.pop("payload", None):
            item, pos = run_queue.enqueue_payload(payload)
            submitted_jobs.append({"nodeId": node["id"], "iteration": it, "jobId": item.id, "position": pos, "label": payload.options["runLabel"]})
            noted |= {"status": "queued", "jobId": item.id}
            del noted["summary"]
        elif error := summary.pop("error", None):
            noted |= {"status": "error", "error": error}
        node["cache"][it] = noted
        if noted["status"] == "done":
            walk.finish(node, it)

    return {"submittedJobs": submitted_jobs, "waiting": waiting, "variables": walk.variables, "evaluations": evaluations, "loops": walk.loops(needed)}


def _outcome(
    session_id: str, flow: dict[str, Any], base_model: dict[str, Any], walk: _Walk, node: dict[str, Any], iteration: str, resolved: dict[str, Any], *, dry_run: bool,
) -> dict[str, Any]:
    """What one box gives: the ``summary`` of its cache entry, with ``payload`` for a run to queue and ``error`` for a box that failed."""
    kind, params = node["kind"], node.get("params") or {}
    dry = {"dryRun": True} if dry_run else {}
    if kind == "solve":
        if not base_model and not dry_run:
            return {"path": resolved["path"], "error": f"No model loaded in session {session_id!r}."}
        label = " / ".join([flow["name"], *resolved.get("cases", []), node["name"]]) + (f" [{iteration}]" if iteration != "default" else "")
        payload, said = _payload_of(session_id, base_model, node, resolved, label, _year_of(flow, node, iteration)) if base_model else (None, {})
        if payload is not None and not dry_run and not payload.options.get("dryRun"):
            return {"payload": payload, **said}
        return {"dryRun": True, **said, "path": resolved["path"], **{k: resolved[k] for k in ("scenario", "adjustments") if resolved[k] and not any("case" in a for a in resolved["adjustments"])}}
    if kind in ("extract", "feedback"):
        read = next(iter(walk.reads(node, iteration)), None)
        run_name = walk.entry(*read).get("runName") if read else None
        blank = {"source": params.get("source"), "value": None, "targetVar": params.get("targetVar")} if kind == "extract" else {}
        if dry_run:
            return {**dry, **blank, **({"value": RUN_TO_COME} if params.get("source") == RUN else {})}
        if not run_name:
            return {**blank, "error": f"The box {read[0]['name']!r} above it is a dry run, which has no result." if read else "There is no solve box above it to read."}
        if kind == "extract":
            found = extract_from_run(run_name, params)
            name = params.get("metric") if params.get("source") == "kpi" else params.get("source")
            return found if found["value"] is not None else {**found, "error": f"The run {run_name!r} has no {name!r}."}
        try:
            return apply_feedback_rules(run_name, params.get("rules") or [])
        except ValueError as exc:
            return {"error": f"Carry: {exc}."}
    if kind == "evaluate":
        loops = walk.loops(set(_sources_of(flow, node)))
        return {**evaluate_collect(flow, node, {**walk.variables, **walk.given}, assumptions=walk.assumptions, passes_of=walk.passes), **({"loops": loops} if loops else {}), **dry}
    return {"deltas": _deltas(flow, node, walk.assumptions)}
