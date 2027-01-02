"""Flow tools: graphical project process, layered scenario tree, yearly feedback loops, and Import / Export.

Thin wrappers over ``/api/flow*`` via :class:`RagnarokClient`; nothing here imports ``backend.app``.
All tools in this module are marked **experimental** in ``backend/data/config/experimental.json``:
refused when ``showExperimental`` is off in Settings, and executed with a warning when on.
"""
from __future__ import annotations

import json
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import (
    _EDIT,
    _EXPORT_ANN,
    _MUT,
    _RO,
    _SUBMIT,
    _needs_confirm,
    _preview,
    _resolve_in,
    _resolve_out,
    get_client,
    mcp,
)


@mcp.tool(
    annotations=_RO,
    description=(
        "Read the working project's Flow (experimental): user-defined process groups (directories and yearly/convergence "
        "Loop containers), individual step/branch/Feedback boxes inside each group, dashed side-feed bindings, "
        "representative value deltas, the current cached vs. stale execution plan (plan.solves: how many solves it makes; plan.cases: what the cases of modules have to report; plan.waiting: the boxes that the last run left waiting, each with "
        "iteration and waitsFor, the boxes it needs a result of; plan.loops: how each loop ended or stands), and the project's "
        "RAGNAROK_Assumptions rows (assumptions) plus status summary (assumptionsSummary)."
    ),
)
async def get_flow() -> Any:
    return await get_client().get_flow()


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Save or replace the working project's Flow definition (experimental) in project.db (_app_state). "
        "flow holds {name, description, groups: [{id, name, kind: group|loop, collapsed, parentLoopId, loop}], "
        "nodes: [{id, groupId, parentId, order, name, kind: base|edit|policy|case|solve|extract|feedback|evaluate, "
        "params, sideFeeds}]}. A group with module and cases is the box of a module: change it with add_flow_module, add_flow_case and change_flow_case, and send it back here as it was read. "
        "A solve box with solves = the name of a run choice (solveChoices of list_flow_modules) solves that whatever the project has switched on. loop of a loop group is {mode: years, years: [2030, 2035]} or {mode: convergence, metric, tolerance, maxIterations}: "
        "the loop stops when metric (total_cost, co2_emissions, any KPI) of every solve box in it moved by no more than tolerance (relative) from one pass "
        "to the next, or after maxIterations passes; all three are required. Optional: measure = change (blank) or value (the metric is a change itself, and the loop stops when it is no more than tolerance, from the second pass on), nodeIds = the solve boxes that decide (blank = all); metric may be a path in the result such as procurement.market.change. "
        "In a yearly loop each solve takes the model of its year: units outside build_year and lifetime are off, the snapshots of that year are used where the "
        "model has them, else its snapshots stand for the year at the carbon price of the schedule for it; an override of an edit box with year: 2035 "
        "holds in that pass alone. An edit box holds adjustments: [{sheet, column, op: set|multiply|add, value, carrier, name, year}] (carrier, name of a row and year are optional); one that can change "
        "nothing (no such sheet, row or carrier, an empty cell to multiply or add to, no such column or PyPSA input, a word where a number belongs, a year that is not solved) is refused by run_flow with the box, sheet, row and column. So is every part of a box that could not be used: "
        "an unknown field, a feedback box outside a loop, an extract or feedback box without a solve box above it, a source of an evaluate box that is gone, boxes that wait for one another. "
        "params of base: snapshotStart, snapshotEnd, snapshotWeight; policy: co2Cap, disableCo2Cap, carbonPrice, carbonPriceSchedule, discountRate, customDsl, options; solve: options, dryRun, or any run option by its name; "
        "extract: source (run = the name of the stored run), metric, budgetName, targetVar, multiplier, offset; feedback: rules [{from, to, damping, offset}] (to = options.<name> sets a run option of the next pass, and from: run gives it the name of the run), toNodeId (another solve box of the same loop that takes them; blank = the one above); evaluate: sourceNodeIds, socialWacc, carbonValuationPrice, checks [{kind: optimal|zero_unserved|max_emissions, limit}]. "
        "sideFeeds: [{fromNodeId, varName, targetParam, multiplier, offset}] (targetParam may be a path such as options.loadSheddingCost). Nodes (edit, policy, solve, evaluate) may bind RAGNAROK_Assumptions via "
        "assumptionKey, assumptionBindings, ${assumption:<key>}, or @assumption:<key>. Open Flow screens refresh live."
    ),
)
async def save_flow(flow: dict[str, Any], confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(
            f"Save Flow {flow.get('name', 'Untitled')!r} ({len(flow.get('groups') or [])} groups, {len(flow.get('nodes') or [])} boxes).",
            {"name": flow.get("name"), "groups": len(flow.get("groups") or []), "nodes": len(flow.get("nodes") or [])},
        )
    return await get_client().save_flow(flow)


@mcp.tool(
    annotations=_RO,
    description=(
        "Preview the Flow execution plan without solving (experimental): resolves top-to-bottom branch inheritance, "
        "loop iterations (years or convergence steps), side-feed variable bindings, RAGNAROK_Assumptions bindings "
        "(assumptionKey, assumptionBindings, ${assumption:<key>}, @assumption:<key>; folded into inputHash), "
        "representative deltas, which boxes are already cached vs. stale (a solve is stale too when the model or a project setting it uses has changed since), in loops how each loop stands, and in waitsFor of each step the boxes "
        "whose result it still needs. Optional flow previews an unsaved Flow; "
        "target_node_ids narrows to one branch; an id that is not in the Flow is refused."
    ),
)
async def plan_flow(
    flow: dict[str, Any] | None = None,
    target_node_ids: list[str] | None = None,
    force: bool = False,
) -> Any:
    return await get_client().plan_flow(flow=flow, target_node_ids=target_node_ids, force=force)


@mcp.tool(
    annotations=_SUBMIT,
    description=(
        "Run stale boxes of the saved Flow (experimental): resolves RAGNAROK_Assumptions bindings into node params "
        "and inputHash (editing an assumption via set_assumptions invalidates downstream caches), queues PyPSA solves "
        "for solve boxes, extracts duals/KPIs for side-feed arrows, carries loop state from year t to t+1 via Feedback "
        "boxes, and evaluates Collect/Compare boxes (including social-WACC re-annuitisation and checks). A call goes as far as the results reach: "
        "'waiting' names the boxes that need a solve still in the queue; call again when it is done. 'loops' says for each convergence loop how many passes "
        "it took, the last change and whether it converged (false = maxIterations reached without settling), and for a yearly loop what each year changed (notes). dry_run=true "
        "checks without queueing solves and refuses with the same message as a run; force=true ignores cached hashes. Re-call with confirm=true to run."
    ),
)
async def run_flow(
    target_node_ids: list[str] | None = None,
    force: bool = False,
    dry_run: bool = False,
    confirm: bool = False,
) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            "Run the project Flow (queues PyPSA solves for stale solve boxes).",
            {"targetNodeIds": target_node_ids, "force": force, "dryRun": dry_run},
        )
    return await get_client().run_flow(target_node_ids=target_node_ids, force=force, dry_run=dry_run)


