"""``/api/function-log``: what is applied to the model, by function, and taking it out again. (``/api/log`` is the log of the server.)"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.session.loaded import SessionBody

from . import parts, store
from .book import Book

router = APIRouter(prefix="/api/function-log", tags=["function-log"])


class RemoveBody(SessionBody):
    function: str
    entry: int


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
    entries = _checked(lambda: store.opened(session_id).view(function=function, sheet=sheet, column=column))
    return {"functions": [{"id": p.id, "label": p.label, "entries": sum(e["function"] == p.id for e in entries)} for p in parts.parts()], "entries": entries}


def _answer(book: Book, function: str, removed: list[int], changed: int) -> dict[str, Any]:
    return {"removed": removed, "changed": changed, "entries": book.view(function=function)}


@router.post("/remove")
def remove(body: RemoveBody) -> dict[str, Any]:
    """Take one entry out of the log of a function; its cells are computed again from the original with the entries that remain."""
    def run(book: Book) -> dict[str, Any]:
        return _answer(book, body.function, [body.entry], book.remove(body.function, [body.entry]))

    return _checked(lambda: store.change(body.sessionId, f"{parts.check(body.function)} log: remove entry {body.entry}", run))


@router.post("/back")
def back(body: BackBody) -> dict[str, Any]:
    """Go back to an entry of the log of a function: every later entry of this function is taken out. Without ``entry``: back to the original."""
    def run(book: Book) -> dict[str, Any]:
        removed, changed = book.back_to(body.function, body.entry)
        return _answer(book, body.function, removed, changed)

    where = "the original" if body.entry is None else f"entry {body.entry}"
    return _checked(lambda: store.change(body.sessionId, f"{parts.check(body.function)} log: back to {where}", run))
