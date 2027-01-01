"""What a Flow states that no box can use: each is named with its box and field before anything runs, as a part that is passed over looks like one that is done."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

component_schema = use("engine.component_schema")
component_sheets = use("engine.component_sheets")
number = use("utils.number")

Model = dict[str, list[dict[str, Any]]]

#: Settings of a run that a carry rule can write; any other ``to`` is a column of the units.
CARRY_SETTINGS = ("carbonPrice", "discountRate", "co2Cap")
#: ``from`` of a carry rule and source of an extract box: the name of the stored run, for an option that reads one.
RUN = "run"
#: A carry rule to ``options.<name>`` sets a run option of the next pass.
OPTIONS = "options"
_BOUND = ("assumptionKey", "assumptionTarget", "assumptionBindings")
#: The fields of each kind of box. Those of a solve box are the options of a run, which the submission checks.
FIELDS: dict[str, tuple[str, ...]] = {
    "base": ("snapshotStart", "snapshotEnd", "snapshotWeight"),
    "edit": ("adjustments", *_BOUND),
    "case": ("caseId",),
    "policy": ("co2Cap", "disableCo2Cap", "carbonPrice", "carbonPriceSchedule", "discountRate", "customDsl", "options", *_BOUND),
    "extract": ("source", "metric", "budgetName", "targetVar", "multiplier", "offset"),
    "feedback": ("rules", "toNodeId"),
    "evaluate": ("sourceNodeIds", "socialWacc", "carbonValuationPrice", "checks", *_BOUND),
}
NUMBERS: dict[str, tuple[str, ...]] = {
    "policy": ("co2Cap", "carbonPrice", "discountRate"), "solve": ("carbonPrice", "discountRate"),
    "extract": ("multiplier", "offset"), "evaluate": ("socialWacc", "carbonValuationPrice"),
}
#: The lists of a box: what one row of each is called, its fields, and those that hold a number.
ROWS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "adjustments": ("override", ("sheet", "column", "op", "value", "carrier", "name", "year", "assumptionKey"), ()),
    "rules": ("carry rule", ("from", "to", "damping", "offset"), ("damping", "offset")),
    "checks": ("check", ("kind", "limit"), ("limit",)),
}
CHECKS = ("optimal", "zero_unserved", "max_emissions")


def no_number(value: Any) -> bool:
    """Whether a stated value is no number. Blank is not stated."""
    return value is not None and value != "" and (isinstance(value, bool) or number(value, None) is None)


def _input_type(sheet: str, column: str) -> str | None:
    """The type of an input column of a component; ``None`` when PyPSA has no such input."""
    found = next((a for a in (component_schema(sheet) or {}).get("attributes", []) if a.get("attribute") == column and a.get("status") == "input"), None)
    return str(found.get("type") or "") if found else None


def refuse_column(sheet: str, column: str, rows: list[dict[str, Any]], value: Any) -> str | None:
    """Why ``column`` of ``sheet`` cannot be set to ``value``; ``None`` when it can."""
    kind = _input_type(sheet, column)
    if kind is None and not any(column in r for r in rows):
        return f"the sheet {sheet} has no column {column!r} and PyPSA has no such input. Check the name; to use a column of your own, add it to the sheet first."
    if kind is not None and (kind in ("float", "int", "integer", "series") or kind.startswith("static or ")) and no_number(value):
        return f"{sheet}.{column} holds numbers, and {value!r} is no number."
    return None


def _no_target(node: dict[str, Any], target: str) -> bool:
    return node["kind"] != "solve" and target.split(".")[0] not in FIELDS[node["kind"]]


def _of_box(node: dict[str, Any], params: dict[str, Any], model: Model) -> list[str]:
    """``params``: with the values of the assumptions in place."""
    kind, out = node["kind"], []
    fields = ", ".join(f for f in FIELDS.get(kind, ()) if f not in _BOUND)
    if unknown := [k for k in node["params"] if _no_target(node, k)]:
        out.append(f"has no field {', '.join(unknown)}. The fields of this kind of box: {fields}.")
    bound = node["params"].get("assumptionBindings")
    targets = [(f"the assumption {key!r}", str(to)) for to, key in (bound if isinstance(bound, dict) else {}).items()]
    targets += [("an arrow", sf["targetParam"]) for sf in node["sideFeeds"] if sf["targetParam"]]
    out += [f"{what} is to set {to!r}, which this kind of box does not have. Its fields: {fields}." for what, to in targets if _no_target(node, to)]
    if kind in ("edit", "solve") and node["params"].get("assumptionKey") and not node["params"].get("assumptionTarget"):
        out.append("has an assumptionKey without the field it is for. Name it in assumptionTarget, or use assumptionBindings.")
    out += [f"{key} is {params[key]!r}, which is no number." for key in NUMBERS.get(kind, ()) if no_number(params.get(key))]
    for key, (word, known, numbers) in ROWS.items():
        for i, row in enumerate(params.get(key) or [] if key in FIELDS.get(kind, ()) else [], start=1):
            if unknown := [k for k in row if k not in known]:
                out.append(f"{word} {i} has no field {', '.join(unknown)}. Its fields: {', '.join(known)}.")
            out += [f"{n} of {word} {i} is {row[n]!r}, which is no number." for n in numbers if no_number(row.get(n))]
            if key == "checks" and row.get("kind") and row["kind"] not in CHECKS:
                out.append(f"{word} {i} is {row['kind']!r}, which is not one of {', '.join(CHECKS)}.")
            to = str(row.get("to") or "").strip()
            if key == "rules" and str(row.get("from") or "").strip() == RUN and to and not to.startswith(f"{OPTIONS}."):
                out.append(f"{word} {i} carries the name of the run into {to!r}, which takes no name. Only an option of a run that reads a stored run does ({OPTIONS}.<name>).")
            elif key == "rules" and to and to not in CARRY_SETTINGS and not to.startswith(f"{OPTIONS}.") and not any(_input_type(s, to) is not None or any(to in r for r in model.get(s) or []) for s in component_sheets()):
                out.append(f"{word} {i} writes into {to!r}, which is neither a column of the units nor one of {', '.join(CARRY_SETTINGS)}, nor an option of the run ({OPTIONS}.<name>).")
    if kind == "feedback" and not params.get("rules"):
        out.append("has no carry rule, so it hands nothing on. Add one (Box editor > Add carry rule).")
    return out


def wrong_values(flow: dict[str, Any], node_ids: set[str], params: dict[str, dict[str, Any]], model: Model) -> list[str]:
    """One sentence for each part of the boxes ``node_ids`` that would be passed over. ``params``: of each box, with the assumptions in place."""
    by_id, groups, out = {n["id"]: n for n in flow["nodes"]}, {g["id"]: g for g in flow["groups"]}, []
    loops = {}
    for node in (n for n in flow["nodes"] if n["id"] in node_ids):
        out += [f"{node['name']}: {said}" for said in _of_box(node, params[node["id"]], model)]
        group = groups[node["groupId"]]
        loop = group if group["kind"] == "loop" else groups.get(group["parentLoopId"] or "")
        if loop:
            loops[loop["id"]] = loop
        above, cur = False, node["parentId"]
        while cur is not None:
            above, cur = above or by_id[cur]["kind"] == "solve", by_id[cur]["parentId"]
        if node["kind"] in ("extract", "feedback") and not above:
            out.append(f"{node['name']}: there is no solve box above it to read. Put it below one (Box editor > Parent branch).")
        if node["kind"] == "feedback" and not loop:
            out.append(f"{node['name']}: it carries results to the next pass of a loop, and it is in no loop. Move it into the loop.")
        to = str(node["params"].get("toNodeId") or "") if node["kind"] == "feedback" else ""
        if to and not (to in by_id and by_id[to]["kind"] == "solve" and loop and loop["id"] in (by_id[to]["groupId"], groups[by_id[to]["groupId"]]["parentLoopId"])):
            out.append(f"{node['name']}: it hands on to {to!r}, which is no solve box of its loop. Choose the box again (Box editor > Hands on to).")
        if gone := [str(i) for i in node["params"].get("sourceNodeIds") or [] if i not in by_id]:
            out.append(f"{node['name']}: it collects {', '.join(gone)}, which is no box of the Flow. Choose the boxes again (Box editor > Collected solve boxes).")
        if other := [by_id[i]["name"] for i in node["params"].get("sourceNodeIds") or [] if i in by_id and by_id[i]["kind"] != "solve"]:
            out.append(f"{node['name']}: it collects {', '.join(other)}, which is no solve box, so it has no result to collect.")
    for loop in loops.values():
        years = loop["loop"]["years"]
        if twice := sorted({y for y in years if years.count(y) > 1}):
            out.append(f"{loop['name']}: {', '.join(map(str, twice))} is given more than once. State each year of the loop once.")
        solves = {n["id"] for n in flow["nodes"] if n["kind"] == "solve" and loop["id"] in (n["groupId"], groups[n["groupId"]]["parentLoopId"])}
        if gone := [i for i in loop["loop"]["nodeIds"] if i not in solves]:
            out.append(f"{loop['name']}: its stop rule looks at {', '.join(gone)}, which is no solve box of the loop. Choose the boxes again, or none for all of them.")
        if loop["parentLoopId"]:
            out.append(f"{loop['name']}: it is a loop inside the loop {groups[loop['parentLoopId']]['name']}, which Flow does not run. Take it out of that loop.")
    return out


def circle(links: dict[str, set[str]]) -> list[str]:
    """The members of ``links`` (each with what it needs) that wait for one another; empty when all can run."""
    left = {k: set(v) & set(links) for k, v in links.items()}
    while True:
        needed = {d for v in left.values() for d in v}
        loose = {k for k, v in left.items() if not v or k not in needed}
        if not loose:
            return list(left)
        left = {k: v - loose for k, v in left.items() if k not in loose}
        if not left:
            return []
