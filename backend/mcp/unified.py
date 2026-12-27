"""Unified single-tool ``call`` gateway for the Ragnarok MCP server (Option A).

Supports three exposure modes controlled by ``RAGNAROK_MCP_MODE`` (or CLI flags
``--mode`` / ``--unified`` / ``--both`` in :mod:`backend.mcp.__main__`):

* ``full`` (default) — exposes all 372 individual tools unchanged.
* ``unified`` — exposes a single ``call`` tool capable of discovering,
  describing, invoking (read AND write unrestricted), and batching every tool.
* ``both`` — exposes all 372 individual tools alongside ``call``.

Never imports ``backend.app`` (keeps the light MCP dependency boundary intact).
"""

from __future__ import annotations

import difflib
import os
import re
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from . import server
from .catalogue import AREAS, TOOL_AREA
from .experimental import entry_for_tool

VALID_MODES: tuple[str, ...] = ("full", "unified", "both")

_MODE_ALIASES: dict[str, str] = {
    "full": "full",
    "unified": "unified",
    "single": "unified",
    "compact": "unified",
    "call": "unified",
    "both": "both",
    "hybrid": "both",
}

_STOP_STATUSES = frozenset({"error", "disabled", "preview"})
_TOKEN_RE = re.compile(r"[a-z0-9_]+")

_CALL_ANN = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=True,
)


def parse_mcp_mode(raw: str | None) -> str:
    """Normalize ``RAGNAROK_MCP_MODE`` (or CLI ``--mode``) to ``full`` | ``unified`` | ``both``.

    Args:
        raw: Raw mode string or ``None`` / blank (defaults to ``"full"``).

    Returns:
        Canonical mode name: ``"full"``, ``"unified"``, or ``"both"``.

    Raises:
        ValueError: If ``raw`` is not a recognized mode or alias.
    """
    value = (raw or "").strip().lower()
    if not value:
        return "full"
    canonical = _MODE_ALIASES.get(value)
    if canonical is None:
        allowed = ", ".join(VALID_MODES)
        raise ValueError(f"Unknown RAGNAROK_MCP_MODE {raw!r}. Expected one of: {allowed}.")
    return canonical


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
) -> Any:
    """Unified gateway dispatching discovery, inspection, single, and batch tool calls.

    Args:
        tool: Registered Ragnarok tool name to run (or target tool for ``action="describe"``).
        arguments: Keyword arguments forwarded to ``tool``.
        action: Optional meta-action: ``"catalogue"`` | ``"help"`` | ``"search"`` | ``"describe"``.
        query: Search keywords when discovering tools.
        area: Optional area id filter for ``catalogue`` / ``search`` (or ``"sheets"``).
        steps: Optional list of ``{"tool": str, "arguments": dict?, "preview": bool?}``
            executed sequentially in one MCP call.
        preview: When ``True``, forces ``confirm=False`` for gated tools to dry-run.
        stop_on_error: In batch mode, stop on the first error/disabled/preview result.

    Returns:
        Tool payload (single call), discovery/schema dict, or batch summary dict.
    """
    act = (action or "").strip().lower()
    tool_clean = (tool or "").strip()
    tool_lower = tool_clean.lower()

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
        return _describe_tool(target)

    # Search mode.
    if act == "search" or tool_lower == "search" or (query is not None and not tool_clean):
        q = query if query is not None else str((arguments or {}).get("query") or "")
        a = area if area is not None else (arguments or {}).get("area")
        matches = _search_tools(q, area=a)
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
    total = len(server.mcp._tool_manager._tools)
    return (
        f"Ragnarok unified MCP gateway exposing all {total} read and write tools through one `call` tool.\n\n"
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
        f"Areas:\n{area_lines}"
    )


def _register_call_tool(target: FastMCP) -> None:
    total = len(server.mcp._tool_manager._tools)

    @target.tool(
        name="call",
        annotations=_CALL_ANN,
        description=(
            f"Unified gateway for all {total} Ragnarok tools (full unrestricted read and write). "
            "Discover with action='catalogue' (optional area) or action='search' (query), "
            "inspect parameters with action='describe' (tool), run any tool with tool+arguments "
            "(auto-applies confirm=true unless preview=true or arguments.confirm=false), "
            "or run multiple tools sequentially with steps=[{tool, arguments?, preview?}]."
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
        )


def build_unified_server() -> FastMCP:
    """Create a FastMCP server exposing only the single unrestricted ``call`` tool."""
    unified = FastMCP("ragnarok", instructions=_unified_instructions(), lifespan=server._lifespan)
    _register_call_tool(unified)
    return unified


def build_hybrid_server() -> FastMCP:
    """Create a FastMCP server exposing all individual tools plus ``call``."""
    instructions = (
        f"{server._INSTRUCTIONS}\n\n"
        "## Unified `call` gateway\n"
        "This server also exposes `call` for searching/describing tools, running any read/write tool "
        "with auto-confirm (pass `preview=true` for dry-run), or executing multi-step `steps` batches "
        "in a single MCP call."
    )
    hybrid = FastMCP("ragnarok", instructions=instructions, lifespan=server._lifespan)
    hybrid._tool_manager._tools.update(server.mcp._tool_manager._tools)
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
