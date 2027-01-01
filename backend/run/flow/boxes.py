"""Modules and their cases as boxes of a Flow: list, add, copy, change, hang under others, delete, compare, and apply to the project.

A module is a group with ``module`` and ``cases``; a box of kind ``case`` in it (``params.caseId``) hangs one of its cases under another box. A case can hang in
several places and is stored once. Every function takes a Flow and returns a new one; only :func:`apply_to_project` writes into the project, and not into the Flow.
"""
from __future__ import annotations

import copy
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException

from backend import experimental
from backend.app.hook_registry.table import use

from . import cases as case_of
from .schema import FlowValidationError, default_flow, normalize_flow

mh = use("hook_registry.module_hooks")
model_store = use("session.model_store")
run_settings = use("scenarios.run_settings")
timeseries = use("session.timeseries")

Flow = dict[str, Any]
#: Boxes that a case can hang under: those that change what is solved, and no result.
ABOVE = ("base", "edit", "policy", "case")
#: The currency is one for the whole project, so no case has its own.
NOT_IN_A_CASE = ("currencyCode", "currencySymbol")
ALL = "all"


# ── modules ──────────────────────────────────────────────────────────────────

def registered() -> dict[str, Any]:
    """Every module that offers something to Flow, by its id."""
    return {m.module_id: m for hook in mh.hooks("flow_module") for m in [hook.fn()]}


def _choice_label(module: Any) -> str:
    """What is solved below it, in the words of the list of run choices where the modules register one, else by its own name."""
    found = [c for hook in (mh.hooks("run_choice") if "run_choice" in mh.KINDS else []) for c in hook.fn() if c.choice_id == module.solves]
    return found[0].label if found else module.label


def solve_choices() -> dict[str, tuple[str, str]]:
    """What a solve box can name: choice -> (the block of options that ``enabled`` switches on, its name)."""
    return {m.solves: (m.option, _choice_label(m)) for m in registered().values() if m.solves}


def listing(state: dict[str, str] | None) -> list[dict[str, Any]]:
    """The modules that the project can use, without the experimental ones while their switch is off."""
    shown = experimental.switch_is_on(state)
    return [{"id": m.module_id, "label": m.label, "sheets": list(m.sheets), "keys": {s: list(k) for s, k in m.keys.items()}, "settings": list(m.settings),
             "experimental": bool(m.entry), "solves": m.solves or None, "solvesLabel": _choice_label(m) if m.solves else None}
            for m in registered().values() if shown or not m.entry]


def module_named(module_id: str, state: dict[str, str] | None) -> Any:
    """Raises:
        FlowValidationError: there is no such module, or it is experimental and the switch of the project is off.
    """
    known = registered()
    if module_id not in known:
        raise FlowValidationError(f"There is no module {module_id!r} that Flow can use. Those that are there: {', '.join(known) or 'none'}.")
    if known[module_id].entry and not experimental.switch_is_on(state):
        raise FlowValidationError(experimental.function_refusal(known[module_id].entry))
    return known[module_id]


# ── finding ──────────────────────────────────────────────────────────────────

def _new_id(what: str) -> str:
    return f"{what}-{uuid.uuid4().hex[:8]}"


def node_of(flow: Flow, node_id: str) -> dict[str, Any]:
    found = next((n for n in flow["nodes"] if n["id"] == node_id), None)
    if found is None:
        raise FlowValidationError(f"The Flow has no box {node_id!r}. Its boxes: {', '.join(n['id'] for n in flow['nodes'])}.")
    return found


def module_box(flow: Flow, group_id: str | None) -> dict[str, Any]:
    """The box of a module; without an id the only one there is."""
    boxes = [g for g in flow["groups"] if g.get("module")]
    found = [g for g in boxes if g["id"] == group_id] if group_id else boxes
    if len(found) != 1:
        there = ", ".join(f"{g['id']} ({g['name']})" for g in boxes) or "none"
        raise FlowValidationError(f"The Flow has no module box {group_id!r}. Its module boxes: {there}." if group_id else f"State the module box (groupId). Those of the Flow: {there}.")
    return found[0]


