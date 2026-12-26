"""The MCP tools, one file per function: ``tools/<part>/<function>.py`` (docs/module-map.md, section 1).

The parts and functions have the names of ``backend/<part>/<function>``; the map lists the files with another name. Each file registers its tools on the shared
``mcp`` object of :mod:`backend.mcp.server` and declares their areas. ``server.py`` imports every file, so a new file needs
one import there. Nothing here imports ``backend.app``: a remote install has only ``requirements-mcp.txt``.
"""
from .. import server  # noqa: F401  (the server loads the tool files in one order, whichever is imported first)
