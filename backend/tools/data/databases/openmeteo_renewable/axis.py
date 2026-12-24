"""The snapshots under a given series: profiles and inflow come with a period of their own, which may not be the one of the model.

Attaching a series changes the snapshots, as :data:`UNION` (its period is added) or :data:`WINDOW` (its period takes their place), and adds rows to its own
sheet. The first entry that acts keeps what is needed to go back: the snapshots that were left (:meth:`Book.keep`), and as the parameter ``axis`` which rows
were added, by sheet. After every change the snapshots are worked out again from the original ones and the entries that remain:

    S_0 = original snapshots and added ones that another series has values for; S_e = S_(e-1) + W_e (union) or W_e (window), W_e the period of entry e.

Where somebody set the snapshots to others since (retarget, forecast), these count as the original ones: nothing is put back over them.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from typing import Any

from backend.app.log.book import SNAPSHOTS, Book, Entry
from backend.app.session.timeseries import is_series_sheet_name, series_index_col

UNION, WINDOW = "union", "window"
#: The sheets that series are given to -> what stands at a snapshot without a value (``None``: it stays blank).
FILL: dict[str, float | None] = {"generators-p_max_pu": 1.0, "storage_units-inflow": None}
_NEW = 0  # rows that are put in belong to no entry; entries count from 1

#: Sheet -> the snapshots (:func:`key`) of the rows that were added.
Added = dict[str, set[str]]


def key(label: Any) -> str:
    """A snapshot to compare by: ``2030-06-01T00:00:00``, ``2030-06-01 00:00`` and ``2030-06-01`` are the same."""
    text = str(label).strip().replace("T", " ")[:16]
    return f"{text} 00:00" if len(text) == 10 and text.count("-") == 2 else text


def keys(book: Book, sheet: str) -> list[str]:
    return [key(s) for s in book.stamps(sheet)]


def _digest(labels: list[str]) -> str:
    return hashlib.sha1("\n".join(labels).encode()).hexdigest()


def _runs(places: Iterable[int]) -> list[list[int]]:
    """Ascending places as ``[first, last]``."""
    out: list[list[int]] = []
    for at in places:
        if out and out[-1][1] == at - 1:
            out[-1][1] = at
        else:
            out.append([at, at])
    return out


def _insert(book: Book, entry_id: int) -> dict[int, int]:
    """:meth:`Book.insert` for the rows of one sheet only: the other series keep the rows they have, also where they are as many as the snapshots."""
    before = {s: len(rows) for s, rows in book.model().items() if is_series_sheet_name(s) and s not in FILL} | {s: len(book.rows(s) or []) for s in FILL}
    lengths = len(book.rows(SNAPSHOTS) or [])
    for column in {e.column for e in book.entries.values() if e.sheet == SNAPSHOTS}:
        book.settle(SNAPSHOTS, column)  # insert settles only columns with an original now; here all of them may be away, and would count as typed over
    places = book.insert(entry_id, lambda _at, label: label)
    if len(book.rows(SNAPSHOTS) or []) != lengths:
        for sheet, count in before.items():
            if len(book.rows(sheet) or []) != count:
                book.crop(sheet, sorted(places.values()))
    return places


def add(book: Book, sheet: str, labels: Iterable[str]) -> set[str]:
    """Add the snapshots that a sheet does not have, in order of time; which ones."""
    rows, present = book.rows(sheet) or [], keys(book, sheet)
    known = set(present)
    absent = sorted((k, label) for k, label in {key(label): label for label in labels}.items() if k not in known)
    if not absent:
        return set()
    if not rows:
        book.put(sheet, [{"snapshot": label} for _k, label in absent])
        return {k for k, _label in absent}
    fill = {n: FILL[sheet] for n in book.names(sheet) if n != "period"} if FILL.get(sheet) is not None else {}
    index = series_index_col(list(rows[0]))
    found, at, left = [], 0, list(absent)
    for k in [*present, None]:
        while left and (k is None or left[0][0] < k):
            found.append({"sheet": sheet, "at": at, "of": len(rows) + len(absent), "row": {index: left.pop(0)[1], **fill}, "original": {}, "typed": [], "given": [], "cells": []})
            at += 1
        at += 1
    book.keep(_NEW, found)
    _insert(book, _NEW)
    return {k for k, _label in absent}


def active(book: Book) -> list[Entry]:
    """The entries with a given series on one of the sheets, the oldest first."""
    return [e for _id, e in sorted(book.entries.items()) if e.sheet in FILL and "snapshots" in e.parameters]


def lift(book: Book, *entries: Entry) -> Added | None:
    """Put the snapshots that were left in again. Returns the rows that were added, for :func:`arrange`; ``None`` where none of the entries keeps them."""
    holder = next((e for e in entries if e.parameters.get("axis")), None)
    if holder is None:
        return None
    added: Added = {}
    for sheet, known in holder.parameters["axis"].items():
        labels = keys(book, sheet)
        if _digest(labels) == known["labels"]:
            added[sheet] = {labels[at] for first, last in known["added"] for at in range(first, last + 1)}
    places = _insert(book, holder.id)
    if places and SNAPSHOTS not in added:
        book.crop(SNAPSHOTS, sorted(places.values()))
    return added


def _periods(book: Book, entries: list[Entry]) -> dict[int, dict[str, str]]:
    """The snapshots that each entry has values for."""
    out = {}
    for e in entries:
        stamps = book.stamps(e.sheet)
        out[e.id] = {key(stamps[at]): stamps[at] for values in e.given.values() for at, v in enumerate(values) if v is not None}
    return out


def _used(book: Book, sheet: str, wanted: set[str]) -> set[str]:
    """The snapshots of ``wanted`` at which a series has values of its own, not only those of an entry or what fills a gap."""
    places = [(at, k) for at, k in enumerate(keys(book, sheet)) if k in wanted]
    if not places:
        return set()
    names = [n for n in book.names(sheet) if n != "period"]
    if sheet in FILL:
        first = [book.original(sheet, "", n) or [] for n in names]
        return {k for at, k in places if any(v[at] not in (None, "", FILL[sheet]) for v in first)}
    rows = book.rows(sheet) or []
    return {k for at, k in places if any(rows[at].get(n) not in (None, "") for n in names)}


def _snapshots(book: Book, added: set[str], entries: list[Entry], periods: dict[int, dict[str, str]]) -> tuple[set[str], list[dict[str, Any]]]:
    """Set the snapshots; ``(added ones, rows that were left)``."""
    first = {k for k in keys(book, SNAPSHOTS) if k not in added}
    target = set(first)
    if added:
        target |= set().union(*(_used(book, s, added) for s in book.model() if is_series_sheet_name(s)))
    labels: dict[str, str] = {}
    for e in entries:
        labels |= periods[e.id]
        target = set(periods[e.id]) if e.parameters["snapshots"] == WINDOW and periods[e.id] else target | set(periods[e.id])
    add(book, SNAPSHOTS, [labels[k] for k in target if k in labels])
    if not target:
        if book.rows(SNAPSHOTS):
            book.put(SNAPSHOTS, None)
        return set(), []
    now = keys(book, SNAPSHOTS)
    kept = [at for at, k in enumerate(now) if k in first or k in target]
    if len(kept) < len(now):
        book.crop(SNAPSHOTS, kept)
    now = keys(book, SNAPSHOTS)
    kept = [at for at, k in enumerate(now) if k in target]
    return target - first, book.crop(SNAPSHOTS, kept) if len(kept) < len(now) else []


def _rows(book: Book, sheet: str, added: set[str], entries: list[Entry], periods: dict[int, dict[str, str]]) -> set[str]:
    """Take the added rows out of a sheet that nothing needs any more; those that stay."""
    mine = [e for e in entries if e.sheet == sheet]
    needed = set().union(*(periods[e.id] for e in mine)) | (set(keys(book, SNAPSHOTS)) if mine else set())
    needed |= _used(book, sheet, added - needed)
    now = keys(book, sheet)
    kept = [at for at, k in enumerate(now) if k not in added or k in needed]
    if not kept:
        book.put(sheet, None)
    elif len(kept) < len(now):
        book.crop(sheet, kept)
    return added & needed


def arrange(book: Book, added: Added) -> None:
    """Work out the snapshots and the rows of the sheets from the original ones and the entries that act now, and keep with the first what is needed to go back."""
    entries = active(book)
    periods = _periods(book, entries)
    new, left = _snapshots(book, added.get(SNAPSHOTS, set()), entries, periods)
    found = {SNAPSHOTS: new} | {s: _rows(book, s, more, entries, periods) for s, more in added.items() if s != SNAPSHOTS and book.rows(s)}
    axis = {}
    for sheet, more in found.items():
        if more or (sheet == SNAPSHOTS and left):
            labels = keys(book, sheet)
            axis[sheet] = {"labels": _digest(labels), "added": _runs(at for at, k in enumerate(labels) if k in more)}
    for n, e in enumerate(entries):
        if n == 0 and axis:
            book.parameter(e.id, axis=axis)
        elif e.parameters.get("axis"):
            book.parameter(e.id, axis={})
    if entries:
        book.keep(entries[0].id, left)
