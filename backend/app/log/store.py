"""The book of a session: read from the project, changed under the lock of its journal and written back in one step, with a point in the tree of each part.

Every change of the model comes through here: an operation of the log (:func:`change`), going to another point (:func:`go`), and an edit written straight
into the sheets (:func:`tracked`, called by :mod:`backend.app.journal`). The journal lists each as one entry, which names the points; taking it back leads the parts
to the points of before (:func:`take_back`). No copy of the project is made.
"""
from __future__ import annotations

import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, TypeVar

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from . import changes, kinds, parts
from .book import LOG, ORIGINALS, OWN_SHEETS, SERIES, SHEETS, Book, Key, Row
from .changes import State
from .tree import REBUILT, START, TREE, TREE_SHEETS, Change, Point, Tree

actor_context = use("events.actor_context")
journal = use("journal.journal")
model_store = use("session.model_store")
is_series_sheet_name = use("session.is_series_sheet_name")
other_axis = changes.other_axis

journal.keep_points_with(sys.modules[__name__])

T = TypeVar("T")
U = TypeVar("U")
ALL = 10_000_000  # rows of a page: every row of a sheet
Reader = Callable[[str], list[Row] | None]
#: Part -> ``[the point before, the point after]``.
Places = dict[str, list[int]]


def _reader(session_id: str) -> Reader:
    def read(sheet: str) -> list[Row] | None:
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


def _key_owner(book: Book, before: Reader | None = None) -> Callable[[Key], str]:
    """The part of a cell of the log: that of its entries, else of its row, now or before."""
    by_entry = {(e.sheet, e.column, n): e.function for e in book.entries.values() for n in [*e.names, *e.dropped]}
    owner = parts.owner_of(book.rows)

    def of(key: Key) -> str:
        if key in by_entry:
            return by_entry[key]
        component = parts.component_of(key[0])
        for read in (book.rows, before):
            rows = read(component) if read else None
            if row := next((r for r in rows or [] if str(r.get("name")) == key[2]), None):
                return owner(key[0], row)
        return owner(key[0], {})

    return of


def tree_of(book: Book) -> Tree:
    """The tree of a project; one made from its log where it has none yet."""
    tree = Tree(book.rows)
    if not tree and book.entries:
        changes.grow(book, tree, _key_owner(book))
    return tree


def tree(session_id: str) -> Tree:
    """The tree of a session, to read. The originals are read only where the project has no tree yet."""
    if not model_store.has_model(session_id):
        raise HTTPException(status_code=400, detail="No working model in this session.")
    parts.parts()
    found = Tree(_reader(session_id))
    return found or tree_of(opened(session_id))


# ── a change becomes points ──────────────────────────────────────────────────

def _row_owner(book: Book, before: Reader) -> Callable[[str, Mapping[str, Any]], str]:
    """``(sheet, row) -> part``; for a series the row has only the name of the asset."""
    owner = parts.owner_of(book.rows)
    found: dict[str, dict[str, Row]] = {}

    def of(sheet: str, row: Mapping[str, Any]) -> str:
        component = parts.component_of(sheet)
        if component == sheet:
            return owner(sheet, row)
        if component not in found:
            found[component] = {str(r.get("name")): r for rows in (book.rows(component), before(component)) for r in rows or []}
        return owner(component, found[component].get(str(row.get("name")), row))

    return of


