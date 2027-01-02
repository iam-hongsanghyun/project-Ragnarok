"""The price loop of Procurement: a Flow that solves the grid and the site in turns, written for the user, and what its passes found.

The loop is an ordinary loop of Flow, with its stop rule, its queue and its cache; nothing here runs anything. A pass is a run of the grid
(:func:`.grid.stand_in`) and a run of the site at its price (:func:`.grid.priced`). Flow hands on the names of the runs only.
"""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

from . import grid
from .tables import OPTION

mh = use("hook_registry.module_hooks")
run_store = use("history.run_store")
flow_store = None
with mh.part_may_be_absent():
    flow_store = use("flow.store")
    flow_engine = use("flow.engine")

METRIC = "procurement.market.change"
GROUPS = ("procurement-loop-base", "procurement-loop")
MODEL, GRID, PRICE, SITE, DRAW, BEFORE = (f"procurement-loop-{x}" for x in ("model", "grid", "price", "site", "draw", "before"))
MEANING = (
    "In the end point each side answers the last answer of the other: the plan is the cheapest at a price that this plan itself leads to, within the tolerance.",
    "It is no proof that the buyer uses its power over the price. The plan never counts on lowering the price by drawing less, and the cost of a plan that did could be lower.",
    "It is no proof that only one such point exists. Another damping, or another start, can end elsewhere.",
)
JUMPS = "The passes end at the highest number allowed and not at a settled price: the plan of the last pass is the answer to a price that this plan would change again. Where the draw goes back and forth, a damping below 1 can settle it."


def _box(name: str, title: str, kind: str, parent: str | None, group: str, order: int, params: dict[str, Any], feeds: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"id": name, "name": title, "kind": kind, "groupId": group, "parentId": parent, "order": order, "params": params, "sideFeeds": feeds or [], "cache": {}}


def _boxes() -> list[dict[str, Any]]:
    base, loop = GROUPS
    return [
        _box(MODEL, "Working model", "base", None, base, 0, {}),
        _box(GRID, "Grid with the site's draw", "solve", MODEL, loop, 0, {"options": {OPTION: {"enabled": False}, grid.OPTION: {"enabled": True}}}),
        _box(PRICE, "Price at the meter", "extract", GRID, loop, 1, {"source": "run", "targetVar": "grid_run"}),
        _box(SITE, "Site at that price", "solve", MODEL, loop, 2, {"options": {OPTION: {"enabled": True}}},
             [{"fromNodeId": PRICE, "varName": "grid_run", "targetParam": f"options.{OPTION}.gridRun"}]),
        _box(DRAW, "Draw to the next grid run", "feedback", SITE, loop, 3, {"toNodeId": GRID, "rules": [{"from": "run", "to": f"options.{grid.OPTION}.siteRun"}]}),
        _box(BEFORE, "This grid run to the next one", "feedback", GRID, loop, 4, {"toNodeId": GRID, "rules": [{"from": "run", "to": f"options.{grid.OPTION}.beforeRun"}]}),
    ]