@mcp.tool(
    annotations=_EXPORT_ANN,
    description=(
        "Export the working project's Flow to a portable .flow.json file (experimental). include_model=false (default) "
        "exports a reusable Flow template without the workbook data; include_model=true bundles the working model for "
        "self-contained sharing. dest sets the output path (default <name>.flow.json)."
    ),
)
async def export_flow(dest: str | None = None, include_model: bool = False) -> Any:
    pkg = await get_client().export_flow(include_model=include_model)
    flow_name = str((pkg.get("flow") or {}).get("name") or "project").strip() or "project"
    safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in flow_name).strip("_") or "project"
    out = _resolve_out(dest, f"{safe}.flow.json")
    out.write_text(json.dumps(pkg, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "status": "exported",
        "path": str(out),
        "mode": pkg.get("mode"),
        "groups": len((pkg.get("flow") or {}).get("groups") or []),
        "nodes": len((pkg.get("flow") or {}).get("nodes") or []),
    }


@mcp.tool(
    annotations=_MUT,
    description=(
        "Import a .flow.json file into the working project (experimental). Replaces the project's Flow definition; "
        "set load_model=true to also load the bundled model when the file is a self-contained package. "
        "Re-call with confirm=true to apply."
    ),
)
async def import_flow(path: str, load_model: bool = False, confirm: bool = False) -> Any:
    src = _resolve_in(path)
    if not src.is_file():
        return {"error": f"Flow file not found: {src}"}
    try:
        package = json.loads(src.read_text(encoding="utf-8"))
    except ValueError as exc:
        return {"error": f"Invalid Flow JSON in {src}: {exc}"}
    if _needs_confirm(cheap=False) and not confirm:
        flow_meta = package.get("flow") if isinstance(package, dict) and isinstance(package.get("flow"), dict) else package
        return _preview(
            f"Import Flow from {src.name} (load_model={load_model}).",
            {
                "path": str(src),
                "name": flow_meta.get("name") if isinstance(flow_meta, dict) else None,
                "loadModel": load_model,
            },
        )
    return await get_client().import_flow(package, load_model=load_model)


def _said(answer: Any) -> Any:
    """The answer without the whole Flow: the module box that was changed, where its cases hang, and the plan in numbers."""
    if not isinstance(answer, dict) or "flow" not in answer:
        return answer
    flow, plan = answer["flow"], answer.get("plan") or {}
    group = next((g for g in flow["groups"] if g["id"] == answer.get("groupId")), None)
    places = [{"nodeId": n["id"], "caseId": n["params"]["caseId"], "under": n["parentId"], "solves": [s["id"] for s in flow["nodes"] if s["parentId"] == n["id"] and s["kind"] == "solve"]}
              for n in flow["nodes"] if group and n["groupId"] == group["id"]]
    return {**{k: v for k, v in answer.items() if k not in ("flow", "plan")}, "module": group, "places": places, "solves": plan.get("solves"), "toReport": plan.get("cases")}


@mcp.tool(
    annotations=_RO,
    description=(
        "List the modules whose inputs a Flow can hold cases of (experimental): every function of the app that takes something in, by its place in the menu. search = words that must all be in its name, its pages or its place in the menus (blank = all), as in the search of the + in the app. Of each: id, label, pages, its own sheets, its columns, rows and series in shared sheets, "
        "the columns that name a row (keys), its settings, and solves = what a new solve box below it solves. solveChoices = everything a solve box can solve. "
        "An input has one address, whichever module or case it is in: 'sheet / row / column', 'sheet / series', or 'setting' (a row that several columns name: 'a | b'); ' @ case' after it is the value in that case. "
        "A case is a set of differences from the project inside the Flow; the project itself is never changed by it."
    ),
)
async def list_flow_modules(search: str = "") -> Any:
    return await get_client().list_flow_modules(search)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Put a module into the project's Flow (experimental) as a box with one case that follows the project, and a solve box below it. module = an id of list_flow_modules. solves = what that box solves (an id of solveChoices there); blank = what the pages of the module solve where that is one thing, else the grid. "
        "under = ids of the boxes it hangs under (base, edit, policy or case), or [\"all\"] for every box of the band above; blank while there is only one. into = an empty group that the module takes; blank = a group of its own below what it hangs under. name = of the first case. "
        "An untouched starter Flow gives way to it, and a Flow without boxes gets a base box. Returns the module box with its cases, where they hang (places), and solves = how many solves the Flow makes."
    ),
)
async def add_flow_module(module: str, under: list[str] | None = None, name: str | None = None, solves: str | None = None, into: str | None = None) -> Any:
    return _said(await get_client().add_flow_module(module, _under(under), name, solves, into))