def _did(book: Book, before: State, after: State, rows: Reader, sheets: Iterable[str], only: set[str] | None = None) -> dict[str, Change]:
    """What was done, by part. ``rows``: the sheets as they were; ``sheets``: those whose rows can have changed beside the log."""
    found = changes.log_changed(before, after, _key_owner(book, rows))
    written = {i for change in found.values() for i in change.get("entries", {})}
    named = [(after.entries.get(int(i)) or before.entries[int(i)]) for i in written]
    if hooked := [e for e in named if kinds.of(e["kind"]).redo]:
        # The operation moves snapshots and takes them back itself: nothing of its rows is kept.
        found = _entries_only(found)
        for e in hooked:
            change = found[e["function"]]
            change["hook"] = True
            there = e["id"] in book.entries
            change.setdefault("kept", {})[str(e["id"])] = changes.kept(e, book.rows if there else rows, book.away(e["id"]) if there else _away(rows, e["id"]))
        return found
    own = {e["function"] for e in named if kinds.of(e["kind"]).undo}  # the rows that an operation writes are its own, whatever part they would belong to
    owner = _row_owner(book, rows)
    explained = changes.logged(before, after)
    for sheet in sheets:
        if sheet in SHEETS:
            continue
        for part, piece in changes.rows_changed(sheet, rows(sheet), book.rows(sheet), explained.get(sheet, {}), owner, only).items():
            found.setdefault(next(iter(own)) if len(own) == 1 else part, {}).setdefault("rows", []).append(piece)
    return found


def _entries_only(found: dict[str, Change]) -> dict[str, Change]:
    """The changes of an operation that moved the snapshots: the originals by snapshot were only lined up again, and that is no change of theirs."""
    return {part: {"entries": change["entries"]} for part, change in found.items() if "entries" in change}


def _away(rows: Reader, entry: int) -> dict[str, list[int]]:
    """The snapshots an entry had taken away before it was taken out."""
    out: dict[str, list[int]] = {}
    for r in rows("RAGNAROK_LogRows") or []:
        if int(r["entry"]) == entry:
            out.setdefault(str(r["sheet"]), []).append(int(r["at"]))
    return out


def _file(tree: Tree, did: Mapping[str, Change], *, kind: str, text: str, last: int, words: Mapping[str, str] | None = None, source: str = "") -> Places:
    """A point for every part that a change touched."""
    places: Places = {}
    op: int | None = None
    for part, change in did.items():
        here = tree.place(part)
        point = tree.add(part, change, kind=kind, text=(words or {}).get(part, text), last=last, op=op, source=source, **now())
        op = point.op if op is None else op
        places[part] = [here, point.id]
    return places


def _words(book: Book, did: Mapping[str, Change]) -> tuple[dict[str, str], str]:
    """What was applied, by part, and the tool that did it."""
    said, source = {}, ""
    for part, change in did.items():
        new = [book.entries[int(i)] for i, pair in change.get("entries", {}).items() if pair[1] is not None and pair[0] is None and int(i) in book.entries]
        if new:
            first = [e for e in new if "with" not in e.parameters] or new
            said[part], source = "; ".join(Book.words(e) for e in first), first[0].source
    return said, source


# ── written ──────────────────────────────────────────────────────────────────

def _write(session_id: str, book: Book, tree: Tree) -> dict[str, Any] | None:
    """Store what a book and its tree changed. The store is written directly: the functions of the journal would ask for its lock again."""
    raw, sheets = model_store.unjournaled(), book.changes()
    if book.whole:
        meta = model_store.get_meta(session_id) or {}
        log = {s: rows for s in OWN_SHEETS if (rows := book.stored(s)) is not None}
        return raw.save_model(session_id, {**book.model(), **log, **sheets, **tree.sheets()}, filename=str(meta.get("filename") or ""), scenario_name=str(meta.get("scenarioName") or ""))
    whole, more = tree.written()
    meta = None
    if static := {s: rows for s, rows in sheets.items() if not is_series_sheet_name(s)}:
        meta = raw.merge_static_model(session_id, static)
    if series := {s: rows for s, rows in {**sheets, **whole}.items() if is_series_sheet_name(s)}:
        meta = raw.merge_series_sheets(session_id, series)
    for sheet, rows in more.items():
        meta = model_store.append_rows(session_id, sheet, rows)
    return meta


@dataclass
class Done:
    """What the journal keeps of a change: the sheets that are other than before, and the points."""

    result: Any = None
    sheets: list[str] = field(default_factory=list)
    places: Places = field(default_factory=dict)


def _run(session_id: str, summary: str, fn: Callable[[Book, Tree], tuple[Any, Places]]) -> Any:
    """``fn`` on the book and the tree of a session, under the lock of the journal, as one entry of it. Nothing is written when it changes nothing or raises."""

    def write() -> Done:
        book = opened(session_id)
        tree = tree_of(book)
        found, places = fn(book, tree)
        changed = sorted(book.changed)
        if changed or places or book.dirty:
            _write(session_id, book, tree)
        return Done(found, changed, places)

    return journal.record_log(session_id, summary, write)


