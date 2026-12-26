"""Extension tools: plugins and third-party tab modules.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

A plugin is a small extension (importer / panel / analytics hook). A TAB MODULE is a whole Ragnarok tab (docs/module.md),
with the same reach a native tab has (read the model, submit solves, read analytics). Built-in modules are compiled into the
app and always shown; the tab-module tools manage the THIRD-PARTY ones, which live on the server under
``backend/data/modules/`` so they belong to the project.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _gated_preview, _needs_confirm, _preview, _resolve_in, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="List installed backend plugins (Python, run in the backend) and their ids/config. Plugins that run in the browser are in list_frontend_plugins and cannot be run from here. Run one with run_plugin_analysis (read-only analyze), run_plugin_transform (rewrite the model) or run_plugin_contribute (merge sheets/constraints).",
)
async def list_plugins() -> Any:
    return await get_client().list_plugins()


@mcp.tool(
    annotations=_RO,
    description="List third-party tab-modules installed on the server: id, label, area and order in the top menu, whether the tab is shown, and the package's files. A tab-module is a whole tab (see install_tab_module); plugins are separate — use list_plugins.",
)
async def list_tab_modules() -> Any:
    modules = await get_client().list_tab_modules()
    # Drop file BODIES from the listing — a module's source can be large and an
    # agent listing modules wants the inventory, not the code.
    out = []
    for m in (modules or {}).get("modules", []):
        manifest = m.get("manifest") or {}
        out.append({
            "id": manifest.get("id"),
            "label": manifest.get("label"),
            "description": manifest.get("description"),
            "area": manifest.get("area"),
            "order": manifest.get("order"),
            "entry": manifest.get("entry"),
            "enabled": m.get("enabled"),
            "files": sorted((m.get("files") or {}).keys()),
            "installedAt": m.get("installedAt"),
        })
    return {"modules": out}


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    ),
    description=(
        "Install a third-party tab-module from a DIRECTORY on this machine — it becomes a new tab in the web UI. "
        "The directory needs `tabmodule.json` ({id, label, hint?, description?, area?, order?, entry?}; area = the top menu that "
        "holds the tab: model, setup, results or risk, anything else goes under More) and a CommonJS entry "
        "file exporting `mount(el, ctx)`; ctx gives {apiBase, sessionId}, i.e. the whole Ragnarok HTTP API, so the "
        "module can read the model, submit solves and read analytics like a native tab. Installing the same id again "
        "updates it in place and keeps its shown/hidden state. Ids that collide with a core tab or a built-in module "
        "are refused."
    ),
)
async def install_tab_module(path: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Install the tab-module at {path} (adds a tab to the web UI).", {"path": path})
    installed = await get_client().install_tab_module(path)
    manifest = (installed or {}).get("manifest") or {}
    return {
        "status": "installed",
        "id": manifest.get("id"),
        "label": manifest.get("label"),
        "enabled": (installed or {}).get("enabled"),
        "files": sorted(((installed or {}).get("files") or {}).keys()),
        "hint": "The tab appears in the top menu of its area (More when it names none); reload the browser tab if it is already open.",
    }


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    ),
    description="Show or hide an installed tab-module's tab. Persisted on the server, so it survives a browser cache clear or an app update. Does not uninstall anything.",
)
async def set_tab_module_enabled(module_id: str, enabled: bool, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(
            f"{'Show' if enabled else 'Hide'} the {module_id!r} tab.",
            {"module_id": module_id, "enabled": enabled},
        )
    return await get_client().set_tab_module_enabled(module_id, enabled)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=True,
        openWorldHint=False,
    ),
    description="Uninstall a third-party tab-module: deletes its package directory on the server and removes its tab. The model, settings, run history and results are untouched.",
)
async def remove_tab_module(module_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Uninstall the tab-module {module_id!r} (deletes its files).", {"module_id": module_id})
    return await get_client().remove_tab_module(module_id)


@mcp.tool(
    annotations=_RO,
    description="Run an installed plugin's read-only analyze(result, config) hook and return its output — custom analyses, scenario comparisons. Pass run_name to analyse one stored run, as the screen does with the open run ('result' = your own result object instead). Pass 'runs' (stored-run names; more than the run setting limitCompareRuns, when set, are refused) for a cross-run/multiRun plugin. Enumerate plugins and their ids/config with list_plugins first. Does not change the model.",
)
async def run_plugin_analysis(
    plugin_id: str,
    config: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    runs: list[str] | None = None,
    run_name: str | None = None,
) -> Any:
    if run_name and result is None:
        result = (await get_client().get_analytics(run_name)).get("result") or {}
    return await get_client().run_plugin_analyze(plugin_id, config, result, runs)


@mcp.tool(
    annotations=_MUT,
    description="Run an installed plugin's transform(model, config) hook, which rewrites the working model and persists it. A first-class model-edit path for site-specific plugins. Use run_plugin_analysis for the read-only analyze hook; run_plugin_contribute to MERGE a plugin's sheets/constraints instead of replacing.",
)
async def run_plugin_transform(
    plugin_id: str, config: dict[str, Any] | None = None, confirm: bool = False
) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Run plugin transform {plugin_id!r} on the working model.", {"plugin": plugin_id, "config": config or {}})
    return await client.run_plugin_transform(plugin_id, config)


@mcp.tool(
    annotations=_MUT,
    description="Run an installed plugin's contribute(model, config) hook and MERGE its produced sheets + DSL constraints into the working model (additive, unlike transform which replaces).",
)
async def run_plugin_contribute(
    plugin_id: str, config: dict[str, Any] | None = None, confirm: bool = False
) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Merge plugin contribution {plugin_id!r} into the model.", {"plugin": plugin_id, "config": config or {}})
    return await client.run_plugin_contribute(plugin_id, config)


def _zip_dir(src: Path) -> bytes:
    """Zip a plugin/module directory in memory (its contents at the zip root)."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(src.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                zf.write(f, f.relative_to(src).as_posix())
    return buf.getvalue()


