"""Model-store facade — selects the session storage backend at startup.

All app code (routes, run/queue) goes through this module instead of importing
a concrete store, so the storage engine is a one-line config flip:

* ``RAGNAROK_STORE=sqlite`` (**default**) — one ``project.db`` per session
  (:mod:`sqlite_store`). Ragnarok keeps zero scattered files; a legacy session is
  migrated into its ``project.db`` on first read (see ``_ensure_migrated``).
* ``RAGNAROK_STORE=legacy`` — JSON + Parquet files (:mod:`session_store`). Escape
  hatch for one release while the SQLite store beds in.

The public API (signatures + JSON shapes) is identical for both, so the
``/api/session/*`` endpoint contract and the frontend are unchanged either way.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from contextvars import ContextVar
from pathlib import Path

from . import session_store, sqlite_store

# SQLite is the default; only an explicit ``RAGNAROK_STORE=legacy`` opts out.
USE_SQLITE = os.environ.get("RAGNAROK_STORE", "sqlite").strip().lower() != "legacy"
_impl = sqlite_store if USE_SQLITE else session_store

#: Set while :func:`resave_model` writes: the model is an edit of the one that is there, so the journal keeps points and not a copy.
editing: ContextVar[bool] = ContextVar("ragnarok_editing_model", default=False)
#: Sheets that the write under way makes without a change of the user: they are stored, and no point or entry tells of them.
unasked: ContextVar[frozenset[str]] = ContextVar("ragnarok_unasked_sheets", default=frozenset())

# ── delegated public API (identical surface in both backends) ───────────────────
save_model = _impl.save_model
merge_static_model = _impl.merge_static_model
merge_series_sheets = _impl.merge_series_sheets
get_meta = _impl.get_meta
get_sheet_page = _impl.get_sheet_page
get_series_window = _impl.get_series_window
load_full_model = _impl.load_full_model
get_app_state = _impl.get_app_state
set_app_state = _impl.set_app_state
patch_sheet = _impl.patch_sheet
clear = _impl.clear
has_model = _impl.has_model
is_series_sheet = _impl.is_series_sheet


def append_rows(session_id: str, sheet: str, rows: list[dict]) -> dict | None:
    """Add rows at the end of a sheet that stays on the server, without reading or writing the others. Not in the journal: for :mod:`backend.app.log`."""
    native = getattr(_impl, "append_rows", None)
    if native is not None:
        return native(session_id, sheet, rows)
    return _impl.patch_sheet(session_id, sheet, [{"op": "addRow", "values": r} for r in rows])


def model_fingerprint(session_id: str, leave_out: tuple[str, ...] = ()) -> str | None:
    """A hash of the content of every sheet, but those whose name starts with one of ``leave_out``; ``None`` without a project."""
    native = getattr(_impl, "model_fingerprint", None)
    if native is not None:
        return native(session_id, leave_out)
    model = _impl.load_full_model(session_id)
    if model is None:
        return None
    kept = {k: v for k, v in model.items() if not (leave_out and k.startswith(leave_out))}
    return hashlib.sha256(json.dumps(kept, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def unjournaled():
    """The store without the journal, for a write made inside a journal entry (:mod:`backend.app.log.store`)."""
    return _impl


def get_cost_basis_migration(session_id: str):
    """The session's un-acknowledged cost-basis migration report (SQLite store), else ``None``."""
    fn = getattr(_impl, "get_cost_basis_migration", None)
    return fn(session_id) if fn else None


def acknowledge_cost_basis_migration(session_id: str) -> bool:
    """Mark the migration notice as seen (SQLite store)."""
    fn = getattr(_impl, "acknowledge_cost_basis_migration", None)
    return bool(fn(session_id)) if fn else False


def resave_model(session_id: str, model: dict) -> dict:
    """Replace the session's model, KEEPING its filename and scenario name.

    ``save_model`` rebuilds the meta from its arguments, so a bare call (as merge-fragment
    and the transform endpoints made) turned the header from the loaded file's name into
    "Untitled model". Use this whenever the model is an edit of the current session.
    """
    current = get_meta(session_id) or {}
    token = editing.set(True)
    try:
        return save_model(
            session_id,
            model,
            filename=str(current.get("filename") or ""),
            scenario_name=str(current.get("scenarioName") or ""),
        )
    finally:
        editing.reset(token)