def change(session_id: str, summary: str, fn: Callable[[Book], T], answer: Callable[[Book, T], U] | None = None, *, kind: str = "applied") -> Any:
    """Run ``fn`` on the book of a session and write what it changed, as a point of each part it touched. Nothing is written when it changes nothing or raises.

    ``answer``: makes the answer out of the result, after the values that follow others were brought up to date.
    """
    return _run(session_id, summary, _change(session_id, summary, fn, answer, kind))


def _change(session_id: str, summary: str, fn: Callable[[Book], T], answer: Callable[[Book, T], U] | None, kind: str) -> Callable[[Book, Tree], tuple[Any, Places]]:
    def run(book: Book, tree: Tree) -> tuple[Any, Places]:
        before = changes.state(book)
        book.stash.clear()
        after = [then for follower in kinds.followers if (then := follower(book)) is not None]
        found = fn(book)
        for then in after:
            then()
        result = found if answer is None else answer(book, found)
        did = _did(book, before, changes.state(book), _reader(session_id), sorted(book.stash))
        words, source = _words(book, did)
        return result, _file(tree, did, kind=kind, text=summary, last=book.last, words=words if kind == "applied" else None, source=source)

    return run


def changed(session_id: str, summary: str, run: Callable[[Book], dict[str, Any]]) -> dict[str, Any]:
    """Run a function of a part on the log, for a route: a value the log refuses is a 400. Its answer has the entries it wrote as ``log``."""
    try:
        return change(session_id, summary, run, lambda book, found: {**{k: v for k, v in found.items() if k != "ids"}, "log": book.view(ids=found["ids"])})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def now() -> dict[str, str]:
    """When and by whom an entry is made."""
    return {"time": datetime.now(UTC).isoformat(timespec="seconds"), "actor": actor_context.current().actor}


# ── going to another point ───────────────────────────────────────────────────

def _lead(book: Book, tree: Tree, wanted: Mapping[str, int]) -> tuple[int, list[str], Places]:
    """Bring parts to points; ``(cells of the log with another value, what could not be changed, places)``. A part that lost rows by it gets a point for that."""
    places: Places = {}
    changed, absent = 0, []
    # A part whose way changes the snapshots goes first: the points of the others may need them.
    moves = {part: any(tree.change(i).get("hook") for way in tree.way(tree.place(part), tree.point(part, point)) for i in way) for part, point in wanted.items()}
    for part, point in sorted(wanted.items(), key=lambda w: not moves[w[0]]):
        here = tree.place(part)
        if here == point:
            continue
        book.settle_all()
        before = changes.state(book)
        count, missed = changes.go(book, tree, part, point)
        changed, absent = changed + count, absent + missed
        places[part] = [here, point]
        others = {p: c for p, c in changes.log_changed(before, changes.state(book), _key_owner(book, book.stored)).items() if p not in wanted}
        if moves[part]:
            others = _entries_only(others)
        places |= _file(tree, others, kind="follows", text=f"Follows {part}: its rows were taken away or came back", last=book.last)
    return changed, absent, places


def go(session_id: str, wanted: Mapping[str, int], answer: Callable[[Book, Tree], T]) -> dict[str, Any]:
    """Bring each part to a point of its own tree. The other parts stay where they are."""
    def run(book: Book, tree: Tree) -> tuple[Any, Places]:
        changed, absent, places = _lead(book, tree, wanted)
        return {"changed": changed, "absent": absent, "tree": answer(book, tree)}, places

    said = ", ".join(f"{part} to {'its start' if point == START else f'point {point}'}" for part, point in wanted.items())
    return _run(session_id, f"log: {said}", run)


