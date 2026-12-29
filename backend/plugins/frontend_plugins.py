"""Frontend (browser) plug-ins of a project: read, add and remove them on the server.

A frontend plug-in is JavaScript that runs in the browser. The installed packages are one app setting of the project,
the browser's ``ragnarok:fe-plugins:installed`` string in ``_app_state``, so the Plugins tab, an opened project file and
the MCP tools all see the same list. This module only reads and writes that string; it never runs plug-in code.

A package that did not come through the Plugins tab of a browser does not run there until the person allows it
(``frontend/.../plugins/logic/trust.ts``).
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

limits = use("project_settings.limits")

plugins = use("plugins.plugins")

#: The browser's key: a JSON list of ``{id, name, version, description, manifest, files}``.
KEY = "ragnarok:fe-plugins:installed"


def _bad(message: str) -> HTTPException:
    return HTTPException(status_code=400, detail=message)


def installed(state: dict[str, str]) -> list[dict[str, Any]]:
    """The packages in an app state (empty when it holds none, or an unreadable list)."""
    try:
        value = json.loads(state.get(KEY) or "[]")
    except ValueError:
        return []
    return [p for p in value if isinstance(p, dict) and p.get("id")] if isinstance(value, list) else []


def parse_package(data: bytes) -> dict[str, Any]:
    """A plug-in ``.zip`` as the browser stores it (``parsePackage`` in ``frontendPlugins.ts``).

    ``module.json`` sits at the root or one folder deep and needs an ``id``; the files beside it are kept as text.

    Raises:
        HTTPException: 400 for a package the Plugins tab could not run, 413 over the zip-bomb guard.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise _bad("Uploaded file is not a valid .zip.") from None
    limit, why = limits.unzipped_bytes(plugins.MAX_PLUGIN_UNZIPPED_BYTES)
    if limit > 0 and sum(info.file_size for info in archive.infolist()) > limit:
        raise HTTPException(status_code=413, detail=f"Plugin .zip expands to more than {limit // (1024 * 1024)} MB: {why} "
                            "(RAGNAROK_MAX_PLUGIN_UNZIPPED_MB, 0 = off).")
    names = [n for n in archive.namelist() if not n.endswith("/")]
    if any(n.rsplit("/", 1)[-1] == "plugin.py" for n in names):
        raise _bad("This is a backend plug-in (plugin.py); install it with POST /api/plugins/install.")
    manifest_name = next((n for n in names if re.sub(r"^[^/]+/", "", n) == "module.json"), None)
    if manifest_name is None:
        raise _bad("Package has no module.json manifest.")
    prefix = manifest_name[: manifest_name.rfind("/") + 1]
    files = {n[len(prefix):]: archive.read(n).decode("utf-8-sig", errors="replace") for n in names if n.startswith(prefix)}
    try:
        manifest = json.loads(files["module.json"])
    except ValueError:
        raise _bad("module.json is not valid JSON.") from None
    if not isinstance(manifest, dict):
        raise _bad("module.json must be an object.")
    plugin_id = str(manifest.get("id") or "").strip()
    if not plugin_id:
        raise _bad('module.json is missing an "id".')
    entry = str(manifest.get("entry") or "index.js")
    if entry not in files:
        raise _bad(f'Entry file "{entry}" not found in the plugin package.')
    package = {"id": plugin_id, "name": str(manifest.get("name") or plugin_id).strip(), "manifest": manifest, "files": files}
    package.update({k: str(manifest[k]) for k in ("version", "description") if manifest.get(k)})
    return package


def summary(package: dict[str, Any]) -> dict[str, Any]:
    """A package without its code: what it is, and the length of each file."""
    manifest = package.get("manifest") if isinstance(package.get("manifest"), dict) else {}
    files = package.get("files") if isinstance(package.get("files"), dict) else {}
    return {
        "id": package["id"], "name": package.get("name"), "version": package.get("version"), "description": package.get("description"),
        "entry": manifest.get("entry") or "index.js", "files": {name: len(str(text)) for name, text in sorted(files.items())},
    }


def with_package(state: dict[str, str], package: dict[str, Any]) -> str:
    """The setting with ``package`` added, in place of one with the same id."""
    return json.dumps([*(p for p in installed(state) if p["id"] != package["id"]), package])


def without_package(state: dict[str, str], plugin_id: str) -> str:
    """The setting without ``plugin_id``. 404 when the project does not have it."""
    have = installed(state)
    rest = [p for p in have if p["id"] != plugin_id]
    if len(rest) == len(have):
        raise HTTPException(status_code=404, detail=f"This project has no frontend plug-in {plugin_id!r}. "
                            f"Installed: {', '.join(p['id'] for p in have) or 'none'}.")
    return json.dumps(rest)
