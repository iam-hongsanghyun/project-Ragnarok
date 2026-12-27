"""The originals and the entries of one project, and the values computed from them (the calculation is in :mod:`backend.app.log`).

A :class:`Book` works on rows it is given by a reader and changes only its own copy; :meth:`Book.changes` says which sheets have to be written. It is kept in
five sheets of the project, so it is saved, exported, imported and undone together with the values it explains:

``RAGNAROK_Log``           one row per entry
``RAGNAROK_LogCells``      one row per entry and cell: the amount, and why the entry no longer acts on it (``typed``, ``gone``)
``RAGNAROK_LogOriginals``  the first original of each static cell, and what was typed over an original (``at``: row, ``after``: last entry then)
``RAGNAROK_LogSeries``     the first original series, one column ``<sheet>:<asset>`` each; a series typed over whole is ``<after>:<sheet>:<asset>``,
                          one that an entry was given is ``given <entry>:<sheet>:<asset>``
``RAGNAROK_LogRows``       the snapshots an entry took away (a trend fit keeps one year), with their originals, so that they come back with it

No operation of the log changes or drops a first original. It leaves only with its cell, or with the snapshots it was given for.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use as from_table

from . import kinds
from .tree import TREE, TREE_SHEETS

is_series_sheet_name = from_table("session.is_series_sheet_name")
series_index_col = from_table("session.series_index_col")

Row = dict[str, Any]
Key = tuple[str, str, str]  # (sheet, column, name); the column of a series sheet is ""

LOG, CELLS, ORIGINALS, SERIES, ROWS = "RAGNAROK_Log", "RAGNAROK_LogCells", "RAGNAROK_LogOriginals", "RAGNAROK_LogSeries", "RAGNAROK_LogRows"
OWN_SHEETS = (LOG, CELLS, ORIGINALS, SERIES, ROWS)
SHEETS = (*OWN_SHEETS, *TREE_SHEETS)  # with the points and branches (:mod:`.tree`)
KEPT = ("row", "original", "typed", "given", "cells")  # what ROWS has of a snapshot, as JSON
SNAPSHOTS = "snapshots"  # its cells are named by place: a forecast changes the labels
MODES = ("replace", "add")
TYPED, GONE = "typed", "gone"
GIVEN = "given "  # and the number of the entry: the head of its columns in SERIES


def nth(place: int) -> str:
    """The name of a row that is called by its place (from 0)."""
    return f"#{place + 1}"


def text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def number(value: Any) -> float:
    """The number of a cell; NaN where it has none."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return math.nan
    try:
        found = float(value)
    except (TypeError, ValueError):
        return math.nan
    return found if math.isfinite(found) else math.nan


def numbers(values: list[Any]) -> np.ndarray:
    """:func:`number` of a list."""
    try:
        found = np.array(values, dtype=float)  # None is NaN
    except (TypeError, ValueError):
        return np.array([number(v) for v in values], dtype=float)
    found[np.isinf(found)] = np.nan
    return found


def tidy(value: float) -> float | int:
    """A whole number without its decimal point."""
    return int(value) if float(value).is_integer() and abs(value) < 1e15 else float(value)


def _said(value: Any) -> str:
    """The text of a cell without a finite number; one that is not a number is blank."""
    return "" if isinstance(value, float) and math.isnan(value) else text(value)


def same(a: Any, b: Any) -> bool:
    """Whether two cells hold the same value; a number keeps its value through a workbook, not its last digit, and a switch may come back as a text."""
    if a == b:
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return text(a).lower() == text(b).lower()
    x, y = number(a), number(b)
    if math.isnan(x) and math.isnan(y):
        return _said(a) == _said(b)
    return math.isclose(x, y, rel_tol=1e-9)


def is_component(sheet: str) -> bool:
    """Whether the rows of a static sheet can be assets, which are called by name, and not the lines of a table of the program."""
    return not sheet.startswith("RAGNAROK_")


def places_of(sheet: str, rows: list[Row]) -> dict[str, int]:
    """Name of a row of a static sheet -> its place; ``#3`` where a name is blank or stands twice. Snapshots are always called by their place."""
    if sheet == SNAPSHOTS:
        return {nth(i): i for i in range(len(rows))}
    found = [text(r.get("name")) for r in rows]
    count: dict[str, int] = {}
    for name in found:
        count[name] = count.get(name, 0) + 1
    return {name if name and count[name] == 1 else nth(i): i for i, name in enumerate(found)}


@dataclass
class Entry:
    """One line of the log. ``names``: amount per cell; ``dropped``: the cells it no longer acts on, and why; ``given``: series that came with it, by asset."""

    id: int
    function: str
    kind: str
    sheet: str
    column: str
    target: str
    parameters: dict[str, Any]
    time: str
    actor: str
    source: str
    names: dict[str, float] = field(default_factory=dict)
    dropped: dict[str, str] = field(default_factory=dict)
    given: dict[str, list[Any]] = field(default_factory=dict)


@dataclass
class Original:
    """The first values of a cell, which never change, and those typed later: ``(last entry then, row) -> value``. ``of``: how many snapshots there are, for a cell of theirs."""

    values: list[Any]
    typed: dict[tuple[int, int], Any] = field(default_factory=dict)
    of: int | None = None

    def before(self, after: int) -> Original:
        """What was the original before the values typed at ``after`` or later."""
        return Original(self.values, {k: v for k, v in self.typed.items() if k[0] < after}, self.of)

    def whole(self, after: int) -> bool:
        """Whether every value was typed over at ``after`` or later, so nothing of an entry up to then is left."""
        return bool(self.typed) and len({at for a, at in self.typed if a >= after}) == len(self.values)