def take_out(session_id: str, function: str, summary: str, ids: Callable[[Book], list[int]], answer: Callable[[Book, tuple[list[int], int]], T]) -> T:
    """Take entries out of the log of a part. Where an earlier point of the part has just the entries that are left, the part goes there and no point is made."""
    def by_point(book: Book, tree: Tree) -> tuple[Any, Places]:
        gone = ids(book)
        book.settle_all()
        before = changes.state(book)
        together = book.together(function, gone)
        wanted = {}
        for part in {before.entries[i]["function"] for i in together}:
            left = {i: e for i, e in before.entries.items() if e["function"] == part and i not in together}
            found = next((point for point, entries, clean in changes.entries_at(tree, part, before) if clean and _acting(entries) == _acting(left)), None)
            if found is None:
                raise _NoPoint
            wanted[part] = found
        changed, _absent, places = _lead(book, tree, wanted)
        return answer(book, (gone, changed)), places

    try:
        return _run(session_id, summary, by_point)
    except (_NoPoint, changes.OtherSnapshotsError):  # nothing was written
        return _run(session_id, summary, _change(session_id, summary, lambda b: (found := ids(b), b.remove(function, found)), answer, "taken out"))


class _NoPoint(Exception):
    """No earlier point has just the entries that are left."""


def _acting(entries: Mapping[int, dict[str, Any]]) -> dict[int, dict[str, Any] | None]:
    """The entries without those that the program keeps up to date."""
    return {i: changes.plain(e) for i, e in entries.items() if e["kind"] not in kinds.automatic()}


def rename(session_id: str, part: str, branch: int, name: str, answer: Callable[[Book, Tree], T]) -> T:
    """Name a branch."""
    def run(book: Book, tree: Tree) -> tuple[Any, Places]:
        tree.rename(part, branch, name)
        _write(session_id, book, tree)
        return answer(book, tree), {}

    return _run(session_id, f"log: name branch {branch} of {part}", run)


# ── an edit written straight into the sheets ─────────────────────────────────

def _logged_names(read: Reader, meta: Mapping[str, Any] | None) -> set[tuple[str, str]]:
    """``(sheet, name)`` of the cells with an original, without reading the original series."""
    found = {(str(r.get("sheet")), str(r.get("name"))) for r in read(ORIGINALS) or []}
    series = next((s for s in (meta or {}).get("sheets") or [] if isinstance(s, dict) and s.get("name") == SERIES), {})
    return found | {(p[0], p[1]) for c in series.get("columns") or [] if len(p := str(c).split(":", 1)) == 2}


def tracked(session_id: str, summary: str, names: Iterable[str], write: Callable[[], T], *, after: Mapping[str, list[Row]] | None = None, only: set[str] | None = None,
            kind: str = "typed", log: bool = False) -> Done:
    """Run ``write``, which changes the sheets ``names`` in the store, and keep what it did as points. The caller holds the lock of the journal.

    Args:
        after: the sheets as they are afterwards, where the caller knows them.
        only: the assets of a series that can have changed.
        log: ``write`` can bring entries of the log with it.
    """
    read, sheets = _reader(session_id), [s for s in dict.fromkeys(names) if s not in SHEETS]
    old = {s: read(s) for s in sheets}
    first = changes.state(opened(session_id)) if log else None
    tree = tree_of(opened(session_id)) if not read(TREE) and read(LOG) else Tree(read)
    result = write()
    if result is None:
        return Done()
    new = {s: after[s] if after and s in after else read(s) for s in sheets}
    other = [s for s in sheets if old[s] != new[s]]
    if not other and first is None:
        return Done(result)
    components = {parts.component_of(s) for s in other}
    if first is not None or any(s in components or s in other or parts.component_of(s) in components for s, _name in _logged_names(read, model_store.get_meta(session_id))):
        book = opened(session_id)
        before = first or changes.state(book)
        book.settle_all()
    else:  # no cell of the log: its sheets are not read
        parts.parts()
        book = Book(lambda s: new[s] if s in new else None if s in SHEETS else read(s))
        before = changes.state(book)
    did = _did(book, before, changes.state(book), lambda s: old[s] if s in old else read(s), other, only)
    places = _file(tree, did, kind=kind, text=summary, last=max([book.last, *(p.last for p in tree.points.values())]))
    if places:
        _write(session_id, _only_log(book), tree)
    return Done(result, other, places)


