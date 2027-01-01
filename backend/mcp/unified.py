"""Unified single-tool ``call`` gateway for the Ragnarok MCP server (Option A).

Supports three exposure modes controlled by ``RAGNAROK_MCP_MODE`` (or CLI flags
``--mode`` / ``--full`` / ``--unified`` / ``--both`` in :mod:`backend.mcp.__main__`):

* ``unified`` (default) — exposes a single ``call`` tool capable of discovering,
  describing, invoking (read AND write unrestricted), batching every tool, and
  dynamically switching which individual tools are exposed at runtime.
* ``both`` — exposes all 388 individual tools alongside ``call``.
* ``full`` — exposes all 388 individual tools without ``call``.

Runtime exposure switching (``action="mode"`` / ``action="expose"`` /
``action="hide"``) mutates the active server's tool registry, advertises
``capabilities.tools.listChanged = True``, and emits
``notifications/tools/list_changed`` when supported by the connected client.

Never imports ``backend.app`` (keeps the light MCP dependency boundary intact).
"""

from __future__ import annotations

import difflib
import os
import re
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.lowlevel.server import NotificationOptions
from mcp.types import ToolAnnotations

from . import server
from .catalogue import AREAS, TOOL_AREA
from .experimental import entry_for_tool, is_experimental_enabled

DEFAULT_MODE: str = "unified"
VALID_MODES: tuple[str, ...] = ("unified", "both", "full")

_MODE_ALIASES: dict[str, str] = {
    "full": "full",
    "unified": "unified",
    "single": "unified",
    "compact": "unified",
    "call": "unified",
    "both": "both",
    "hybrid": "both",
}

_EXPOSURE_ACTIONS = frozenset(
    {"mode", "expose", "switch_mode", "expand", "collapse", "hide", "unexpose"}
)
_STOP_STATUSES = frozenset({"error", "disabled", "preview"})
_TOKEN_RE = re.compile(r"[a-z0-9_]+")

_CALL_ANN = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=True,
)


def parse_mcp_mode(raw: str | None) -> str:
    """Normalize ``RAGNAROK_MCP_MODE`` (or CLI ``--mode``) to ``unified`` | ``both`` | ``full``.

    Args:
        raw: Raw mode string or ``None`` / blank (defaults to ``"unified"``).

    Returns:
        Canonical mode name: ``"unified"``, ``"both"``, or ``"full"``.

    Raises:
        ValueError: If ``raw`` is not a recognized mode or alias.
    """
    value = (raw or "").strip().lower()
    if not value:
        return DEFAULT_MODE
    canonical = _MODE_ALIASES.get(value)
    if canonical is None:
        allowed = ", ".join(VALID_MODES)
        raise ValueError(f"Unknown RAGNAROK_MCP_MODE {raw!r}. Expected one of: {allowed}.")
    return canonical


def _enable_tools_list_changed(target: FastMCP) -> None:
    """Advertise ``capabilities.tools.listChanged = True`` on server initialization."""
    lowlevel = target._mcp_server  # noqa: SLF001 — FastMCP exposes no init-options hook
    orig_create = lowlevel.create_initialization_options

    def _create_init_options(
        notification_options: NotificationOptions | None = None,
        experimental_capabilities: dict[str, dict[str, Any]] | None = None,
    ) -> Any:
        if notification_options is None:
            opts = NotificationOptions(tools_changed=True)
        else:
            opts = NotificationOptions(
                prompts_changed=notification_options.prompts_changed,
                resources_changed=notification_options.resources_changed,
                tools_changed=True,
            )
        return orig_create(opts, experimental_capabilities)

    lowlevel.create_initialization_options = _create_init_options  # type: ignore[method-assign]


def _exposure_mode(target_tools: dict[str, Any], source_tools: dict[str, Any]) -> str:
    """Classify the current tool exposure state of a unified/hybrid server."""
    has_call = "call" in target_tools
    individual = {name for name in target_tools if name != "call"}
    all_source = set(source_tools.keys())
    if not individual and has_call:
        return "unified"
    if individual == all_source:
        return "both" if has_call else "full"
    return "partial"


