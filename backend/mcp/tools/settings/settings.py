"""Settings tools: saved app state, config reload and the API keys of the importers.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="Read every app setting the working project holds (its app state): {key: value} with values as the browser stores them (JSON strings). Keys include 'project_ragnarok_settings' (Settings), 'ragnarok:session:controls' (run controls: window, carbon price, constraints, the live scenario), 'ragnarok:fe-plugins:configs' and 'ui:be-plugin-cfg:<plugin>' (plugin settings), 'ragnarok:dashboard:...' and 'ui:card:...' (the results dashboard and its charts), 'ui:comparison:...', 'ui:screening:...' and 'ui:physical-risk...' (what those views show) and each module's own keys. prefix or keys narrows the answer; names_only=true lists the keys with the length of each value. To change how a run is set up use set_run_settings, which checks the values. null when no project is loaded.",
)
async def get_app_state(keys: list[str] | None = None, prefix: str | None = None, names_only: bool = False) -> Any:
    out = await get_client().get_app_state()
    state = out.get("state") if isinstance(out, dict) else None
    if not isinstance(state, dict):
        return out
    state = {k: v for k, v in state.items() if (keys is None or k in keys) and (prefix is None or k.startswith(prefix))}
    return {**out, "state": {k: len(str(v)) for k, v in state.items()} if names_only else state}


@mcp.tool(
    annotations=_MUT,
    description="Change the working project's app settings (see get_app_state for the keys). state = {key: value-string}; replace=false (default) merges these keys in and a null value removes a key; replace=true stores exactly this set. Open GUIs re-apply the settings at once. Values are the browser's strings: JSON-encode objects. Re-call with confirm=true to apply.",
)
async def set_app_state(state: dict[str, str | None], replace: bool = False, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(
            f"{'Replace' if replace else 'Update'} {len(state)} app setting(s) of the working project.",
            {"keys": sorted(state), "replace": replace},
        )
    return await get_client().set_app_state(state, replace=replace)


@mcp.tool(
    annotations=_MUT,
    description="Rebuild the cached PyPSA schema/config bundle (after the PyPSA package changed) without restarting the backend. Re-call with confirm=true to apply.",
)
async def reload_config(confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Rebuild the PyPSA schema/config bundle.", {})
    return await get_client().reload_config()


@mcp.tool(annotations=_RO, description="Names of the API keys the backend holds for importers (stored on the server or set in its environment). Values are never returned.")
async def list_import_secrets() -> Any:
    return await get_client().list_import_secrets()


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    description="Store an importer API key on the backend (name = entsoe_key, eia_key, ember_key, or another name a dataset lists under requires_secrets in list_importers); an empty value deletes it. Only pass a key the user gave you for this purpose — never echo it back. Re-call with confirm=true to apply.",
)
async def set_import_secret(name: str, value: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Store the API key {name!r} on the backend.", {"name": name, "value": "***"})
    return await get_client().put_import_secret(name, value)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    description="Remove a stored importer API key. Re-call with confirm=true to apply.",
)
async def delete_import_secret(name: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Delete the stored API key {name!r}.", {"name": name})
    return await get_client().delete_import_secret(name)


# Tool areas (see catalogue.py).
declare_areas({
    "get_app_state": "session",
    "set_app_state": "session",
    "reload_config": "session",
    "list_import_secrets": "data",
    "set_import_secret": "data",
    "delete_import_secret": "data",
})