def set_up(session_id: str, *, tolerance: float | None, most: int | None, damping: float | None) -> dict[str, Any]:
    """Write the loop into the Flow of the project. Other boxes stay, and a box of the loop that is there keeps what the user changed in it.

    Raises:
        ValueError: a value of the stop rule that is missing or cannot be used, by its name.
    """
    faults = []
    if tolerance is None:
        faults.append("tolerance is missing: the largest change of price and draw, as a share of their size, at which the loop has settled (0.01 = 1 %).")
    if most is None:
        faults.append("maxIterations is missing: the highest number of passes.")
    if tolerance is not None and not 0 <= tolerance < float("inf"):
        faults.append(f"tolerance is {tolerance:g}; it must be 0 or more.")
    if most is not None and most < 1:
        faults.append(f"maxIterations is {most}; it must be at least 1.")
    try:
        grid.damping_of({"damping": damping})
    except ValueError as exc:
        faults.append(str(exc))
    if faults:
        raise ValueError(" ".join(faults))
    if flow_store is None:
        raise ValueError("The price loop is a Flow, and the module of Flow (run/flow) is not here.")
    flow = flow_store.load_flow(session_id) if flow_store.has_saved_flow(session_id) else {"id": "flow-default", "name": "Price loop", "groups": [], "nodes": []}
    there, groups = {n["id"]: n for n in flow["nodes"]}, {g["id"]: g for g in flow["groups"]}
    base, loop = GROUPS
    if base not in groups:
        flow["groups"].append({"id": base, "name": "Price loop: model", "kind": "group"})
    if loop not in groups:
        groups[loop] = {"id": loop, "name": "Price loop: grid and site", "kind": "loop", "loop": {"mode": "convergence", "metric": METRIC, "measure": "value", "nodeIds": [SITE]}}
        flow["groups"].append(groups[loop])
    groups[loop]["loop"] = {**(groups[loop].get("loop") or {}), "tolerance": tolerance, "maxIterations": most}
    for box in _boxes():
        if box["id"] not in there:
            there[box["id"]] = box
            flow["nodes"].append(box)
    options = there[GRID]["params"].setdefault("options", {})
    options[grid.OPTION] = {k: v for k, v in {**(options.get(grid.OPTION) or {}), "damping": damping}.items() if v is not None}
    return flow_store.save_flow(session_id, flow)


# ── what the passes found ────────────────────────────────────────────────────

def _result(run: str | None, key: str) -> dict[str, Any] | None:
    found = run_store.get_run_analytics(run) if run and run_store.run_exists(run) else None
    return ((found or {}).get("result") or {}).get(key)


def _pass(number: int, at_grid: dict[str, Any], at_site: dict[str, Any]) -> dict[str, Any]:
    """One pass, from the two stored runs; a part that is not solved yet is ``None``."""
    grid_run, site_run = at_grid.get("runName"), at_site.get("runName")
    of_grid, of_site = _result(grid_run, grid.RESULT), _result(site_run, "procurement")
    market = (of_site or {}).get("market") or {}
    answers = {s["site"]: s for s in market.get("sites") or []}
    bills = {s["site"]: s for s in (of_site or {}).get("sites") or []}
    sites = [{
        "site": s["site"], "bus": s["bus"], "meanPrice": s["meanPrice"], "loadMwh": s["loadMwh"], "priceChange": s["priceChange"], "priceMoved": s["priceMoved"],
        **{k: (answers.get(s["site"]) or {}).get(k) for k in ("drawMwh", "outsideMwh", "answerMwh", "drawChange", "drawMoved", "change", "offers")},
        "cost": (bills.get(s["site"]) or {}).get("total"),
    } for s in (of_grid or {}).get("sites") or []]
    return {
        "pass": number, "gridRun": grid_run, "siteRun": site_run, "start": bool((of_grid or {}).get("start")), "gridStatus": at_grid.get("status"), "siteStatus": at_site.get("status"),
        "error": at_grid.get("error") or at_site.get("error"), "cost": (of_site or {}).get("total"), "change": market.get("change"), "sites": sites,
    }


def _end(passes: list[dict[str, Any]]) -> dict[str, Any]:
    """The last pass against the first: the same site, each time with its best plan at the price of that pass."""
    first, last = passes[0], passes[-1]
    plan = _result(last["siteRun"], "procurement") or {}
    begun = {s["site"]: s for s in first["sites"]}
    return {
        "siteRun": last["siteRun"], "gridRun": last["gridRun"], "cost": last["cost"], "firstCost": first["cost"],
        "costChange": None if last["cost"] is None or first["cost"] is None else last["cost"] - first["cost"],
        "sites": [{
            "site": s["site"], "bus": s["bus"], "meanPrice": s["meanPrice"], "firstMeanPrice": begun[s["site"]]["meanPrice"], "meanPriceChange": s["meanPrice"] - begun[s["site"]]["meanPrice"],
            "drawMwh": s["drawMwh"], "firstDrawMwh": begun[s["site"]]["drawMwh"], "cost": s["cost"], "firstCost": begun[s["site"]]["cost"],
        } for s in last["sites"] if s["site"] in begun],
        "plan": [{
            "site": s["site"], "total": s["total"],
            "offers": [{k: o.get(k) for k in ("offer", "mw", "energyMwh", "cost")} for o in s["offers"]],
            "equipment": [{k: e.get(k) for k in ("name", "size", "unit", "cost")} for e in s["equipment"]],
        } for s in plan.get("sites") or []],
    }