def _only_log(book: Book) -> Book:
    """The rows are written already."""
    book.written()
    return book


def rebuilt(session_id: str, summary: str, before: Mapping[str, list[Row]]) -> None:
    """After the model was made anew as a whole: its tree stays, and each part has a point that nothing leads back over but the undo of the journal."""
    if not before.get(TREE):
        return
    tree = Tree(before.get)
    book = opened(session_id)
    book.settle_all()
    for part in list(tree.places):
        tree.add(part, {}, kind=REBUILT, text=summary, last=max(book.last, max(p.last for p in tree.points.values())), source="", **now())
    raw = model_store.unjournaled()
    raw.merge_static_model(session_id, book.changes())
    raw.merge_series_sheets(session_id, {**book.changes(), **tree.sheets()})


def same_tree(stored: Mapping[str, list[Row]], model: Mapping[str, Any]) -> bool:
    """Whether a model carries the tree of the project, so it is an edit of it and not another project."""
    def first(rows: Any) -> set[tuple[int, str, str]]:
        return {(int(r["point"]), str(r["part"]), str(r["time"] or "")) for r in rows or [] if isinstance(r, dict) and r.get("point") not in (None, "")}

    found = first(model.get(TREE))
    return bool(found) and found <= first(stored.get(TREE))


def brings_entries(session_id: str, model: Mapping[str, Any]) -> bool:
    """Whether a model has entries of the log that the project never had. The log that a client sends back is otherwise as old as its last read."""
    if not isinstance(model.get(LOG), list):
        return False
    read = _reader(session_id)
    known = max([0, *(int(r["id"]) for r in read(LOG) or []), *(int(r["last"] or 0) for r in read(TREE) or [])])
    return any(int(r["id"]) > known for r in model[LOG] if isinstance(r, dict))


def tree_sheets(session_id: str) -> dict[str, list[Row]]:
    """The sheets of the tree as they are stored."""
    read = _reader(session_id)
    return {s: rows for s in TREE_SHEETS if (rows := read(s))}


def take_back(session_id: str, places: Mapping[str, list[int]], text: str) -> Done:
    """Take back a change of the journal. A part that is still at the point of after goes to the point of before; in one that went on, the change is undone
    where it is, as a new point. The caller holds the lock of the journal."""
    book = opened(session_id)
    tree = tree_of(book)
    book.stash.clear()
    here = {part: before for part, (before, after) in places.items() if tree.place(part) == after}
    _changed, _absent, done = _lead(book, tree, here)
    for part, (before, after) in places.items():
        if part in here:
            continue
        up, down = tree.way(after, before)
        if down:
            raise ValueError(f"The log of {part} went on since; choose a point of it instead.")
        walk = changes.Walk()
        book.settle_all()
        was = changes.state(book)
        for point in up:
            changes.step(book, tree.change(point), changes.BEFORE, walk)
        changes.finish(book, walk)
        done |= _file(tree, _did(book, was, changes.state(book), _reader(session_id), sorted(walk.sheets)), kind="undone", text=text, last=book.last)
    sheets = sorted(book.changed)
    _write(session_id, book, tree)
    return Done(True, sheets, done)


# ── reads ────────────────────────────────────────────────────────────────────

def points_of(model: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The present point of every part that has a tree, of a whole model as a run keeps it: ``{part: {label, point, branch, text, time}}``."""
    if not model.get(TREE) and not model.get(LOG):
        return {}
    labels = {p.id: p.label for p in parts.parts()}
    tree = tree_of(Book(lambda sheet: model.get(sheet), list(model)))
    return {part: {"label": labels.get(part, part), **about(tree, point)} for part, point in tree.places.items()}


def about(tree: Tree, point: int) -> dict[str, Any]:
    """A point in short."""
    if point == START:
        return {"point": START, "branch": "", "text": "Start", "time": ""}
    found: Point = tree.points[point]
    return {"point": point, "branch": tree.branches[found.branch].name, "text": found.text, "time": found.time}
