"""The book of a session: read from the project, changed under the lock of its journal and written back in one step.

A change is one entry of the journal (:mod:`backend.app.journal`), so ``undo_journal_entry`` takes back the values and the log together.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from . import kinds, parts
from .book import SHEETS, Book

actor_context = use("events.actor_context")
journal = use("journal.journal")
model_store = use("session.model_store")

T = TypeVar("T")
U = TypeVar("U")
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
    parts.parts()  # loads the parts, which bring their operations
    entries = (model_store.get_meta(session_id) or {}).get("sheets") or []
    return Book(_reader(session_id), [str(e["name"]) for e in entries if isinstance(e, dict)])


def change(session_id: str, summary: str, fn: Callable[[Book], T], answer: Callable[[Book, T], U] | None = None) -> Any:
    """Run ``fn`` on the book of a session and write what it changed. Nothing is written, and no journal entry made, when it changes nothing or raises.

    ``answer``: makes the answer out of the result, after the values that follow others were brought up to date.
    """
    result: list[Any] = []
    failed: list[Exception] = []

    def write() -> dict[str, Any] | None:
        # Read under the lock of the journal, so no other edit comes between reading and writing. The store is written directly: the wrapped functions
        # would ask for the same lock again.
        try:
            book = opened(session_id)
            after = [then for follower in kinds.followers if (then := follower(book)) is not None]
            found = fn(book)
            for then in after:
                then()
            result.append(found if answer is None else answer(book, found))
            sheets = book.changes()
        except Exception as exc:  # noqa: BLE001 - raised again below, after the journal dropped its copy
            failed.append(exc)
            return None
        if not sheets and not book.whole:
            return None
        raw = model_store.unjournaled()
        if book.whole:
            meta = model_store.get_meta(session_id) or {}
            read = _reader(session_id)
            log = {s: rows for s in SHEETS if (rows := read(s)) is not None}
            return raw.save_model(session_id, {**book.model(), **log, **sheets}, filename=str(meta.get("filename") or ""), scenario_name=str(meta.get("scenarioName") or ""))
        raw.merge_static_model(session_id, sheets)
        return raw.merge_series_sheets(session_id, sheets)

    journal.record_external_replace(session_id, summary, write)
    if failed:
        raise failed[0]
    return result[0]


def changed(session_id: str, summary: str, run: Callable[[Book], dict[str, Any]]) -> dict[str, Any]:
    """Run a function of a part on the log, for a route: a value the log refuses is a 400. Its answer has the entries it wrote as ``log``."""
    try:
        return change(session_id, summary, run, lambda book, found: {**{k: v for k, v in found.items() if k != "ids"}, "log": book.view(ids=found["ids"])})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def now() -> dict[str, str]:
    """When and by whom an entry is made."""
    return {"time": datetime.now(UTC).isoformat(timespec="seconds"), "actor": actor_context.current().actor}
