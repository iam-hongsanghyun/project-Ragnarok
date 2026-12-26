"""``/api/function-log``: what is applied to the model, by function, and taking it out again. (``/api/log`` is the log of the server.)"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.session.loaded import SessionBody

from . import changes, parts, store
from .book import Book, Row
from .tree import START, Tree

router = APIRouter(prefix="/api/function-log", tags=["function-log"])


class RemoveBody(SessionBody):
    function: str
    entry: int


class TypedBody(SessionBody):
    function: str
    sheet: str
    column: str = ""  # blank for a time series sheet
    name: str


class BackBody(SessionBody):
    function: str
    entry: int | None = None


def _checked(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("")
def read(session_id: str = "default", function: str | None = None, sheet: str | None = None, column: str | None = None) -> dict[str, Any]:
    """The entries that act on the model, the oldest first: of one function, of one sheet or column, or all."""
    if function is not None:
        _checked(lambda: parts.check(function))
    book = store.opened(session_id)
    entries = _checked(lambda: book.view(function=function, sheet=sheet, column=column))
    return {"functions": [{"id": p.id, "label": p.label, "entries": sum(e["function"] == p.id for e in entries)} for p in parts.parts()], "entries": entries,
            "typed": _typed(book, function, sheet, column)}


def _typed(book: Book, function: str | None, sheet: str | None = None, column: str | None = None) -> list[dict[str, Any]]:
    """The values typed over an original, each with the function its row belongs to."""
    owner, out = parts.owner_of(book.rows), []
    for cell in book.typed(sheet=sheet, column=column):
        component = parts.component_of(cell["sheet"])
        place = book.names(component).get(cell["name"])
        row: Row = {} if place is None else (book.rows(component) or [])[place]
        out.append({"function": owner(cell["sheet"], row), **cell})
    return [c for c in out if function in (None, c["function"])]


def _answer(book: Book, function: str, removed: list[int], changed: int) -> dict[str, Any]:
    return {"removed": removed, "changed": changed, "entries": book.view(function=function), "typed": _typed(book, function)}


@router.post("/remove")
def remove(body: RemoveBody) -> dict[str, Any]:
    """Take one entry out of the log of a function; its cells are computed again from the original with the entries that remain."""
    return _checked(lambda: store.take_out(body.sessionId, parts.check(body.function), f"{body.function} log: remove entry {body.entry}", lambda _book: [body.entry],
                                           lambda book, done: _answer(book, body.function, [body.entry], done[1])))


@router.post("/typed/remove")
def take_back(body: TypedBody) -> dict[str, Any]:
    """Take back a value typed over an original: the original of before counts again, and the entries of before act on it again."""
    def run(book: Book) -> int:
        if not any(c["name"] == body.name for c in _typed(book, body.function, body.sheet, body.column)):
            raise KeyError(f"The log of {body.function} has no typed value of {body.name!r} in {' '.join(filter(None, [body.sheet, body.column]))}.")
        return book.take_back(body.sheet, body.column, body.name)

    return _checked(lambda: store.change(body.sessionId, f"{parts.check(body.function)} log: take back the typed value of {body.name}", run,
                                         lambda book, changed: _answer(book, body.function, [], changed), kind="taken out"))


@router.post("/back")
def back(body: BackBody) -> dict[str, Any]:
    """Go back to an entry of the log of a function: every later entry of this function is taken out. Without ``entry``: back to the original."""
    where = "the original" if body.entry is None else f"entry {body.entry}"
    return _checked(lambda: store.take_out(body.sessionId, parts.check(body.function), f"{body.function} log: back to {where}", lambda book: book.later(body.function, body.entry),
                                           lambda book, done: _answer(book, body.function, *done)))


# ── the tree: points and branches ────────────────────────────────────────────

class Goal(BaseModel):
    """Where a part goes: a point, or the last point of a branch. Point 0 is the start, before the first point."""

    function: str
    point: int | None = None
    branch: int | None = None


class GoBody(SessionBody):
    places: list[Goal]


class NameBody(SessionBody):
    function: str
    branch: int
    name: str


def _tree(tree: Tree, functions: list[str]) -> dict[str, Any]:
    """The points and branches of parts, each with its present place."""
    labels = {p.id: p.label for p in parts.parts()}
    out = []
    for function in functions:
        line = set(tree.line(tree.place(function)))
        out.append({
            "id": function, "label": labels[function], "here": tree.place(function),
            "branches": [{"id": b.id, "name": b.name, "start": b.start, "tip": b.tip} for b in tree.branches.values() if b.part == function],
            "points": [{"id": p.id, "parent": p.parent, "branch": p.branch, "kind": p.kind, "text": p.text, "time": p.time, "actor": p.actor, "source": p.source, "op": p.op,
                        "acts": p.id in line} for p in tree.of(function)],
        })
    return {"parts": out}


@router.get("/tree")
def read_tree(session_id: str = "default", function: str | None = None) -> dict[str, Any]:
    """The points and branches of one part, or of all. ``here`` is the present point (0: the start), ``acts`` marks the points that lead to it."""
    wanted = [p.id for p in parts.parts()] if function is None else [_checked(lambda: parts.check(function))]
    return _tree(store.tree(session_id), wanted)


@router.get("/tree/point")
def read_point(function: str, point: int, session_id: str = "default") -> dict[str, Any]:
    """What one point did: the entries of the log, and the values and rows changed by hand or by a function without a log, before and after."""
    def run() -> dict[str, Any]:
        parts.check(function)
        tree = store.tree(session_id)
        if tree.point(function, point) == START:
            return {"function": function, **store.about(tree, START), "did": []}
        found = tree.points[point]
        return {"function": function, **store.about(tree, point), "kind": found.kind, "parent": found.parent, "actor": found.actor, "source": found.source,
                "did": changes.told(tree.change(point))}

    return _checked(run)


@router.post("/tree/go")
def go(body: GoBody) -> dict[str, Any]:
    """Bring parts to a point or branch of their own trees; the others stay where they are. Nothing is lost: every point can be gone to again.

    ``changed``: cells of the log with another value. ``absent``: rows or series of the points that another part took away since, so they could not be changed.
    """
    def run() -> dict[str, Any]:
        if not body.places or len({g.function for g in body.places}) < len(body.places):
            raise ValueError("places needs each part once, with a point or a branch.")
        tree = store.tree(body.sessionId)
        wanted = {}
        for goal in body.places:
            parts.check(goal.function)
            if (goal.point is None) == (goal.branch is None):
                raise ValueError(f"Give either a point or a branch for {goal.function}.")
            wanted[goal.function] = tree.point(goal.function, goal.point) if goal.point is not None else tree.branch(goal.function, int(goal.branch or 0)).tip
        return store.go(body.sessionId, wanted, lambda _book, after: _tree(after, list(wanted)))

    return _checked(run)


@router.post("/tree/name")
def name_branch(body: NameBody) -> dict[str, Any]:
    """Name a branch of a part."""
    return _checked(lambda: store.rename(body.sessionId, parts.check(body.function), body.branch, body.name, lambda _book, tree: _tree(tree, [body.function])))
