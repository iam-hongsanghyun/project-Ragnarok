"""What a project file carries beside the model (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")

MODULE = "files"

mh.register("inputs", "files", lambda: [
    Inputs("files", sheets={"RAGNAROK_AppState": ("key",), "RAGNAROK_RunSettings": ("setting",), "RAGNAROK_Schema": (), "RAGNAROK_Provenance": ()},
           records=("RAGNAROK_AppState", "RAGNAROK_RunSettings", "RAGNAROK_Schema", "RAGNAROK_Provenance")),
], module=MODULE)
