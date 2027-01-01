"""Session mutation journal — audit trail + per-step diff + undo (Bifrost).

Every mutation of the working model — from the GUI, the MCP server, or the
embedded agent — lands here by wrapping the mutators of the
:mod:`backend.app.session.model_store` facade at startup (:func:`wrap_model_store`).
All writers call the facade by attribute access, so coverage is total without
touching the ~15 call sites. Each successful mutation:

1. becomes a point in the tree of each part it changed (:mod:`backend.app.log.store`), which is what undoes it,
2. appends one entry to ``backend/data/journal/<session>/journal.jsonl``
   (append-only, monotonic ``version`` — the provenance-log pattern), and
3. publishes a ``session.version`` event so the GUI repaints live.

Entries carry the actor (``user`` / ``mcp`` / ``agent``) and originating
endpoint from :mod:`backend.app.events.actor_context`; multiple writes by one HTTP
request share a ``requestId`` so the timeline can group them.

Undo strategies (``undo.strategy``):

* ``log``              — the points of before and after, by part: the undo leads each
                          part back. Every edit of the model has this one, from a
                          typed cell to an operation of the log; no copy is made.
* ``inverse-ops``      — only in journals written before 2026-12-26: the exact inverse
                          ops of a patch.
* ``series-transform`` — only in journals written before 2026-12-25: gzip snapshot
                          of the touched sheet, restored whole.
* ``model-snapshot``   — full session snapshot (SQLite ``backup()`` /
                          legacy dir copy), restored whole; settings made
                          after the edit stay. For a model that is replaced by
                          another one, put on other snapshots, or cleared.

An undo writes an entry of kind ``revert`` whose own undo info is the change it took
back, so redo = undo-the-revert and falls out free.

Journal storage lives OUTSIDE the session store (which ``save_model``/``clear``
delete wholesale). Best-effort like the provenance log: a journal failure logs a
warning and never blocks the edit. NaN-vs-NaN and None-vs-NaN compare as equal
(:func:`values_equal`) so parquet/JSON round-trips don't produce phantom diffs.
"""
from __future__ import annotations

import contextlib
import gzip
import json
import logging
import math
import os
import shutil
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from backend.app.hook_registry.table import use

actor_context = use("events.actor_context")
events_bus = use("events.events_bus")
limits = use("project_settings.limits")
model_store = use("session.model_store")
data_root = use("project_settings.data_root")

logger = logging.getLogger("pypsa_gui.journal")

_DATA_DIR = data_root()

# Inverse-op and cell-diff payloads bigger than this go to a snapshot file instead of the journal line.
_INLINE_UNDO_LIMIT = 32_768

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

# Originals kept for capture reads + undo application (never re-journaled).
_orig: dict[str, Callable[..., Any]] = {}


class Points(Protocol):
    """What the journal asks of the log, which keeps every edit as points of its tree. :mod:`backend.app.log.store` is the one there is."""

    SHEETS: tuple[str, ...]

    def tracked(self, session_id: str, summary: str, names: Iterable[str], write: Callable[[], Any], **more: Any) -> Any: ...
    def other_axis(self, sheet: str, before: Any, after: Any) -> bool: ...
    def tree_sheets(self, session_id: str) -> dict[str, Any]: ...
    def same_tree(self, stored: Mapping[str, Any], model: Mapping[str, Any]) -> bool: ...
    def brings_entries(self, session_id: str, model: Mapping[str, Any]) -> bool: ...
    def rebuilt(self, session_id: str, summary: str, before: Mapping[str, Any]) -> None: ...
    def take_back(self, session_id: str, places: Mapping[str, list[int]], text: str) -> Any: ...


_kept_by: list[Points] = []


def keep_points_with(points: Points) -> None:
    """The log hands itself in when it is loaded. It uses the journal, so the journal must not import it: that would be a cycle."""
    _kept_by[:] = [points]


def _points() -> Points:
    return _kept_by[0]


def _lock(session_id: str) -> threading.Lock:
    with _locks_guard:
        lk = _locks.get(session_id)
        if lk is None:
            lk = _locks[session_id] = threading.Lock()
        return lk


def _dir(session_id: str) -> Path:
    root = Path(os.environ.get("RAGNAROK_JOURNAL_DIR", str(_DATA_DIR / "journal")))
    return root / session_id


def _jsonl(session_id: str) -> Path:
    return _dir(session_id) / "journal.jsonl"


def _snapshot_dir(session_id: str, entry_id: int) -> Path:
    return _dir(session_id) / "snapshots" / str(entry_id)


# ── value comparison (NaN-safe) ─────────────────────────────────────────────────

def values_equal(a: Any, b: Any) -> bool:
    """True when two cell values are the same *for diff purposes*.

    Both-NaN counts as equal (NaN != NaN would flag every unset float), and
    ``None`` is treated as NaN's JSON twin — a parquet→JSON round trip turns
    NaN into None and must not produce a phantom whole-sheet diff.
    """
    a_nan = a is None or (isinstance(a, float) and math.isnan(a))
    b_nan = b is None or (isinstance(b, float) and math.isnan(b))
    if a_nan or b_nan:
        return a_nan and b_nan
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
            and not isinstance(a, bool) and not isinstance(b, bool):
        return float(a) == float(b)
    return a == b


