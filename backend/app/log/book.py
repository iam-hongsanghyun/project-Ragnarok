"""The originals and the entries of one project, and the values computed from them (the calculation is in :mod:`backend.app.log`).

A :class:`Book` works on rows it is given by a reader and changes only its own copy; :meth:`Book.changes` says which sheets have to be written. It is kept in
four sheets of the project, so it is saved, exported, imported and undone together with the values it explains:

``RAGNAROK_Log``           one row per entry
``RAGNAROK_LogCells``      one row per entry and cell: the amount, and why the entry no longer acts on it (``typed``, ``gone``)
``RAGNAROK_LogOriginals``  the original of each static cell, and the hours of a series that were changed afterwards (``at``: row, ``after``: last entry then)
``RAGNAROK_LogSeries``     the original series, one column ``<sheet>:<asset>`` each
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.app.session.timeseries import is_series_sheet_name, series_index_col

from . import kinds

Row = dict[str, Any]
Key = tuple[str, str, str]  # (sheet, column, name); the column of a series sheet is ""

LOG, CELLS, ORIGINALS, SERIES = "RAGNAROK_Log", "RAGNAROK_LogCells", "RAGNAROK_LogOriginals", "RAGNAROK_LogSeries"
SHEETS = (LOG, CELLS, ORIGINALS, SERIES)
MODES = ("replace", "add")
TYPED, GONE = "typed", "gone"


def text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def number(value: Any) -> float:
    """The number of a cell; NaN where it has none."""
    if value is None or isinstance(value, str) and not value.strip():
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


def same(a: Any, b: Any) -> bool:
    """Whether two cells hold the same value; a number keeps its value through a workbook, not its last digit."""
    if a == b:
        return True
    x, y = number(a), number(b)
    if math.isnan(x) and math.isnan(y):
        return text(a) == text(b)
    return math.isclose(x, y, rel_tol=1e-9)


@dataclass
class Entry:
    """One line of the log. ``names``: amount per cell; ``dropped``: the cells it no longer acts on, and why."""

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


@dataclass
class Original:
    """The first values of a cell, and those typed later: ``(last entry then, row) -> value``."""

    values: list[Any]
    typed: dict[tuple[int, int], Any] = field(default_factory=dict)


class Book:
    """The log of a project over the rows ``read(sheet)`` gives (``None``: there is no such sheet)."""

    def __init__(self, read: Callable[[str], list[Row] | None]) -> None:
        self._read = read
        self._rows: dict[str, list[Row] | None] = {}
        self._places: dict[str, dict[str, int]] = {}
        self._changed: set[str] = set()
        self._settled: set[tuple[str, str]] = set()
        self.entries: dict[int, Entry] = {}
        self._originals: dict[Key, Original] = {}
        self._last = 0
        #: The sheets of the log that differ from the stored ones.
        self._dirty: set[str] = set()
        self._load()

    # ── the sheets ──────────────────────────────────────────────────────────

    def rows(self, sheet: str) -> list[Row] | None:
        """The rows of a sheet with what was applied so far."""
        if sheet not in self._rows:
            found = self._read(sheet)
            self._rows[sheet] = None if found is None else [r for r in found if isinstance(r, dict)]
        return self._rows[sheet]

    def names(self, sheet: str) -> dict[str, int]:
        """The cells a sheet can have: name of a row -> its place (``#3`` where a name is blank or stands twice), or the assets of a series sheet."""
        if sheet not in self._places:
            rows = self.rows(sheet) or []
            if is_series_sheet_name(sheet):
                columns = list(dict.fromkeys(c for r in rows for c in r))
                index = series_index_col(columns)
                self._places[sheet] = {c: i for i, c in enumerate(columns) if c != index}
            else:
                found = [text(r.get("name") if r.get("name") is not None else r.get("snapshot")) for r in rows]
                count: dict[str, int] = {}
                for name in found:
                    count[name] = count.get(name, 0) + 1
                self._places[sheet] = {name if name and count[name] == 1 else f"#{i + 1}": i for i, name in enumerate(found)}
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
        for i, row in targets:
            now = row.get(cell)
            if now == values[i]:
                continue
            changed = changed or not same(now, values[i])
            if values[i] is None:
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
        original = self._originals[key]
        raw = list(original.values)
        x = numbers(raw)
        touched = np.zeros(len(raw), dtype=bool)
        steps: list[tuple[int, int, Any]] = [(e.id, 0, e) for e in entries]
        typed: dict[int, list[tuple[int, Any]]] = {}
        for (after, at), value in original.typed.items():
            typed.setdefault(after, []).append((at, value))
        steps += [(after, 1, cells) for after, cells in typed.items()]
        for _id, is_typed, what in sorted(steps, key=lambda s: s[:2]):
            if is_typed:
                for at, value in what:
                    raw[at], x[at], touched[at] = value, number(value), False
                continue
            try:
                y = kinds.effect(what.kind)(x, what.names[key[2]], what.parameters)
            except ValueError as exc:
                raise ValueError(f"Entry {what.id} ({self.words(what)}) cannot be computed for {key[2]!r}: {exc}.") from exc
            touched |= ~((x == y) | (np.isnan(x) & np.isnan(y)))
            x = y
        return [tidy(new) if use else old for new, use, old in zip(x.tolist(), (touched & ~np.isnan(x)).tolist(), raw)]

    def _compute(self, sheet: str, column: str, names: Iterable[str]) -> int:
        """Compute cells again from their originals; how many have another value than before. An original on which nothing acts is given back."""
        changed = 0
        for name in names:
            key = (sheet, column, name)
            if key not in self._originals:
                continue
            acting = self._acting(key)
            changed += self._write(key, self._play(key, acting))
            if not acting:
                self._forget(key)
        return changed

    def _keep(self, key: Key, original: Original) -> None:
        self._originals[key] = original
        self._dirty.add(SERIES if is_series_sheet_name(key[0]) else ORIGINALS)

    def _forget(self, key: Key) -> None:
        original = self._originals.pop(key, None)
        if original is not None:
            self._dirty |= {SERIES if is_series_sheet_name(key[0]) else ORIGINALS, *([ORIGINALS] if original.typed else [])}

    # ── what was typed since ────────────────────────────────────────────────

    def settle(self, sheet: str, column: str) -> None:
        """Take over what was changed outside the log: the value found is the new original, and the entries so far no longer act on it."""
        if (sheet, column) in self._settled:
            return
        self._settled.add((sheet, column))
        for key in [k for k in self._originals if k[:2] == (sheet, column)]:
            now, original = self.value(*key), self._originals[key]
            if now is None:
                self._drop(key, GONE)
                continue
            if len(now) != len(original.values):
                self._drop(key, TYPED)
                continue
            due = self._play(key, self._acting(key))
            if now == due:
                continue
            other = {i for i, (a, b) in enumerate(zip(now, due)) if not same(a, b)}
            if not other:
                continue
            first = self._play(key, [])
            if all(i in other or same(due[i], first[i]) for i in range(len(due))):
                self._drop(key, TYPED)  # nothing of what was applied is left
            else:
                original.typed.update({(self._last, i): now[i] for i in other})
                self._dirty.add(ORIGINALS)

    def _drop(self, key: Key, why: str) -> None:
        for entry in self._acting(key):
            del entry.names[key[2]]
            entry.dropped[key[2]] = why
            self._dirty.add(CELLS)
        self._forget(key)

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

    def apply(self, function: str, kind: str, sheet: str, column: str, amounts: Mapping[str, float], *, parameters: dict[str, Any], target: str, source: str,
              time: str, actor: str = "", mode: str = "replace", keep: Iterable[int] = ()) -> tuple[int | None, int]:
        """Write an entry and compute its cells.

        Args:
            function: whose log it stands in.
            amounts: cell name -> amount, as the kind reads it.
            parameters: what the user entered, for the line of the log; the kind may read them.
            target: the rows, in words.
            source: the tool that applied it.
            mode: ``replace`` takes out the earlier entries of this kind on these cells; ``add`` leaves them, so both act.
            keep: entries that ``replace`` leaves: the lines given together with this one.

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
        replaced, dirty = False, set(self._dirty)
        for entry in list(self.entries.values()):
            if self._replaced(entry, kind, sheet, column, mode, keep):
                replaced = self._take_out(entry, amounts) or replaced
        self._last += 1
        entry = Entry(self._last, function, kind, sheet, column, target, dict(parameters), time, actor, source, names={n: float(a) for n, a in amounts.items()})
        self.entries[entry.id] = entry
        self._dirty |= {LOG, CELLS}
        for name in amounts:
            if (sheet, column, name) not in self._originals:
                self._keep((sheet, column, name), Original(self.value(sheet, column, name) or []))
        changed = self._compute(sheet, column, amounts)
        if not changed and not replaced:
            del self.entries[entry.id]
            self._last -= 1
            self._compute(sheet, column, amounts)
            self._dirty = dirty
            return None, 0
        return entry.id, changed

    def _take_out(self, entry: Entry, names: Iterable[str]) -> bool:
        """Take cells out of an entry, and the entry when none is left."""
        found = [n for n in names if n in entry.names or n in entry.dropped]
        for name in found:
            entry.names.pop(name, None)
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
        for entry in [self._of(function, i) for i in ids]:
            self.settle(entry.sheet, entry.column)
            cells.setdefault((entry.sheet, entry.column), {}).update(dict.fromkeys(entry.names))
            del self.entries[entry.id]
            self._dirty |= {LOG, CELLS}
        return sum(self._compute(sheet, column, names) for (sheet, column), names in cells.items())

    def back_to(self, function: str, entry_id: int | None) -> tuple[list[int], int]:
        """Take out every entry of a function after ``entry_id``, all of them for ``None``; ``(entries, cells with another value)``."""
        if entry_id is not None:
            self._of(function, entry_id)
        ids = [e.id for e in self.entries.values() if e.function == function and (entry_id is None or e.id > entry_id)]
        return ids, self.remove(function, ids)

    def restore(self, sheet: str, column: str, values: Mapping[str, Any]) -> None:
        """Put given values into cells and take every entry off them."""
        self.settle(sheet, column)
        for name, value in values.items():
            for entry in self._acting((sheet, column, name)):
                self._take_out(entry, [name])
            self._forget((sheet, column, name))
            self._write((sheet, column, name), [value])

    # ── reads ───────────────────────────────────────────────────────────────

    def original(self, sheet: str, column: str, name: str) -> list[Any] | None:
        """The original of a cell: its present values where nothing acts on it."""
        found = self._originals.get((sheet, column, name))
        return self.value(sheet, column, name) if found is None else self._play((sheet, column, name), [])

    def on(self, sheet: str, column: str, names: Iterable[str]) -> list[int]:
        """The entries that act on one of these cells."""
        self.settle(sheet, column)
        wanted = set(names)
        return [i for i, e in sorted(self.entries.items()) if (e.sheet, e.column) == (sheet, column) and wanted & set(e.names)]

    @staticmethod
    def words(entry: Entry) -> str:
        """An entry in one line."""
        return f"{entry.sheet if not entry.column else entry.column} of {entry.target} {kinds.words(entry.kind, entry.parameters)}"

    def view(self, *, function: str | None = None, sheet: str | None = None, column: str | None = None, ids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        """Entries as the screen and the MCP show them, the oldest first."""
        wanted = None if ids is None else set(ids)
        found = [e for i, e in sorted(self.entries.items()) if (wanted is None or i in wanted) and function in (None, e.function) and sheet in (None, e.sheet) and column in (None, e.column)]
        return [self._view(e) for e in found]

    def _view(self, entry: Entry) -> dict[str, Any]:
        self.settle(entry.sheet, entry.column)
        series, cells, hours = is_series_sheet_name(entry.sheet), [], {}

        def shown(values: list[Any] | None) -> Any:
            if not series:
                return values[0] if values else None
            found = numbers(values or [])
            found = found[~np.isnan(found)]
            return float(found.mean()) if found.size else None

        for name in entry.names:
            cells.append({"name": name, "original": shown(self.original(entry.sheet, entry.column, name)), "value": shown(self.value(entry.sheet, entry.column, name))})
            typed = {at for after, at in self._originals[(entry.sheet, entry.column, name)].typed if after >= entry.id}
            if typed:
                hours[name] = len(typed)
        return {
            "id": entry.id, "function": entry.function, "kind": entry.kind, "sheet": entry.sheet, "column": entry.column, "target": entry.target,
            "parameters": entry.parameters, "text": self.words(entry), "time": entry.time, "actor": entry.actor, "source": entry.source, "series": series, "cells": cells,
            "typed": [n for n, why in entry.dropped.items() if why == TYPED], "gone": [n for n, why in entry.dropped.items() if why == GONE], "typedHours": hours,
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
        for column in dict.fromkeys(c for r in stored for c in r if ":" in c):
            sheet, name = column.split(":", 1)
            values = [r.get(column) for r in stored]
            length = len(self.rows(sheet) or [])
            if all(v is None for v in values[length:]):
                values = values[:length]
            self._originals[(sheet, "", name)] = Original(values)
        for r in self._read(ORIGINALS) or []:
            key = (text(r.get("sheet")), text(r.get("column")), text(r.get("name")))
            if r.get("at") is None or text(r.get("at")) == "":
                self._originals[key] = Original([r.get("original")])
            elif key in self._originals and int(r["at"]) < len(self._originals[key].values):
                self._originals[key].typed[(int(r["after"]), int(r["at"]))] = r.get("original")
        self._last = max([0, *self.entries, *(after for o in self._originals.values() for after, _at in o.typed)])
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
            else:
                originals.append({"sheet": sheet, "column": column, "name": name, "original": o.values[0], "at": None, "after": None})
            originals += [{"sheet": sheet, "column": column, "name": name, "original": v, "at": at, "after": after} for (after, at), v in sorted(o.typed.items(), key=lambda t: t[0])]
        return {LOG: log, CELLS: cells, ORIGINALS: originals, SERIES: series}

    def changes(self) -> dict[str, list[Row]]:
        """The sheets that are other than when the book was opened, whole."""
        log = self._dump() if self._dirty else {}
        return {**{s: self.rows(s) or [] for s in sorted(self._changed)}, **{s: rows for s, rows in log.items() if s in self._dirty}}
