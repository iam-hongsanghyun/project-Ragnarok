"""Bifrost MCP server — Ragnarok's tool catalog for any MCP-capable agent.

Read-only tools run freely. Mutating / expensive / live-network tools are
"GATE" tools: under the ``RAGNAROK_MCP_AUTONOMY`` guard they return a *preview*
unless called with ``confirm=true`` (see ``_needs_confirm``). Build/transform
tools that the API returns *without persisting* are applied back into the
session here, so their effect shows up live in the Ragnarok web UI when it is on the same session.

This file holds what the tools share: the server object, the client, the annotations,
the confirm guard and the file paths. The tools are in ``tools/<part>/<function>.py``,
with the names of ``backend/<part>/<function>``.

Everything is a thin wrapper over the REST API via :class:`RagnarokClient`; nothing
here imports ``backend.app``.
"""

from __future__ import annotations

import functools
import inspect
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .catalogue import build_instructions
from .client import RagnarokAPIError, RagnarokClient
from .experimental import (
    attach_warning,
    disabled_response,
    entry_for_sheet,
    entry_for_study,
    entry_for_tool,
    experimental_run_uses,
    experimental_sheets,
    is_experimental_enabled,
    read_saved_run_options,
    refused_run,
)
from .tool_order import TOOL_ORDER

_INSTRUCTIONS = build_instructions()  # routing map + recipes, generated from catalogue.AREAS

# ── shared client (created in lifespan; lazily in tests / introspection) ────────
_client: RagnarokClient | None = None


def get_client() -> RagnarokClient:
    global _client
    if _client is None:
        _client = RagnarokClient()
    return _client


@asynccontextmanager
async def _lifespan(_server: FastMCP):
    global _client
    _client = RagnarokClient()
    try:
        yield {}
    finally:
        await _client.aclose()
        _client = None


mcp = FastMCP("ragnarok", instructions=_INSTRUCTIONS, lifespan=_lifespan)

_RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
# Shared annotation for in-session mutating tools (edits, transforms, model
# swaps). Live-network and physical-risk tools keep their own inline annotations.
_MUT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
)
# Writes one named setting or record: the same call twice gives the same state.
_EDIT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
# Puts work in the queue.
_SUBMIT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)
# Adds or changes rows of the working model.
_BUILD_ANN = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, openWorldHint=False
)


# ── autonomy guard ──────────────────────────────────────────────────────────────
def _autonomy() -> str:
    lvl = os.environ.get("RAGNAROK_MCP_AUTONOMY", "guided").lower()
    return lvl if lvl in ("auto", "guided", "manual") else "guided"


def _needs_confirm(cheap: bool) -> bool:
    """Whether a GATE tool must be called with confirm=true first.

    auto → never; manual → always; guided (default) → only non-cheap tools
    (imports, transforms, solves) — cheap in-session edits run.
    """
    lvl = _autonomy()
    if lvl == "auto":
        return False
    if lvl == "manual":
        return True
    return not cheap  # guided


def _preview(effect: str, would_send: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "preview",
        "effect": effect,
        "wouldSend": would_send,
        "autonomy": _autonomy(),
        "confirmHint": "Re-invoke this tool with confirm=true to apply.",
    }


def _gated_preview(preview: dict[str, Any]) -> dict[str, Any]:
    """``_preview`` for a tool whose preview is the backend's own dry run: its result, marked as a preview."""
    return {
        "status": "preview",
        "autonomy": _autonomy(),
        "confirmHint": "Re-invoke with confirm=true to apply.",
        **preview,
    }