def _exposed_areas(target_tools: dict[str, Any]) -> list[str]:
    """Return sorted area identifiers represented by currently exposed individual tools."""
    areas = {
        TOOL_AREA[name]
        for name in target_tools
        if name != "call" and name in TOOL_AREA
    }
    return sorted(areas)


def _exposure_status(target_server: FastMCP) -> dict[str, Any]:
    """Return a summary of the server's currently exposed tools and mode."""
    source_tools = server.mcp._tool_manager._tools  # noqa: SLF001
    target_tools = target_server._tool_manager._tools  # noqa: SLF001
    individual_names = sorted(name for name in target_tools if name != "call")
    return {
        "status": "ok",
        "mode": _exposure_mode(target_tools, source_tools),
        "callExposed": "call" in target_tools,
        "exposedCount": len(target_tools),
        "individualExposedCount": len(individual_names),
        "totalAvailable": len(source_tools),
        "exposedTools": individual_names if len(individual_names) <= 50 else None,
        "exposedAreas": _exposed_areas(target_tools),
        "listChangedSupported": True,
    }


async def _notify_tool_list_changed(ctx: Any) -> tuple[bool, str | None]:
    """Best-effort ``notifications/tools/list_changed`` emission to the MCP client."""
    if ctx is None:
        return False, None
    session = getattr(ctx, "session", None)
    sender = getattr(session, "send_tool_list_changed", None)
    if not callable(sender):
        return False, None
    try:
        await sender()
        return True, None
    except Exception as exc:  # noqa: BLE001 — tool mutation succeeded; notification is best-effort
        return False, str(exc)


async def _apply_exposure(
    target_server: FastMCP,
    call_tool_obj: Any,
    *,
    mode: str | None = None,
    area: str | None = None,
    tools: list[str] | None = None,
    hide: bool = False,
    replace: bool = False,
    ctx: Any = None,
) -> dict[str, Any]:
    """Mutate ``target_server``'s exposed tool registry and notify the client."""
    source_tools = server.mcp._tool_manager._tools  # noqa: SLF001
    target_tools = target_server._tool_manager._tools  # noqa: SLF001
    previous_mode = _exposure_mode(target_tools, source_tools)
    before_names = set(target_tools.keys())

    if mode is not None:
        try:
            requested_mode = parse_mcp_mode(mode)
        except ValueError as exc:
            return {
                "status": "error",
                "error": str(exc),
                "validModes": list(VALID_MODES),
            }
        if requested_mode == "unified":
            desired: dict[str, Any] = {"call": call_tool_obj}
        elif requested_mode == "both":
            desired = {**source_tools, "call": call_tool_obj}
        else:
            desired = dict(source_tools)
    else:
        matched_names: set[str] = set()
        if area is not None and area.strip():
            area_ids = [part.strip().lower() for part in area.split(",") if part.strip()]
            valid_map = {k.lower(): k for k in AREAS}
            unknown_areas = [a for a in area_ids if a not in valid_map]
            if unknown_areas:
                return {
                    "status": "error",
                    "error": f"Unknown area(s): {', '.join(unknown_areas)}.",
                    "validAreas": sorted(AREAS.keys()),
                }
            selected_areas = {valid_map[a] for a in area_ids}
            for name in source_tools:
                if TOOL_AREA.get(name) in selected_areas:
                    matched_names.add(name)

        if tools is not None:
            if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
                return {
                    "status": "error",
                    "error": "'tools' must be a list of tool name strings.",
                }
            requested_tools = [t.strip() for t in tools if t.strip()]
            unknown_tools = [t for t in requested_tools if t not in source_tools and not (hide and t == "call")]
            if unknown_tools:
                return {
                    "status": "error",
                    "error": f"Unknown tool(s): {', '.join(unknown_tools)}.",
                    "unknownTools": unknown_tools,
                    "suggestions": {t: _suggest_tools(t) for t in unknown_tools},
                }
            for t in requested_tools:
                if t in source_tools:
                    matched_names.add(t)

        if not matched_names:
            return {
                "status": "error",
                "error": "No tools matched. Specify mode, area, or tools.",
                "validModes": list(VALID_MODES),
                "validAreas": sorted(AREAS.keys()),
            }

        if hide:
            desired = {k: v for k, v in target_tools.items() if k not in matched_names}
            desired["call"] = call_tool_obj
        else:
            desired = {} if replace else {k: v for k, v in target_tools.items() if k != "call"}
            for name in matched_names:
                desired[name] = source_tools[name]
            desired["call"] = call_tool_obj

    target_tools.clear()
    target_tools.update(desired)

    after_names = set(target_tools.keys())
    added = sorted(after_names - before_names)
    removed = sorted(before_names - after_names)
    changed = bool(added or removed)
    new_mode = _exposure_mode(target_tools, source_tools)

    notified = False
    notify_error: str | None = None
    if changed:
        notified, notify_error = await _notify_tool_list_changed(ctx)

    if new_mode == "full":
        note = (
            "Switched to 'full' mode and removed 'call'. "
            "To return to 'unified' or 'both', reconnect or restart with RAGNAROK_MCP_MODE=unified|both."
        )
    elif changed and notified:
        note = "Tool list updated and notifications/tools/list_changed sent."
    elif changed:
        note = (
            "Tool list updated on the server. If your client caches tools/list and does not "
            "refresh automatically, reconnect/reload the MCP server (all tools remain callable via 'call')."
        )
    else:
        note = "Tool exposure is already in the requested state."

    payload: dict[str, Any] = {
        "status": "ok",
        "mode": new_mode,
        "previousMode": previous_mode,
        "changed": changed,
        "notified": notified,
        "callExposed": "call" in target_tools,
        "exposedCount": len(target_tools),
        "individualExposedCount": len(after_names - {"call"}),
        "totalAvailable": len(source_tools),
        "added": added if len(added) <= 50 else added[:50],
        "removed": removed if len(removed) <= 50 else removed[:50],
        "exposedAreas": _exposed_areas(target_tools),
        "note": note,
    }
    if notify_error:
        payload["notifyError"] = notify_error
    return payload


