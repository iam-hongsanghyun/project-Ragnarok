"""The project's app state: every setting the app holds, in one key -> string format.

The browser keeps its settings (Settings, each module's options, plugin configs, the live
run controls, view state) as ``localStorage`` key -> string pairs. A project carries all of
them, verbatim, in the ``_app_state`` table of its ``project.db`` (see
:mod:`backend.app.session.sqlite_store`), so opening the project restores the app exactly as it was
saved. Which keys travel is decided by the browser (``lib/appState``): secrets, caches and
per-user learning progress stay out.

Outside ``project.db`` the same pairs travel as the ``RAGNAROK_AppState`` sheet - in an
exported workbook, in a run's input-model snapshot, and in any model pushed into a session.
:func:`split_from_model` takes that sheet out of a model before it is stored, so app state
never sits among the model sheets. A value longer than one Excel cell is split across rows
(``part`` 0, 1, ...).
"""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

#: Sheet name of the app state when it travels inside a model or a workbook.
SHEET = "RAGNAROK_AppState"

#: Key of the Settings object (discount rate, currency, solver, limits, ...).
SETTINGS_KEY = "project_ragnarok_settings"

#: Key of the live run controls (run window, carbon price, constraints, ...).
CONTROLS_KEY = "ragnarok:session:controls"

#: Key prefixes that must NEVER be persisted in a project's ``_app_state`` table
#: (secrets, plugin-trust consent, caches, build markers, per-learner progress).
#: Mirrors ``EXCLUDE_PREFIXES`` in ``frontend/.../logic/appState.ts``.
FORBIDDEN_KEY_PREFIXES: tuple[str, ...] = (
    "ragnarok:secret:",
    "ragnarok:fe-plugins:trusted",
    "ragnarok:config:",
    "ragnarok:build-id",
    "ragnarok:training:",
    "ragnarok:tour:",
)

#: Fields that older versions wrote into a block of the run options and that nothing reads any more. A run refuses a name that a block does not have,
#: so they are dropped when a project is opened (:func:`without_old_names`).
OLD_NAMES: dict[str, frozenset[str]] = {
    "pathwayConfig": frozenset({"overridePolicy"}),
    "rollingConfig": frozenset({"stepPolicy", "preserveTerminalState", "selectedWindow"}),
}

#: Excel caps a cell at 32 767 characters; stay safely under it.
_CHUNK = 30_000


def is_forbidden_key(key: str) -> bool:
    """Return True when ``key`` must never be stored in a project's ``_app_state``."""
    return str(key).startswith(FORBIDDEN_KEY_PREFIXES)


def filter_forbidden(state: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Strip forbidden keys from ``state``; returns ``(clean_state, dropped_keys)``."""
    clean: dict[str, Any] = {}
    dropped: list[str] = []
    for key, value in state.items():
        k = str(key)
        if is_forbidden_key(k):
            dropped.append(k)
        else:
            clean[k] = value
    if dropped:
        # Log key names only — never values (they may contain secrets).
        logger.warning("Stripped forbidden _app_state key(s): %s", sorted(dropped))
    return clean, dropped


def without_old_names(text: str) -> str:
    """The JSON ``text`` without the fields of :data:`OLD_NAMES`, wherever their block stands in it; the same text when it holds none or is no JSON."""
    if not isinstance(text, str) or not any(name in text for names in OLD_NAMES.values() for name in names):
        return text
    try:
        value = json.loads(text)
    except ValueError:
        return text
    found = False

    def walk(at: Any) -> None:
        nonlocal found
        if isinstance(at, list):
            for item in at:
                walk(item)
        elif isinstance(at, dict):
            for key, item in at.items():
                if isinstance(item, dict):
                    for name in OLD_NAMES.get(key, frozenset()) & item.keys():
                        del item[name]
                        found = True
                walk(item)

    walk(value)
    return json.dumps(value, ensure_ascii=False) if found else text


def to_rows(state: dict[str, str]) -> list[dict[str, Any]]:
    """``{key: value}`` -> sheet rows ``{key, part, value}`` (long values split across parts)."""
    clean, _ = filter_forbidden(state)
    rows: list[dict[str, Any]] = []
    for key in sorted(clean):
        value = str(clean[key])
        parts = [value[i:i + _CHUNK] for i in range(0, len(value), _CHUNK)] or [""]
        rows.extend({"key": key, "part": n, "value": chunk} for n, chunk in enumerate(parts))
    return rows


def from_rows(rows: list[Any]) -> dict[str, str]:
    """Sheet rows -> ``{key: value}``, joining parts in order. Rows without a key are skipped."""
    parts: dict[str, dict[int, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or "").strip()
        if not key:
            continue
        try:
            part = int(row.get("part") or 0)
        except (TypeError, ValueError):
            part = 0
        parts.setdefault(key, {})[part] = _as_text(row.get("value"))
    joined = {key: "".join(chunks[i] for i in sorted(chunks)) for key, chunks in parts.items()}
    clean, _ = filter_forbidden(joined)
    return clean


def _as_text(value: Any) -> str:
    """A cell back to the browser's string: a spreadsheet reader may have turned ``"true"`` / ``"3"`` into a bool / number."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def name_controls(state: dict[str, str], filename: str) -> dict[str, str]:
    """``state`` with its live run controls recorded as those of the project ``filename``.

    A project's own settings belong to its model, but the file may be opened under another name than it was saved
    under; the browser restores the run window only when both names agree.
    """
    try:
        controls = json.loads(state.get(CONTROLS_KEY) or "null")
    except ValueError:
        return state
    if not filename or not isinstance(controls, dict):
        return state
    return {**state, CONTROLS_KEY: json.dumps({**controls, "filename": filename}, ensure_ascii=False)}


def split_from_model(model: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str] | None]:
    """Return ``(model without the app-state sheet, its state or None when the model had none)``."""
    if SHEET not in model:
        return model, None
    rest = {name: rows for name, rows in model.items() if name != SHEET}
    rows = model.get(SHEET)
    return rest, from_rows(rows if isinstance(rows, list) else [])
