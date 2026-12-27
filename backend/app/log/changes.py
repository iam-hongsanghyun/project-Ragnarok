r"""What one point of the tree did to its part, taken back and done again (:mod:`.tree`).

A change is JSON:

``entries``    ``{number: [before, after]}``: entries of the log written, taken out or altered; ``None`` where there is none
``originals``  ``[[sheet, column, name], before, after]``: what was typed over an original, and originals that left with their cell
``rows``       the values and rows that no entry of the log explains, by sheet (:func:`rows_changed`)
``hook``       the operation moves snapshots; its kind takes it back (``undo``) and does it again (``redo``). ``kept``: entry -> what the latter needs (:func:`kept`)
``unknown``    a point of a project of before the tree: what its operation did to rows is found when it is taken back for the first time

Algorithm:
    From a point $a$ to a point $b$ of a tree with the last common point $c$, for every cell with an original $o$:

    $$ E_b = E_a \ominus \Delta_a \ominus \dots \ominus \Delta_{c+1} \oplus \Delta_{c+1'} \oplus \dots \oplus \Delta_b, \qquad v = (f_{e_n} \circ \dots \circ f_{e_1})(o), \; e_i \in E_b $$

    ASCII: take the changes back from a to c, do those from c to b again, then v = f_n(...f_1(o)) with the entries that act at b.

    E: the entries that act and the values typed over originals; Delta: the change of a point; v and o: value and original of a cell, in the unit of its column.
    So a value of the log is never stored with a point: it is computed from the original. Other values are stored as they were before and after.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from backend.app.hook_registry.table import use as from_table

from . import kinds
from .book import (
    GONE,
    SHEETS,
    SNAPSHOTS,
    Book,
    Entry,
    Key,
    Original,
    Row,
    is_component,
    places_of,
    same,
)
from .tree import REBUILT, START, Change, Tree

is_series_sheet_name = from_table("session.is_series_sheet_name")
series_index_col = from_table("session.series_index_col")

BEFORE, AFTER = 0, 1
Rows = list[Row] | None


@dataclass
class State:
    """The log of a book at one moment."""

    entries: dict[int, dict[str, Any]]
    originals: dict[Key, tuple[list[Any], dict[tuple[int, int], Any], int | None]]


def state(book: Book) -> State:
    return State({i: _frozen(e) for i, e in book.entries.items()}, {k: (o.values, dict(o.typed), o.of) for k, o in book.originals.items()})


def _frozen(entry: Entry) -> dict[str, Any]:
    return {**vars(entry), "parameters": dict(entry.parameters), "names": dict(entry.names), "dropped": dict(entry.dropped), "given": dict(entry.given)}


def plain(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    """An entry to compare: without what the program itself changes in it when the snapshots move (a given series is lined up again)."""
    if entry is None:
        return None
    own = kinds.of(entry["kind"]).own
    return {**entry, "given": sorted(entry["given"]), "parameters": {k: v for k, v in entry["parameters"].items() if k not in own}}


def kept(entry: Mapping[str, Any], read: Callable[[str], Rows], away: dict[str, list[int]]) -> dict[str, Any]:
    """What ``redo`` needs beside the entry: the places of the snapshots it took away, by sheet, and the snapshots that its given series stand at."""
    rows = read(entry["sheet"]) or []
    return {"away": away, "stamps": [str(r.get(series_index_col(list(rows[0])))) for r in rows] if entry["given"] and rows else []}


def _original(found: tuple[list[Any], dict[tuple[int, int], Any], int | None] | None) -> dict[str, Any] | None:
    return None if found is None else {"values": found[0], "typed": [[after, at, v] for (after, at), v in found[1].items()], "of": found[2]}


def logged(before: State, after: State) -> dict[str, dict[str, set[str]]]:
    """The cells whose values come from the log: ``{sheet: {column: {name}}}``."""
    out: dict[str, dict[str, set[str]]] = {}
    for sheet, column, name in {**before.originals, **after.originals}:
        out.setdefault(sheet, {}).setdefault(column, set()).add(name)
    return out


# ── what changed ─────────────────────────────────────────────────────────────

def log_changed(before: State, after: State, owner: Callable[[Key], str]) -> dict[str, Change]:
    """The entries and originals that are other than before, by part."""
    out: dict[str, Change] = {}
    for i in sorted({*before.entries, *after.entries}):
        was, now = before.entries.get(i), after.entries.get(i)
        if plain(was) != plain(now):
            out.setdefault((now or was or {})["function"], {}).setdefault("entries", {})[str(i)] = [was, now]
    for key in dict.fromkeys([*before.originals, *after.originals]):
        old, new = before.originals.get(key), after.originals.get(key)
        if old == new or (old is None and new is not None and not new[1]):
            continue  # an original that came with an entry is kept for good
        a, b = _original(old), _original(new)
        if a and b and a["values"] == b["values"]:
            a["values"] = b["values"] = None  # the first original stays: only what was typed changed
        elif b and a is None:
            a = {"values": None, "typed": [], "of": b["of"]}
        out.setdefault(owner(key), {}).setdefault("originals", []).append([list(key), a, b])
    return out


def _filled(row: Mapping[str, Any], explained: Mapping[str, set[str]], name: str) -> dict[str, Any]:
    return {c: v for c, v in row.items() if v is not None and v != "" and name not in explained.get(c, ())}


def rows_changed(sheet: str, before: Rows, after: Rows, explained: Mapping[str, set[str]], owner: Callable[[str, Mapping[str, Any]], str],
                 only: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """The rows and values of a sheet that are other than before, by part, without those of the log.

    A row belongs to the part it belonged to before; a new one to the part it belongs to now. ``explained``: column -> names of the cells of the log.
    ``only``: the assets of a series that can have changed.

    Returns:
        Part -> one of ``{"whole": [rows, rows]}`` (a sheet whose rows have no names), ``{"cells", "gone", "new"}`` or, for a series, ``{"columns", "labels"}``.
    """
    if is_series_sheet_name(sheet):
        return _series_changed(sheet, before, after, explained.get("", set()), owner, only)
    old, new = before or [], after or []
    a, b = places_of(sheet, old), places_of(sheet, new)
    if sheet == SNAPSHOTS or not is_component(sheet) or not any(not n.startswith("#") for n in [*a, *b]):
        whole = len(old) != len(new) or any(not _alike(x, y, explained, f"#{i + 1}") for i, (x, y) in enumerate(zip(old, new, strict=False)))
        return {owner(sheet, {}): {"sheet": sheet, "whole": [before, after]}} if whole else {}
    out: dict[str, dict[str, Any]] = {}

    def mine(row: Mapping[str, Any]) -> dict[str, Any]:
        return out.setdefault(owner(sheet, row), {"sheet": sheet, "cells": [], "gone": [], "new": []})

    for name, i in a.items():
        if name not in b:
            mine(old[i])["gone"].append([i, name, old[i]])
        elif name.startswith("#"):  # a row without a name of its own is told apart by its place only
            if not _alike(old[i], new[b[name]], explained, name):
                piece = mine(old[i])
                piece["gone"].append([i, name, old[i]])
                piece["new"].append([b[name], name, new[b[name]]])
        else:
            x, y = _filled(old[i], explained, name), _filled(new[b[name]], explained, name)
            if other := [[name, c, x.get(c), y.get(c)] for c in dict.fromkeys([*x, *y]) if not same(x.get(c), y.get(c))]:
                mine(old[i])["cells"] += other
    for name, i in b.items():
        if name not in a:
            mine(new[i])["new"].append([i, name, new[i]])
    return out


def _alike(x: Row, y: Row, explained: Mapping[str, set[str]], name: str) -> bool:
    a, b = _filled(x, explained, name), _filled(y, explained, name)
    return all(same(a.get(c), b.get(c)) for c in {**a, **b})


def _series_changed(sheet: str, before: Rows, after: Rows, explained: set[str], owner: Callable[[str, Mapping[str, Any]], str], only: set[str] | None) -> dict[str, dict[str, Any]]:
    old, new = before or [], after or []
    out: dict[str, dict[str, Any]] = {}
    if not old and not new:
        return out
    index = series_index_col(list((new or old)[0]))
    of = max(len(old), len(new))
    columns = [c for c in dict.fromkeys(c for r in [*old, *new] for c in r) if c != index and c not in explained and (only is None or c in only)]
    names = [r.get(index) for r in new or old]
    for column in columns:
        x, y = ([r.get(column) for r in rows] if rows else [None] * of for rows in (old, new))
        if x == y:
            continue
        at = [i for i, (p, q) in enumerate(zip(x, y, strict=True)) if not same(p, q)]
        if at:
            found = out.setdefault(owner(sheet, {"name": column}), {"sheet": sheet, "of": of, "index": index, "names": names if not old or not new else None, "columns": {}})
            found["columns"][column] = [None if len(at) == of else at, [x[i] for i in at], [y[i] for i in at]]
    if old and new:
        labels = [[r.get(index) for r in rows] for rows in (old, new)]
        if labels[0] != labels[1]:
            out.setdefault(owner(SNAPSHOTS, {}), {"sheet": sheet, "of": of, "index": index, "names": None, "columns": {}})["labels"] = labels
    return out


def other_axis(sheet: str, before: Rows, after: Rows) -> bool:
    """Whether a sheet by snapshot has another number of them than before, so nothing of before fits."""
    return (sheet == SNAPSHOTS or is_series_sheet_name(sheet)) and sheet not in SHEETS and bool(before) and bool(after) and len(before or []) != len(after or [])


# ── from one point to another ────────────────────────────────────────────────

@dataclass
class Walk:
    """What was touched on the way. ``back``: the rows put in again, by sheet; ``absent``: what was not there any more to be changed."""

    keys: dict[Key, None] = field(default_factory=dict)
    sheets: dict[str, None] = field(default_factory=dict)
    back: dict[str, set[str]] = field(default_factory=dict)
    absent: list[str] = field(default_factory=list)


def go(book: Book, tree: Tree, part: str, point: int) -> tuple[int, list[str]]:
    """Bring a part to a point of its tree. The values of the log are computed from their originals.

    Returns:
        How many cells of the log have another value, and the rows or series that could not be changed as another part took them away.
    """
    up, down = tree.way(tree.place(part), tree.point(part, point))
    if any(tree.points[i].kind == REBUILT for i in [*up, *down]):
        raise ValueError(f"The model was made anew as a whole between here and point {point} of {part}. Take that back in the journal first (undo_journal_entry).")
    if not up and not down:
        return 0, []
    book.settle_all()
    walk = Walk()
    for i in up:
        change = tree.change(i)
        if change.get("unknown"):
            change = _find_out(book, change, walk)
            tree.know(i, change)
        else:
            step(book, change, BEFORE, walk)
    for i in down:
        step(book, tree.change(i), AFTER, walk)
    _again(book, tree, part, walk)
    changed = finish(book, walk)
    tree.go(part, point)
    return changed, walk.absent


def step(book: Book, change: Change, to: int, walk: Walk) -> None:
    """Take a change back (``BEFORE``) or do it again (``AFTER``)."""
    if change.get("hook"):
        _hooked(book, change, to, walk)
    else:
        for i, pair in change.get("entries", {}).items():
            _entry(book, int(i), pair[to], walk)
        for key, before, after in change.get("originals", []):
            _put_original(book, (key[0], key[1], key[2]), (before, after)[to], walk)
    for piece in change.get("rows", []):
        _rows(book, piece, to, walk)


def inverse(change: Change) -> Change:
    """The change that takes this one back."""
    out = dict(change)
    if "entries" in change:
        out["entries"] = {i: pair[::-1] for i, pair in change["entries"].items()}
    if "originals" in change:
        out["originals"] = [[key, after, before] for key, before, after in change["originals"]]
    if "rows" in change:
        out["rows"] = [_turned(piece) for piece in change["rows"]]
    return out


def _turned(piece: dict[str, Any]) -> dict[str, Any]:
    out = dict(piece)
    for key in ("whole", "labels"):
        if piece.get(key):
            out[key] = piece[key][::-1]
    if "cells" in piece:
        out |= {"cells": [[n, c, y, x] for n, c, x, y in piece["cells"]], "gone": piece["new"], "new": piece["gone"]}
    if "columns" in piece:
        out["columns"] = {c: [at, y, x] for c, (at, x, y) in piece["columns"].items()}
    return out


class OtherSnapshotsError(ValueError):
    """A point has values by snapshot, and another part has changed the snapshots since."""

    def __init__(self, sheet: str) -> None:
        super().__init__(f"The model has other snapshots now than this point has values for ({sheet}). Bring the part that changed the snapshots to its point of then first.")


def _fits(book: Book, sheet: str, count: int) -> None:
    if is_series_sheet_name(sheet) and (rows := book.rows(sheet) or book.rows(SNAPSHOTS)) and len(rows) != count:
        raise OtherSnapshotsError(sheet)


def _entry(book: Book, i: int, wanted: dict[str, Any] | None, walk: Walk) -> None:
    for values in (wanted or {}).get("given", {}).values():
        _fits(book, (wanted or {})["sheet"], len(values))
    now = book.entries.get(i)
    for entry in (now, wanted and Entry(**wanted)):
        if entry:
            walk.keys.update(dict.fromkeys((entry.sheet, entry.column, n) for n in entry.names))
    book.put_entry(i, None if wanted is None else Entry(**{**wanted, "parameters": dict(wanted["parameters"]), "names": dict(wanted["names"]),
                                                         "dropped": dict(wanted["dropped"]), "given": dict(wanted["given"])}))


def _put_original(book: Book, key: Key, wanted: dict[str, Any] | None, walk: Walk) -> None:
    walk.keys[key] = None
    now = book.originals.get(key)
    if wanted is None:
        book.put_original(key, None)
        return
    values = wanted["values"] if wanted["values"] is not None else now.values if now else None
    if values is not None:
        _fits(book, key[0], len(values))
        book.put_original(key, Original(list(values), {(after, at): v for after, at, v in wanted["typed"]}, wanted["of"]))


def _rows(book: Book, piece: dict[str, Any], to: int, walk: Walk) -> None:
    sheet = piece["sheet"]
    walk.sheets[sheet] = None
    if "whole" in piece:
        rows = piece["whole"][to]
        book.set_rows(sheet, None if rows is None else [dict(r) for r in rows])
    elif "columns" in piece:
        _columns(book, piece, to, walk)
    else:
        out, back = (piece["new"], piece["gone"]) if to == BEFORE else (piece["gone"], piece["new"])
        rows, places = list(book.rows(sheet) or []), book.names(sheet)
        walk.absent += [f"{name} in {sheet}" for _at, name, _row in out if name not in places]
        drop = {places[name] for _at, name, _row in out if name in places}
        rows = [r for i, r in enumerate(rows) if i not in drop]
        there = places_of(sheet, rows)
        for at, name, row in sorted(back, key=lambda r: r[0]):
            if name.startswith("#") or name not in there:
                rows.insert(min(at, len(rows)), dict(row))
                walk.back.setdefault(sheet, set()).add(name)
        book.set_rows(sheet, rows)
        _cells(book, sheet, piece["cells"], to, walk)


def _cells(book: Book, sheet: str, cells: Iterable[list[Any]], to: int, walk: Walk) -> None:
    rows, places = list(book.rows(sheet) or []), book.names(sheet)
    for name, column, *values in cells:
        original = book.originals.get((sheet, column, name))
        if name in places and original is not None:  # typed before the first entry on this cell: it is the original that changes
            _base(book, (sheet, column, name), {0: values[to]}, walk)
        elif name not in places:
            walk.absent.append(f"{column} of {name} in {sheet}")
        elif values[to] is None:
            rows[places[name]] = {c: v for c, v in rows[places[name]].items() if c != column}
        else:
            rows[places[name]] = {**rows[places[name]], column: values[to]}
    book.set_rows(sheet, rows)


def _columns(book: Book, piece: dict[str, Any], to: int, walk: Walk) -> None:
    sheet, index = piece["sheet"], piece["index"]
    rows = [dict(r) for r in book.rows(sheet) or []] or [{index: n} for n in piece["names"] or []]
    if len(rows) != piece["of"]:
        raise OtherSnapshotsError(sheet)
    for column, (at, *values) in piece["columns"].items():
        if (sheet, "", column) in book.originals:
            _base(book, (sheet, "", column), dict(zip(range(len(rows)) if at is None else at, values[to], strict=True)), walk)
            continue
        for i, value in zip(range(len(rows)) if at is None else at, values[to], strict=True):
            if value is None:
                rows[i].pop(column, None)
            else:
                rows[i][column] = value
    if piece.get("labels"):
        rows = [{**r, index: label} for r, label in zip(rows, piece["labels"][to], strict=True)]
    book.set_rows(sheet, rows)


def _base(book: Book, key: Key, values: Mapping[int, Any], walk: Walk) -> None:
    """Change the original itself. The value of before is not lost: the point that changed it has it."""
    now = book.originals[key]
    book.put_original(key, Original([values.get(i, v) for i, v in enumerate(now.values)], dict(now.typed), now.of))
    walk.keys[key] = None


def _hooked(book: Book, change: Change, to: int, walk: Walk) -> None:
    """A change of an operation with ``redo``: it takes its own rows and snapshots back and does them again."""
    pairs = {int(i): pair for i, pair in change.get("entries", {}).items()}
    leave = [i for i, pair in pairs.items() if pair[to] is None]
    come = [i for i, pair in pairs.items() if pair[1 - to] is None]
    _take_out(book, [i for i in leave if i in book.entries], walk)
    for i in come:
        entry = Entry(**pairs[i][to])
        if redo := kinds.of(entry.kind).redo:
            redo(book, entry, change["kept"][str(i)])
    for i, pair in pairs.items():
        if pair[to] is not None:
            if i in come and i in book.entries:  # its kind has put it in itself
                now = book.entries[i]
                walk.keys.update(dict.fromkeys((now.sheet, now.column, n) for n in now.names))
            else:
                _entry(book, i, pair[to], walk)
            walk.sheets[pair[to]["sheet"]] = None


def _take_out(book: Book, ids: list[int], walk: Walk) -> None:
    """Take entries out with what they did besides values of cells."""
    entries = [book.entries[i] for i in ids]
    for entry in entries:
        _entry(book, entry.id, None, walk)
    for entry in sorted(entries, key=lambda e: -e.id):
        if undo := kinds.of(entry.kind).undo:
            undo(book, entry)
        walk.sheets[entry.sheet] = None


def _find_out(book: Book, change: Change, walk: Walk) -> Change:
    """Take back a change whose rows are unknown; the change with them."""
    first = {s: [dict(r) for r in rows] for s, rows in book.model().items() if not is_series_sheet_name(s)} | {s: rows for s, rows in book.model().items() if is_series_sheet_name(s)}
    before = state(book)
    book.stash.clear()
    _take_out(book, [int(i) for i in change["entries"] if int(i) in book.entries], walk)
    explained = logged(before, state(book))
    pieces = [piece for s in list(book.stash) for piece in rows_changed(s, book.rows(s), first.get(s), explained.get(s, {}), lambda _s, _r: "").values()]
    return {**{k: v for k, v in change.items() if k != "unknown"}, "rows": pieces}


def _again(book: Book, tree: Tree, part: str, walk: Walk) -> None:
    """Rows that came back have the values their other parts gave them since."""
    if not walk.back:
        return
    for other in tree.places:
        if other == part:
            continue
        for point in tree.line(tree.place(other)):
            for piece in tree.change(point).get("rows", []):
                names = walk.back.get(piece["sheet"])
                if names and (cells := [c for c in piece.get("cells", []) if c[0] in names]):
                    _cells(book, piece["sheet"], cells, AFTER, walk)


def finish(book: Book, walk: Walk) -> int:
    """Compute the cells of the log that were touched; how many have another value."""
    for entry in book.entries.values():
        if is_series_sheet_name(entry.sheet) and any((entry.sheet, "", n) in walk.keys for n in entry.names):
            here = {str(r.get("name")) for r in book.rows(entry.sheet.split("-", 1)[0]) or []}
            book.open_series(entry.sheet, [n for n in entry.names if n in here])
        for name in list(entry.names):
            key = (entry.sheet, entry.column, name)
            if key not in book.originals and (now := book.value(*key)) is not None:
                book.put_original(key, Original(now, of=len(book.rows(entry.sheet) or []) if entry.sheet == SNAPSHOTS else None))
                walk.keys[key] = None
    keys = dict.fromkeys([*walk.keys, *(k for k in book.originals if k[0] in walk.sheets)])
    changed = 0
    for key in keys:
        if key in book.originals and book.value(*key) is not None:
            changed += book.compute(key)
    for key in [k for k in book.originals if book.value(*k) is None]:
        book.drop(key, GONE)
    for entry in book.entries.values():
        for name in [n for n in entry.names if (entry.sheet, entry.column, n) not in book.originals]:
            entry.dropped[name] = GONE
            del entry.names[name]
    book.close_blank({k[0] for k in keys if is_series_sheet_name(k[0])} | {s for s in walk.sheets if is_series_sheet_name(s)})
    book.seen()
    return changed


# ── a project of before the tree ─────────────────────────────────────────────

def grow(book: Book, tree: Tree, owner: Callable[[Key], str]) -> None:
    """The log of a project that has no tree yet, as one branch per part: its entries in order, and what was typed between them."""
    book.settle_all()
    now = state(book)
    steps: list[tuple[int, int, str, Change, dict[str, str]]] = []
    together: dict[tuple[str, int], tuple[Change, dict[str, str]]] = {}
    for i, entry in sorted(book.entries.items()):
        first = int(entry.parameters.get("with", i))
        if (entry.function, first) not in together:
            kind = kinds.of(entry.kind)
            change: Change = {"entries": {}}
            if kind.redo:
                change |= {"hook": True, "kept": {}}
            elif kind.undo:
                change["unknown"] = True
            together[entry.function, first] = change, {"text": Book.words(entry), "time": entry.time, "actor": entry.actor, "source": entry.source, "kind": "applied"}
            steps.append((i, 0, entry.function, *together[entry.function, first]))
        mine = together[entry.function, first][0]
        mine["entries"][str(i)] = [None, now.entries[i]]
        if "kept" in mine:
            mine["kept"][str(i)] = kept(now.entries[i], book.rows, book.away(i))
    typed: dict[tuple[str, int], list[Any]] = {}
    for key, (_values, cells, of) in now.originals.items():
        known: list[list[Any]] = []
        for after in sorted({a for a, _at in cells}):
            more = [*known, *([a, at, v] for (a, at), v in cells.items() if a == after)]
            typed.setdefault((owner(key), after), []).append([list(key), {"values": None, "typed": known, "of": of}, {"values": None, "typed": more, "of": of}])
            known = more
    for (part, after), found in typed.items():
        steps.append((after, 1, part, {"originals": found}, {"text": typed_words([f[0] for f in found]), "time": "", "actor": "", "source": "", "kind": "typed"}))
    for number, _order, part, change, about in sorted(steps, key=lambda s: s[:2]):
        tree.add(part, change, last=number, **about)


def typed_words(keys: Iterable[Any]) -> str:
    """Which cells were typed, in words."""
    found: dict[str, list[str]] = {}
    for sheet, column, name in keys:
        found.setdefault(column or sheet, []).append(str(name))
    return "; ".join(f"{column} of {', '.join(dict.fromkeys(names))}" for column, names in found.items())


def entries_at(tree: Tree, part: str, now: State) -> Iterable[tuple[int, dict[int, dict[str, Any]], bool]]:
    """From the present place back to the start: ``(point, the entries of the part there, whether only the log changed since)``."""
    entries, clean = {i: e for i, e in now.entries.items() if e["function"] == part}, True
    point = tree.place(part)
    while point != START:
        if tree.points[point].kind == REBUILT:
            return
        change = tree.change(point)
        for i, (was, _after) in change.get("entries", {}).items():
            entries.pop(int(i), None)
            if was is not None:
                entries[int(i)] = was
        own = [int(i) for i in change.get("entries", {})]
        clean = clean and not change.get("originals") and (not change.get("rows") or bool(own))
        point = tree.points[point].parent
        yield point, dict(entries), clean


def _shown(value: Any) -> Any:
    """A value as an answer can hold it: JSON has no infinity, which would read as a blank cell."""
    return str(value) if isinstance(value, float) and math.isinf(value) else value


def told(change: Change) -> list[dict[str, Any]]:
    """What a change did, one line per entry, cell, row or series. A series is told by the number of its snapshots that changed."""
    out: list[dict[str, Any]] = []
    for i, (was, now) in change.get("entries", {}).items():
        entry = Entry(**(now or was))
        out.append({"what": "entry", "entry": int(i), "text": Book.words(entry), "sheet": entry.sheet, "column": entry.column, "names": list(entry.names or entry.dropped),
                    "state": "applied" if was is None else "taken out" if now is None else "altered"})
    for (sheet, column, name), was, now in change.get("originals", []):
        cells = [{(after, at): v for after, at, v in (side or {}).get("typed", [])} for side in (was, now)]
        out.append({"what": "typed", "sheet": sheet, "column": column, "name": name, "values": len({*cells[0].items()} ^ {*cells[1].items()}) if is_series_sheet_name(sheet) else 1,
                    "after": None if is_series_sheet_name(sheet) else next(iter(reversed(cells[1].values())), None)})
    for piece in change.get("rows", []):
        sheet = piece["sheet"]
        if "whole" in piece:
            out.append({"what": "sheet", "sheet": sheet, "before": len(piece["whole"][BEFORE] or []), "after": len(piece["whole"][AFTER] or [])})
        out += [{"what": "series", "sheet": sheet, "name": c, "values": len(before)} for c, (_at, before, _after) in piece.get("columns", {}).items()]
        out += [{"what": "cell", "sheet": sheet, "column": c, "name": n, "before": _shown(x), "after": _shown(y)} for n, c, x, y in piece.get("cells", [])]
        out += [{"what": what, "sheet": sheet, "name": n, "row": {c: _shown(v) for c, v in row.items()}} for key, what in (("gone", "row removed"), ("new", "row added")) for _at, n, row in piece.get(key, [])]
    return out