def distinct_values(session_id: str, sheet: str, column: str) -> list[str] | None:
    """Distinct non-empty string values of ``column`` in ``sheet`` (sorted).

    Uses the backend's native query (SQLite ``SELECT DISTINCT``) when available;
    otherwise computes it from the sheet rows so the capability works on the
    legacy store too.
    """
    native = getattr(_impl, "distinct_values", None)
    if native is not None:
        return native(session_id, sheet, column)
    page = get_sheet_page(session_id, sheet, offset=0, limit=10_000_000)
    if page is None or not column:
        return [] if page is not None else None
    seen: set[str] = set()
    for row in page.get("rows", []):
        v = row.get(column)
        if v is None:
            continue
        s = str(v).strip()
        if s:
            seen.add(s)
    return sorted(seen)


__all__ = [
    "USE_SQLITE",
    "acknowledge_cost_basis_migration",
    "append_rows",
    "clear",
    "distinct_values",
    "editing",
    "get_app_state",
    "get_cost_basis_migration",
    "get_meta",
    "get_series_window",
    "get_sheet_page",
    "has_model",
    "is_series_sheet",
    "load_full_model",
    "merge_series_sheets",
    "merge_static_model",
    "patch_sheet",
    "resave_model",
    "save_model",
    "set_app_state",
    "unasked",
]


#: The start of the id of a session that is a working copy of a case of Flow (``backend/run/flow/place.py``). It is no project of the user, so no list shows it.
PLACE_PREFIX = "flowcase-"
_MADE_OF = "made_of.txt"


def session_root() -> Path:
    """The folder that holds the sessions."""
    return session_store.SESSION_DIR


def mark_place(place: str, project: str) -> None:
    """Note the project that the copy ``place`` was made of."""
    (session_root() / place / _MADE_OF).write_text(project, encoding="utf-8")


def files_session(session_id: str) -> str:
    """The session whose uploaded files this one uses: a copy behind a case uses those of its project (read only, see ``in_case.REFUSED``), any other its own."""
    noted = session_root() / session_id / _MADE_OF
    return noted.read_text(encoding="utf-8") if session_id.startswith(PLACE_PREFIX) and noted.is_file() else session_id


def copy_session(session_id: str, to: str) -> dict | None:
    """Copy the project of a session into another one, whole. Returns its meta, ``None`` without a project.

    Raises:
        ValueError: an id that is no folder name.
    """
    if not session_store._is_safe_id(to) or not session_store._is_safe_id(session_id):
        raise ValueError("Not a session id.")
    if USE_SQLITE:
        return sqlite_store.export_file(session_id, session_root() / to / "project.db")
    clear(to)
    shutil.copytree(session_root() / session_id, session_root() / to)
    return get_meta(to)


def list_sessions() -> list[dict]:
    """Every session on this server that holds a project, newest first.

    One entry per folder under the session root with a readable project: ``id``, ``filename``,
    ``scenarioName``, ``savedAt``, ``snapshotCount`` and ``componentCounts`` (from the project's meta).
    Reading never creates a session.
    """
    root = session_store.SESSION_DIR
    if not root.is_dir():
        return []
    out: list[dict] = []
    for entry in root.iterdir():
        if not entry.is_dir() or entry.name.startswith((".", PLACE_PREFIX)) or not session_store._is_safe_id(entry.name):
            continue
        meta = get_meta(entry.name)
        if not meta:
            continue
        out.append({
            "id": entry.name,
            "filename": meta.get("filename") or "",
            "scenarioName": meta.get("scenarioName") or "",
            "savedAt": meta.get("savedAt") or "",
            "snapshotCount": meta.get("snapshotCount"),
            "componentCounts": component_counts(meta),
        })
    out.sort(key=lambda s: str(s["savedAt"]), reverse=True)
    return out


def component_counts(meta: dict) -> dict:
    """Rows per component sheet as the project holds them now.

    The sheet entries' ``rowCount`` follows every edit; the meta's ``componentCounts`` is written only when the
    whole model is saved, so an agent's added row would not show in it.
    """
    counts: dict = {}
    for entry in meta.get("sheets") or []:
        if not isinstance(entry, dict) or entry.get("kind") != "static":
            continue
        name = str(entry.get("name") or "")
        if not name or name in ("snapshots", "network") or name.startswith(("RAGNAROK_", "_")):
            continue
        counts[name] = int(entry.get("rowCount") or 0)
    return counts or dict(meta.get("componentCounts") or {})