class Book:
    """The log of a project over the rows ``read(sheet)`` gives (``None``: there is no such sheet)."""

    def __init__(self, read: Callable[[str], list[Row] | None], sheets: Iterable[str] = ()) -> None:
        """``sheets``: the names of all sheets of the project, for :meth:`model`."""
        self._read = read
        self._sheets = dict.fromkeys(sheets)
        self._stamps: dict[str, tuple[str, ...]] = {}
        #: The project has to be written as a whole: its snapshots were changed, or a sheet was taken away.
        self.whole = False
        self._rows: dict[str, list[Row] | None] = {}
        self._places: dict[str, dict[str, int]] = {}
        self._changed: set[str] = set()
        self._settled: set[tuple[str, str]] = set()
        self.entries: dict[int, Entry] = {}
        self._originals: dict[Key, Original] = {}
        self._last = 0
        #: Entry -> the rows it took away (:meth:`crop`).
        self._cropped: dict[int, list[Row]] = {}
        #: The sheets of the log that differ from the stored ones.
        self._dirty: set[str] = set()
        #: The sheets that were replaced (:meth:`put`), or changed beside the log: their rows are compared for the tree.
        self.stash: set[str] = set()
        self._load()
        self._had_given = any(e.given for e in self.entries.values())

    # ── the sheets ──────────────────────────────────────────────────────────

    def rows(self, sheet: str) -> list[Row] | None:
        """The rows of a sheet with what was applied so far."""
        if sheet not in self._rows:
            found = self._read(sheet)
            self._rows[sheet] = None if found is None else [r for r in found if isinstance(r, dict)]
        return self._rows[sheet]

    def model(self) -> dict[str, list[Row]]:
        """Every sheet with rows as they are now, without those of the log."""
        found = {s: self.rows(s) for s in [*self._sheets, *(s for s in self._rows if s not in self._sheets)] if s not in SHEETS}
        return {s: rows for s, rows in found.items() if rows is not None}

    def put(self, sheet: str, rows: list[Row] | None, fresh: Iterable[str] = ()) -> None:
        """Replace a sheet; ``None`` takes it away. The number of snapshots stays (:meth:`crop`).

        ``fresh``: rows, or assets of a series, that are made anew under an old name: no entry and no original of before holds for them.
        """
        for pair in dict.fromkeys(k[:2] for k in self._originals if k[0] == sheet):
            self.settle(*pair)
        self.set_rows(sheet, rows)
        if is_series_sheet_name(sheet) and any(k[0] == sheet for k in self._originals):
            self._dirty.add(SERIES)  # it has the labels
        gone = set(fresh)
        for key in [k for k in self._originals if k[0] == sheet]:
            if key[2] in gone or self.value(*key) is None:
                self._drop(key, GONE)

    def set_rows(self, sheet: str, rows: list[Row] | None) -> None:
        """The rows of a sheet and nothing else: the log is not looked at."""
        self.rows(sheet)
        self._rows[sheet] = rows
        self._places.pop(sheet, None)
        self._stamps.pop(sheet, None)
        self._changed.add(sheet)
        self.stash.add(sheet)
        self.whole = self.whole or rows is None

    def crop(self, sheet: str, kept: list[int]) -> list[Row]:
        """Keep only some rows of ``snapshots`` or a series sheet, by place, in the originals too. Returns the others, for :meth:`keep`."""
        for pair in dict.fromkeys(k[:2] for k in self._originals if k[0] == sheet):
            self.settle(*pair)
        rows, keys = self.rows(sheet) or [], [k for k in self._originals if k[0] == sheet and is_series_sheet_name(sheet)]
        place = {at: i for i, at in enumerate(kept)}
        if sheet == SNAPSHOTS:
            out = self._leave(rows, place)
            self._renumber(place, len(kept))
            self.put(sheet, [rows[i] for i in kept])
            self.whole = True
            return out
        out = [{"sheet": sheet, "at": at, "of": len(rows), "row": dict(row), "original": {k[2]: self._originals[k].values[at] for k in keys},
                "typed": [[after, k[2], v] for k in keys for (after, i), v in self._originals[k].typed.items() if i == at],
                "given": [[e.id, n, v[at]] for e in self.entries.values() if e.sheet == sheet for n, v in e.given.items()], "cells": []} for at, row in enumerate(rows) if at not in place]
        for key in keys:
            original = self._originals[key]
            self._originals[key] = Original([original.values[i] for i in kept], {(after, place[at]): v for (after, at), v in original.typed.items() if at in place})
            self._mark(key)
        for entry in self.entries.values():
            if entry.sheet == sheet:
                entry.given = {n: [v[i] for i in kept] for n, v in entry.given.items()}
        self.put(sheet, [rows[i] for i in kept])
        self.whole = True
        return out

    def _leave(self, rows: list[Row], place: Mapping[int, int]) -> list[Row]:
        """The snapshots without a new ``place``, with the originals of their cells by column and what the entries have for them."""
        columns = list(dict.fromkeys(k[1] for k in self._originals if k[0] == SNAPSHOTS))
        entries = [e for e in self.entries.values() if e.sheet == SNAPSHOTS]
        out: list[Row] = []
        for at, row in enumerate(rows):
            if at in place:
                continue
            name = nth(at)
            found = {c: o for c in columns if (o := self._originals.get((SNAPSHOTS, c, name))) is not None}
            out.append({"sheet": SNAPSHOTS, "at": at, "of": len(rows), "row": dict(row), "original": {c: o.values[0] for c, o in found.items()},
                        "typed": [[after, c, v] for c, o in found.items() for (after, _at), v in o.typed.items()], "given": [],
                        "cells": [[e.id, e.names.get(name), e.dropped.get(name, "")] for e in entries if name in e.names or name in e.dropped]})
        return out

    def _renumber(self, place: Mapping[int, int], of: int) -> None:
        """The snapshots have other places: the names of their cells follow. Those without a place are taken out."""
        names = {nth(old): nth(new) for old, new in place.items()}
        self._originals = {(k if k[0] != SNAPSHOTS else (k[0], k[1], names[k[2]])): o for k, o in self._originals.items() if k[0] != SNAPSHOTS or k[2] in names}
        for key, original in self._originals.items():
            if key[0] == SNAPSHOTS:
                original.of = of
        for entry in self.entries.values():
            if entry.sheet == SNAPSHOTS:
                entry.names = {names[n]: a for n, a in entry.names.items() if n in names}
                entry.dropped = {names[n]: why for n, why in entry.dropped.items() if n in names}
        self._dirty |= {CELLS, ORIGINALS}

    def _return(self, found: Mapping[int, Row], kept: list[int]) -> None:
        """The other way round of :meth:`_leave`: ``kept`` are the places of the snapshots that were left."""
        of = len(kept) + len(found)
        self._renumber(dict(enumerate(kept)), of)
        for at, r in found.items():
            for column, value in r["original"].items():
                self._originals[(SNAPSHOTS, column, nth(at))] = Original([value], {(after, 0): v for after, c, v in r["typed"] if c == column}, of)
            for i, amount, why in r["cells"]:
                if (entry := self.entries.get(i)) is None:
                    continue  # taken out since
                if why:
                    entry.dropped[nth(at)] = why
                else:
                    entry.names[nth(at)] = amount

    def keep(self, entry_id: int, rows: list[Row]) -> None:
        """Keep the rows that :meth:`crop` took away with the entry it belongs to."""
        if rows:
            self._cropped[entry_id] = rows
            self._dirty.add(ROWS)

    def insert(self, entry_id: int, label: Callable[[int, str], str]) -> dict[int, int]:
        """Put the kept rows of an entry back and compute the series again from their whole originals.

        ``label``: ``(place, snapshot of then) -> snapshot of now``. Nothing is done where the project has another number of snapshots since.

        Returns:
            Present place of a snapshot -> its place after, empty where nothing was put back.
        """
        saved = self._cropped.pop(entry_id, [])
        if not saved:
            return {}
        self._dirty.add(ROWS)
        by_sheet: dict[str, dict[int, Row]] = {}
        for r in saved:
            by_sheet.setdefault(r["sheet"], {})[r["at"]] = r
        by_sheet = {s: found for s, found in by_sheet.items() if self.rows(s)}
        if any(len(self.rows(s) or []) + len(found) != next(iter(found.values()))["of"] for s, found in by_sheet.items()):
            return {}
        if times := by_sheet.get("snapshots"):  # a series written since for the snapshots that were left: blank at the others
            for sheet, rows in self.model().items():
                if sheet not in by_sheet and is_series_sheet_name(sheet) and len(rows) == len(self.rows("snapshots") or []):
                    index = series_index_col(list(rows[0]))
                    by_sheet[sheet] = {at: {"row": {index: r["row"].get("snapshot")}, "original": {}, "typed": [], "given": [], "cells": []} for at, r in times.items()}
        places: dict[int, int] = {}
        for sheet, found in by_sheet.items():
            # also the columns whose logged rows are all away: they have no original now, and settled after the rows are back they would count as typed over
            away = [(sheet, e.column) for e in self.entries.values() if e.sheet == sheet] + [(sheet, c) for r in found.values() for c in r["original"]]
            for pair in dict.fromkeys([k[:2] for k in self._originals if k[0] == sheet] + away):
                self.settle(*pair)
            rows = self.rows(sheet) or []
            index = series_index_col(list(rows[0])) if is_series_sheet_name(sheet) else "snapshot"
            kept = [at for at in range(len(rows) + len(found)) if at not in found]
            places = dict(enumerate(kept)) if sheet == "snapshots" or not places else places
            keys = [k for k in self._originals if k[0] == sheet and is_series_sheet_name(sheet)]
            for key in keys:
                original, name = self._originals[key], key[2]
                values = {**{kept[i]: v for i, v in enumerate(original.values)}, **{at: r["original"].get(name, r["row"].get(name)) for at, r in found.items()}}
                typed = {(after, kept[at]): v for (after, at), v in original.typed.items()}
                typed |= {(after, at): v for at, r in found.items() for after, n, v in r["typed"] if n == name}
                self._originals[key] = Original([values[at] for at in range(len(values))], typed)
                self._mark(key)
            for entry in self.entries.values():
                if entry.sheet == sheet and entry.given:  # blank at the snapshots that were away when it was written
                    away = {(n, at): v for at, r in found.items() for i, n, v in r["given"] if i == entry.id}
                    now = {n: dict(zip(kept, v)) for n, v in entry.given.items()}
                    entry.given = {n: [v[at] if at in v else away.get((n, at)) for at in range(len(rows) + len(found))] for n, v in now.items()}
            if sheet == SNAPSHOTS:
                self._return(found, kept)
            back = {**{kept[i]: r for i, r in enumerate(rows)}, **{at: {**r["row"], index: label(at, text(r["row"].get(index)))} for at, r in found.items()}}
            self.put(sheet, [back[at] for at in range(len(back))])
            self._compute(sheet, "", [k[2] for k in keys])
            for column in dict.fromkeys(k[1] for k in self._originals if k[0] == sheet == SNAPSHOTS):
                self._compute(sheet, column, [k[2] for k in self._originals if k[:2] == (sheet, column)])
        self.whole = True
        return places

    def stamps(self, sheet: str) -> tuple[str, ...]:
        """The snapshot labels of a series sheet."""
        if sheet not in self._stamps:
            rows = self.rows(sheet) or []
            index = series_index_col(list(rows[0])) if rows else ""
            self._stamps[sheet] = tuple(str(r.get(index, "")) for r in rows)
        return self._stamps[sheet]

    def names(self, sheet: str) -> dict[str, int]:
        """The cells a sheet can have: name of a row -> its place (``#3`` where a name is blank or stands twice), or the assets of a series sheet.

        Snapshots are always called by their place."""
        if sheet not in self._places:
            rows = self.rows(sheet) or []
            if is_series_sheet_name(sheet):
                columns = list(dict.fromkeys(c for r in rows for c in r))
                index = series_index_col(columns)
                self._places[sheet] = {c: i for i, c in enumerate(columns) if c != index}
            else:
                self._places[sheet] = places_of(sheet, rows)
        return self._places[sheet]

    def value(self, sheet: str, column: str, name: str) -> list[Any] | None:
        """The present values of a cell: one, or one per snapshot. ``None``: there is no such cell."""
        place = self.names(sheet).get(name)
        if place is None:
            return None
        rows = self.rows(sheet) or []
        return [r.get(name) for r in rows] if is_series_sheet_name(sheet) else [rows[place].get(column)]

    def _write(self, key: Key, values: list[Any]) -> bool:
        """Put values into the rows; whether one of them is another than before."""
        sheet, column, name = key
        rows, changed = self.rows(sheet) or [], False
        targets = list(enumerate(rows)) if is_series_sheet_name(sheet) else [(0, rows[self.names(sheet)[name]])]
        cell = name if is_series_sheet_name(sheet) else column
        # A series that an entry made blank keeps its column: without it the asset, and its original, would count as gone.
        stays = is_series_sheet_name(sheet) and key in self._originals and all(v is None for v in values) and any(v is not None for v in self._originals[key].values)
        for i, row in targets:
            now = row.get(cell)
            if now is None and values[i] is None:
                if stays:
                    row[cell] = None
                else:
                    row.pop(cell, None)
                continue
            if now == values[i]:
                continue
            changed = changed or not same(now, values[i])
            if values[i] is None and not stays:
                row.pop(cell, None)
            else:
                row[cell] = values[i]
            self._changed.add(sheet)
        return changed

    # ── the values from the original ────────────────────────────────────────

    def _acting(self, key: Key) -> list[Entry]:
        sheet, column, name = key
        return [e for _id, e in sorted(self.entries.items()) if (e.sheet, e.column) == (sheet, column) and name in e.names]

    def _play(self, key: Key, entries: Iterable[Entry]) -> list[Any]:
        """The original with the entries applied in order, and what was typed in its place in time."""
        return self._played(self._originals[key], key, entries)

    def _played(self, original: Original, key: Key, entries: Iterable[Entry]) -> list[Any]:
        raw = list(original.values)
        x = numbers(raw)
        more = {"name": key[2], "stamps": self.stamps(key[0])} if is_series_sheet_name(key[0]) else {}
        touched, switch, blank = (np.zeros(len(raw), dtype=bool) for _ in range(3))
        steps: list[tuple[int, int, Any]] = [(e.id, 0, e) for e in entries]
        typed: dict[int, list[tuple[int, Any]]] = {}
        for (after, at), value in original.typed.items():
            typed.setdefault(after, []).append((at, value))
        steps += [(after, 1, cells) for after, cells in typed.items()]
        for _id, is_typed, what in sorted(steps, key=lambda s: s[:2]):
            if is_typed:
                for at, value in what:
                    raw[at], x[at], touched[at], blank[at] = value, number(value), False, False
                continue
            try:
                given = {"given": numbers(what.given[key[2]])} if key[2] in what.given else {}
                y = kinds.effect(what.kind)(x, what.names[key[2]], {**what.parameters, **more, **given})
            except ValueError as exc:
                raise ValueError(f"Entry {what.id} ({self.words(what)}) cannot be computed for {key[2]!r}: {exc}.") from exc
            other = ~((x == y) | (np.isnan(x) & np.isnan(y)))
            touched |= other
            switch = np.where(other, kinds.of(what.kind).switch, switch)
            blank = np.isnan(y) & (blank | (kinds.of(what.kind).blanks & ~np.isnan(x)))
            x = y
        written = (touched & ~np.isnan(x)).tolist()
        return [None if empty else (bool(new) if yes_no else tidy(new)) if use else old
                for new, use, yes_no, empty, old in zip(x.tolist(), written, switch.tolist(), blank.tolist(), raw)]

    def _compute(self, sheet: str, column: str, names: Iterable[str]) -> int:
        """Compute cells again from their originals; how many have another value than before."""
        changed = 0
        for name in names:
            key = (sheet, column, name)
            if key not in self._originals:
                continue
            changed += self._write(key, self._play(key, self._acting(key)))
        return changed

    def _mark(self, key: Key) -> None:
        """An original was added, dropped or typed over: its sheets have to be written."""
        self._dirty |= {ORIGINALS, SERIES} if is_series_sheet_name(key[0]) else {ORIGINALS}

    def _type(self, key: Key, values: Mapping[int, Any]) -> None:
        """Values typed over the original of a cell, by row, after the entries so far."""
        self._originals[key].typed.update({(self._last, at): value for at, value in values.items()})
        self._mark(key)

    # ── what was typed since ────────────────────────────────────────────────

    def settle(self, sheet: str, column: str) -> None:
        """Take over what was changed outside the log: the value found counts as the original from here on, and the entries so far no longer act on it."""
        if (sheet, column) in self._settled:
            return
        self._settled.add((sheet, column))
        for key in [k for k in self._originals if k[:2] == (sheet, column)]:
            now, original = self.value(*key), self._originals[key]
            if original.of is not None and original.of != len(self.rows(sheet) or []):
                self._drop(key, TYPED)  # other snapshots: the place is another one
                continue
            if now is None:
                self._drop(key, GONE)
                continue
            if len(now) != len(original.values):
                self._drop(key, TYPED)  # other snapshots: the original has no place in them
                continue
            acting = self._acting(key)
            due = self._play(key, acting)
            if now == due:
                continue
            other = {i for i, (a, b) in enumerate(zip(now, due)) if not same(a, b)}
            if not other:
                continue
            if not acting and all(map(same, now, original.values)):
                original.typed.clear()  # the first original was typed back
                self._mark(key)
                continue
            first = self._play(key, [])
            if acting and all(i in other or same(due[i], first[i]) for i in range(len(due))):
                other = set(range(len(due)))  # nothing of what was applied is left
            self._type(key, {i: now[i] for i in other})

    def settle_all(self) -> None:
        """:meth:`settle` for every cell of the log."""
        for pair in dict.fromkeys(k[:2] for k in self._originals):
            self.settle(*pair)

    def _drop(self, key: Key, why: str) -> None:
        for entry in self._acting(key):
            del entry.names[key[2]]
            entry.given.pop(key[2], None)
            entry.dropped[key[2]] = why
            self._dirty.add(CELLS)
        del self._originals[key]
        self._mark(key)

    # ── for the points of the tree (:mod:`.changes`) ────────────────────────

    @property
    def originals(self) -> Mapping[Key, Original]:
        return self._originals

    @property
    def last(self) -> int:
        """The number of the last entry there was, on any branch."""
        return self._last

    @property
    def dirty(self) -> bool:
        """Whether a sheet of the log has to be written."""
        return bool(self._dirty)

    def stored(self, sheet: str) -> list[Row] | None:
        """The rows of a sheet as the project has them, without what was changed here."""
        return self._read(sheet)

    def written(self) -> None:
        """The rows of the model are in the project already."""
        self._changed.clear()
        self.whole = False

    def together(self, function: str, ids: Iterable[int]) -> set[int]:
        """These entries of a part and those written by the same operations."""
        return {e.id for e in self._together([self._of(function, i) for i in ids])} if ids else set()

    def later(self, function: str, entry_id: int | None) -> list[int]:
        """The entries of a part after one, all of them for ``None``."""
        if entry_id is not None:
            self._of(function, entry_id)
        return [e.id for e in self.entries.values() if e.function == function and (entry_id is None or e.id > entry_id)
                and not kinds.of(e.kind).automatic and int(e.parameters.get("with", -1)) != entry_id]

    def put_entry(self, entry_id: int, entry: Entry | None) -> None:
        """An entry as it was; ``None`` takes it out. Nothing is computed."""
        if entry is None:
            self.entries.pop(entry_id, None)
        else:
            self.entries[entry_id] = entry
            self._last = max(self._last, entry_id)
        self._dirty |= {LOG, CELLS}

    def put_original(self, key: Key, original: Original | None) -> None:
        """An original as it was; ``None`` takes it away. Nothing is computed."""
        if original is None:
            self._originals.pop(key, None)
        else:
            self._originals[key] = original
        self._settled.add(key[:2])
        self._mark(key)

    def compute(self, key: Key) -> int:
        """Compute one cell from its original; whether it has another value."""
        return self._compute(*key[:2], [key[2]])

    def drop(self, key: Key, why: str) -> None:
        """The cell is not there any more: no entry acts on it."""
        self._drop(key, why)

    def seen(self) -> None:
        """What the cells of the log hold now is what the log wrote."""
        self._settled |= {k[:2] for k in self._originals}

    def away(self, entry_id: int) -> dict[str, list[int]]:
        """The places of the snapshots that an entry took away, by sheet."""
        out: dict[str, list[int]] = {}
        for r in self._cropped.get(entry_id, []):
            out.setdefault(r["sheet"], []).append(r["at"])
        return out

    def close_blank(self, sheets: Iterable[str]) -> None:
        """Take away series sheets without a value: there was no such sheet before the entries."""
        for sheet in sheets:
            if self.rows(sheet) and not any(v is not None for r in self.rows(sheet) or [] for c, v in r.items() if c != series_index_col(list(r))):
                self.put(sheet, None)

    # ── what can be done ────────────────────────────────────────────────────

    def _replaced(self, entry: Entry, kind: str, sheet: str, column: str, mode: str, keep: Iterable[int]) -> bool:
        return mode == "replace" and (entry.kind, entry.sheet, entry.column) == (kind, sheet, column) and entry.id not in keep

    def before(self, kind: str, sheet: str, column: str, names: Iterable[str], mode: str = "replace", keep: Iterable[int] = ()) -> dict[str, list[Any]]:
        """The values that an operation of this kind would start from: without the entries it replaces."""
        self.settle(sheet, column)
        out: dict[str, list[Any]] = {}
        for name in names:
            key = (sheet, column, name)
            now = self.value(*key)
            if now is not None:
                out[name] = self._play(key, [e for e in self._acting(key) if not self._replaced(e, kind, sheet, column, mode, keep)]) if key in self._originals else now
        return out

    def open_series(self, sheet: str, names: Iterable[str]) -> None:
        """Give assets that have no series yet a blank one, and the sheet its rows, so that an entry can act on them. Their original is blank."""
        absent = [n for n in names if n not in self.names(sheet)]
        if not absent:
            return
        labels = [r.get("snapshot") for r in self.rows("snapshots") or []]
        if not labels:
            raise ValueError("The model has no snapshots for a time series.")
        self.put(sheet, [{**r, **dict.fromkeys(absent)} for r in self.rows(sheet) or [{"snapshot": s} for s in labels]])

    def apply(self, function: str, kind: str, sheet: str, column: str, amounts: Mapping[str, float], *, parameters: dict[str, Any], target: str, source: str,
              time: str, actor: str = "", mode: str = "replace", keep: Iterable[int] = (), always: bool = False,
              given: Mapping[str, list[Any]] | None = None) -> tuple[int | None, int]:
        """Write an entry and compute its cells.

        Args:
            function: whose log it stands in.
            amounts: cell name -> amount, as the kind reads it.
            parameters: what the user entered, for the line of the log; the kind may read them.
            target: the rows, in words.
            source: the tool that applied it.
            mode: ``replace`` takes out the earlier entries of this kind on these cells; ``add`` leaves them, so both act.
            keep: entries that ``replace`` leaves: the lines given together with this one.
            given: asset -> a series that belongs to the operation, one value per snapshot, blank where it says nothing. It is kept in the project, and the
                kind reads it as the parameter ``given`` of the asset.
            always: write the entry even where no value is different, as it did something else.

        Returns:
            The number of the entry and how many cells have another value; ``(None, 0)`` where nothing is different, and nothing is written then.
        """
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}, got {mode!r}.")
        kinds.effect(kind)
        self.settle(sheet, column)
        missing = [n for n in amounts if self.value(sheet, column, n) is None]
        if missing:
            raise ValueError(f"{sheet!r} has no {', '.join(missing)}.")
        given = {n: list(v) for n, v in (given or {}).items() if n in amounts}
        if given and not is_series_sheet_name(sheet):
            raise ValueError(f"{sheet!r} is no time series, so nothing can be given by snapshot.")
        if short := [n for n, v in given.items() if len(v) != len(self.rows(sheet) or [])]:
            raise ValueError(f"The series given for {', '.join(short)} has another number of values than {sheet!r} has snapshots.")
        replaced, dirty = False, set(self._dirty)
        for entry in list(self.entries.values()):
            if self._replaced(entry, kind, sheet, column, mode, keep):
                replaced = self._take_out(entry, amounts) or replaced
        self._last += 1
        entry = Entry(self._last, function, kind, sheet, column, target, dict(parameters), time, actor, source, names={n: float(a) for n, a in amounts.items()}, given=given)
        self.entries[entry.id] = entry
        self._dirty |= {LOG, CELLS}
        new = [key for name in amounts if (key := (sheet, column, name)) not in self._originals]
        for key in new:
            self._originals[key] = Original(self.value(*key) or [], of=len(self.rows(sheet) or []) if sheet == SNAPSHOTS else None)
            self._mark(key)
        changed = self._compute(sheet, column, amounts)
        if not changed and not replaced and not always:
            del self.entries[entry.id]
            self._last -= 1
            self._compute(sheet, column, amounts)
            for key in new:
                del self._originals[key]
            self._dirty = dirty
            return None, 0
        return entry.id, changed

    def _take_out(self, entry: Entry, names: Iterable[str]) -> bool:
        """Take cells out of an entry, and the entry when none is left."""
        found = [n for n in names if n in entry.names or n in entry.dropped]
        for name in found:
            entry.names.pop(name, None)
            entry.given.pop(name, None)
            entry.dropped.pop(name, None)
        if found:
            self._dirty.add(CELLS)
        if not entry.names and not entry.dropped:
            self.entries.pop(entry.id, None)
            self._dirty.add(LOG)
        return bool(found)

    def _of(self, function: str, entry_id: int) -> Entry:
        entry = self.entries.get(entry_id)
        if entry is None or entry.function != function:
            raise KeyError(f"The log of {function} has no entry {entry_id}.")
        return entry

    def remove(self, function: str, ids: Iterable[int]) -> int:
        """Take entries out of the log of a function and compute their cells again with the others; how many have another value."""
        cells: dict[tuple[str, str], dict[str, None]] = {}
        entries = self._together([self._of(function, i) for i in ids])
        for entry in entries:
            if kinds.of(entry.kind).automatic:
                raise ValueError(f"Entry {entry.id} ({self.words(entry)}) follows other values and goes with them.")
        for entry in entries:
            self.settle(entry.sheet, entry.column)
            cells.setdefault((entry.sheet, entry.column), {}).update(dict.fromkeys(entry.names))
            del self.entries[entry.id]
            self._dirty |= {LOG, CELLS}
        changed = sum(self._compute(sheet, column, names) for (sheet, column), names in cells.items())
        for entry in sorted(entries, key=lambda e: -e.id):
            if undo := kinds.of(entry.kind).undo:
                undo(self, entry)
        self.close_blank({e.sheet for e in entries if is_series_sheet_name(e.sheet)})
        return changed

    def _together(self, entries: list[Entry]) -> list[Entry]:
        """Entries with those written by the same operation, whose parameter ``with`` names its first entry."""
        first = {int(e.parameters.get("with", e.id)) for e in entries}
        return [e for _id, e in sorted(self.entries.items()) if int(e.parameters.get("with", e.id)) in first]

    def discard(self, ids: Iterable[int]) -> None:
        """Delete entries without going back: the caller has replaced what they did."""
        for i in ids:
            if self.entries.pop(i, None) is not None:
                self._dirty |= {LOG, CELLS}

    def own_rows(self, function: str, kind: str, out: Mapping[str, Any], parameters: dict[str, Any], *, target: str, source: str, time: str, actor: str = "") -> list[int]:
        """Write the rows that belong to a function, in place of those it wrote before, as one entry without cells. Its kind has an ``undo``.

        Args:
            out: ``{"model", "sheets": [changed], "rows": {sheet: [row written]}, "series": {sheet: [asset written]}, "removed": {sheet: [name]}}``. An asset
                or row that is written under a name it had before is a new one. ``loads`` are not the function's own: they only move to another bus.

        Returns:
            The number of the entry, if there are rows. The parameter ``carrier`` says that the function added its carrier.
        """
        before = [e for e in self.entries.values() if e.kind == kind]
        carrier = bool(out["rows"].get("carriers")) or any(e.parameters.get("carrier") for e in before)
        written = {s: [text(r.get("name")) for r in rows] for s, rows in out["rows"].items()}
        for sheet in out["sheets"]:
            fresh = [*written.get(sheet, []), *out.get("series", {}).get(sheet, []), *out["removed"].get(sheet, [])]
            self.put(sheet, out["model"].get(sheet), [] if sheet in ("loads", "carriers") else fresh)
        if not any(out["rows"].values()):
            self.discard(e.id for e in before)
            if carrier and before:
                kinds_undo = kinds.of(kind).undo
                if kinds_undo:
                    kinds_undo(self, before[-1])
            return []
        if not out["sheets"] and before:
            return [before[-1].id]
        self.discard([e.id for e in before])
        self._last += 1
        self.entries[self._last] = Entry(self._last, function, kind, next(s for s in written if s != "carriers"), "", target, {**parameters, "carrier": carrier}, time, actor, source)
        self._dirty.add(LOG)
        return [self._last]

    def amounts(self, entry_id: int, amounts: Mapping[str, float | None]) -> None:
        """Set amounts of an entry, for an automatic one; ``None`` takes the cell out, and the entry when none is left."""
        entry = self.entries[entry_id]
        entry.names.update({n: float(a) for n, a in amounts.items() if a is not None})
        self._take_out(entry, [n for n, a in amounts.items() if a is None])
        self._dirty.add(CELLS)
        self._compute(entry.sheet, entry.column, amounts)

    def parameter(self, entry_id: int, **values: Any) -> None:
        """Set parameters of an entry."""
        self.entries[entry_id].parameters.update(values)
        self._dirty.add(LOG)

    @property
    def changed(self) -> frozenset[str]:
        """The sheets of the model that are other than when the book was opened."""
        return frozenset(self._changed)

    def back_to(self, function: str, entry_id: int | None) -> tuple[list[int], int]:
        """Take out every entry of a function after ``entry_id``, all of them for ``None``; ``(entries, cells with another value)``."""
        ids = self.later(function, entry_id)
        return ids, self.remove(function, ids)

    def restore(self, sheet: str, column: str, values: Mapping[str, Any]) -> None:
        """Put given values into cells and take every entry off them. A value other than the original counts as typed."""
        self.settle(sheet, column)
        for name, value in values.items():
            key = (sheet, column, name)
            for entry in self._acting(key):
                self._take_out(entry, [name])
            if key in self._originals and not same(self._play(key, [])[0], value):
                self._type(key, {0: value})
            if key not in self._originals:
                self.stash.add(sheet)
            self._write(key, [value])

    def take_back(self, sheet: str, column: str, name: str) -> int:
        """Take back what was typed last over the original of a cell: the original of before counts again, and the entries of before act on it again."""
        self.settle(sheet, column)
        key = (sheet, column, name)
        original = self._originals.get(key)
        if original is None or not original.typed:
            raise KeyError(f"No value was typed over the original of {name!r} in {' '.join(filter(None, [sheet, column]))}.")
        self._originals[key] = original.before(max(after for after, _at in original.typed))
        self._mark(key)
        return self._compute(sheet, column, [name])

    # ── reads ───────────────────────────────────────────────────────────────

    def original(self, sheet: str, column: str, name: str) -> list[Any] | None:
        """The original of a cell, with what was typed over it: its present values where nothing acts on it."""
        found = self._originals.get((sheet, column, name))
        return self.value(sheet, column, name) if found is None else self._play((sheet, column, name), [])

    def on(self, sheet: str, column: str, names: Iterable[str]) -> list[int]:
        """The entries that act on one of these cells."""
        self.settle(sheet, column)
        wanted = set(names)
        return [i for i, e in sorted(self.entries.items()) if (e.sheet, e.column) == (sheet, column) and any(not self._over(e, n) for n in wanted & set(e.names))]

    def _over(self, entry: Entry, name: str) -> bool:
        """Whether the cell was typed over whole after the entry."""
        return self._originals[(entry.sheet, entry.column, name)].whole(entry.id)

    def typed(self, *, sheet: str | None = None, column: str | None = None) -> list[dict[str, Any]]:
        """The cells with a typed value in place of an earlier original, each with both: what :meth:`take_back` would take back. ``hours``: the rows of a series."""
        out = []
        for pair in dict.fromkeys(k[:2] for k in self._originals if sheet in (None, k[0]) and column in (None, k[1])):
            self.settle(*pair)
            for key in [k for k in self._originals if k[:2] == pair and self._originals[k].typed]:
                original = self._originals[key]
                last = max(after for after, _at in original.typed)
                out.append({"sheet": key[0], "column": key[1], "name": key[2], **self._label(key[0], key[2]), "series": is_series_sheet_name(key[0]), "hours": sum(after == last for after, _at in original.typed),
                            "original": self._shown(key, self._played(original.before(last), key, [])), "value": self._shown(key, self._play(key, []))})
        return out

    def _label(self, sheet: str, name: str) -> dict[str, str]:
        """The time of a snapshot, whose name is its place."""
        place = self.names(sheet).get(name) if sheet == SNAPSHOTS else None
        return {} if place is None else {"label": text((self.rows(sheet) or [])[place].get("snapshot"))}

    @staticmethod
    def _shown(key: Key, values: list[Any] | None) -> Any:
        """The value of a cell, or the mean of a series."""
        if not is_series_sheet_name(key[0]):
            return values[0] if values else None
        found = numbers(values or [])
        found = found[~np.isnan(found)]
        return float(found.mean()) if found.size else None

    @staticmethod
    def words(entry: Entry) -> str:
        """An entry in one line."""
        if not entry.names and not entry.dropped:
            return f"{entry.target}: {kinds.words(entry.kind, entry.parameters)}"
        return f"{entry.sheet if not entry.column else entry.column} of {entry.target} {kinds.words(entry.kind, entry.parameters)}"

    def view(self, *, function: str | None = None, sheet: str | None = None, column: str | None = None, ids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        """Entries as the screen and the MCP show them, the oldest first."""
        wanted = None if ids is None else set(ids)
        found = [e for i, e in sorted(self.entries.items()) if (wanted is None or i in wanted) and function in (None, e.function) and sheet in (None, e.sheet) and column in (None, e.column)]
        return [self._view(e) for e in found]

    def _view(self, entry: Entry) -> dict[str, Any]:
        self.settle(entry.sheet, entry.column)
        cells, hours, earlier = [], {}, {}
        for name in entry.names:
            key = (entry.sheet, entry.column, name)
            original = self._originals[key]
            typed = {at for after, at in original.typed if after >= entry.id}
            if typed:
                earlier[name] = self._shown(key, self._played(original.before(entry.id), key, []))
            if self._over(entry, name):
                continue
            cells.append({"name": name, **self._label(entry.sheet, name), "original": self._shown(key, self.original(*key)), "value": self._shown(key, self.value(*key))})
            if typed:
                hours[name] = len(typed)
        return {
            "id": entry.id, "function": entry.function, "kind": entry.kind, "sheet": entry.sheet, "column": entry.column, "target": entry.target,
            "parameters": entry.parameters, "text": self.words(entry), "time": entry.time, "actor": entry.actor, "source": entry.source,
            "automatic": entry.kind in kinds.automatic(),
            "series": is_series_sheet_name(entry.sheet), "cells": cells, "earlier": earlier,
            "typed": [n for n in entry.names if self._over(entry, n)] + [n for n, why in entry.dropped.items() if why == TYPED], "gone": [n for n, why in entry.dropped.items() if why == GONE], "typedHours": hours,
        }

    # ── kept in the project ─────────────────────────────────────────────────

    def _load(self) -> None:
        for r in self._read(LOG) or []:
            entry = Entry(int(r["id"]), text(r.get("function")), text(r.get("kind")), text(r.get("sheet")), text(r.get("column")), text(r.get("target")),
                          json.loads(r.get("parameters") or "{}"), text(r.get("time")), text(r.get("actor")), text(r.get("source")))
            self.entries[entry.id] = entry
        for r in self._read(CELLS) or []:
            entry = self.entries.get(int(r["entry"]))
            if entry is None:
                continue
            if text(r.get("dropped")):
                entry.dropped[text(r.get("name"))] = text(r.get("dropped"))
            else:
                entry.names[text(r.get("name"))] = number(r.get("amount"))
        stored = self._read(SERIES) or []
        whole: list[tuple[int, Key, list[Any]]] = []
        given: list[tuple[int, Key, list[Any]]] = []
        for column in dict.fromkeys(c for r in stored for c in r if ":" in c):
            head, _, rest = column.partition(":")
            sheet, name = rest.split(":", 1) if head.isdigit() or head.startswith(GIVEN) else (head, rest)
            values = [r.get(column) for r in stored]
            length = len(self.rows(sheet) or [])
            if all(v is None for v in values[length:]):
                values = values[:length]
            if head.isdigit():
                whole.append((int(head), (sheet, "", name), values))
            elif head.startswith(GIVEN):
                given.append((int(head.removeprefix(GIVEN)), (sheet, "", name), values))
            else:
                self._originals[(sheet, "", name)] = Original(values)
        for after, key, values in whole:
            if key in self._originals and len(values) == len(self._originals[key].values):
                self._originals[key].typed.update({(after, at): v for at, v in enumerate(values)})
        for i, key, values in given:
            if i in self.entries and key[2] in self.entries[i].names and key in self._originals and len(values) == len(self._originals[key].values):
                self.entries[i].given[key[2]] = values
        for r in self._read(ORIGINALS) or []:
            key = (text(r.get("sheet")), text(r.get("column")), text(r.get("name")))
            if r.get("at") is None or text(r.get("at")) == "":
                self._originals[key] = Original([r.get("original")], of=None if text(r.get("of")) == "" else int(r["of"]))
            elif key in self._originals and int(r["at"]) < len(self._originals[key].values):
                self._originals[key].typed[(int(r["after"]), int(r["at"]))] = r.get("original")
        self._last = max([0, *self.entries, *(after for o in self._originals.values() for after, _at in o.typed), *(int(r["last"] or 0) for r in self._read(TREE) or [])])
        for r in self._read(ROWS) or []:
            self._cropped.setdefault(int(r["entry"]), []).append({"sheet": text(r.get("sheet")), "at": int(r["at"]), "of": int(r["of"]), **{k: json.loads(r.get(k) or "[]") for k in KEPT}})
        # An entry without the original it acts on (a sheet deleted by hand) acts on nothing.
        for entry in self.entries.values():
            for name in [n for n in entry.names if (entry.sheet, entry.column, n) not in self._originals]:
                del entry.names[name]
                entry.dropped[name] = GONE

    def _dump(self) -> dict[str, list[Row]]:
        entries = [e for _id, e in sorted(self.entries.items())]
        log = [{"id": e.id, "function": e.function, "kind": e.kind, "sheet": e.sheet, "column": e.column, "target": e.target,
                "parameters": json.dumps(e.parameters, ensure_ascii=False), "time": e.time, "actor": e.actor, "source": e.source} for e in entries]
        cells = [{"entry": e.id, "name": n, "amount": a, "dropped": ""} for e in entries for n, a in e.names.items()]
        cells += [{"entry": e.id, "name": n, "amount": None, "dropped": why} for e in entries for n, why in e.dropped.items()]
        originals: list[Row] = []
        series: list[Row] = []
        for (sheet, column, name), o in self._originals.items():
            if is_series_sheet_name(sheet):
                if len(series) < len(o.values):
                    source = self.rows(sheet) or []
                    index = series_index_col(list(source[0])) if source else "snapshot"
                    series += [{"snapshot": source[i].get(index) if i < len(source) else None} for i in range(len(series), len(o.values))]
                for i, value in enumerate(o.values):
                    series[i][f"{sheet}:{name}"] = value
                times = [after for after, _at in o.typed]
                for whole in [a for a in dict.fromkeys(times) if times.count(a) == len(o.values)]:
                    for i in range(len(o.values)):
                        series[i][f"{whole}:{sheet}:{name}"] = o.typed[(whole, i)]
            else:
                originals.append({"sheet": sheet, "column": column, "name": name, "original": o.values[0], "at": None, "after": None, "of": o.of})
            originals += [{"sheet": sheet, "column": column, "name": name, "original": v, "at": at, "after": after} for (after, at), v in sorted(o.typed.items(), key=lambda t: t[0])
                          if not is_series_sheet_name(sheet) or f"{after}:{sheet}:{name}" not in series[0]]
        for entry in entries:
            for name, values in entry.given.items():
                for i, value in enumerate(values):
                    series[i][f"{GIVEN}{entry.id}:{entry.sheet}:{name}"] = value
        cropped = [{"entry": i, "sheet": r["sheet"], "at": r["at"], "of": r["of"], **{k: json.dumps(r[k], ensure_ascii=False) for k in KEPT}}
                   for i, rows in sorted(self._cropped.items()) for r in rows]
        return {LOG: log, CELLS: cells, ORIGINALS: originals, SERIES: series, ROWS: cropped}

    def changes(self) -> dict[str, list[Row]]:
        """The sheets that are other than when the book was opened, whole, without the tree (:mod:`.store`)."""
        if self._dirty & {LOG, CELLS} and (self._had_given or any(e.given for e in self.entries.values())):
            self._dirty.add(SERIES)
        log = self._dump() if self._dirty else {}
        return {**{s: self.rows(s) or [] for s in sorted(self._changed) if self._rows[s] is not None}, **{s: rows for s, rows in log.items() if s in self._dirty}}