def read(session_id: str) -> dict[str, Any]:
    """The loop of the project: its inputs, how far it is, its passes and its end.

    ``state``: none (not set up), ready (no pass yet), running, next (the next step waits to be run), settled, not settled, error, changed (the model, the
    settings or the loop changed since the passes were solved).
    """
    if flow_store is None:
        raise ValueError("The price loop is a Flow, and the module of Flow (run/flow) is not here.")
    flow = flow_engine.refresh_results(flow_store.load_flow(session_id))
    boxes, groups = {n["id"]: n for n in flow["nodes"]}, {g["id"]: g for g in flow["groups"]}
    lost = [name for name in (MODEL, GRID, PRICE, SITE, DRAW, BEFORE) if name not in boxes]
    if lost or GROUPS[1] not in groups or not groups[GROUPS[1]].get("loop"):
        said = "No price loop is set up in this project." if GRID not in boxes and SITE not in boxes else f"The Flow of the project lacks boxes of the loop ({', '.join(lost) or GROUPS[1]}). Start the loop again to put them back."
        return {"state": "none", "message": said, "inputs": {"tolerance": None, "maxIterations": None, "damping": None}, "targets": [], "passes": [], "end": None, "notes": []}
    rule = groups[GROUPS[1]]["loop"]
    options = ((boxes[GRID]["params"].get("options") or {}).get(grid.OPTION)) or {}
    passes = []
    for i in range(1, (rule["maxIterations"] or 0) + 1):
        entries = [boxes[b]["cache"].get(f"iter-{i}") or {} for b in (GRID, SITE)]
        if not any(e.get("runName") or e.get("jobId") or e.get("error") for e in entries):
            break
        passes.append(_pass(i, *entries))
    plan = flow_engine.plan_flow(flow, target_node_ids=[SITE], assumptions=flow_engine.load_session_assumptions(session_id), session_id=session_id)
    loop = next(x for x in plan["loops"] if x["loopId"] == GROUPS[1])
    stale = any(s["status"] == "stale" and s["runName"] and not s["waitsFor"] and s["nodeId"] in (GRID, SITE) for s in plan["steps"])
    busy = any(e.get("jobId") and e.get("status") in ("queued", "running") for i in range(1, len(passes) + 1) for e in (boxes[b]["cache"].get(f"iter-{i}") or {} for b in (GRID, SITE)))
    error = next((p["error"] for p in passes if p["error"]), None)
    decided = loop["converged"] is not None and not stale
    state = "ready" if not passes else "running" if busy else "error" if error else "changed" if stale else "settled" if loop["converged"] else "not settled" if decided else "next"
    message = {
        "ready": "No pass is solved yet.", "error": error, "changed": "The model, the settings or the loop changed since these passes were solved. Start the loop again.",
    }.get(state) or loop["message"]
    ended = state in ("settled", "not settled")
    return {
        "state": state, "message": message, "inputs": {"tolerance": rule["tolerance"], "maxIterations": rule["maxIterations"], "damping": options.get("damping")},
        "targets": [SITE], "passes": passes, "end": _end(passes) if ended and all(p["sites"] for p in (passes[0], passes[-1])) else None,
        "notes": [] if not ended else list(MEANING) if state == "settled" else [JUMPS, *MEANING[1:]],
    }
