"""Snapshot labels written as day/month text, read in the project's date format.

The screen turns such labels into ISO before it sends a model (``app/workbook/workbook.ts``); this is the same rule for
a model that reaches the server another way (an agent's import, a plug-in). Labels that begin with a four-digit year
are plain already and are left as they are, and so is a text that is no calendar date in the chosen order. A column that
can be read two ways stops with ``UnclearDateError`` (:mod:`backend.app.utils.date_text`).
"""
from __future__ import annotations

import json
import re
from typing import Any

from backend.app.hook_registry.table import use

from . import app_state

run_settings = use("project_settings.run_settings")
date_text = use("utils.date_text")
order_of, to_iso = date_text.order_of, date_text.to_iso
_SPACED = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$", re.ASCII)


def _to_t(value: Any) -> Any:
    m = _SPACED.match(value.strip()) if isinstance(value, str) else None
    return value if m is None else f"{m[1]}T{m[2]}{m[3] or ':00'}{m[4] or ''}{m[5] or ''}"


def format_of(state: dict[str, str] | None) -> str:
    """The date format set in ``state`` (``auto`` when none is)."""
    return str(run_settings.reader().read(state).get("dateFormat") or "auto")


def read_model(model: dict[str, Any], state: dict[str, str] | None) -> dict[str, Any]:
    """``model`` with the ``snapshot`` column of every sheet read in the format of its own settings, else of ``state``."""
    own = model.get(app_state.SHEET)
    own_state = app_state.from_rows(own) if isinstance(own, list) else {}
    fmt = format_of(own_state if "dateFormat" in _settings(own_state) else state)
    out = dict(model)
    for name, rows in model.items():
        if not isinstance(rows, list):
            continue
        labels = [r["snapshot"] for r in rows if isinstance(r, dict) and "snapshot" in r]
        if any(map(date_text.match, labels)):
            order = order_of(labels, fmt, f"{name}.snapshot")
            out[name] = [{**r, "snapshot": to_iso(r["snapshot"], order)} if isinstance(r, dict) and "snapshot" in r else r for r in rows]
    return out


def read_ops(ops: list[dict[str, Any]], sheet: str, state: dict[str, str] | None) -> list[dict[str, Any]]:
    """Edits of one sheet (``set`` of a cell, ``addRow``) with their ``snapshot`` labels read the same way."""
    def label(op: dict[str, Any]) -> Any:
        if op.get("op") == "set":
            return op.get("value") if op.get("column") == "snapshot" else None
        return op["values"].get("snapshot") if isinstance(op.get("values"), dict) else None

    labels = [label(op) for op in ops]
    has_non_iso = any(map(date_text.match, labels))
    has_spaced = any(isinstance(v, str) and _SPACED.match(v.strip()) for v in labels)
    if not has_non_iso and not has_spaced:
        return ops
    order = order_of(labels, format_of(state), f"{sheet}.snapshot") if has_non_iso else "ymd"
    out = []
    for op, said in zip(ops, labels, strict=True):
        if date_text.match(said):
            iso = to_iso(said, order)
            op = {**op, "value": iso} if op.get("op") == "set" else {**op, "values": {**op["values"], "snapshot": iso}}
        elif isinstance(said, str) and _SPACED.match(said.strip()):
            iso = _to_t(said)
            op = {**op, "value": iso} if op.get("op") == "set" else {**op, "values": {**op["values"], "snapshot": iso}}
        out.append(op)
    return out


def with_t(model: dict[str, Any]) -> dict[str, Any]:
    """``snapshot`` labels ``2030-01-01 00:00`` as ``2030-01-01T00:00:00``, so that two models are joined on the same text."""
    def written(r: Any) -> Any:
        if not isinstance(r, dict) or not isinstance(r.get("snapshot"), str):
            return r
        converted = _to_t(r["snapshot"])
        return r if converted == r["snapshot"] else {**r, "snapshot": converted}

    return {k: [written(r) for r in rows] if isinstance(rows, list) else rows for k, rows in model.items()}


def read_fragment(fragment: dict[str, Any], state: dict[str, str] | None) -> dict[str, Any]:
    """An importer's fragment (``sheets`` and a list ``snapshots``), read the same way and written as ISO with a ``T``."""
    out = dict(fragment)
    if isinstance(fragment.get("sheets"), dict):
        out["sheets"] = with_t(read_model(fragment["sheets"], state))
    if isinstance(fragment.get("snapshots"), list):
        order = order_of(fragment["snapshots"], format_of(state), "snapshots")
        rows = [{"snapshot": to_iso(s, order)} for s in fragment["snapshots"]]
        out["snapshots"] = [r["snapshot"] for r in with_t({"snapshots": rows})["snapshots"]]
    return out


def _settings(state: dict[str, str]) -> dict[str, Any]:
    try:
        value = json.loads(state.get(app_state.SETTINGS_KEY) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}
