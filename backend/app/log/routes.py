"""``/api/function-log``: what is applied to the model, by function, and taking it out again. (``/api/log`` is the log of the server.)"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.session.loaded import SessionBody

from . import parts, store
from .book import Book, Row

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
    return _checked(lambda: store.change(body.sessionId, f"{parts.check(body.function)} log: remove entry {body.entry}", lambda book: book.remove(body.function, [body.entry]),
                                         lambda book, changed: _answer(book, body.function, [body.entry], changed)))


@router.post("/typed/remove")
def take_back(body: TypedBody) -> dict[str, Any]:
    """Take back a value typed over an original: the original of before counts again, and the entries of before act on it again."""
    def run(book: Book) -> int:
        if not any(c["name"] == body.name for c in _typed(book, body.function, body.sheet, body.column)):
            raise KeyError(f"The log of {body.function} has no typed value of {body.name!r} in {' '.join(filter(None, [body.sheet, body.column]))}.")
        return book.take_back(body.sheet, body.column, body.name)

    return _checked(lambda: store.change(body.sessionId, f"{parts.check(body.function)} log: take back the typed value of {body.name}", run,
                                         lambda book, changed: _answer(book, body.function, [], changed)))


@router.post("/back")
def back(body: BackBody) -> dict[str, Any]:
    """Go back to an entry of the log of a function: every later entry of this function is taken out. Without ``entry``: back to the original."""
    where = "the original" if body.entry is None else f"entry {body.entry}"
    return _checked(lambda: store.change(body.sessionId, f"{parts.check(body.function)} log: back to {where}", lambda book: book.back_to(body.function, body.entry),
                                         lambda book, done: _answer(book, body.function, *done)))