def _under(under: list[str] | None) -> list[str] | str | None:
    return "all" if under == ["all"] else under


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Add a case to a module box of the Flow (experimental): a new one that follows the project, or with copy_of (id or name) a copy of another with its differences. group_id may stay blank while the Flow has one module box. "
        "It hangs where the others do (a copy: where the copied one does); under = ids of other boxes, or [\"all\"]. Cases of several modules are never combined by themselves: what hangs under what is what you state."
    ),
)
async def add_flow_case(name: str | None = None, copy_of: str | None = None, under: list[str] | None = None, group_id: str | None = None) -> Any:
    return _said(await get_client().add_flow_case({"groupId": group_id, "name": name, "copyOf": copy_of, "under": _under(under)}))


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Change what a case of the Flow holds (experimental); the project stays as it is. case = id or name. "
        "values = {address: value}, such as {\"generators / gas1 / marginal_cost\": 60, \"loads-p_set / load1\": [one number for each snapshot], \"carbonPrice\": 50}; null is blank. The addresses may end in \" @ case\", and case may then stay blank. "
        "The same by sheet: "
        "changes = [{sheet, row, values: {column: value}}] changes or adds a row, {sheet, row, remove: true} removes one, {sheet, series, values: [one number for each snapshot]} does the same for a series. "
        "row is the name, or {column: value} where several columns name it, such as {\"tariff\": \"T\", \"line\": \"energy\"} (keys of list_flow_modules). A value of null is blank. Example: "
        "{\"sheet\": \"RAGNAROK_BuyOffers\", \"row\": \"ppa\", \"values\": {\"price\": 60}}. A value equal to that of the project is no difference and is not stored. "
        "settings = {run setting: value} (names of get_run_settings), reset = settings that are blank in the case. "
        "take_back = \"all\" or a list of addresses (a sheet, a row, a cell, a series, a setting) or of [{sheet, row, column}, {sheet, row}, {sheet, series}, {sheet}, {setting, field}]: from then on these follow the project again. "
        "keep = true fixes every value of the module as it is in the project now, false releases them. under hangs the case under more boxes ([\"all\"] = under all). new_name renames it."
    ),
)
async def change_flow_case(
    case: str | None = None,
    values: dict[str, Any] | None = None,
    changes: list[dict[str, Any]] | None = None,
    settings: dict[str, Any] | None = None,
    reset: list[str] | None = None,
    take_back: list[dict[str, Any] | str] | str | None = None,
    keep: bool | None = None,
    under: list[str] | None = None,
    new_name: str | None = None,
    group_id: str | None = None,
) -> Any:
    return _said(await get_client().change_flow_case({
        "groupId": group_id, "caseId": case or "", "name": new_name, "under": _under(under), "changes": changes, "values": values, "settings": settings, "reset": reset, "takeBack": take_back, "keep": keep,
    }))


