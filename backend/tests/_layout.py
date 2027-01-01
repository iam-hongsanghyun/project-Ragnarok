"""Where the units of the program are: the one list the import graph and the module-map test read.

The names of the parts are ``backend.paths.PART_FOLDERS``. What each folder is for: docs/module-map.md, section 1.
"""
from __future__ import annotations

from typing import NamedTuple

from backend.paths import PART_FOLDERS, without_menu_folder


class Layout(NamedTuple):
    """Folders as paths from the repository root. A unit is ``<part>/<function>``, without the folder of the menu."""

    top: str  # the folder that holds the parts of the server
    folders: tuple[str, ...]  # the folders below or at ``top`` that are read
    engine: str  # build, solve and read: each file or folder directly in it is a unit of its own
    shared: str  # the part every other may import
    tools: str  # the MCP tools: <part>/<function>.py
    screen: str  # the folder that holds the parts of the screen
    whole: tuple[str, ...] = ()  # parts that are one unit: their files stand directly in the folder and import each other

    @property
    def read(self) -> tuple[str, ...]:
        """Every folder with server code, none inside another."""
        inside = any(self.engine.startswith(f"{folder}/") for folder in self.folders)
        return self.folders if inside else (*self.folders, self.engine)

    def below_top(self, path: tuple[str, ...]) -> tuple[str, ...] | None:
        """The names of a file or module from its part on: below ``top`` and the folder of the menu; ``None`` when it is not server code of a part or of the engine."""
        if not any(path[:len(folder)] == folder for folder in (tuple(f.split("/")) for f in self.read)):
            return None
        top = tuple(self.top.split("/"))
        return without_menu_folder(path[len(top):] if path[:len(top)] == top else path[1:])

    def in_engine(self, path: tuple[str, ...]) -> bool:
        engine = tuple(self.engine.split("/"))
        return path[:len(engine)] == engine

    def unit_of(self, module: tuple[str, ...]) -> str:
        """``('backend', 'market', 'market', 'fuel', 'plan')`` -> ``market/fuel``; ``('backend', 'run', 'engine', 'rolling')`` -> ``run/engine/rolling``."""
        if self.in_engine(module):
            return "/".join(module[1:self.engine.count("/") + 2])
        below = self.below_top(module) or ()
        return "/".join(below[:1 if below[:1] and below[0] in self.whole else 2]) or "app"


LAYOUT = Layout(
    top="backend",
    folders=tuple(f"backend/{name}" for name in PART_FOLDERS),
    engine="backend/run/engine",
    shared="app",
    tools="backend/mcp/tools",
    screen="frontend/Ragnarok_default/src",
    whole=("procurement",),
)