def _outcome(effect: str, args: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    """The preview of a transform that was computed but not written: its counts, without the model."""
    return {**_preview(effect, args), "result": {k: v for k, v in resp.items() if k != "model" and v is not None}}


async def _apply_model(client: RagnarokClient, resp: dict[str, Any]) -> dict[str, Any]:
    """Write the model a transform returned into the session."""
    await client.save_model(resp["model"])
    return {"status": "applied", "before": resp.get("before"), "after": resp.get("after")}


# ══════════════════════════════════════════════════════════════════════════════
# File export / import: where a tool writes and reads files (project, model and run
# export, plugin packages, master).
# Files land on / are read from the MCP server process's filesystem (the embedded
# agent's sandboxed workdir; for a stdio client, the client machine). Set
# RAGNAROK_MCP_FILE_DIR to redirect the default directory.
# ══════════════════════════════════════════════════════════════════════════════
_FILE_DIR = Path(os.environ.get("RAGNAROK_MCP_FILE_DIR", ".")).expanduser()
# Exports write a local artefact but leave the Ragnarok model untouched — safe to
# run freely (classified read-only in the agent's approval policy).
_EXPORT_ANN = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


def _resolve_out(dest: str | None, default_name: str) -> Path:
    """Resolve an export destination path (relative → under _FILE_DIR); a
    directory (or trailing-slash) target gets default_name appended."""
    p = Path(dest).expanduser() if dest else _FILE_DIR / default_name
    if not p.is_absolute():
        p = _FILE_DIR / p
    if p.is_dir() or (dest is not None and dest.endswith(("/", os.sep))):
        p = p / default_name
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _resolve_in(path: str) -> Path:
    """Resolve an import source path (relative → under _FILE_DIR)."""
    p = Path(path).expanduser()
    return p if p.is_absolute() else _FILE_DIR / p


# The tools, one file per feature. The files import the shared parts above, so this stays at the end.
from .tools import catalogue as _tool_catalogue  # noqa: F401
from .tools.plugins import extensions  # noqa: F401
from .tools.app import journal  # noqa: F401
from .tools.run import run_settings  # noqa: F401
from .tools.app import server, session  # noqa: F401
from .tools.settings import settings  # noqa: F401
from .tools.model import build  # noqa: F401
from .tools.demand import demand_forecast, ev_demand  # noqa: F401
from .tools.tools import forge, importers  # noqa: F401
from .tools.network import line_rating  # noqa: F401
from .tools.generation import maintenance  # noqa: F401
from .tools.tools import master  # noqa: F401
from .tools.model import model_check  # noqa: F401
from .tools.generation import outages  # noqa: F401
from .tools.demand import p2x  # noqa: F401
from .tools.model import piecewise  # noqa: F401
from .tools.app import composites as plants  # noqa: F401
from .tools.model import project_file, pypsa_io  # noqa: F401
from .tools.network import reduction  # noqa: F401
from .tools.model import sheets, temporal, temporal_cluster, workbook  # noqa: F401
from .tools.structure import market_baseline  # noqa: F401
from .tools.market import project_finance  # noqa: F401
from .tools.policy import annual_budgets, carbon_pricing, constraints, control_panel  # noqa: F401
from .tools.demand import demand_response  # noqa: F401
from .tools.policy import emissions  # noqa: F401
from .tools.demand import ev_fleet  # noqa: F401
from .tools.generation import expansion  # noqa: F401
from .tools.market import fuel_costs  # noqa: F401
from .tools.market import procurement as procurement_tables  # noqa: F401
from .tools.results import results  # noqa: F401
from .tools.analysis import studies  # noqa: F401
from .tools.analysis import physical_risk  # noqa: F401
from .tools.renewables import siting, siting_screening  # noqa: F401
from .tools.structure import chain  # noqa: F401
from .tools.run import flow as run_flow_tools, live, options, queue, scenarios  # noqa: F401
from .tools.results import store  # noqa: F401
from .tools.app import outages as chain_outages  # noqa: F401
from .tools.app import retirement  # noqa: F401
from .tools.app import expansion as expansion_room  # noqa: F401
from .tools.structure import market_dispatch, market_game  # noqa: F401
from .tools.market import company_rules  # noqa: F401
from .tools.structure import market_clock  # noqa: F401
from .tools.market import market_contracts, market_ledger  # noqa: F401
from .tools.policy import market_policies  # noqa: F401
from .tools.market import market_rules, market_tariffs  # noqa: F401
from .tools.app import capacity_limits as market_capacity_limits  # noqa: F401
from .tools.structure import market_price_outlook  # noqa: F401
from .tools.analysis import company  # noqa: F401
from .tools.demand import flexibility_value  # noqa: F401
from .tools.market import auction as market_studies  # noqa: F401
from .tools.results import reporting  # noqa: F401
from .tools.app import log  # noqa: F401
from .tools.app import hook_registry  # noqa: F401


def _wrap_experimental_tool(name: str, orig_fn: Any, entry: dict[str, Any]) -> Any:
    @functools.wraps(orig_fn)
    async def wrapped(*args: Any, **kwargs: Any) -> Any:
        if not await is_experimental_enabled(get_client()):
            return disabled_response(tool=name, entries=[entry])
        result = await orig_fn(*args, **kwargs)
        return attach_warning(result, [entry])

    return wrapped


async def _solve_uses(client: Any, given: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    """What the run would use. One that names its choice is without the saved switches that the choice has off, as ``list_run_choices`` says."""
    saved = await read_saved_run_options(client)
    if choice := given.get("run_choice"):
        with suppress(RagnarokAPIError):  # no choice of the list: the tool gives the reason of the app
            saved |= (await client.list_run_choices(choice.get("solve"), choice.get("with")))["options"]
    return [("", experimental_run_uses(given.get("options"), saved))]


async def _scenario_uses(client: Any, given: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    """What each saved scenario of the call would use; an unknown id is left to the tool's own error."""
    ids = [given["scenario_id"]] if given.get("scenario_id") else list(given.get("scenario_ids") or [])
    if not given.get("scenario_id"):
        known = [s["id"] for s in (await client.list_scenarios()).get("scenarios", [])]
        ids = [i for i in ids if i in known] or ([] if ids else known)
    saved = await read_saved_run_options(client)
    out = []
    for scenario_id in ids:
        body = await client.resolve_scenario(
            scenario_id, ui_options=given.get("solver_options"), carbon_schedule_id=given.get("carbon_schedule_id"),
            options_patch=given.get("options_patch"), run_label=None,
        )
        out.append((f" (scenario '{scenario_id}')", experimental_run_uses(body["options"], saved)))
    return out


async def _export_uses(client: Any, given: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    if not given.get("scenario_id"):
        return await _solve_uses(client, given)
    body = await client.resolve_scenario(given["scenario_id"])
    run_options = {**body["options"], **(given.get("options") or {})}
    return [(f" (scenario '{given['scenario_id']}')", experimental_run_uses(run_options, await read_saved_run_options(client)))]


async def _queue_item_uses(client: Any, given: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    """What a kept queue item would use: its options were completed when it was submitted, so saved settings add nothing."""
    item_id = given.get("item_id")
    item = next((j for j in (await client.get_queue()).get("jobs", []) if j.get("id") == item_id), {})
    on = item.get("optionsOn")
    if on is None:  # queued before the options were recorded: only the three flags of the card are known
        on = [key for flag, key in (("rolling", "rollingConfig"), ("pathway", "pathwayConfig"), ("chain", "chainRun")) if item.get(flag)]
    run_options: dict[str, Any] = dict.fromkeys((k for k in on if k != "chainSettings"), True)
    run_options["modelOverrides"] = [{"sheet": sheet} for sheet in item.get("overrideSheets") or []]
    return [(f" (queue item {item_id})", experimental_run_uses(run_options, {}))]


#: The tools that start a run (or build its problem) from options, and how to read what the run would use.
_RUN_TOOLS: dict[str, Any] = {
    "submit_solve": _solve_uses,
    "submit_scenario": _scenario_uses,
    "submit_scenarios": _scenario_uses,
    "export_lp": _export_uses,
    "rerun_queue_item": _queue_item_uses,
}


async def _model_uses(client: Any) -> list[Any]:
    """The sheets of experimental functions that have rows in the open project: the app refuses a run for them too, and one answer names everything."""
    names = [s["name"] for s in (await client.get_meta()).get("sheets") or [] if entry_for_sheet(s["name"]) and s.get("rowCount") != 0]
    model = {name: (await client.get_sheet_page(name)).get("rows") or [] for name in names}
    return [("rows", sheet, entry) for sheet, entry in experimental_sheets(model)]


def _wrap_run_tool(name: str, orig_fn: Any, uses_of: Any) -> Any:
    """Refuse a run that would use an experimental function while they are off; one refused scenario means none is queued.

    A run that uses none by its options goes to the app, which refuses it when a sheet of the model belongs to one.
    """
    signature = inspect.signature(orig_fn)

    @functools.wraps(orig_fn)
    async def wrapped(*args: Any, **kwargs: Any) -> Any:
        client = get_client()
        runs = [(where, uses) for where, uses in await uses_of(client, signature.bind(*args, **kwargs).arguments) if uses]
        if runs and not await is_experimental_enabled(client):
            if name != "rerun_queue_item":  # a queue item carries a model of its own
                rows = await _model_uses(client)
                runs = [(where, uses + rows) for where, uses in runs]
            refused = [refused_run(name, uses, where) for where, uses in runs]
            if len(refused) == 1:
                return refused[0]
            return {**refused_run(name, [u for _, uses in runs for u in uses], "".join(where for where, _ in runs)), "refused": refused}
        result = await orig_fn(*args, **kwargs)
        return attach_warning(result, [entry for _, uses in runs for _, _, entry in uses]) if runs else result

    return wrapped


def _wrap_get_study_result(orig_fn: Any) -> Any:
    @functools.wraps(orig_fn)
    async def wrapped(*args: Any, **kwargs: Any) -> Any:
        study = kwargs.get("study") if "study" in kwargs else (args[1] if len(args) > 1 else None)
        entry = entry_for_study(study) if isinstance(study, str) else None
        if entry is None:
            return await orig_fn(*args, **kwargs)
        if not await is_experimental_enabled(get_client()):
            return disabled_response(
                tool="get_study_result",
                entries=[entry],
                subject=f"Experimental study '{study}'",
            )
        result = await orig_fn(*args, **kwargs)
        return attach_warning(result, [entry])

    return wrapped


def _apply_experimental_guards() -> None:
    """Gate experimental tools (and experimental options/studies) behind ``showExperimental``."""
    tools = mcp._tool_manager._tools
    for name, tool in tools.items():
        if getattr(tool.fn, "_ragnarok_exp_guarded", False):
            continue
        entry = entry_for_tool(name)
        if entry is not None:
            wrapped = _wrap_experimental_tool(name, tool.fn, entry)
        elif name in _RUN_TOOLS:
            wrapped = _wrap_run_tool(name, tool.fn, _RUN_TOOLS[name])
        elif name == "get_study_result":
            wrapped = _wrap_get_study_result(tool.fn)
        else:
            continue
        wrapped._ragnarok_exp_guarded = True
        tool.fn = wrapped


def refuse_unknown_arguments(tools: Any) -> None:
    """An argument a tool does not have is refused by name. FastMCP would leave it out, and the tool would do something else than it was asked."""
    for tool in tools:
        arguments = tool.fn_metadata.arg_model
        if arguments.model_config.get("extra") != "forbid":
            arguments.model_config["extra"] = "forbid"
            arguments.model_rebuild(force=True)


def _put_in_list_order() -> None:
    """List the tools in the order of :data:`TOOL_ORDER`, whatever file they come from; tools it does not name come last."""
    tools = mcp._tool_manager._tools
    place = {name: i for i, name in enumerate(TOOL_ORDER)}
    ordered = sorted(tools.items(), key=lambda item: place.get(item[0], len(place)))
    tools.clear()
    tools.update(ordered)


_apply_experimental_guards()
refuse_unknown_arguments(mcp._tool_manager._tools.values())
_put_in_list_order()
