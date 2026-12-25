"""The points and branches of a project: what was done to each part, in the order it was done, with nothing lost by going back.

Every part of the system (:mod:`.parts`) has a tree of its own. A point is the part after one change: something applied, taken out or typed by hand. A change
made at the end of a branch lengthens it; one made at an earlier point starts a new branch there, so what came after that point stays. The present place of a
part is one point of its tree, and each part has its own.

A point keeps only what its change did (:mod:`.changes`). It is kept in three sheets of the project, which stay on the server:

``RAGNAROK_LogTree``      one row per point; a row is never changed
``RAGNAROK_LogBranches``  one row per branch: its name, the point it starts from, its last point, and ``here``: the present place, where it is on this branch
``RAGNAROK_LogChanges``   what each point did, as compressed text in pieces that fit a cell of a workbook
"""
from __future__ import annotations

import base64
import gzip
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from typing import Any

Row = dict[str, Any]
Change = dict[str, Any]

TREE, BRANCHES, CHANGES = "RAGNAROK_LogTree", "RAGNAROK_LogBranches", "RAGNAROK_LogChanges"
TREE_SHEETS = (TREE, BRANCHES, CHANGES)
START = 0  # the place before the first point: the part as it was first
REBUILT = "rebuilt"  # the model was made anew as a whole: nothing leads back over this point but the undo of the journal
_CELL = 30_000  # characters of a piece; a cell of an Excel workbook holds 32 767


@dataclass(frozen=True)
class Point:
    """A state of a part.

    Attributes:
        parent: the point it was made from; ``START`` for the first.
        kind: ``applied``, ``typed``, ``taken out``, ``undone``, ``follows``, ``rebuilt``.
        text: what was done.
        op: the first point of the same operation, which can change several parts.
        last: the number of the last entry of the log then, so no later entry takes a number that a branch has.
    """

    id: int
    part: str
    parent: int
    branch: int
    kind: str
    text: str
    time: str
    actor: str
    source: str
    op: int
    last: int


@dataclass
class Branch:
    """A line of points. ``start``: the point it leaves from; ``tip``: its last point."""

    id: int
    part: str
    name: str
    start: int
    tip: int


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def pack(change: Change) -> list[str]:
    """A change as pieces of text."""
    whole = base64.b64encode(gzip.compress(json.dumps(change, ensure_ascii=False, default=str).encode("utf-8"), mtime=0)).decode("ascii")
    return [whole[i:i + _CELL] for i in range(0, len(whole), _CELL)]


def unpack(pieces: Iterable[str]) -> Change:
    return json.loads(gzip.decompress(base64.b64decode("".join(pieces))).decode("utf-8"))


