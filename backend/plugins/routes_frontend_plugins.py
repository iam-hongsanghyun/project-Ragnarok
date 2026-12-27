"""Browser plug-ins of a project (:mod:`.frontend_plugins`), kept with its settings::

    GET    /api/session/frontend-plugins              -> {plugins: [...]}, or {plugin} with ?plugin_id=
    POST   /api/session/frontend-plugins              -> add or replace a .zip (?dry_run=true only reports it)
    DELETE /api/session/frontend-plugins/{plugin_id}  -> {id, removed}
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from backend.app.hook_registry.table import use

model_store = use("session.model_store")
frontend_plugins = use("plugins.frontend_plugins")
read_upload = use("plugins.read_upload")
require_plugin_install_allowed = use("app.require_plugin_install_allowed")

router = APIRouter(prefix="/api/session", tags=["session"])


def _project_state(session_id: str) -> dict[str, str]:
    state = model_store.get_app_state(session_id)
    if state is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    return state


def _store_frontend_plugins(session_id: str, value: str) -> None:
    events_bus = use("events.events_bus")

    model_store.set_app_state(session_id, {frontend_plugins.KEY: value}, replace=False)
    events_bus.publish(session_id, "session.appState", {"keys": [frontend_plugins.KEY]})


@router.get("/frontend-plugins")
def list_frontend_plugins(session_id: str = Query("default", alias="session_id"), plugin_id: str | None = None) -> dict:
    """The project's browser plug-ins without their code; with ``plugin_id`` that one package whole."""
    packages = frontend_plugins.installed(_project_state(session_id))
    if plugin_id is None:
        return {"plugins": [frontend_plugins.summary(p) for p in packages]}
    package = next((p for p in packages if p["id"] == plugin_id), None)
    if package is None:
        raise HTTPException(status_code=404, detail=f"This project has no frontend plug-in {plugin_id!r}.")
    return {"plugin": package}


@router.post("/frontend-plugins", dependencies=[Depends(require_plugin_install_allowed)])
async def install_frontend_plugin(
    file: UploadFile = File(...), session_id: str = Query("default", alias="session_id"), dry_run: bool = False
) -> dict:
    """Add a browser plug-in ``.zip`` to the project, or replace the one with its id; ``dry_run`` only reports it.
    No plug-in code runs here, and a browser asks the person before it runs one that was added this way."""
    package = frontend_plugins.parse_package(await read_upload(file, "Plugin .zip"))
    state = _project_state(session_id)
    before = next((p for p in frontend_plugins.installed(state) if p["id"] == package["id"]), None)
    if not dry_run:
        _store_frontend_plugins(session_id, frontend_plugins.with_package(state, package))
    return {"plugin": frontend_plugins.summary(package), "replaces": frontend_plugins.summary(before) if before else None,
            "installed": not dry_run}


@router.delete("/frontend-plugins/{plugin_id}")
def uninstall_frontend_plugin(plugin_id: str, session_id: str = Query("default", alias="session_id")) -> dict:
    """Remove a browser plug-in from the project. Its settings stay, as when it is removed on the screen."""
    _store_frontend_plugins(session_id, frontend_plugins.without_package(_project_state(session_id), plugin_id))
    return {"id": plugin_id, "removed": True}