def case_in(box: dict[str, Any], case_id: str) -> dict[str, Any]:
    """A case of a module box, by its id or its name."""
    found = [c for c in box["cases"] if c["id"] == case_id] or [c for c in box["cases"] if c["name"] == case_id]
    if len(found) != 1:
        raise FlowValidationError(f"{box['name']} has {'more than one' if found else 'no'} case {case_id!r}. Its cases: {', '.join(f'{c['id']} ({c['name']})' for c in box['cases'])}.")
    return found[0]


def placed(flow: Flow, box: dict[str, Any], case_id: str | None = None) -> list[dict[str, Any]]:
    """The boxes by which the cases of a module, or one of them, hang in the Flow."""
    return [n for n in flow["nodes"] if n["kind"] == "case" and n["groupId"] == box["id"] and case_id in (None, n["params"]["caseId"])]


def case_of_node(flow: Flow, node: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(module box, case)`` of a case box."""
    box = next(g for g in flow["groups"] if g["id"] == node["groupId"])
    return box, case_in(box, node["params"]["caseId"])


def _titles(flow: Flow, ids: list[str]) -> str:
    return ", ".join(f"{i} ({node_of(flow, i)['name']})" for i in ids)


def _path(flow: Flow, node_id: str | None) -> list[str]:
    out: list[str] = []
    while node_id is not None:
        out.insert(0, node_id)
        node_id = node_of(flow, node_id)["parentId"]
    return out


# ── adding ───────────────────────────────────────────────────────────────────

def _box(name: str, kind: str, group: str, parent: str | None, params: dict[str, Any], flow: Flow) -> dict[str, Any]:
    order = 1 + max((n["order"] for n in flow["nodes"] if n["groupId"] == group), default=-1)
    return {"id": _new_id("n"), "name": name, "kind": kind, "groupId": group, "parentId": parent, "order": order, "params": params, "sideFeeds": [], "cache": {}}


def _is_starter(flow: Flow) -> bool:
    """Whether nobody has changed the Flow that a project begins with."""
    plain = {**flow, "nodes": [{**n, "cache": {}} for n in flow["nodes"]]}
    return all(plain[k] == default_flow()[k] for k in ("groups", "nodes", "name"))


def _free_name(taken: list[str], stem: str) -> str:
    i = 1
    while f"{stem} {i}" in taken:
        i += 1
    return f"{stem} {i}"


def _solves_below(flow: Flow, node_id: str) -> list[dict[str, Any]]:
    return [n for n in flow["nodes"] if n["parentId"] == node_id and n["kind"] == "solve"]


def _solve_group(flow: Flow, after: str) -> str:
    """The group that new solve boxes go into: the first one with solve boxes below the group ``after``, or a new one under it."""
    at = next(i for i, g in enumerate(flow["groups"]) if g["id"] == after)
    solving = {n["groupId"] for n in flow["nodes"] if n["kind"] == "solve"}
    for group in flow["groups"][at + 1:]:
        if group["id"] in solving and group["kind"] == "group" and not group["parentLoopId"] and not group.get("module"):
            return group["id"]
    flow["groups"].insert(at + 1, {"id": _new_id("grp"), "name": "Solve", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None})
    return flow["groups"][at + 1]["id"]


def _hang(flow: Flow, box: dict[str, Any], case: dict[str, Any], parent: str, module: Any | None) -> None:
    """Hang a case under a box, with what is solved below it: the solve box that stood there, where it solves the same and no other case has it, else one of its own."""
    known = placed(flow, box)
    first = not any(n["parentId"] == parent for n in known)
    node = _box(case["name"], "case", box["id"], parent, {"caseId": case["id"]}, flow)
    flow["nodes"].append(node)
    solves = module.solves if module else ""
    if first and (moved := [s for s in _solves_below(flow, parent) if not solves or s["params"].get("solves") == solves]):
        for solve in moved:
            solve["parentId"] = node["id"]
        return
    alike = sorted((n for n in known if n["id"] != node["id"]), key=lambda n: n["parentId"] != parent)
    models = next((found for n in alike if (found := _solves_below(flow, n["id"]))), [])
    params = [(s["groupId"], s["params"]) for s in models] or [(_solve_group(flow, box["id"]), {"solves": solves} if solves else {})]
    for group, own in params:
        flow["nodes"].append(_box(f"Solve {case['name']}", "solve", group, node["id"], copy.deepcopy(own), flow))


def _under(flow: Flow, stated: list[str] | str | None, choices: list[str]) -> list[str]:
    """The boxes that a case is to hang under. ``choices``: those of the band above."""
    if stated == ALL:
        found = choices
    elif stated:
        found = list(dict.fromkeys(stated if isinstance(stated, list) else [stated]))
    elif len(choices) == 1:
        found = choices
    else:
        raise FlowValidationError(f"State what it hangs under (under): {_titles(flow, choices)}, or all of them (\"all\")." if choices else "The Flow has no box that a case can hang under. Add a base box first.")
    for i in found:
        if (kind := node_of(flow, i)["kind"]) not in ABOVE:
            raise FlowValidationError(f"{node_of(flow, i)['name']} is a {kind} box. A case hangs under one of: {', '.join(ABOVE)}.")
    return found


def _band(flow: Flow, group_id: str) -> list[str]:
    return [n["id"] for n in flow["nodes"] if n["groupId"] == group_id and n["kind"] in ABOVE]


def _blank_case(name: str) -> dict[str, Any]:
    return {"id": _new_id("case"), "name": name, "changes": [], "settings": {}, "kept": None}


def add_module(flow: Flow, module: Any, *, under: list[str] | str | None = None, name: str | None = None) -> tuple[Flow, dict[str, Any], dict[str, Any]]:
    """``(Flow, module box, its first case)``. The case follows the project. The Flow that a project begins with gives way: of it only the base box stays."""
    flow = copy.deepcopy(flow)
    base = next((n for n in flow["nodes"] if n["kind"] == "base"), None)
    if _is_starter(flow) and under in (None, ALL, base["id"], [base["id"]]):  # a user who names another of its boxes wants to keep it
        flow |= {"groups": [g for g in flow["groups"] if g["id"] == base["groupId"]], "nodes": [base]}
    with_boxes = [g["id"] for g in flow["groups"] if _band(flow, g["id"])]
    parents = _under(flow, under, _band(flow, with_boxes[-1]) if with_boxes else [])
    above = {node_of(flow, i)["groupId"] for i in parents}
    at = max(i for i, g in enumerate(flow["groups"]) if g["id"] in above)
    case = _blank_case(name or "Case 1")
    box = {"id": _new_id("mod"), "name": module.label, "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None, "module": module.module_id, "cases": [case]}
    flow["groups"].insert(at + 1, box)
    for parent in parents:
        _hang(flow, box, case, parent, module)
    return normalize_flow(flow), box, case


def add_case(flow: Flow, box_id: str | None, *, name: str | None = None, copy_of: str | None = None, under: list[str] | str | None = None) -> tuple[Flow, dict[str, Any], dict[str, Any]]:
    """A case that follows the project, or a copy of another with all its differences. It hangs where the copied one does, or where the user says."""
    flow = copy.deepcopy(flow)
    box = module_box(flow, box_id)
    names = [c["name"] for c in box["cases"]]
    if name and name in names:
        raise FlowValidationError(f"{box['name']} has a case {name!r} already. Give another name.")
    if copy_of:
        source = case_in(box, copy_of)
        case = {**copy.deepcopy(source), "id": _new_id("case"), "name": name or _free_name(names, f"{source['name']} copy")}
        there = [n["parentId"] for n in placed(flow, box, source["id"])]
    else:
        case = _blank_case(name or _free_name(names, "Case"))
        there = list(dict.fromkeys(n["parentId"] for n in placed(flow, box)))
    box["cases"].append(case)
    if not under and copy_of and there:
        parents = list(dict.fromkeys(there))
    elif not under and len(there) == 1:
        parents = there
    else:
        parents = _under(flow, under, _above(flow, box))
    module = registered().get(box["module"])
    for parent in parents:
        _hang(flow, box, case, parent, module)
    return normalize_flow(flow), box, case


def _above(flow: Flow, box: dict[str, Any]) -> list[str]:
    """The boxes of the bands that the cases of a module hang under."""
    bands = dict.fromkeys(node_of(flow, n["parentId"])["groupId"] for n in placed(flow, box) if n["parentId"])
    return [i for g in bands for i in _band(flow, g)]


def hang_under(flow: Flow, box_id: str | None, case_id: str, under: list[str] | str) -> Flow:
    """Hang a case under more boxes, or under all of the band above. Where it hangs already it stays as it is."""
    flow = copy.deepcopy(flow)
    box = module_box(flow, box_id)
    case = case_in(box, case_id)
    there = {n["parentId"] for n in placed(flow, box, case["id"])}
    for parent in _under(flow, under, _above(flow, box)):
        if parent in {i for n in placed(flow, box, case["id"]) for i in _path(flow, parent) if i == n["id"]}:
            raise FlowValidationError(f"{case['name']} cannot hang under itself.")
        if parent not in there:
            _hang(flow, box, case, parent, registered().get(box["module"]))
    return normalize_flow(flow)


def delete_case(flow: Flow, box_id: str | None, case_id: str) -> tuple[Flow, list[str]]:
    """``(Flow, the names of the boxes that went)``: the case, and everything that hangs below it, for that was solved with it. The last case takes the module box with it."""
    flow = copy.deepcopy(flow)
    box = module_box(flow, box_id)
    case = case_in(box, case_id)
    gone = {n["id"] for n in placed(flow, box, case["id"])}
    while more := {n["id"] for n in flow["nodes"] if n["parentId"] in gone} - gone:
        gone |= more
    names = [n["name"] for n in flow["nodes"] if n["id"] in gone]
    return without(flow, gone, {case["id"]}), names


def without(flow: Flow, gone: set[str], cases: set[str] | None = None) -> Flow:
    """The Flow without these boxes, and without the cases that hang nowhere any more and the module boxes that have none."""
    nodes = []
    for n in flow["nodes"]:
        if n["id"] in gone:
            continue
        n = {**n, "sideFeeds": [s for s in n["sideFeeds"] if s["fromNodeId"] not in gone]}
        if isinstance(n["params"].get("sourceNodeIds"), list):
            n["params"] = {**n["params"], "sourceNodeIds": [i for i in n["params"]["sourceNodeIds"] if i not in gone]}
        nodes.append(n)
    hanging = {n["params"]["caseId"] for n in nodes if n["kind"] == "case"}
    groups = [{**g, "cases": [c for c in g["cases"] if c["id"] in hanging and c["id"] not in (cases or ())]} if g.get("module") else g for g in flow["groups"]]
    return normalize_flow({**flow, "groups": [g for g in groups if not g.get("module") or g["cases"]], "nodes": nodes})


# ── what a case holds ────────────────────────────────────────────────────────

def settings_now(state: dict[str, str] | None, labels: list[str]) -> dict[str, Any]:
    """Every run setting, as a saved app state holds it."""
    return run_settings.read(state, labels)


def put_settings(state: dict[str, str] | None, steps: list[tuple[dict[str, Any], list[str]]], model: dict[str, Any], *, who: str) -> dict[str, str]:
    """The settings of the project with those of a case written into them, in memory.

    Raises:
        FlowValidationError: a value that the setting does not take.
    """
    out = dict(state or {})
    for values, reset in steps:
        try:
            out = run_settings.apply(out, values, labels=timeseries.snapshot_labels(model), step_hours=timeseries.step_hours_of(model), reset=reset)
        except HTTPException as exc:
            raise FlowValidationError(f"{who}: {exc.detail}") from exc
    return out


def _project(session_id: str) -> tuple[dict[str, Any], dict[str, str]]:
    return model_store.load_full_model(session_id) or {}, model_store.get_app_state(session_id) or {}


def _replaced(flow: Flow, box: dict[str, Any], case: dict[str, Any]) -> Flow:
    was = case_in(box, case["id"])["name"]
    groups = [{**g, "cases": [case if c["id"] == case["id"] else c for c in g["cases"]]} if g["id"] == box["id"] else g for g in flow["groups"]]
    mine = {n["id"] for n in placed(flow, box, case["id"])}
    nodes = [{**n, "name": case["name"]} if n["id"] in mine else {**n, "name": f"Solve {case['name']}"} if n["parentId"] in mine and n["name"] == f"Solve {was}" else n for n in flow["nodes"]]
    return normalize_flow({**flow, "groups": groups, "nodes": nodes})


def folded(session_id: str, flow: Flow, box: dict[str, Any], case: dict[str, Any], start: tuple[dict[str, Any], dict[str, str]], end: tuple[dict[str, Any], dict[str, str]],
           keys: list[str] | None = None) -> Flow:
    """The Flow with what was edited in a case: ``start`` is the case on the project and ``end`` the same after the edit, each ``(model, app state)``.

    ``keys``: the settings that were edited; without them those of the module. Others can move with them and are no edit.
    """
    module = registered().get(box["module"])
    project, state = _project(session_id)
    labels = timeseries.snapshot_labels(project)
    kept = [s for s in case_of.setting_steps({**case, "settings": {}})]
    base = settings_now(put_settings(state, kept, project, who=case["name"]), labels)
    keys = list(module.settings if module else ()) if keys is None else keys
    before, after = ({k: v for k, v in settings_now(s[1], labels).items() if k in keys} for s in (start, end))
    settings = case_of.fold_settings(case, base, before, after)
    return _replaced(flow, box, {**case, "changes": case_of.fold(module, case, project, start[0], end[0]), "settings": settings})


def change_case(
    session_id: str, flow: Flow, box_id: str | None, case_id: str, *, name: str | None = None, changes: list[dict[str, Any]] | None = None,
    settings: dict[str, Any] | None = None, reset: list[str] | None = None, take_back: list[dict[str, Any]] | str | None = None, keep: bool | None = None,
) -> tuple[Flow, str, str]:
    """``(Flow, module box, case)`` after a change of what the case holds. What is stated is done in this order: name, take back, keep or release, changes, settings.

    Raises:
        FlowValidationError: a part that cannot be done, and then none of it is.
    """
    box = module_box(flow, box_id)
    case = copy.deepcopy(case_in(box, case_id))
    module = registered().get(box["module"])
    if name is not None:
        if not name.strip() or any(c["name"] == name.strip() and c["id"] != case["id"] for c in box["cases"]):
            raise FlowValidationError(f"{box['name']} has a case {name!r} already. Give another name." if name.strip() else "Give the case a name.")
        case["name"] = name.strip()
    if take_back:
        case = case_of.taken_back(module, case, take_back)
    if keep is None and not changes and not settings and not reset:
        return _replaced(flow, box, case), box["id"], case["id"]
    project, state = _project(session_id)
    if keep is not None:
        if keep and module is None:
            raise FlowValidationError(f"The module {box['module']!r} is not in this Ragnarok, so its values cannot be kept.")
        labels = timeseries.snapshot_labels(project)
        case["kept"] = case_of.keep(module, project, settings_now(state, labels), datetime.now(UTC).isoformat(timespec="seconds")) if keep else None
    flow = _replaced(flow, box, case)
    if not changes and not settings and not reset:
        return flow, box["id"], case["id"]
    if said := [k for k in [*(settings or {}), *(reset or [])] if k in NOT_IN_A_CASE]:
        raise FlowValidationError(f"{', '.join(said)}: a project has one currency, so a case has none of its own.")
    start = case_of.on(module, project, case).model
    end = case_of.edited(module, start, changes or [])
    _check(module, project, start, end, changes or [])
    before = put_settings(state, case_of.setting_steps(case), project, who=case["name"])
    after = put_settings(before, [(settings or {}, reset or [])], project, who=case["name"])
    return folded(session_id, flow, box, case, (start, before), (end, after), [*(settings or {}), *(reset or [])]), box["id"], case["id"]


def _check(module: Any | None, project: dict[str, Any], start: dict[str, Any], end: dict[str, Any], changes: list[dict[str, Any]]) -> None:
    """Refuse a sheet and a column that nothing reads, and what the module calls wrong."""
    from .checks import component_sheets, refuse_column

    own = module.sheets if module else ()
    for change in changes:
        sheet = change["sheet"]
        if sheet not in project and sheet not in own and sheet not in component_sheets() and not case_of.is_series(sheet):
            raise FlowValidationError(f"The project has no sheet {sheet!r}, and no component of PyPSA is called so. Check the name.")
        if sheet in own or sheet.startswith("RAGNAROK_") or not isinstance(change.get("values"), dict):
            continue
        for column, value in change["values"].items():
            if said := refuse_column(sheet, column, start.get(sheet) or [], value):
                raise FlowValidationError(said)
    if module and module.check and (wrong := module.check(start, end)):
        raise FlowValidationError(" ".join(wrong))


def compare(session_id: str, flow: Flow, box_id: str | None, *, everything: bool = False) -> dict[str, Any]:
    """The project and every case of a module beside each other (:func:`.cases.compare`)."""
    box = module_box(flow, box_id)
    project, state = _project(session_id)
    labels = timeseries.snapshot_labels(project)
    settings = {c["id"]: settings_now(put_settings(state, case_of.setting_steps(c), project, who=c["name"]), labels) for c in box["cases"]}
    found = case_of.compare(registered().get(box["module"]), project, settings_now(state, labels), box["cases"], settings, everything=everything)
    return {"groupId": box["id"], "module": box["module"], "name": box["name"], **found}


def states(session_id: str, flow: Flow) -> list[dict[str, Any]]:
    """For each place a case hangs that has something to report: its ``problems`` (they keep a run from starting) and ``notes``, with the cases above it in place."""
    nodes = [n for n in flow["nodes"] if n["kind"] == "case"]
    if not any(c["changes"] or c["kept"] for g in flow["groups"] if g.get("module") for c in g["cases"]):
        return _gone_modules(flow, nodes)
    project = model_store.load_full_model(session_id) or {}
    known, out = registered(), _gone_modules(flow, nodes)
    for node in nodes:
        model = project
        for i in _path(flow, node["id"]):
            step = node_of(flow, i)
            if step["kind"] != "case":
                continue
            box, case = case_of_node(flow, step)
            done = case_of.on(known.get(box["module"]), model, case)
            model = done.model
            if i == node["id"] and (done.problems or done.notes):
                out.append({"nodeId": i, "groupId": box["id"], "caseId": case["id"], "name": case["name"], "problems": done.problems, "notes": done.notes})
    return out


def _gone_modules(flow: Flow, nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out, known = [], registered()
    for node in nodes:
        box, case = case_of_node(flow, node)
        if box["module"] not in known:
            out.append({"nodeId": node["id"], "groupId": box["id"], "caseId": case["id"], "name": case["name"], "notes": [],
                        "problems": [{"op": "module", "text": gone_module(box)}]})
    return out


def gone_module(box: dict[str, Any]) -> str:
    return f"The module {box['module']!r} is not in this Ragnarok, so its cases cannot be solved."


# ── to the project ───────────────────────────────────────────────────────────

def apply_to_project(session_id: str, flow: Flow, box_id: str | None, case_id: str) -> dict[str, Any]:
    """Write the differences of one case into the project, as an edit of the user. The case keeps what it stored; the project has the same now.

    Returns:
        ``{sheets, settings, notes}``: what was written.

    Raises:
        FlowValidationError: a change has no row in the project any more, so nothing is written.
    """
    box = module_box(flow, box_id)
    case = case_in(box, case_id)
    project, state = _project(session_id)
    if not project:
        raise FlowValidationError("No model is loaded in this session.")
    done = case_of.on(registered().get(box["module"]), project, case)
    if done.problems:
        raise FlowValidationError(f"{case['name']} was not applied. " + " ".join(p["text"] for p in done.problems))
    sheets = {s: rows for s, rows in done.model.items() if rows is not project.get(s) and case_of.diff(registered().get(box["module"]), project, done.model, [s])}
    steps = case_of.setting_steps(case)
    after = put_settings(state, steps, project, who=case["name"])
    keys = [k for k in state.keys() | after.keys() if state.get(k) != after.get(k)]
    series = {s: rows for s, rows in sheets.items() if case_of.is_series(s)}
    if series:
        model_store.merge_series_sheets(session_id, series)
    if static := {s: rows for s, rows in sheets.items() if s not in series}:
        model_store.merge_static_model(session_id, static)
    if keys:
        model_store.set_app_state(session_id, after)
        use("events.events_bus").publish(session_id, "session.appState", {"keys": sorted(keys)})
    return {"sheets": sorted(sheets), "settings": sorted({k for values, reset in steps for k in [*values, *reset]}) if keys else [], "notes": done.notes}