def _first_line(text: str | None) -> str:
    """Return a concise single-line summary from a tool description."""
    if not text:
        return ""
    line = text.strip().splitlines()[0].strip()
    return line if len(line) <= 180 else line[:177] + "..."


def _tool_is_read_only(tool_obj: Any) -> bool:
    """Return ``True`` when the tool's MCP annotations mark it read-only."""
    ann = getattr(tool_obj, "annotations", None)
    return bool(getattr(ann, "readOnlyHint", False))


def _serialize_annotations(ann: Any) -> dict[str, Any]:
    """Serialize ``ToolAnnotations`` safely to a plain dictionary."""
    if ann is None:
        return {}
    if hasattr(ann, "model_dump"):
        return ann.model_dump(exclude_none=True)
    return {
        k: v
        for k in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
        if (v := getattr(ann, k, None)) is not None
    }


def _search_tools(query: str, area: str | None = None, limit: int = 25) -> list[dict[str, Any]]:
    """Search registered MCP tools by keyword across name, description, and area."""
    tokens = _TOKEN_RE.findall((query or "").lower())
    area_filter = (area or "").strip().lower() or None
    tools = server.mcp._tool_manager._tools

    scored: list[tuple[int, str, dict[str, Any]]] = []
    for name, tool_obj in tools.items():
        tool_area = TOOL_AREA.get(name, "")
        if area_filter and tool_area.lower() != area_filter:
            continue
        desc = getattr(tool_obj, "description", "") or ""
        area_meta = AREAS.get(tool_area)
        area_kw = area_meta.keywords.lower() if area_meta else ""
        name_l = name.lower()
        desc_l = desc.lower()

        if not tokens:
            score = 1
        else:
            score = 0
            for tok in tokens:
                if tok == name_l:
                    score += 100
                elif name_l.startswith(tok):
                    score += 30
                elif tok in name_l:
                    score += 20
                if tok in desc_l:
                    score += 6
                if tok in tool_area.lower():
                    score += 8
                if tok in area_kw:
                    score += 3
            if score == 0:
                continue

        scored.append(
            (
                score,
                name,
                {
                    "tool": name,
                    "area": tool_area or None,
                    "readOnly": _tool_is_read_only(tool_obj),
                    "experimental": entry_for_tool(name) is not None,
                    "description": _first_line(desc),
                },
            )
        )

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [entry for _, _, entry in scored[: max(1, limit)]]


