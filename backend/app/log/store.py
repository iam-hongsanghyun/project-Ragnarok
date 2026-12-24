"""The book of a session: read from the project, changed under the lock of its journal and written back in one step.

A change is one entry of the journal (:mod:`backend.app.journal`), so ``undo_journal_entry`` takes back the values and the log together.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, TypeVar

from fastapi import HTTPException

from backend.app.events import actor_context
from backend.app.journal import journal
from backend.app.session import model_store

from .book import Book

T = TypeVar("T")
ALL = 10_000_000  # rows of a page: every row of a sheet


def _reader(session_id: str) -> Callable[[str], list[dict[str, Any]] | None]:
    def read(sheet: str) -> list[dict[str, Any]] | None:
        page = model_store.get_sheet_page(session_id, sheet, 0, ALL)
        return None if page is None else page["rows"]

    return read


def opened(session_id: str) -> Book:
    """The book of a session, to read. A 400 where the session holds no model."""
    if not model_store.has_model(session_id):
        raise HTTPException(status_code=400, detail="No working model in this session.")
    return Book(_reader(session_id))


def change(session_id: str, summary: str, fn: Callable[[Book], T]) -> T:
    """Run ``fn`` on the book of a session and write what it changed. Nothing is written, and no journal entry made, when it changes nothing or raises."""
    result: list[T] = []
    failed: list[Exception] = []

    def write() -> dict[str, Any] | None:
        # Read under the lock of the journal, so no other edit comes between reading and writing. The store is written directly: the wrapped functions
        # would ask for the same lock again.
        try:
            book = opened(session_id)
            result.append(fn(book))
            sheets = book.changes()
        except Exception as exc:  # noqa: BLE001 - raised again below, after the journal dropped its copy
            failed.append(exc)
            return None
        if not sheets:
            return None
        raw = model_store.unjournaled()
        raw.merge_static_model(session_id, sheets)
        return raw.merge_series_sheets(session_id, sheets)

    journal.record_external_replace(session_id, summary, write)
    if failed:
        raise failed[0]
    return result[0]


def now() -> dict[str, str]:
    """When and by whom an entry is made."""
    return {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "actor": actor_context.current().actor}