# ── jsonl primitives ────────────────────────────────────────────────────────────

def _read_entries(session_id: str) -> list[dict[str, Any]]:
    try:
        lines = _jsonl(session_id).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _append_entry(session_id: str, entry: dict[str, Any]) -> None:
    path = _jsonl(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")


def _rewrite_entries(session_id: str, entries: list[dict[str, Any]]) -> None:
    path = _jsonl(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text(
        "".join(json.dumps(e, ensure_ascii=False, default=str) + "\n" for e in entries),
        encoding="utf-8",
    )
    tmp.replace(path)


def current_version(session_id: str) -> int:
    """The session's monotonic model version (0 = never journaled)."""
    entries = _read_entries(session_id)
    return int(entries[-1]["version"]) if entries else 0


# ── capture helpers ─────────────────────────────────────────────────────────────

def _sheet_rows(session_id: str, sheet: str) -> list[dict[str, Any]] | None:
    page = _orig["get_sheet_page"](session_id, sheet, offset=0, limit=10_000_000)
    if page is None:
        return None
    return list(page.get("rows") or [])


def _snapshot_sheet(session_id: str, entry_id: int, sheet: str, rows: list[dict[str, Any]]) -> str:
    sdir = _snapshot_dir(session_id, entry_id)
    sdir.mkdir(parents=True, exist_ok=True)
    # Sheet names are safe ids (store-validated) but keep the filename tame.
    fname = f"{sheet.replace('/', '_')}.json.gz"
    with gzip.open(sdir / fname, "wt", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, default=str)
    return fname


def _diff_detail(session_id: str, entry_id: int, sheet: str, diffs: list[dict[str, Any]]) -> dict[str, Any]:
    """The ``detail`` of a patch entry: its cell diffs, or a reference when they are too long for the journal line."""
    if len(json.dumps(diffs, default=str)) <= _INLINE_UNDO_LIMIT:
        return {"cellDiffs": diffs}
    return {"cellDiffsRef": _snapshot_sheet(session_id, entry_id, f"__diff__{sheet}", diffs), "cellDiffCount": len(diffs)}


def _load_sheet_snapshot(session_id: str, entry_id: int, fname: str) -> list[dict[str, Any]]:
    with gzip.open(_snapshot_dir(session_id, entry_id) / fname, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def _session_db_path(session_id: str) -> Path:
    ss = use("session.session_store")
    return ss.SESSION_DIR / session_id / "project.db"


def _snapshot_model(session_id: str, entry_id: int) -> dict[str, Any] | None:
    """Full-fidelity session snapshot; returns the ``undo`` ref or None if empty."""
    sdir = _snapshot_dir(session_id, entry_id)
    if model_store.USE_SQLITE:
        src_path = _session_db_path(session_id)
        if not src_path.exists():
            return None
        sdir.mkdir(parents=True, exist_ok=True)
        # sqlite backup API is WAL-safe (a plain file copy can miss WAL pages).
        src = sqlite3.connect(str(src_path))
        try:
            dest = sqlite3.connect(str(sdir / "project.db"))
            try:
                src.backup(dest)
            finally:
                dest.close()
        finally:
            src.close()
        return {"strategy": "model-snapshot", "snapshotRef": "project.db"}
    ss = use("session.session_store")
    src_dir = ss.SESSION_DIR / session_id
    if not src_dir.exists():
        return None
    sdir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_dir, sdir / "session", dirs_exist_ok=True)
    return {"strategy": "model-snapshot", "snapshotRef": "session"}


def _snapshot_settings(session_id: str, entry_id: int, before: dict[str, str], after: dict[str, str]) -> str:
    """Keeps, beside the snapshot, each setting that the edit itself changed with its value after it (``None`` = gone); returns the file name."""
    changed = {k: after.get(k) for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)}
    return _snapshot_sheet(session_id, entry_id, "__settings__", [changed])


_GONE = object()


def _taken_back(before: Any, after: Any, now: Any) -> Any:
    """``now`` without the change ``before`` -> ``after``: a part that the edit left alone keeps its present value."""
    if before == after:
        return now
    if isinstance(before, dict) and isinstance(after, dict) and isinstance(now, dict):
        parts = {k: _taken_back(before.get(k, _GONE), after.get(k, _GONE), now.get(k, _GONE)) for k in [*now, *(k for k in before if k not in now)]}
        return {k: v for k, v in parts.items() if v is not _GONE}
    return before


def _json_object(value: str | None) -> Any:
    try:
        found = json.loads(value or "")
    except ValueError:
        return value
    return found if isinstance(found, dict) else value


def _settings_after_undo(before: dict[str, str], changed: dict[str, str | None], now: dict[str, str]) -> dict[str, str]:
    """The settings of now, less what the undone edit did to them. Settings are not journalled, so one made later than the edit stays."""
    out = dict(now)
    for key, after in changed.items():
        was, present = before.get(key), now.get(key)
        kept = was if present == after else _taken_back(_json_object(was), _json_object(after), _json_object(present))
        if kept is None:
            out.pop(key, None)
        else:
            out[key] = kept if isinstance(kept, str) else json.dumps(kept)
    return out


def _restore_model(session_id: str, entry_id: int, ref: str) -> None:
    ss = use("session.session_store")
    dest_dir = ss.SESSION_DIR / session_id
    if model_store.USE_SQLITE:
        src = _snapshot_dir(session_id, entry_id) / ref
        dest_dir.mkdir(parents=True, exist_ok=True)
        tmp = dest_dir / "project.db.tmp"
        shutil.copy2(src, tmp)
        # Drop stale WAL/SHM so the restored db is read as-is.
        for ext in ("-wal", "-shm"):
            side = dest_dir / f"project.db{ext}"
            if side.exists():
                side.unlink()
        tmp.replace(dest_dir / "project.db")
        return
    src_dir = _snapshot_dir(session_id, entry_id) / ref
    shutil.rmtree(dest_dir, ignore_errors=True)
    shutil.copytree(src_dir, dest_dir)


# ── inverse ops (patch) ─────────────────────────────────────────────────────────

def inverse_patch_ops(
    before_rows: list[dict[str, Any]], ops: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Forward-replay ``ops`` against ``before_rows``; return (inverse_ops, cell_diffs).

    Ops apply in order and shift indices, so each op's inverse is computed
    against the state *at its application time*; inverses are emitted in
    reverse order so applying them as one batch restores the original rows.
    ``cell_diffs`` records ``set`` before/after pairs for the timeline.
    """
    state = [dict(r) for r in before_rows]
    inverses: list[dict[str, Any]] = []
    diffs: list[dict[str, Any]] = []
    for op in ops:
        if not isinstance(op, dict):
            continue
        kind = op.get("op")
        if kind == "set":
            i, col = op.get("row"), op.get("column")
            if isinstance(i, int) and 0 <= i < len(state) and isinstance(col, str):
                before = state[i].get(col)
                after = op.get("value")
                if not values_equal(before, after):
                    diffs.append({"row": i, "column": col, "before": before, "after": after})
                inverses.append({"op": "set", "row": i, "column": col, "value": before})
                state[i][col] = after
        elif kind == "addRow":
            values = op.get("values") if isinstance(op.get("values"), dict) else {}
            at = op.get("index")
            idx = at if isinstance(at, int) and 0 <= at <= len(state) else len(state)
            state.insert(idx, dict(values))
            inverses.append({"op": "deleteRows", "rows": [idx]})
        elif kind == "deleteRows":
            drop = sorted({i for i in (op.get("rows") or []) if isinstance(i, int) and 0 <= i < len(state)})
            # Ascending re-insertion restores the original positions.
            restore = [{"op": "addRow", "values": dict(state[i]), "index": i} for i in drop]
            inverses.extend(reversed(restore))
            state = [r for idx, r in enumerate(state) if idx not in set(drop)]
    inverses.reverse()
    return inverses, diffs


def _summarize_ops(ops: list[dict[str, Any]]) -> str:
    sets = sum(1 for o in ops if isinstance(o, dict) and o.get("op") == "set")
    adds = sum(1 for o in ops if isinstance(o, dict) and o.get("op") == "addRow")
    dels = sum(
        len(o.get("rows") or []) for o in ops if isinstance(o, dict) and o.get("op") == "deleteRows"
    )
    parts = []
    if sets:
        parts.append(f"{sets} set")
    if adds:
        parts.append(f"+{adds} row" + ("s" if adds != 1 else ""))
    if dels:
        parts.append(f"-{dels} row" + ("s" if dels != 1 else ""))
    return ", ".join(parts) or "no-op"


# ── recording ───────────────────────────────────────────────────────────────────

def _next_id(session_id: str) -> int:
    return current_version(session_id) + 1


def _record(
    session_id: str,
    *,
    kind: str,
    sheets: list[dict[str, Any]],
    summary: str,
    undo: dict[str, Any],
    detail: dict[str, Any] | None = None,
    entry_id: int | None = None,
    reverts: int | None = None,
) -> dict[str, Any]:
    ctx = actor_context.current()
    entry = {
        "id": entry_id if entry_id is not None else _next_id(session_id),
        "version": entry_id if entry_id is not None else _next_id(session_id),
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "actor": ctx.actor,
        "origin": {
            "endpoint": ctx.endpoint,
            "requestId": ctx.request_id,
            "conversationId": ctx.conversation_id,
        },
        "kind": kind,
        "sheets": sheets,
        "summary": summary,
        "undo": undo,
    }
    if detail:
        entry["detail"] = detail
    if reverts is not None:
        entry["reverts"] = reverts
    _append_entry(session_id, entry)
    _enforce_retention(session_id)
    events_bus.publish(session_id, "session.version", {
        "sessionId": session_id,
        "version": entry["version"],
        "entryId": entry["id"],
        "actor": entry["actor"],
        "kind": kind,
        "sheets": [{"name": s.get("name"), "kind": s.get("kind")} for s in sheets],
        "summary": summary,
        "ts": entry["ts"],
    })
    # Every other open screen learns that this session changed, so a screen on another session can
    # offer to switch to it (an agent works in its own session by default) and the session list re-reads.
    events_bus.publish_all("server.changed", {
        "area": "sessions", "sessionId": session_id, "actor": entry["actor"], "summary": summary,
        "kind": kind,
    })
    return entry


def _enforce_retention(session_id: str) -> None:
    """Apply the user's Settings > Limits > Edit history entries / size; blank keeps everything.
    An entry whose undo copy is dropped for size stays listed with ``undo.strategy`` ``none``."""
    max_entries = limits.of_session(session_id, "limitJournalEntries")
    max_mb = limits.of_session(session_id, "limitJournalMb")
    if max_entries is None and max_mb is None:
        return
    try:
        entries = _read_entries(session_id)
        changed = False
        if max_entries is not None and len(entries) > max_entries:
            for e in entries[: len(entries) - max_entries]:
                changed |= _evict_snapshot(session_id, e)
            entries = entries[len(entries) - max_entries:]
            changed = True
        snap_root = _dir(session_id) / "snapshots"
        if max_mb is not None and snap_root.exists():
            max_bytes = max_mb * 1_000_000

            def dir_size(p: Path) -> int:
                return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            total = dir_size(snap_root)
            if total > max_bytes:
                by_entry = {e["id"]: e for e in entries}
                for d in sorted(snap_root.iterdir(), key=lambda p: int(p.name) if p.name.isdigit() else 0):
                    if total <= max_bytes:
                        break
                    total -= dir_size(d)
                    entry = by_entry.get(int(d.name)) if d.name.isdigit() else None
                    if entry is not None:
                        _evict_snapshot(session_id, entry)
                        changed = True
                    else:
                        shutil.rmtree(d, ignore_errors=True)
        if changed:
            _rewrite_entries(session_id, entries)
    except Exception:  # noqa: BLE001 — retention is best-effort
        logger.warning("journal retention pass failed for %s", session_id, exc_info=True)


def _evict_snapshot(session_id: str, entry: dict[str, Any]) -> bool:
    sdir = _snapshot_dir(session_id, int(entry["id"]))
    if sdir.exists():
        shutil.rmtree(sdir, ignore_errors=True)
    undo = entry.get("undo") or {}
    if undo.get("strategy") not in (None, "none"):
        entry["undo"] = {"strategy": "none"}
        return True
    return False


# ── wrapped mutators ────────────────────────────────────────────────────────────

def _tracked(session_id: str, summary: str, sheets: list[str], write: Callable[[], Any], **more: Any) -> tuple[Any, list[str], dict[str, Any]]:
    """Run ``write`` and keep what it did as points of the log. ``(its result, the sheets that are other than before, the undo)``.

    A failure of the bookkeeping does not lose the edit: it is logged, and the entry has no undo.
    """
    result: list[Any] = []

    def once() -> Any:
        result.append(write())
        return result[0]

    try:
        done = _points().tracked(session_id, summary, sheets, once, **more)
    except Exception:  # noqa: BLE001
        if not result:
            raise  # the edit itself failed
        logger.warning("the log could not keep an edit (%s %s)", summary, session_id, exc_info=True)
        return result[0], sheets, {"strategy": "none"}
    return done.result, done.sheets, {"strategy": "log", "places": done.places}


def _journaled_patch_sheet(session_id: str, sheet: str, ops: list[dict[str, Any]]):
    with _lock(session_id):
        if not model_store.has_model(session_id):
            return None
        try:
            before = _sheet_rows(session_id, sheet)
        except Exception:  # noqa: BLE001
            before = None
        after = use("session.session_store")._apply_ops(before or [], ops)
        summary = f"edit {sheet}: {_summarize_ops(ops)}"

        def write() -> Any:
            return _orig["patch_sheet"](session_id, sheet, ops)

        if _points().other_axis(sheet, before, after):
            return _replaced(session_id, summary, write, edit=True)
        named = {str(o.get("column")) for o in ops if isinstance(o, dict)} if all(isinstance(o, dict) and o.get("op") == "set" for o in ops) else None
        result, _changed, undo = _tracked(session_id, summary, [sheet], write, after={sheet: after}, only=named)
        if result is None:
            return None
        try:
            entry_id = _next_id(session_id)
            _inverse, diffs = inverse_patch_ops(before or [], ops)
            _record(
                session_id,
                kind="patch",
                sheets=[{
                    "name": sheet, "kind": result.get("kind"),
                    "rowsBefore": len(before or []), "rowsAfter": result.get("total"),
                }],
                summary=summary,
                undo=undo,
                detail=_diff_detail(session_id, entry_id, sheet, diffs),
                entry_id=entry_id,
            )
        except Exception:  # noqa: BLE001 — journaling never breaks the edit
            logger.warning("journal record failed (patch %s/%s)", session_id, sheet, exc_info=True)
        return result


def _meta_sheets(meta: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [s for s in (meta or {}).get("sheets", []) if isinstance(s, dict)]


def _sheets_changed(before: dict[str, Any] | None, after: dict[str, Any] | None, names: list[str] | None = None) -> list[dict[str, Any]]:
    """The sheets of an entry with their numbers of rows: ``names``, or every one of the model."""
    old, new = ({s["name"]: s for s in _meta_sheets(meta)} for meta in (before, after))
    out = []
    for name in dict.fromkeys([*new, *old]) if names is None else names:
        b, s = old.get(name), new.get(name)
        found: dict[str, Any] = {"name": name, "kind": (s or b or {}).get("kind"), "rowsBefore": (b or {}).get("rowCount"), "rowsAfter": (s or {}).get("rowCount")}
        out.append({**found, "removed": True} if s is None else {**found, "added": b is None})
    return out


def record_log(session_id: str, summary: str, write: Callable[[], Any]) -> Any:
    """Run a change of the log, which writes the model and its points itself, as one entry. Nothing is recorded when it changed nothing.

    ``write`` returns a :class:`backend.app.log.store.Done`; the answer is its ``result``.
    """
    with _lock(session_id):
        before = model_store.get_meta(session_id)
        done = write()
        if done.places or done.sheets:
            _record(session_id, kind="log", sheets=_sheets_changed(before, model_store.get_meta(session_id), done.sheets), summary=summary,
                    undo={"strategy": "log", "places": done.places})
        return done.result


def _edited(session_id: str, summary: str, sheets: list[str], write: Callable[[], Any], *, log: bool = False) -> Any:
    """An edit of some sheets given whole, as one entry with the sheets that are other than before; none where every sheet stays as it was. The caller holds the lock."""
    settings = model_store.get_app_state(session_id) or {}
    before = model_store.get_meta(session_id)
    result, changed, undo = _tracked(session_id, summary, sheets, write, log=log)
    if result is None:
        return None
    now = model_store.get_app_state(session_id) or {}
    other = {k: [settings.get(k), now.get(k)] for k in sorted({*settings, *now}) if settings.get(k) != now.get(k)}
    if changed or undo.get("places") or other:
        if other:
            undo["settings"] = other
        _record(session_id, kind="model-replace", sheets=_sheets_changed(before, model_store.get_meta(session_id), changed), summary=f"{summary}: {', '.join(changed)}", undo=undo)
    return result


def _model_replace_entry(session_id: str, summary_prefix: str, fn: Callable[[], Any]):
    """An entry for a model that is replaced as a whole: a copy of the project of before takes it back."""
    with _lock(session_id):
        return _replaced(session_id, summary_prefix, fn)


def _replaced(session_id: str, summary_prefix: str, fn: Callable[[], Any], *, edit: bool = False) -> Any:
    """Copy the project, run ``fn`` and record it. ``edit``: it is the same model made anew, so the points of before stay in its tree. The caller holds the lock."""
    if edit:
        log = _points()
        kept, write = log.tree_sheets(session_id), fn

        def fn() -> Any:
            result = write()
            if result is not None:
                log.rebuilt(session_id, summary_prefix, kept)
            return result

    before_meta = None
    before_settings: dict[str, str] = {}
    entry_id = None
    undo: dict[str, Any] = {"strategy": "none"}
    try:
        before_settings = model_store.get_app_state(session_id) or {}
        before_meta = _orig["get_meta"](session_id)
        entry_id = _next_id(session_id)
        snap = _snapshot_model(session_id, entry_id)
        if snap is not None:
            undo = snap
    except Exception:  # noqa: BLE001
        logger.warning("journal capture failed (%s %s)", summary_prefix, session_id, exc_info=True)
    result = fn()
    if result is None:
        # Mutation didn't happen (e.g. merge into an empty session) — drop
        # the pre-taken snapshot so it doesn't leak.
        if entry_id is not None:
            shutil.rmtree(_snapshot_dir(session_id, entry_id), ignore_errors=True)
        return None
    try:
        if undo["strategy"] == "model-snapshot" and entry_id is not None:
            undo["settingsRef"] = _snapshot_settings(session_id, entry_id, before_settings, model_store.get_app_state(session_id) or {})
        after_meta = result if isinstance(result, dict) and "sheets" in result else _orig["get_meta"](session_id)
        before_sheets = {s["name"]: s for s in _meta_sheets(before_meta)}
        after_sheets = {s["name"]: s for s in _meta_sheets(after_meta)}
        sheets = []
        for name, s in after_sheets.items():
            b = before_sheets.get(name)
            sheets.append({
                "name": name, "kind": s.get("kind"),
                "rowsBefore": (b or {}).get("rowCount"), "rowsAfter": s.get("rowCount"),
                "added": b is None,
            })
        for name, b in before_sheets.items():
            if name not in after_sheets:
                sheets.append({
                    "name": name, "kind": b.get("kind"),
                    "rowsBefore": b.get("rowCount"), "rowsAfter": None, "removed": True,
                })
        n_added = sum(1 for s in sheets if s.get("added"))
        n_removed = sum(1 for s in sheets if s.get("removed"))
        bits = [f"{len(after_sheets)} sheet(s)"]
        if n_added:
            bits.append(f"{n_added} new")
        if n_removed:
            bits.append(f"{n_removed} removed")
        _record(
            session_id,
            kind="model-replace",
            sheets=sheets,
            summary=f"{summary_prefix}: {', '.join(bits)}",
            undo=undo,
            entry_id=entry_id,
        )
    except Exception:  # noqa: BLE001
        logger.warning("journal record failed (%s %s)", summary_prefix, session_id, exc_info=True)
    return result


def _journaled_save_model(session_id: str, model, *, filename: str = "", scenario_name: str = "", **kwargs):
    def write(given: Any = model) -> Any:
        return _orig["save_model"](session_id, given, filename=filename, scenario_name=scenario_name, **kwargs)

    with _lock(session_id):
        return _saved(session_id, model, write)


def _saved(session_id: str, model: dict[str, Any], write: Callable[..., Any]) -> Any:
    """A whole model: an edit of the one that is there where a tool says so or it carries its tree, else another project. The caller holds the lock."""
    log = _points()
    kept = log.tree_sheets(session_id)
    same = bool(kept) and log.same_tree(kept, model)
    if not (same or model_store.editing.get()) or not _orig["get_meta"](session_id):
        return _replaced(session_id, "replace model", write)
    whole = {**{k: v for k, v in model.items() if k not in kept}, **kept}  # an edit of the model that is there: the tree is the project's own, not what a tool made of it
    read = {s: _sheet_rows(session_id, s) for s in whole if s == "snapshots" or model_store.is_series_sheet(s)}
    if any(log.other_axis(s, read[s], whole[s]) for s in read):
        return _replaced(session_id, "replace model", lambda: write(whole), edit=True)
    names = [str(s["name"]) for s in _meta_sheets(_orig["get_meta"](session_id))]
    return _edited(session_id, "change the model", [*dict.fromkeys([*names, *whole])], lambda: write(whole), log=True)


def _merged(session_id: str, what: str, model: dict[str, Any], raw: str, *, series: bool) -> Any:
    log = _points()
    if _orig["get_meta"](session_id) is None:
        return _orig[raw](session_id, model)
    brings = log.brings_entries(session_id, model)
    if not brings:  # the log of the project is not older than what a client sends back
        model = {k: v for k, v in model.items() if k not in log.SHEETS}
    names = [s for s, rows in model.items() if isinstance(rows, list) and model_store.is_series_sheet(s) == series and s not in model_store.unasked.get()]

    def write() -> Any:
        return _orig[raw](session_id, model)

    if any(log.other_axis(s, _sheet_rows(session_id, s), model[s]) for s in names if s == "snapshots" or series):
        return _replaced(session_id, what, write, edit=True)
    return _edited(session_id, what, names, write, log=brings)


def _journaled_merge_static_model(session_id: str, model):
    with _lock(session_id):
        return _merged(session_id, "merge static sheets", model, "merge_static_model", series=False)


def _journaled_merge_series_sheets(session_id: str, model):
    with _lock(session_id):
        return _merged(session_id, "merge series sheets", model, "merge_series_sheets", series=True)


def _journaled_clear(session_id: str) -> bool:
    with _lock(session_id):
        entry_id = None
        undo: dict[str, Any] = {"strategy": "none"}
        try:
            entry_id = _next_id(session_id)
            snap = _snapshot_model(session_id, entry_id)
            if snap is not None:
                undo = snap
        except Exception:  # noqa: BLE001
            logger.warning("journal capture failed (clear %s)", session_id, exc_info=True)
        cleared = _orig["clear"](session_id)
        if not cleared:
            if entry_id is not None:
                shutil.rmtree(_snapshot_dir(session_id, entry_id), ignore_errors=True)
            return cleared
        try:
            _record(
                session_id, kind="clear", sheets=[],
                summary="session cleared", undo=undo, entry_id=entry_id,
            )
        except Exception:  # noqa: BLE001
            logger.warning("journal record failed (clear %s)", session_id, exc_info=True)
        return cleared


def wrap_model_store() -> None:
    """Install the journal wrappers on the :mod:`model_store` facade (idempotent).

    Store-internal calls (e.g. ``sqlite_store.save_model`` → module-local
    ``clear``) bypass the facade attributes, so wrapping here journals exactly
    one entry per facade-level mutation.
    """
    if not _kept_by:
        raise RuntimeError("Load backend.app.log.store first: the journal keeps the edits as points of the log.")
    if _orig:
        return
    _orig.update({
        "save_model": model_store.save_model,
        "merge_static_model": model_store.merge_static_model,
        "merge_series_sheets": model_store.merge_series_sheets,
        "patch_sheet": model_store.patch_sheet,
        "clear": model_store.clear,
        "get_meta": model_store.get_meta,
        "get_sheet_page": model_store.get_sheet_page,
    })
    model_store.save_model = _journaled_save_model  # type: ignore[assignment]
    model_store.merge_static_model = _journaled_merge_static_model  # type: ignore[assignment]
    model_store.merge_series_sheets = _journaled_merge_series_sheets  # type: ignore[assignment]
    model_store.patch_sheet = _journaled_patch_sheet  # type: ignore[assignment]
    model_store.clear = _journaled_clear  # type: ignore[assignment]
    logger.info("journal: model_store facade wrapped")


@contextlib.contextmanager
def migration_scope(session_id: str, summary: str):
    """Journal an in-place migration of the session db (the cost-basis schema upgrade).

    Appends one ``model-replace`` entry afterwards when the body set ``scope["changed"]``, with
    the full report in its ``detail``. The entry is NOT undoable: restoring the old file would
    only be migrated again on its next read. Takes no session lock - it runs from inside store
    reads, which can already be under a journaled mutation's lock. Best-effort like the rest of
    the journal: a failure here never blocks the migration.
    """
    scope: dict[str, Any] = {}
    yield scope
    try:
        if not scope.get("changed"):
            return
        report = scope.get("report") or {}
        changed_sheets = sorted({str(r.get("sheet")) for r in report.get("changedRows", [])})
        _record(
            session_id,
            kind="model-replace",
            sheets=[{"name": n, "kind": "static"} for n in changed_sheets],
            summary=f"{summary}: {len(report.get('changedRows', []))} row(s) converted, "
                    f"{len(report.get('review', []))} flagged for review",
            undo={"strategy": "none"},
            detail={"costBasisMigration": report},
        )
    except Exception:  # noqa: BLE001
        logger.warning("journal record failed (migration %s)", session_id, exc_info=True)


def record_external_replace(session_id: str, summary: str, fn: Callable[[], Any]):
    """Journal a model replacement that bypasses the facade (e.g. an example's
    ``project.db`` copied over the session). Runs ``fn`` under the session lock
    with a model-snapshot capture; same semantics as ``save_model``."""
    return _model_replace_entry(session_id, summary, fn)


# ── read/undo API (used by the /api/session/journal router) ─────────────────────

def retention_notes(session_id: str) -> list[str]:
    """What the user's limits removed from the history, for the Journal screen and ``get_journal``."""
    entries = _read_entries(session_id)
    notes = []
    cap = limits.of_session(session_id, "limitJournalEntries")
    if cap is not None and entries and entries[0]["id"] > 1:
        notes.append(f"Edits before v{entries[0]['id']} were removed: {limits.name_of('limitJournalEntries')} is {cap}.")
    cap = limits.of_session(session_id, "limitJournalMb")
    if cap is not None:
        notes.append(f"Undo copies use at most {cap} MB ({limits.name_of('limitJournalMb')}); an older edit may not be undoable.")
    return notes


def list_entries(session_id: str, limit: int = 50, before: int | None = None) -> list[dict[str, Any]]:
    """Newest-first entries (undo payloads stripped; diffs fetched lazily)."""
    entries = _read_entries(session_id)
    if before is not None:
        entries = [e for e in entries if e["id"] < before]
    out = []
    for e in reversed(entries[-limit:] if before is None else entries):
        slim = {k: v for k, v in e.items() if k != "detail"}
        slim["undo"] = {"strategy": (e.get("undo") or {}).get("strategy", "none")}
        slim["hasDetail"] = "detail" in e
        out.append(slim)
        if len(out) >= limit:
            break
    return out


def entry_diff(session_id: str, entry_id: int) -> dict[str, Any] | None:
    """The detailed diff for one entry (lazy)."""
    for e in _read_entries(session_id):
        if e["id"] == entry_id:
            detail = dict(e.get("detail") or {})
            ref = detail.pop("cellDiffsRef", None)
            if ref is not None:
                try:
                    detail["cellDiffs"] = _load_sheet_snapshot(session_id, entry_id, ref)
                except OSError:
                    detail["note"] = f"The cell changes of this edit were removed: {limits.name_of('limitJournalMb')}."
            return {
                "id": e["id"], "kind": e["kind"], "sheets": e.get("sheets", []),
                "summary": e.get("summary"), "detail": detail,
                "undoStrategy": (e.get("undo") or {}).get("strategy", "none"),
            }
    return None


def _entry_sheet_names(entry: dict[str, Any]) -> set[str]:
    if entry.get("kind") in ("model-replace", "clear", "revert") and not entry.get("sheets"):
        return {"*"}
    names = {str(s.get("name")) for s in entry.get("sheets", []) if isinstance(s, dict)}
    return names or {"*"}


def _overlaps(a: set[str], b: set[str]) -> bool:
    return "*" in a or "*" in b or bool(a & b)


def _apply_undo(session_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Apply one entry's inverse via the RAW store functions; returns redo-undo info.

    Runs inside the caller's session lock. The returned dict is the ``undo``
    block for the ``revert`` entry that the caller records (so redo works).
    """
    undo = entry.get("undo") or {}
    strategy = undo.get("strategy")
    entry_id = int(entry["id"])
    if strategy == "log":
        done = _points().take_back(session_id, undo.get("places") or {}, f"undo v{entry_id}: {entry.get('summary', '')}")
        out: dict[str, Any] = {"strategy": "log", "places": done.places}
        if settings := undo.get("settings"):
            now = model_store.get_app_state(session_id) or {}
            after = _settings_after_undo({k: v[0] for k, v in settings.items() if v[0] is not None}, {k: v[1] for k, v in settings.items()}, now)
            model_store.set_app_state(session_id, after)
            out["settings"] = {k: [now.get(k), after.get(k)] for k in sorted({*now, *after}) if now.get(k) != after.get(k)}
        return out
    if strategy == "inverse-ops":
        sheet = undo["sheet"]
        inverse = undo.get("inverseOps")
        if inverse is None:
            inverse = _load_sheet_snapshot(session_id, entry_id, undo["snapshotRef"])
        # Redo = the inverse of the inverse, computed against the CURRENT rows
        # (the state the inverse is about to be applied to) — after the undo it
        # would be inverted against the wrong base.
        current = _sheet_rows(session_id, sheet)
        if current is None:
            raise RuntimeError(f"undo failed: sheet {sheet!r} no longer exists")
        redo_ops, _ = inverse_patch_ops(current, inverse)
        if _orig["patch_sheet"](session_id, sheet, inverse) is None:
            raise RuntimeError(f"undo failed: sheet {sheet!r} no longer exists")
        payload = json.dumps(redo_ops, default=str)
        if len(payload) > _INLINE_UNDO_LIMIT:
            new_id = _next_id(session_id)
            fname = _snapshot_sheet(session_id, new_id, f"__inverse__{sheet}", redo_ops)
            return {"strategy": "inverse-ops", "sheet": sheet, "snapshotRef": fname, "_entryId": new_id}
        return {"strategy": "inverse-ops", "sheet": sheet, "inverseOps": redo_ops}
    if strategy == "sheet-snapshot":
        sheet = undo["sheet"]
        new_id = _next_id(session_id)
        current = _sheet_rows(session_id, sheet)
        redo_ref = _snapshot_sheet(session_id, new_id, sheet, current or [])
        rows = _load_sheet_snapshot(session_id, entry_id, undo["snapshotRef"])
        # Restore by rewriting the whole sheet through patch ops: delete all, add all.
        n_now = len(current or [])
        ops: list[dict[str, Any]] = []
        if n_now:
            ops.append({"op": "deleteRows", "rows": list(range(n_now))})
        ops.extend({"op": "addRow", "values": r} for r in rows)
        if _orig["patch_sheet"](session_id, sheet, ops) is None:
            raise RuntimeError(f"undo failed: sheet {sheet!r} no longer exists")
        return {"strategy": "sheet-snapshot", "sheet": sheet, "snapshotRef": redo_ref, "_entryId": new_id}
    if strategy == "model-snapshot":
        new_id = _next_id(session_id)
        now = model_store.get_app_state(session_id)
        redo = _snapshot_model(session_id, new_id)
        _restore_model(session_id, entry_id, undo["snapshotRef"])
        out = redo or {"strategy": "none"}
        if now is not None and undo.get("settingsRef"):  # an entry of before this was kept puts the whole project back
            changed = _load_sheet_snapshot(session_id, entry_id, undo["settingsRef"])[0]
            settings = _settings_after_undo(model_store.get_app_state(session_id) or {}, changed, now)
            model_store.set_app_state(session_id, settings)
            if redo is not None:
                out["settingsRef"] = _snapshot_settings(session_id, new_id, now, settings)
        out["_entryId"] = new_id
        return out
    raise ValueError(f"entry {entry_id} is not revertible (strategy: {strategy or 'none'})")


def undo(session_id: str, entry_id: int) -> dict[str, Any]:
    """Undo a single entry. 409-style conflict when a later entry overlaps."""
    with _lock(session_id):
        entries = _read_entries(session_id)
        target = next((e for e in entries if e["id"] == entry_id), None)
        if target is None:
            raise KeyError(f"journal entry {entry_id} not found")
        strategy = (target.get("undo") or {}).get("strategy", "none")
        if strategy in (None, "none"):
            raise ValueError(f"entry {entry_id} is not revertible (strategy: none)")
        mine = _entry_sheet_names(target)
        for later in entries:
            if later["id"] > entry_id and _overlaps(mine, _entry_sheet_names(later)):
                raise ConflictError(
                    f"a later change (v{later['id']}) touches the same sheet(s); "
                    "use revert-to-here instead"
                )
        redo_undo = _apply_undo(session_id, target)
        new_id = redo_undo.pop("_entryId", None)
        entry = _record(
            session_id,
            kind="revert",
            sheets=target.get("sheets", []),
            summary=f"undo v{entry_id}: {target.get('summary', '')}",
            undo=redo_undo,
            entry_id=new_id,
            reverts=entry_id,
        )
        return {"version": entry["version"], "undone": [entry_id]}


def revert_to(session_id: str, to_version: int) -> dict[str, Any]:
    """Undo every entry newer than ``to_version`` (newest first)."""
    with _lock(session_id):
        entries = _read_entries(session_id)
        if to_version > (now := current_version(session_id)) or to_version < 0:
            raise ValueError(f"there is no version {to_version}: the versions go from 0 to {now}.")
        pending = [e for e in entries if e["id"] > to_version]
        if not pending:
            return {"version": current_version(session_id), "undone": []}
        blocked = [e["id"] for e in pending if (e.get("undo") or {}).get("strategy", "none") == "none"]
        if blocked:
            raise ValueError(
                f"cannot go back past v{max(blocked)}: no undo is stored for it (the first model of a session has nothing "
                f"before it, and old undo copies are removed when the journal grows). The earliest version to go back to is v{max(blocked)}."
            )
        undone: list[int] = []
        last = None
        for e in reversed(pending):
            redo_undo = _apply_undo(session_id, e)
            new_id = redo_undo.pop("_entryId", None)
            last = _record(
                session_id,
                kind="revert",
                sheets=e.get("sheets", []),
                summary=f"undo v{e['id']}: {e.get('summary', '')}",
                undo=redo_undo,
                entry_id=new_id,
                reverts=int(e["id"]),
            )
            undone.append(int(e["id"]))
        return {"version": (last or {}).get("version", current_version(session_id)), "undone": undone}


def purge(session_id: str) -> None:
    """Delete the session's journal + snapshots (Settings-level action)."""
    with _lock(session_id):
        shutil.rmtree(_dir(session_id), ignore_errors=True)


class ConflictError(RuntimeError):
    """Undo blocked by a later overlapping entry (HTTP 409)."""