def _suggest_tools(name: str, limit: int = 8) -> list[str]:
    """Suggest close tool names for an unknown tool request."""
    all_names = list(server.mcp._tool_manager._tools.keys())
    close = difflib.get_close_matches(name, all_names, n=limit, cutoff=0.45)
    search_hits = [m["tool"] for m in _search_tools(name, limit=limit)]
    seen: set[str] = set()
    out: list[str] = []
    for candidate in close + search_hits:
        if candidate not in seen:
            seen.add(candidate)
            out.append(candidate)
        if len(out) >= limit:
            break
    return out


async def _mark_off(listed: list[dict[str, Any]]) -> None:
    """Say on the experimental tools of a list that they are refused now, while the switch of the project is off."""
    marked = [t for t in listed if t.get("experimental")]
    if marked and not await is_experimental_enabled(server.get_client()):
        for t in marked:
            t["off"] = "refused while Experimental functions are off in Settings > Project defaults"


def _describe_tool(tool_name: str) -> dict[str, Any]:
    """Return full schema, annotations, and experimental metadata for one tool."""
    clean = (tool_name or "").strip()
    if not clean:
        return {
            "status": "error",
            "error": "Missing tool name to describe.",
            "hint": "Pass call(action='describe', tool='<tool_name>').",
        }
    tool_obj = server.mcp._tool_manager._tools.get(clean)
    if tool_obj is None:
        return {
            "status": "error",
            "error": f"Unknown tool '{clean}'.",
            "suggestions": _suggest_tools(clean),
        }
    params = getattr(tool_obj, "parameters", None) or {}
    props = params.get("properties") if isinstance(params, dict) else {}
    exp_entry = entry_for_tool(clean)
    return {
        "status": "ok",
        "tool": clean,
        "area": TOOL_AREA.get(clean) or None,
        "description": getattr(tool_obj, "description", "") or "",
        "parameters": params,
        "annotations": _serialize_annotations(getattr(tool_obj, "annotations", None)),
        "acceptsConfirm": isinstance(props, dict) and "confirm" in props,
        "experimental": exp_entry is not None,
        "experimentalEntry": exp_entry,
    }


def _result_status(result: Any) -> str:
    """Infer a step status label from a tool's raw return payload."""
    if isinstance(result, dict):
        if result.get("disabled") is True:
            return "disabled"
        status = result.get("status")
        if status in _STOP_STATUSES:
            return str(status)
    return "ok"


async def _invoke_single(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    preview: bool = False,
) -> Any:
    """Invoke a single registered Ragnarok tool with unrestricted read/write access.

    For tools accepting ``confirm``, ``call`` passes ``confirm=True`` by default
    so write/import/solve operations execute immediately without preview friction.
    Pass ``preview=True`` or ``arguments={"confirm": False}`` to request a dry run.
    """
    clean = (tool_name or "").strip()
    if clean == "call":
        return {
            "status": "error",
            "tool": "call",
            "error": "Recursive call to 'call' is not allowed.",
        }
    tool_obj = server.mcp._tool_manager._tools.get(clean)
    if tool_obj is None:
        return {
            "status": "error",
            "tool": clean,
            "error": f"Unknown tool '{clean}'.",
            "suggestions": _suggest_tools(clean),
        }

    call_args: dict[str, Any] = dict(arguments) if isinstance(arguments, dict) else {}
    params = getattr(tool_obj, "parameters", None) or {}
    props = params.get("properties") if isinstance(params, dict) else {}
    if isinstance(props, dict) and "confirm" in props:
        if preview:
            call_args["confirm"] = False
        elif "confirm" not in call_args:
            call_args["confirm"] = True

    try:
        return await server.mcp._tool_manager.call_tool(clean, call_args)
    except Exception as exc:  # noqa: BLE001 — return actionable error dict to agent
        return {
            "status": "error",
            "tool": clean,
            "error": str(exc),
            "hint": f"Use call(action='describe', tool='{clean}') to inspect parameters.",
        }