def _package_bytes(path: str) -> tuple[bytes, str] | dict[str, str]:
    """A .zip as-is, or a directory zipped on the fly; an error dict otherwise."""
    src = _resolve_in(path)
    if src.is_dir():
        return _zip_dir(src), f"{src.name}.zip"
    if src.is_file() and src.suffix.lower() == ".zip":
        return src.read_bytes(), src.name
    return {"error": f"expected a .zip file or a directory: {src}"}


@mcp.tool(annotations=_RO, description="One backend plugin's manifest: hooks, GUI config schema, actions and options sources.")
async def get_plugin(plugin_id: str) -> Any:
    return await get_client().get_plugin(plugin_id)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    description="Install (or update) a BACKEND plugin from a .zip or a directory on disk holding manifest.json + plugin.py. Installing runs the plugin's Python inside the backend, so only install code the user trusts. A file over the run setting limitUploadMb, when set, is refused. Re-call with confirm=true to apply.",
)
async def install_plugin(path: str, confirm: bool = False) -> Any:
    pkg = _package_bytes(path)
    if isinstance(pkg, dict):
        return pkg
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Install the backend plugin from {path} (runs its Python in the backend).", {"path": path})
    return await get_client().install_plugin(*pkg)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    description="Uninstall a backend plugin: deletes its directory and its uploaded data files. Re-call with confirm=true to apply.",
)
async def uninstall_plugin(plugin_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Uninstall the backend plugin {plugin_id!r} and its data files.", {"plugin_id": plugin_id})
    return await get_client().uninstall_plugin(plugin_id)


@mcp.tool(
    annotations=_RO,
    description="List the frontend plugins of the working project (JavaScript that runs in the browser, Plugins tab): id, name, version, description, entry file, and the length of each file. plugin_id returns that one with its manifest and code. They are saved in the project. Their settings are in get_app_state(keys=['ragnarok:fe-plugins:configs']).",
)
async def list_frontend_plugins(plugin_id: str | None = None) -> Any:
    return await get_client().list_frontend_plugins(plugin_id)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    description="Add a FRONTEND plugin to the working project from a .zip or a directory on disk holding module.json and its JavaScript entry file (docs/plugin.md); one with the same id is replaced. The first call always returns a preview: what the package holds and what it replaces. Re-call with confirm=true to apply. It then shows in the Plugins tab of open GUIs, but the browser runs its code only after the person allows it there. For plugin.py packages use install_plugin.",
)
async def install_frontend_plugin(path: str, confirm: bool = False) -> Any:
    pkg = _package_bytes(path)
    if isinstance(pkg, dict):
        return pkg
    if confirm:
        return await get_client().install_frontend_plugin(*pkg)
    return _gated_preview(await get_client().install_frontend_plugin(*pkg, dry_run=True))


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    description="Remove a frontend plugin from the working project; its settings stay. Re-call with confirm=true to apply.",
)
async def uninstall_frontend_plugin(plugin_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Remove the frontend plugin {plugin_id!r} from the working project.", {"plugin_id": plugin_id})
    return await get_client().uninstall_frontend_plugin(plugin_id)


@mcp.tool(
    annotations=_RO,
    description="Re-scan the plugins directory (picks up a plugin copied in by hand) and list the loaded backend plugins.",
)
async def refresh_plugins() -> Any:
    return await get_client().refresh_plugins()


@mcp.tool(annotations=_RO, description="List the data files uploaded to a backend plugin (referenced by name in its config).")
async def list_plugin_files(plugin_id: str) -> Any:
    return await get_client().list_plugin_files(plugin_id)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    description="Upload a data file from disk into a backend plugin's server-side store (e.g. the workbook a dashboard importer reads); reference it by name in the plugin config. A file over the run setting limitUploadMb, when set, is refused. Re-call with confirm=true to apply.",
)
async def upload_plugin_file(plugin_id: str, path: str, confirm: bool = False) -> Any:
    src = _resolve_in(path)
    if not src.is_file():
        return {"error": f"file not found: {src}"}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Upload {src.name} to plugin {plugin_id!r}.", {"plugin_id": plugin_id, "path": str(src)})
    return await get_client().upload_plugin_file(plugin_id, src.read_bytes(), src.name)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    description="Delete one uploaded data file from a backend plugin. Re-call with confirm=true to apply.",
)
async def delete_plugin_file(plugin_id: str, filename: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Delete {filename!r} from plugin {plugin_id!r}.", {"plugin_id": plugin_id, "filename": filename})
    return await get_client().delete_plugin_file(plugin_id, filename)


@mcp.tool(
    annotations=_RO,
    description="Ask a backend plugin for the choices of one of its dropdowns ('name' = the options source in its manifest), given the current config. Read-only on the model.",
)
async def get_plugin_options(plugin_id: str, name: str, config: dict[str, Any] | None = None) -> Any:
    return await get_client().plugin_options(plugin_id, name, config)


@mcp.tool(
    annotations=_MUT,
    description="Run a backend plugin's named action hook (a manifest 'action' button, e.g. 'Fill table') with a config; returns {ok, message, config?} where config is the patched form. Re-call with confirm=true to apply.",
)
async def run_plugin_action(
    plugin_id: str, hook: str, config: dict[str, Any] | None = None, confirm: bool = False
) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Run action {hook!r} of plugin {plugin_id!r}.", {"hook": hook, "config": config or {}})
    return await get_client().plugin_action(plugin_id, hook, config)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    description="Install a third-party tab-module from a .zip on disk (the zip form of install_tab_module, which takes a directory). A file over the run setting limitUploadMb, when set, is refused. Re-call with confirm=true to apply.",
)
async def install_tab_module_zip(path: str, confirm: bool = False) -> Any:
    src = _resolve_in(path)
    if not (src.is_file() and src.suffix.lower() == ".zip"):
        return {"error": f"expected a .zip file: {src}"}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Install the tab-module {src.name} (adds a tab to the web UI).", {"path": str(src)})
    return await get_client().install_tab_module_zip(src.read_bytes(), src.name)


# Tool areas (see catalogue.py).
declare_areas({
    "list_plugins": "plugins",
    "list_tab_modules": "plugins",
    "install_tab_module": "plugins",
    "set_tab_module_enabled": "plugins",
    "remove_tab_module": "plugins",
    "run_plugin_analysis": "plugins",
    "run_plugin_transform": "plugins",
    "run_plugin_contribute": "plugins",
    "get_plugin": "plugins",
    "install_plugin": "plugins",
    "uninstall_plugin": "plugins",
    "list_frontend_plugins": "plugins",
    "install_frontend_plugin": "plugins",
    "uninstall_frontend_plugin": "plugins",
    "refresh_plugins": "plugins",
    "list_plugin_files": "plugins",
    "upload_plugin_file": "plugins",
    "delete_plugin_file": "plugins",
    "get_plugin_options": "plugins",
    "run_plugin_action": "plugins",
    "install_tab_module_zip": "plugins",
})