@mcp.tool(
    annotations=_RO,
    description=(
        "Read the inputs of a module as rows, with the project and each case of the Flow beside each other (experimental). Only what differs; all=true adds the rest of what the module has. "
        "tables: for each sheet its rows with there (who has the row), and cells {column, project, cases: {case id: value}, stored (cases that hold a value of their own there), differs}. series: only their spread. settings: the run settings. values: the address of everything a case holds ('sheet / row / column @ case'), as change_flow_case takes them. "
        "cases[].problems = a row the project has renamed or removed, or another time axis: the run of that case is refused until it is taken back or entered again. cases[].notes = what does not stop it. "
        "The results are compared after run_flow with the tools that compare runs (compare_runs, for procurement compare_procurement_cases)."
    ),
)
async def compare_flow_cases(group_id: str | None = None, all: bool = False) -> Any:
    return await get_client().compare_flow_case({"groupId": group_id, "all": all})


@mcp.tool(
    annotations=_MUT,
    description=(
        "Delete a case from the Flow (experimental) with every box below it, also the cases of other modules that hang there; removed names them. The last case takes the module box with it. "
        "The project stays as it is. Re-call with confirm=true to apply."
    ),
)
async def delete_flow_case(case: str, group_id: str | None = None, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Delete the case {case!r} from the Flow, with every box below it.", {"case": case, "groupId": group_id})
    return _said(await get_client().delete_flow_case({"groupId": group_id, "caseId": case}))


@mcp.tool(
    annotations=_MUT,
    description=(
        "Write the differences of one case into the project (experimental): its rows, series and run settings. It is logged like any other edit and can be undone with it; the case keeps what it holds. "
        "Nothing else brings a case into the project. Refused while a row it changes is not in the project any more. Re-call with confirm=true to apply."
    ),
)
async def apply_flow_case(case: str, group_id: str | None = None, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Write the differences of the case {case!r} into the project.", {"case": case, "groupId": group_id})
    return (await get_client().apply_flow_case({"groupId": group_id, "caseId": case}))["applied"]


declare_areas({
    "get_flow": "run",
    "save_flow": "run",
    "plan_flow": "run",
    "run_flow": "run",
    "export_flow": "run",
    "import_flow": "run",
    "list_flow_modules": "run",
    "add_flow_module": "run",
    "add_flow_case": "run",
    "change_flow_case": "run",
    "compare_flow_cases": "run",
    "delete_flow_case": "run",
    "apply_flow_case": "run",
})