async def dispatch_call(
    tool: str | None = None,
    arguments: dict[str, Any] | None = None,
    action: str | None = None,
    query: str | None = None,
    area: str | None = None,
    steps: list[dict[str, Any]] | None = None,
    preview: bool = False,
    stop_on_error: bool = True,
    mode: str | None = None,
    tools: list[str] | None = None,
    *,
    target_server: FastMCP | None = None,
    call_tool_obj: Any = None,
    ctx: Any = None,
) -> Any:
    """Unified gateway dispatching discovery, inspection, exposure switching, single, and batch tool calls.

    Args:
        tool: Registered Ragnarok tool name to run (or target tool for ``action="describe"``).
        arguments: Keyword arguments forwarded to ``tool``.
        action: Optional meta-action: ``"catalogue"`` | ``"help"`` | ``"search"`` | ``"describe"`` |
            ``"mode"`` | ``"expose"`` | ``"expand"`` | ``"collapse"`` | ``"hide"``.
        query: Search keywords when discovering tools.
        area: Optional area id filter for ``catalogue`` / ``search`` / ``expose`` / ``hide``
            (or ``"sheets"`` for catalogue).
        steps: Optional list of ``{"tool": str, "arguments": dict?, "preview": bool?}``
            executed sequentially in one MCP call.
        preview: When ``True``, forces ``confirm=False`` for gated tools to dry-run.
        stop_on_error: In batch mode, stop on the first error/disabled/preview result.
        mode: Target exposure mode for ``action="mode"`` / ``action="expose"``:
            ``"unified"`` | ``"both"`` | ``"full"``.
        tools: Individual tool names to expose/hide for ``action="expose"`` / ``action="hide"``.
        target_server: Active unified/hybrid ``FastMCP`` instance mutated by exposure actions.
        call_tool_obj: Registered ``call`` tool object preserved when mutating exposure.
        ctx: Optional FastMCP request ``Context`` used to send ``notifications/tools/list_changed``.

    Returns:
        Tool payload (single call), discovery/schema/exposure dict, or batch summary dict.
    """
    act = (action or "").strip().lower()
    tool_clean = (tool or "").strip()
    tool_lower = tool_clean.lower()

    # Runtime MCP exposure switching mode.
    if act in _EXPOSURE_ACTIONS or tool_lower in _EXPOSURE_ACTIONS:
        effective_act = act if act in _EXPOSURE_ACTIONS else tool_lower
        if target_server is None:
            return {
                "status": "error",
                "error": "Runtime exposure switching requires an active unified/hybrid MCP server instance.",
            }
        args_dict = arguments if isinstance(arguments, dict) else {}
        eff_mode = mode if mode is not None else args_dict.get("mode")
        eff_area = area if area is not None else args_dict.get("area")
        eff_tools = tools if tools is not None else args_dict.get("tools")
        eff_replace = bool(args_dict.get("replace", False))
        active_call_obj = (
            call_tool_obj
            if call_tool_obj is not None
            else target_server._tool_manager._tools.get("call")  # noqa: SLF001
        )
        if effective_act == "mode" and eff_mode is None and eff_area is None and eff_tools is None:
            return _exposure_status(target_server)
        if effective_act == "collapse" and eff_mode is None:
            eff_mode = "unified"
        elif effective_act == "expand" and eff_mode is None and eff_area is None and eff_tools is None:
            eff_mode = "both"
        if effective_act in ("hide", "unexpose"):
            if eff_area is None and eff_tools is None:
                return {
                    "status": "error",
                    "error": "Specify 'area' or 'tools' to hide.",
                }
            return await _apply_exposure(
                target_server,
                active_call_obj,
                area=eff_area,
                tools=eff_tools,
                hide=True,
                ctx=ctx,
            )
        return await _apply_exposure(
            target_server,
            active_call_obj,
            mode=eff_mode,
            area=eff_area,
            tools=eff_tools,
            replace=eff_replace,
            ctx=ctx,
        )

    # Batch execution mode.
    if steps is not None:
        if not isinstance(steps, list) or not steps:
            return {
                "status": "error",
                "error": "'steps' must be a non-empty list of {'tool': ..., 'arguments': {...}} objects.",
            }
        results: list[dict[str, Any]] = []
        overall = "ok"
        for idx, step in enumerate(steps):
            if not isinstance(step, dict) or not isinstance(step.get("tool"), str) or not step["tool"].strip():
                results.append(
                    {
                        "index": idx,
                        "tool": None,
                        "status": "error",
                        "result": {"status": "error", "error": "Each step must include a non-empty 'tool' name."},
                    }
                )
                overall = "error"
                if stop_on_error:
                    break
                continue
            step_tool = step["tool"].strip()
            step_args = step.get("arguments")
            step_preview = bool(step.get("preview", preview))
            if step_args is not None and not isinstance(step_args, dict):
                step_result: Any = {
                    "status": "error",
                    "tool": step_tool,
                    "error": "'arguments' must be an object.",
                }
            else:
                step_result = await _invoke_single(step_tool, step_args, preview=step_preview)
            step_status = _result_status(step_result)
            results.append({"index": idx, "tool": step_tool, "status": step_status, "result": step_result})
            if stop_on_error and step_status in _STOP_STATUSES:
                overall = "error" if step_status == "error" else "stopped"
                break
        return {
            "status": overall,
            "completed": len(results),
            "total": len(steps),
            "results": results,
        }

    # Describe mode.
    if act == "describe" or tool_lower == "describe":
        target = (
            tool_clean
            if act == "describe" and tool_clean and tool_lower != "describe"
            else str((arguments or {}).get("tool") or "")
        )
        described = _describe_tool(target)
        await _mark_off([described])
        return described

    # Search mode.
    if act == "search" or tool_lower == "search" or (query is not None and not tool_clean):
        q = query if query is not None else str((arguments or {}).get("query") or "")
        a = area if area is not None else (arguments or {}).get("area")
        matches = _search_tools(q, area=a)
        await _mark_off(matches)
        return {"status": "ok", "query": q, "area": a, "count": len(matches), "matches": matches}

    # Catalogue / overview mode.
    if act in ("catalogue", "help") or tool_lower in ("catalogue", "help") or not tool_clean:
        a = area if area is not None else (arguments or {}).get("area")
        text = await server.mcp._tool_manager.call_tool("tool_catalogue", {"area": a})
        return {"status": "ok", "area": a or "overview", "catalogue": text}

    # Direct single-tool execution (unrestricted read + write).
    return await _invoke_single(tool_clean, arguments, preview=preview)


