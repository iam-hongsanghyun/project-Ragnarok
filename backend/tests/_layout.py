"""Where the units of the program are: the one list the import graph and the module-map test read.

When the parts become folders directly in ``backend/`` (docs/structure-map.md, section 4, item 4), only :data:`LAYOUT` changes, to::

    Layout(top="backend", folders=<unchanged>, engine="backend/run/engine", shared="app", tools=<unchanged>,
           screen="frontend/Ragnarok_default/src", screen_folders=<the part folders of the screen>)

and ``backend.paths.PART_FOLDERS`` gets the names of the parts.
"""
from __future__ import annotations

from typing import NamedTuple

from backend.paths import PART_FOLDERS


class Layout(NamedTuple):
    """Folders as paths from the repository root. A unit is ``<group>/<feature>``: the first two names below ``top``."""

    top: str  # the folder that holds the groups of the server
    folders: tuple[str, ...]  # the folders below or at ``top`` that are read
    engine: str  # build, solve and read: each file or folder directly in it is a unit of its own
    shared: str  # the group every other may import
    tools: str  # the MCP tools: <group>/<feature>.py
    screen: str  # the folder that holds the groups of the screen
    screen_folders: tuple[str, ...]  # the folders below or at ``screen`` that are read

    @property
    def read(self) -> tuple[str, ...]:
        """Every folder with server code, none inside another."""
        inside = any(self.engine.startswith(f"{folder}/") for folder in self.folders)
        return self.folders if inside else (*self.folders, self.engine)

    def below_top(self, path: tuple[str, ...]) -> tuple[str, ...] | None:
        """The names of a file or module below ``top``; ``None`` when it is not server code of a part or of the engine."""
        if not any(path[:len(folder)] == folder for folder in (tuple(f.split("/")) for f in self.read)):
            return None
        top = tuple(self.top.split("/"))
        return path[len(top):] if path[:len(top)] == top else path[1:]

    def in_engine(self, path: tuple[str, ...]) -> bool:
        engine = tuple(self.engine.split("/"))
        return path[:len(engine)] == engine

    def unit_of(self, module: tuple[str, ...]) -> str:
        """``('backend', 'app', 'run', 'chain', 'stages')`` -> ``run/chain``; ``('backend', 'pypsa', 'rolling')`` -> ``pypsa/rolling``."""
        if self.in_engine(module):
            return "/".join(module[1:self.engine.count("/") + 2])
        return "/".join((self.below_top(module) or ())[:2]) or "app"


LAYOUT = Layout(
    top="backend",
    folders=tuple(f"backend/{name}" for name in PART_FOLDERS),
    engine="backend/run/engine",
    shared="app",
    tools="backend/mcp/tools",
    screen="frontend/Ragnarok_default/src",
    screen_folders=tuple(f"frontend/Ragnarok_default/src/{name}" for name in (
        "app", "model", "network", "generation", "renewables", "storage", "demand", "market", "policy", "structure", "run", "results", "analysis", "tools", "settings", "plugins", "training")),
)