class Tree:
    """The points of a project over the sheets ``read(sheet)`` gives. It holds its own copy; :meth:`written` says what has to be stored."""

    def __init__(self, read: Callable[[str], list[Row] | None]) -> None:
        self._read = read
        self._pieces: dict[int, list[str]] | None = None
        self._changes: dict[int, Change] = {}
        self._fresh: list[int] = []
        self._again = False
        self._moved = False
        self.points: dict[int, Point] = {}
        self.branches: dict[int, Branch] = {}
        #: Part -> its present point.
        self.places: dict[str, int] = {}
        for r in read(TREE) or []:
            point = Point(int(r["point"]), _text(r["part"]), int(r["parent"] or START), int(r["branch"]), _text(r.get("kind")), _text(r.get("text")), _text(r.get("time")),
                          _text(r.get("actor")), _text(r.get("source")), int(r["op"]), int(r["last"] or 0))
            self.points[point.id] = point
        for r in read(BRANCHES) or []:
            branch = Branch(int(r["branch"]), _text(r["part"]), _text(r["name"]), int(r["start"] or START), int(r["tip"]))
            self.branches[branch.id] = branch
            if _text(r.get("here")) != "":
                self.places[branch.part] = int(r["here"])

    def __bool__(self) -> bool:
        return bool(self.points)

    # ── reads ───────────────────────────────────────────────────────────────

    def place(self, part: str) -> int:
        return self.places.get(part, START)

    def of(self, part: str) -> list[Point]:
        return [p for p in self.points.values() if p.part == part]

    def point(self, part: str, point: int) -> int:
        """The id itself; a ``KeyError`` where the part has no such point."""
        if point != START and (point not in self.points or self.points[point].part != part):
            raise KeyError(f"The log of {part} has no point {point}.")
        return point

    def branch(self, part: str, branch: int) -> Branch:
        found = self.branches.get(branch)
        if found is None or found.part != part:
            raise KeyError(f"The log of {part} has no branch {branch}.")
        return found

    def line(self, point: int) -> list[int]:
        """The points from the first to this one."""
        out = []
        while point != START:
            out.append(point)
            point = self.points[point].parent
        return out[::-1]

    def way(self, here: int, there: int) -> tuple[list[int], list[int]]:
        """The points to take back, the last first, and then those to do again, to come from one point to another."""
        a, b = self.line(here), self.line(there)
        same = 0
        while same < min(len(a), len(b)) and a[same] == b[same]:
            same += 1
        return a[same:][::-1], b[same:]

    def change(self, point: int) -> Change:
        """What a point did."""
        if point not in self._changes:
            if self._pieces is None:
                self._pieces = {}
                for r in sorted(self._read(CHANGES) or [], key=lambda r: (int(r["point"]), int(r["piece"]))):
                    self._pieces.setdefault(int(r["point"]), []).append(_text(r["data"]))
            self._changes[point] = unpack(self._pieces[point]) if point in self._pieces else {}
        return self._changes[point]

    # ── changes ─────────────────────────────────────────────────────────────

    def add(self, part: str, change: Change, *, kind: str, text: str, time: str, actor: str, source: str, last: int, op: int | None = None) -> Point:
        """A new point after the present place of a part, which becomes the present place."""
        here = self.place(part)
        number = max(self.points, default=0) + 1
        mine = [b for b in self.branches.values() if b.part == part]
        branch = self.branches[self.points[here].branch] if here != START else None
        if branch is not None and branch.tip == here:
            branch.tip = number
        else:
            branch = Branch(max(self.branches, default=0) + 1, part, f"Branch {len(mine) + 1}", here, number)
            self.branches[branch.id] = branch
        point = Point(number, part, here, branch.id, kind, text, time, actor, source, number if op is None else op, last)
        self.points[number] = point
        self._changes[number] = change
        self._fresh.append(number)
        self.places[part] = number
        self._moved = True
        return point

    def go(self, part: str, point: int) -> None:
        """Make a point the present place of its part."""
        if self.place(part) != point:
            self.places[part] = self.point(part, point)
            self._moved = True

    def rename(self, part: str, branch: int, name: str) -> None:
        """Name a branch. A blank name, and one that another branch of the part has, is a ``ValueError``."""
        found, name = self.branch(part, branch), name.strip()
        if not name:
            raise ValueError("A branch needs a name.")
        if any(b.name == name and b.id != branch for b in self.branches.values() if b.part == part):
            raise ValueError(f"The log of {part} has a branch {name!r} already.")
        found.name = name
        self._moved = True

    def know(self, point: int, change: Change) -> None:
        """Keep what a point did, found when it was left for the first time."""
        self._changes[point] = change
        if point not in self._fresh:
            self._again = True

    # ── kept in the project ─────────────────────────────────────────────────

    def _packed(self, points: Iterable[int]) -> list[Row]:
        return [{"point": i, "piece": n, "data": piece} for i in points for n, piece in enumerate(pack(self.change(i)))]

    def written(self) -> tuple[dict[str, list[Row]], dict[str, list[Row]]]:
        """``(sheets to write whole, rows to add to a sheet)``."""
        whole: dict[str, list[Row]] = {}
        more: dict[str, list[Row]] = {}
        if self._moved:
            whole[BRANCHES] = [{"branch": b.id, "part": b.part, "name": b.name, "start": b.start, "tip": b.tip, "here": self._here(b)} for b in self.branches.values()]
        if self._fresh:
            more[TREE] = [self._row(self.points[i]) for i in self._fresh]
        if self._again:
            whole[CHANGES] = self._packed(self.points)
        elif self._fresh:
            more[CHANGES] = self._packed(self._fresh)
        return whole, more

    def sheets(self) -> dict[str, list[Row]]:
        """The three sheets whole, for a project that is written as a whole."""
        if not self.points:
            return {}
        self._moved = True
        return {TREE: [self._row(p) for p in self.points.values()], BRANCHES: self.written()[0][BRANCHES], CHANGES: self._packed(self.points)}

    def _here(self, branch: Branch) -> int | None:
        """The present place of the part where it is on this branch; the place before the first point is on the first branch."""
        here = self.places.get(branch.part)
        if here is None:
            return None
        on = self.points[here].branch if here != START else min(b.id for b in self.branches.values() if b.part == branch.part)
        return here if on == branch.id else None

    @staticmethod
    def _row(point: Point) -> Row:
        found = asdict(point)
        return {"point": found.pop("id"), **found}