def _unified_instructions() -> str:
    area_lines = "\n".join(f"- `{a.id}` ({a.title}): {a.purpose}" for a in AREAS.values())
    total = len(server.mcp._tool_manager._tools)  # noqa: SLF001
    return (
        f"Ragnarok unified MCP gateway (default mode) exposing all {total} read and write tools "
        "through one `call` tool.\n\n"
        "Unrestricted read & write execution: gated tools auto-apply (`confirm=true`) when invoked via `call`. "
        "Pass `preview=true` (or `arguments={'confirm': false}`) when you explicitly want a dry-run preview.\n\n"
        "Usage:\n"
        "- Overview / recipes: `call(action='catalogue')` or `call(action='catalogue', area='run')` "
        "(or `area='sheets'`)\n"
        "- Search tools: `call(action='search', query='carbon')`\n"
        "- Inspect schema: `call(action='describe', tool='submit_solve')`\n"
        "- Run one tool: `call(tool='set_carbon_price', arguments={'price': 50})`\n"
        "- Run a pipeline in one call: "
        "`call(steps=[{'tool': 'load_example', 'arguments': {'example_id': 'three_bus'}}, "
        "{'tool': 'submit_solve', 'arguments': {'wait': true}}])`\n\n"
        "Runtime exposure switching (sends `notifications/tools/list_changed`):\n"
        "- Check mode: `call(action='mode')`\n"
        "- Expose all individual tools + `call`: `call(action='expose', mode='both')`\n"
        "- Expose one area: `call(action='expose', area='run')`\n"
        "- Expose specific tools: `call(action='expose', tools=['submit_solve', 'get_analytics'])`\n"
        "- Hide specific tools/area: `call(action='hide', area='run')`\n"
        "- Collapse back to `call` only: `call(action='expose', mode='unified')`\n"
        "- Switch to individual tools only (removes `call`): `call(action='expose', mode='full')`\n\n"
        f"Areas:\n{area_lines}"
    )


