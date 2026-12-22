"""The MCP tools, one file per feature: ``tools/<group>/<feature>.py`` (docs/module-map.md, 3.2).

The groups and features have the names of ``backend/app/<group>/<feature>``. Each file registers its tools on the shared
``mcp`` object of :mod:`backend.mcp.server` and declares their areas. ``server.py`` imports every file, so a new file needs
one import there. Nothing here imports ``backend.app``: a remote install has only ``requirements-mcp.txt``.
"""
from .. import server  # noqa: F401  (the server loads the tool files in one order, whichever is imported first)