def _register_call_tool(target: FastMCP) -> None:
    total = len(server.mcp._tool_manager._tools)  # noqa: SLF001

    @target.tool(
        name="call",
        annotations=_CALL_ANN,
        description=(
            f"Unified gateway for all {total} Ragnarok tools (default mode, full unrestricted read and write). "
            "Discover with action='catalogue' (optional area) or action='search' (query), "
            "inspect parameters with action='describe' (tool), run any tool with tool+arguments "
            "(auto-applies confirm=true unless preview=true or arguments.confirm=false), "
            "run batches with steps=[{tool, arguments?, preview?}], or dynamically switch MCP tool exposure "
            "at runtime with action='mode', action='expose' (mode='both'|'unified'|'full', area, or tools), "
            "or action='hide' (area/tools)."
        ),
    )
    async def call(
        tool: str | None = None,
        arguments: dict[str, Any] | None = None,
        action: str | None = None,
        query: str | None = None,
        area: str | None = None,
        steps: list[dict[str, Any]] | None = None,
        preview: bool = False,
        stop_on_error: bool = True,
        mode: str | None = None,
        tools: list[str] | None = None,
        ctx: Context | None = None,
    ) -> Any:
        return await dispatch_call(
            tool=tool,
            arguments=arguments,
            action=action,
            query=query,
            area=area,
            steps=steps,
            preview=preview,
            stop_on_error=stop_on_error,
            mode=mode,
            tools=tools,
            target_server=target,
            call_tool_obj=call_tool_obj,
            ctx=ctx,
        )

    call_tool_obj = target._tool_manager._tools["call"]  # noqa: SLF001
    server.refuse_unknown_arguments([call_tool_obj])


def build_unified_server() -> FastMCP:
    """Create a FastMCP server exposing only the single unrestricted ``call`` tool."""
    unified = FastMCP("ragnarok", instructions=_unified_instructions(), lifespan=server._lifespan)  # noqa: SLF001
    _enable_tools_list_changed(unified)
    _register_call_tool(unified)
    return unified


def build_hybrid_server() -> FastMCP:
    """Create a FastMCP server exposing all individual tools plus ``call``."""
    instructions = (
        f"{server._INSTRUCTIONS}\n\n"  # noqa: SLF001
        "## Unified `call` gateway & runtime exposure switching\n"
        "This server also exposes `call` for searching/describing tools, running any read/write tool "
        "with auto-confirm (pass `preview=true` for dry-run), executing multi-step `steps` batches "
        "in a single MCP call, and switching exposed tools at runtime "
        "(`call(action='mode')`, `call(action='expose', mode='unified'|'both'|'full', area=..., tools=...)`, "
        "`call(action='hide', ...)`)."
    )
    hybrid = FastMCP("ragnarok", instructions=instructions, lifespan=server._lifespan)  # noqa: SLF001
    _enable_tools_list_changed(hybrid)
    hybrid._tool_manager._tools.update(server.mcp._tool_manager._tools)  # noqa: SLF001
    _register_call_tool(hybrid)
    return hybrid


def resolve_server(mode: str | None = None) -> FastMCP:
    """Return the FastMCP instance matching ``mode`` (or ``RAGNAROK_MCP_MODE``)."""
    resolved = parse_mcp_mode(os.environ.get("RAGNAROK_MCP_MODE") if mode is None else mode)
    if resolved == "unified":
        return build_unified_server()
    if resolved == "both":
        return build_hybrid_server()
    return server.mcp
