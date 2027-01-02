"""What a case of a module is: the differences from the project, found, put on a model, taken back and compared.

A case holds ``changes`` (rows and series) and ``settings`` (run settings), and nothing else, so what it does not name follows the project. One change is

* of a row: ``{sheet, key: {column: value}, op: add | change | remove, values: {column: value}}``, found by the columns that are its name,
* of a series: ``{sheet, series: name, op, values: [number], axis: digest}``, one value for each row of the time axis that the digest stands for,
* of a sheet whose rows have no name of their own: ``{sheet, op: table, rows}``, the whole sheet.

``kept`` (*Keep the values of now*) holds every value of the module at one moment; the changes then lie on top of it instead of on the project.
Nothing here reads or writes a project: a model goes in and a new one comes out.
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from backend import module_register
from backend.app.hook_registry.table import use

from .schema import FlowValidationError

statements = use("hook_registry.statements")
timeseries = use("session.timeseries")
number = use("utils.number")

Row = dict[str, Any]
Model = dict[str, list[Row]]
Change = dict[str, Any]
ADD, CHANGE, REMOVE, TABLE = "add", "change", "remove", "table"
#: The columns of a series sheet that are its time axis.
AXIS = ("snapshot", "period", "datetime", "name")
#: Sheets of the program itself, which are no input.
NO_INPUT = ("RAGNAROK_AppState", "RAGNAROK_RunSettings", "RAGNAROK_Log", "RAGNAROK_Schema")


@dataclass
class Applied:
    """A model with a case on it, and what there is to say: a ``problem`` keeps a run from starting, a ``note`` does not."""

    model: Model
    notes: list[str] = field(default_factory=list)
    problems: list[dict[str, Any]] = field(default_factory=list)


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and value != value)


def same(a: Any, b: Any) -> bool:
    """Whether two cells say the same: both blank, the same number however it is written, or the same text."""
    if blank(a) or blank(b):
        return blank(a) and blank(b)
    if isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        return a == b
    if isinstance(a, bool) or isinstance(b, bool):
        return str(a).strip().lower() == str(b).strip().lower()
    one, two = number(a, None), number(b, None)
    return one == two if one is not None and two is not None else str(a).strip() == str(b).strip()


def _word(value: Any) -> str:
    """A name as text: 60.0 and 60 are one."""
    return "" if blank(value) else f"{value:g}" if isinstance(value, float) else str(value).strip()


def filled(row: Row) -> Row:
    return {k: v for k, v in row.items() if not blank(v)}


def key_columns(sheet: str) -> tuple[str, ...]:
    """The columns that together are the name of a row, as the register has them; none for a sheet that is addressed whole."""
    found = module_register.key_of(sheet)
    return ("name",) if found is None else found


def is_series(sheet: str) -> bool:
    return timeseries.is_series_sheet_name(sheet)


def row_label(key: Row) -> str:
    return " / ".join(_word(v) for v in key.values())


def where(change: Change) -> str:
    """What a change is of, in words."""
    if change["op"] == TABLE:
        return f"the sheet {change['sheet']}"
    return f"the series {change['series']!r} of {change['sheet']}" if "series" in change else f"the row {row_label(change['key'])!r} of {change['sheet']}"


def identity(change: Change) -> tuple[str, str, tuple[str, ...]]:
    """What a change is of. A case has at most one change of each."""
    if "series" in change:
        return change["sheet"], "series", (change["series"],)
    return change["sheet"], "row", tuple(_word(v) for v in (change.get("key") or {}).values())


# ── one sheet as rows or as series by name ───────────────────────────────────

def _rows(model: Model, sheet: str) -> list[Row]:
    found = model.get(sheet)
    return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []


def _named(model: Model, sheet: str) -> list[Row]:
    rows = [r for r in _rows(model, sheet) if any(not blank(v) for v in r.values())]
    fill = statements.names_filled().get(sheet) if rows and len(key_columns(sheet)) > 1 else None
    return fill(rows) if fill else rows


def _by_name(model: Model, sheet: str) -> dict[tuple[str, ...], Row] | None:
    """The rows by their name; ``None`` when one has no name or two have the same, so no row can be told from the others."""
    columns, rows = key_columns(sheet), _named(model, sheet)
    out = {tuple(_word(r.get(c)) for c in columns): r for r in rows}
    return None if len(out) < len(rows) or any(not any(k) for k in out) else out


def _axis_columns(rows: list[Row]) -> list[str]:
    columns = list(dict.fromkeys(k for r in rows for k in r))
    first = timeseries.series_index_col(columns)
    return [c for c in columns if c == first or (c == "period" and first == "snapshot")]


def _axis_of(model: Model, sheet: str) -> list[Row]:
    """The time axis of a series sheet: its own, or the snapshots of the model where the sheet is empty."""
    rows = _rows(model, sheet)
    if rows:
        columns = _axis_columns(rows)
        return [{c: r.get(c) for c in columns} for r in rows]
    snapshots = _rows(model, "snapshots")
    return [{"snapshot": label, **({"period": r["period"]} if not blank(r.get("period")) else {})}
            for label, r in zip(timeseries.snapshot_labels(model), snapshots, strict=True)]


def _digest(axis: list[Row]) -> str:
    return hashlib.sha256(json.dumps([[_word(v) for v in r.values()] for r in axis]).encode("utf-8")).hexdigest()[:16]


def _series(model: Model, sheet: str) -> dict[str, list[Any]]:
    rows = _rows(model, sheet)
    axis = set(_axis_columns(rows)) if rows else set()
    names = [n for n in dict.fromkeys(k for r in rows for k in r) if n not in axis]
    found = {n: [r.get(n) for r in rows] for n in names}
    return {n: values for n, values in found.items() if any(not blank(v) for v in values)}


def _same_series(a: list[Any] | None, b: list[Any] | None) -> bool:
    if a is None or b is None:
        return a is b
    return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))


# ── the differences of two models ────────────────────────────────────────────

def _differing(before: Row, after: Row) -> Row:
    return {c: after.get(c) for c in dict.fromkeys([*after, *before]) if not same(before.get(c), after.get(c))}


def _diff_series(sheet: str, before: Model, after: Model) -> list[Change]:
    one, two = _series(before, sheet), _series(after, sheet)
    axis = _digest(_axis_of(after, sheet))
    moved = _rows(before, sheet) and _rows(after, sheet) and _digest(_axis_of(before, sheet)) != axis
    out: list[Change] = [{"sheet": sheet, "series": n, "op": REMOVE} for n in one if n not in two]
    return out + [{"sheet": sheet, "series": n, "op": CHANGE if n in one else ADD, "values": v, "axis": axis}
                  for n, v in two.items() if moved or not _same_series(one.get(n), v)]


def diff(before: Model, after: Model, sheets: list[str] | None = None) -> list[Change]:
    """What has to be changed in ``before`` to get ``after``, in the sheets named or in all."""
    out: list[Change] = []
    for sheet in sheets if sheets is not None else [s for s in dict.fromkeys([*before, *after]) if not s.startswith(NO_INPUT)]:
        if before.get(sheet) is after.get(sheet):
            continue
        if is_series(sheet):
            out += _diff_series(sheet, before, after)
            continue
        one, two = _by_name(before, sheet), _by_name(after, sheet)
        if one is None or two is None:
            rows = [filled(r) for r in _rows(after, sheet)]
            if rows != [filled(r) for r in _rows(before, sheet)]:
                out.append({"sheet": sheet, "op": TABLE, "rows": rows})
            continue
        columns = key_columns(sheet)
        for key, row in two.items():
            name = {c: row.get(c) for c in columns}
            if key not in one:
                out.append({"sheet": sheet, "key": name, "op": ADD, "values": filled(row)})
            elif values := _differing(one[key], row):
                out.append({"sheet": sheet, "key": name, "op": CHANGE, "values": values})
        out += [{"sheet": sheet, "key": {c: row.get(c) for c in columns}, "op": REMOVE} for key, row in one.items() if key not in two]
    return out


# ── a case on a model ────────────────────────────────────────────────────────

def _problem(change: Change, text: str) -> dict[str, Any]:
    return {**{k: change[k] for k in ("sheet", "key", "series", "op") if k in change}, "text": text}


def _put_series(model: Model, sheet: str, changes: list[Change], out: Applied) -> list[Row]:
    axis, there = _axis_of(model, sheet), _series(model, sheet)
    rows = [dict(r) for r in _rows(model, sheet)] or [dict(r) for r in axis]
    for change in changes:
        name = change["series"]
        if change["op"] == REMOVE:
            if name not in there:
                out.notes.append(f"The case removes {where(change)}, which the project does not have any more.")
            rows = [{k: v for k, v in r.items() if k != name} for r in rows]
        elif change["axis"] != _digest(axis):
            out.problems.append(_problem(change, f"{where(change)} was entered for {len(change['values'])} snapshots that the project does not have any more "
                                                 f"(it has {len(axis)} now). Enter the series again, or take the change back."))
        else:
            rows = [{**r, name: v} for r, v in zip(rows, change["values"], strict=True)]
    return rows


def _put_rows(model: Model, sheet: str, changes: list[Change], out: Applied) -> list[Row]:
    if whole := next((c for c in changes if c["op"] == TABLE), None):
        return [dict(r) for r in whole["rows"]]
    there = _by_name(model, sheet)
    if there is None:
        out.problems += [_problem(c, f"{where(c)} cannot be found: the sheet has a row without a name, or two rows with the same name, in the project.") for c in changes]
        return _rows(model, sheet)
    for change in changes:
        key = identity(change)[2]
        if change["op"] == REMOVE:
            if there.pop(key, None) is None:
                out.notes.append(f"The case removes {where(change)}, which the project does not have any more.")
        elif change["op"] == ADD:
            if key in there:
                out.notes.append(f"The case adds {where(change)}, which the project has now too; the values of the case are written over it.")
            there[key] = {**there.get(key, {}), **change["values"]}
        elif key in there:
            there[key] = {**there[key], **change["values"]}
        else:
            out.problems.append(_problem(change, f"{where(change)}, in which the case changes {', '.join(change['values'])}, is not in the project any more: it was renamed or removed. "
                                                 "Take the change back, or make it again in the row that is there now."))
    return list(there.values())


def on(module: Any | None, model: Model, case: dict[str, Any]) -> Applied:
    """``model`` with the case on it; the sheets that it does not change are the same objects."""
    out = Applied(based(module, model, case))
    if out.model is not model and (said := _axis_moved(model, case)):
        out.problems.append({"op": "keep", "text": said})
    sheets: dict[str, list[Change]] = {}
    for change in case["changes"]:
        sheets.setdefault(change["sheet"], []).append(change)
    for sheet, changes in sheets.items():
        rows = _put_series(out.model, sheet, changes, out) if is_series(sheet) else _put_rows(out.model, sheet, changes, out)
        out.model = {**out.model, sheet: rows}
    return out


# ── keep the values of now ───────────────────────────────────────────────────

def keep(module: Any, model: Model, settings: dict[str, Any], at: str) -> dict[str, Any]:
    """Every value of the module as it is in ``model`` now: its own sheets, its columns, rows and series in the others, its settings."""
    own = module.rows(model)
    series: dict[str, dict[str, Any]] = {}
    for sheet in model:
        if not is_series(sheet) or sheet in module.sheets:
            continue
        names = own.get(sheet.split("-", 1)[0], ())
        if found := {n: v for n, v in _series(model, sheet).items() if sheet in module.series or n in names}:
            series[sheet] = {"axis": _digest(_axis_of(model, sheet)), "columns": found}
    return {
        "at": at,
        "sheets": {s: [filled(r) for r in _rows(model, s)] for s in module.sheets},
        "columns": {s: {"names": list(names), "rows": [{c: r.get(c) for c in (*key_columns(s), *names) if c in r} for r in _rows(model, s)]}
                    for s, names in module.columns.items() if s not in module.sheets},
        "rows": {s: [filled(r) for r in _rows(model, s) if _word(r.get("name")) in names] for s, names in own.items()},
        "series": series,
        "settings": {k: copy.deepcopy(settings.get(k)) for k in module.settings},
    }


def _axis_moved(model: Model, case: dict[str, Any]) -> str:
    moved = [s for s, held in case["kept"]["series"].items() if held["axis"] != _digest(_axis_of(model, s))]
    return f"The case keeps the series of {', '.join(moved)} for snapshots that the project does not have any more. Release the values and keep them again." if moved else ""


def based(module: Any | None, model: Model, case: dict[str, Any]) -> Model:
    """What the changes of the case lie on: the project, or for a case that keeps its values the project with these in place of its own."""
    kept = case.get("kept")
    if not kept:
        return model
    out = {**model, **{s: [dict(r) for r in rows] for s, rows in kept["sheets"].items()}}
    for sheet, part in (kept.get("columns") or {}).items():
        held = {tuple(_word(r.get(c)) for c in key_columns(sheet)): r for r in part["rows"]}
        out[sheet] = [{**r, **{c: kept_row.get(c) for c in part["names"] if c in r or c in kept_row}} if (kept_row := held.get(tuple(_word(r.get(c)) for c in key_columns(sheet)))) else r
                      for r in _rows(model, sheet)]
    now = module.rows(model) if module else {}
    for sheet in dict.fromkeys([*now, *kept["rows"]]):
        held = kept["rows"].get(sheet, [])
        gone = now.get(sheet, set()) | {_word(r.get("name")) for r in held}
        out[sheet] = [r for r in _rows(out, sheet) if _word(r.get("name")) not in gone] + [dict(r) for r in held]
    for sheet in [s for s in dict.fromkeys([*model, *kept["series"]]) if is_series(s) and s not in kept["sheets"]]:
        part = sheet.split("-", 1)[0]
        held = kept["series"].get(sheet)
        gone = now.get(part, set()) | {_word(r.get("name")) for r in kept["rows"].get(part, [])}
        if part in kept["sheets"]:  # its components are those of then, so are its series
            gone |= set(_series(model, sheet))
        rows = [{k: v for k, v in r.items() if k not in gone} for r in _rows(model, sheet)] if gone & set(_series(model, sheet)) else model.get(sheet, [])
        if held and held["axis"] == _digest(axis := _axis_of(model, sheet)):
            rows = [{**r, **{n: v[i] for n, v in held["columns"].items()}} for i, r in enumerate(rows or axis)]
        out[sheet] = rows
    return out


# ── settings ─────────────────────────────────────────────────────────────────

def setting_steps(case: dict[str, Any]) -> list[tuple[dict[str, Any], list[str]]]:
    """``[(values, reset)]``: what is written into the settings of the project, in this order."""
    steps = []
    for held, anew in (((case.get("kept") or {}).get("settings") or {}, True), (case["settings"], False)):
        if held:
            steps.append(({k: v for k, v in held.items() if v is not None}, [k for k, v in held.items() if anew or v is None]))
    return steps


def diff_settings(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """The settings that differ; of one that is an object only the fields that do, as a run setting is written by field."""
    out: dict[str, Any] = {}
    for key in dict.fromkeys([*before, *after]):
        one, two = before.get(key), after.get(key)
        if (isinstance(one, dict) and isinstance(two, dict | None)) or (one is None and isinstance(two, dict)):
            one, two = one or {}, two or {}
            off = {"enabled": False}  # a part that does not say it is on is off
            if fields := _differing({**off, **one}, {**off, **two}) if "enabled" in one or "enabled" in two else _differing(one, two):
                out[key] = fields
        elif not same(one, two):
            out[key] = two
    return out


# ── an edit goes into the case ───────────────────────────────────────────────

def _fold_row(old: Change | None, base: Row | None, now: Row | None, name: Row, sheet: str, touched: set[str] | None) -> Change | None:
    """The change that leads from ``base`` to ``now``. ``touched``: the columns that were edited (``None`` = the whole row); the others keep what the case stored."""
    if now is None:
        return {"sheet": sheet, "key": name, "op": REMOVE} if base is not None else None
    if base is None:
        return {"sheet": sheet, "key": name, "op": ADD, "values": filled(now)}
    held = old["values"] if old and old["op"] in (ADD, CHANGE) else {}
    columns = set(now) | set(base) if touched is None else touched
    values = {c: v for c, v in held.items() if c not in columns} | {c: now.get(c) for c in dict.fromkeys([*now, *base]) if c in columns and not same(base.get(c), now.get(c))}
    return {"sheet": sheet, "key": name, "op": CHANGE, "values": values} if values else None


def fold(module: Any | None, case: dict[str, Any], project: Model, start: Model, end: Model) -> list[Change]:
    """The changes of a case after an edit that led from ``start`` (the case on the project) to ``end``.

    Only what was edited is looked at. An edited cell that is now that of the project is no difference any more; a cell that was not edited stays stored, also
    when the project has the same value by now, and so does a change whose row is gone.
    """
    base = based(module, project, case)
    held = {identity(c): c for c in case["changes"]}
    for edit in diff(start, end):
        sheet, name = edit["sheet"], identity(edit)
        if edit["op"] == TABLE or any(c["op"] == TABLE for c in held.values() if c["sheet"] == sheet):
            held = {k: c for k, c in held.items() if c["sheet"] != sheet}
            held |= {identity(c): c for c in diff(base, end, [sheet])}
            continue
        if "series" in edit:
            values = _series(end, sheet).get(edit["series"])
            there = _series(base, sheet).get(edit["series"])
            found = None if _same_series(there, values) else {**edit, "op": REMOVE if values is None else ADD if there is None else CHANGE}
        else:
            before, after = _by_name(base, sheet) or {}, _by_name(end, sheet) or {}
            touched = set(edit["values"]) if edit["op"] == CHANGE else None
            found = _fold_row(held.get(name), before.get(name[2]), after.get(name[2]), edit["key"], sheet, touched)
        if found is None:
            held.pop(name, None)
        else:
            held[name] = found
    return list(held.values())


def fold_settings(case: dict[str, Any], base: dict[str, Any], start: dict[str, Any], end: dict[str, Any]) -> dict[str, Any]:
    """The same for the settings. ``base``: those of the project, or those that the case keeps."""
    out = copy.deepcopy(case["settings"])
    for key, edited in diff_settings(start, end).items():
        now, there = end.get(key), base.get(key)
        if isinstance(edited, dict) and isinstance(out.get(key, {}), dict):
            there = there if isinstance(there, dict) else {}
            held = {k: v for k, v in (out.get(key) or {}).items() if k not in edited} | {k: v for k, v in edited.items() if not same(v, there.get(k))}
            out[key] = held
            if not held:
                del out[key]
        elif same(now, there):
            out.pop(key, None)
        else:
            out[key] = now
    return out


def edited(model: Model, edits: list[dict[str, Any]]) -> Model:
    """``model`` with edits as an agent or a cell of the compare table states them.

    Args:
        edits: ``{sheet, rows: [{column: value}]}`` puts these rows in place of the whole sheet; ``{sheet, row: name or {column: value}, values: {column: value}}`` changes or adds a row, with ``remove: true`` it is removed;
            ``{sheet, series: name, values: [number]}`` does the same for a series.

    Raises:
        FlowValidationError: an edit that cannot be read, or that names a row by a column that is not its name.
    """
    out = dict(model)
    for i, edit in enumerate(edits, start=1):
        said, sheet = f"change {i}", str(edit.get("sheet") or "")
        if unknown := set(edit) - {"sheet", "row", "rows", "series", "values", "remove"}:
            raise FlowValidationError(f"{said} has no field {', '.join(sorted(unknown))}. Its fields: sheet, row, rows or series, values, remove.")
        if not sheet or sheet.startswith(NO_INPUT):
            raise FlowValidationError(f"{said}: enter the sheet." if not sheet else f"{said}: {sheet} is no input of a case.")
        if is_series(sheet):
            out[sheet] = _edited_series(out, sheet, edit, said)
            continue
        columns = key_columns(sheet)
        if "rows" in edit or not columns:
            rows = edit.get("rows")
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise FlowValidationError(f"{said}: enter the rows of {sheet} as a list of {{column: value}}" + ("." if columns else ": none of them has a name, so the sheet is changed whole."))
            out[sheet] = [dict(r) for r in rows]
            continue
        name = edit.get("row")
        key = dict(name) if isinstance(name, dict) else {columns[0]: name} if len(columns) == 1 else {}
        if set(key) != set(columns) or blank(key.get(columns[0])):
            raise FlowValidationError(f"{said}: name the row of {sheet} in row, by {' and '.join(columns)}" + (f", such as {json.dumps(dict.fromkeys(columns, '...'))}." if len(columns) > 1 else "."))
        rows = _by_name(out, sheet)
        if rows is None:
            raise FlowValidationError(f"{said}: {sheet} has a row without a name, or two rows with the same name, so no row of it can be told from the others. Name the rows in the project first.")
        at = tuple(_word(key[c]) for c in columns)
        if edit.get("remove"):
            if rows.pop(at, None) is None:
                raise FlowValidationError(f"{said}: {sheet} has no row {row_label(key)!r} to remove. Its rows: {', '.join(' / '.join(k) for k in rows) or 'none'}.")
        else:
            values = edit.get("values")
            if not isinstance(values, dict) or not values:
                raise FlowValidationError(f"{said}: enter the values of {row_label(key)!r} as {{column: value}}.")
            if renamed := [c for c in columns if c in values and not same(values[c], key[c])]:
                raise FlowValidationError(f"{said}: {', '.join(renamed)} is the name of the row, by which the case finds it. Remove the row and add one with the new name.")
            rows[at] = {**(rows.get(at) or key), **values}
        out[sheet] = list(rows.values())
    return out


def _edited_series(model: Model, sheet: str, edit: dict[str, Any], said: str) -> list[Row]:
    name, values, axis = str(edit.get("series") or ""), edit.get("values"), _axis_of(model, sheet)
    if not name:
        raise FlowValidationError(f"{said}: {sheet} holds series. Name the one in series.")
    rows = [dict(r) for r in _rows(model, sheet)] or axis
    if edit.get("remove"):
        if name not in _series(model, sheet):
            raise FlowValidationError(f"{said}: {sheet} has no series {name!r} to remove.")
        return [{k: v for k, v in r.items() if k != name} for r in rows]
    if not isinstance(values, list) or len(values) != len(rows):
        raise FlowValidationError(f"{said}: the series {name!r} needs one value for each of the {len(rows)} snapshots, and {len(values) if isinstance(values, list) else 'none'} came.")
    if wrong := [v for v in values if number(v, None) is None or isinstance(v, bool)]:
        raise FlowValidationError(f"{said}: {wrong[0]!r} in the series {name!r} is no number.")
    return [{**r, name: v} for r, v in zip(rows, values, strict=True)]


def taken_back(case: dict[str, Any], refs: list[dict[str, Any]] | str) -> dict[str, Any]:
    """The case without these differences.

    Args:
        refs: ``"all"``, or ``{sheet, row, column}`` (without ``column``: the whole row), ``{sheet, series}``, ``{sheet}`` (all of it), ``{setting}`` and ``{setting, field}``.

    Raises:
        FlowValidationError: the case has no such difference.
    """
    out = {**case, "changes": list(case["changes"]), "settings": copy.deepcopy(case["settings"])}
    if refs == "all":
        return {**out, "changes": [], "settings": {}}
    for ref in refs if isinstance(refs, list) else [None]:
        if not isinstance(ref, dict):
            raise FlowValidationError('takeBack is "all" or a list of {sheet, row, column}, {sheet, series}, {sheet} or {setting, field}.')
        missing = FlowValidationError(f"The case {case['name']!r} has no difference {json.dumps(ref, ensure_ascii=False)} to take back.")
        if "setting" in ref:
            held = out["settings"].get(ref["setting"])
            if ref["setting"] not in out["settings"] or ("field" in ref and not (isinstance(held, dict) and ref["field"] in held)):
                raise missing
            if "field" in ref:
                del held[ref["field"]]
            if "field" not in ref or not held:
                del out["settings"][ref["setting"]]
            continue
        sheet, found = ref.get("sheet"), []
        row = ref.get("row")
        key = tuple(_word(row.get(c)) for c in key_columns(str(sheet))) if isinstance(row, dict) else (_word(row),)
        for change in out["changes"]:
            if change["sheet"] == sheet and (("series" not in ref and row is None) or ("series" in ref and change.get("series") == ref["series"]) or (row is not None and "key" in change and identity(change)[2] == key)):
                found.append(change)
        column = ref.get("column")
        if column is not None:
            found = [c for c in found if column in (c.get("values") or {}) and "key" in c]
        if not found:
            raise missing
        if column is not None and found[0]["op"] == CHANGE:
            values = {k: v for k, v in found[0]["values"].items() if k != column}
            out["changes"] = [({**c, "values": values} if c is found[0] else c) for c in out["changes"] if c is not found[0] or values]
        elif column is not None:
            raise FlowValidationError(f"The case {case['name']!r} adds {where(found[0])} whole, so {column} alone follows nothing. Take the row back, or enter another value.")
        else:
            out["changes"] = [c for c in out["changes"] if c not in found]
    return out


# ── side by side ─────────────────────────────────────────────────────────────

def _spread(values: list[Any] | None) -> dict[str, Any] | None:
    numbers = [n for v in values or [] if (n := number(v, None)) is not None]
    return {"count": len(numbers), "min": min(numbers), "max": max(numbers), "mean": sum(numbers) / len(numbers)} if numbers else None


def _stored(case: dict[str, Any], sheet: str, kind: str, key: tuple[str, ...]) -> Change | None:
    return next((c for c in case["changes"] if identity(c) == (sheet, kind, key)), None)


def _sheet_table(sheet: str, project: Model, applied: dict[str, Applied], cases: list[dict[str, Any]], names: set[str] | None, own: tuple[str, ...], *, everything: bool) -> dict[str, Any] | None:
    """The rows of one sheet with the project and each case beside each other. ``names``: the rows that belong to the module (``None`` = all); ``own``: its columns in a
    sheet that it shares (none = all)."""
    tables = {"project": _by_name(project, sheet), **{c["id"]: _by_name(applied[c["id"]].model, sheet) for c in cases}}
    if any(t is None for t in tables.values()):
        differs = [c["id"] for c in cases if diff(project, applied[c["id"]].model, [sheet])]
        return {"sheet": sheet, "whole": True, "differs": differs, "rows": []} if everything or differs else None
    columns = key_columns(sheet)
    stored_keys = {identity(c)[2]: c["key"] for case in cases for c in case["changes"] if c["sheet"] == sheet and "key" in c}
    rows = []
    for key in dict.fromkeys(k for t in tables.values() for k in t) | dict.fromkeys(stored_keys):
        found = {where_: t.get(key) for where_, t in tables.items()}
        some = next((r for r in found.values() if r), None)
        held = {c["id"]: _stored(c, sheet, "row", key) for c in cases}
        cells = []
        for column in dict.fromkeys(k for r in [*found.values(), *((h or {}).get("values") for h in held.values())] if r for k in r):
            if column in columns:
                continue
            values = {w: (r or {}).get(column) for w, r in found.items()}
            there = values.pop("project")
            stored = [i for i, h in held.items() if h and column in (h.get("values") or {})]
            differs = [i for i, v in values.items() if found[i] is not None and found["project"] is not None and not same(v, there)]
            if stored or differs or (((everything and (not own or column in own)) or some is not found["project"] or not all(found.values())) and not (blank(there) and all(blank(v) for v in values.values()))):
                cells.append({"column": column, "project": there, "cases": values, "stored": stored, "differs": differs})
        presence = {w: r is not None for w, r in found.items()}
        moved = any(presence[c["id"]] != presence["project"] for c in cases)
        if not everything and not moved and not any(held.values()):
            cells = [c for c in cells if c["stored"] or c["differs"]]
            if not cells:
                continue
        elif everything and names is not None and not moved and not any(held.values()) and key[0] not in names:
            continue
        name = {c: (some or stored_keys[key]).get(c) for c in columns}
        rows.append({"row": name, "label": row_label(name), "there": presence, "stored": {i: h["op"] for i, h in held.items() if h}, "cells": cells})
    return {"sheet": sheet, "whole": False, "differs": [], "rows": rows} if rows else None


def _series_table(sheet: str, project: Model, applied: dict[str, Applied], cases: list[dict[str, Any]], names: set[str] | None, *, everything: bool) -> list[dict[str, Any]]:
    found = {"project": _series(project, sheet), **{c["id"]: _series(applied[c["id"]].model, sheet) for c in cases}}
    stored = {c["series"]: None for case in cases for c in case["changes"] if c["sheet"] == sheet and "series" in c}
    out = []
    for name in dict.fromkeys([*(n for t in found.values() for n in t), *stored]):
        held = {c["id"]: h["op"] for c in cases if (h := _stored(c, sheet, "series", (name,)))}
        differs = [c["id"] for c in cases if not _same_series(found["project"].get(name), found[c["id"]].get(name))]
        if held or differs or (everything and (names is None or name in names)):
            out.append({"sheet": sheet, "series": name, "there": {w: name in t for w, t in found.items()}, "stored": held, "differs": differs,
                        "project": _spread(found["project"].get(name)), "cases": {c["id"]: _spread(found[c["id"]].get(name)) for c in cases}})
    return out


def _settings_table(project: dict[str, Any], settings: dict[str, dict[str, Any]], cases: list[dict[str, Any]], own: tuple[str, ...], *, everything: bool) -> list[dict[str, Any]]:
    out = []
    for key in dict.fromkeys([*own, *(k for c in cases for k in c["settings"])]):
        values = {"project": project.get(key), **{i: s.get(key) for i, s in settings.items()}}
        fields: list[str | None] = list(dict.fromkeys(f for v in values.values() if isinstance(v, dict) for f in v)) or [None]
        for name in fields:
            cells = {w: (v.get(name) if isinstance(v, dict) else None) if name is not None else v for w, v in values.items()}
            there = cells.pop("project")
            stored = [c["id"] for c in cases if key in c["settings"] and (name is None or name in (c["settings"][key] or {}))]
            differs = [i for i, v in cells.items() if not same(v, there)]
            if stored or differs or everything:
                out.append({"setting": key, **({"field": name} if name is not None else {}), "project": there, "cases": cells, "stored": stored, "differs": differs})
    return out


def compare(module: Any | None, project: Model, settings: dict[str, Any], cases: list[dict[str, Any]], settings_of: dict[str, dict[str, Any]], *, everything: bool) -> dict[str, Any]:
    """The project and the cases beside each other.

    Returns:
        ``tables`` (``[{sheet, rows: [{row, label, there, stored, cells: [{column, project, cases, stored, differs}]}]}]``), ``series`` and ``settings``.
        ``stored``: the cases that hold a value of their own there, which can be taken back; ``differs``: those whose value is not that of the project.
        Only what is stored or differs; ``everything``: also the rest of what the module has.
    """
    applied = {c["id"]: on(module, project, c) for c in cases}
    own = module.rows(project) if everything and module else {}
    shown = [*module.sheets, *module.columns, *own, *(s for s in project if is_series(s) and (s in module.series or s.split("-", 1)[0] in own))] if everything and module else []
    touched = [s for a in applied.values() for s, rows in a.model.items() if rows is not project.get(s)]
    tables, series = [], []
    for sheet in dict.fromkeys([*shown, *touched, *(c["sheet"] for case in cases for c in case["changes"])]):
        whole = module is not None and (sheet in module.sheets or sheet in module.series)
        columns = module.columns.get(sheet, ()) if module and not whole else ()
        if is_series(sheet):
            series += _series_table(sheet, project, applied, cases, None if whole else own.get(sheet.split("-", 1)[0], set()), everything=everything)
        elif table := _sheet_table(sheet, project, applied, cases, None if whole or columns else own.get(sheet, set()), columns if sheet not in own else (), everything=everything):
            tables.append(table)
    return {
        "cases": [{"id": c["id"], "name": c["name"], "keptAt": (c.get("kept") or {}).get("at"), "problems": applied[c["id"]].problems, "notes": applied[c["id"]].notes} for c in cases],
        "tables": tables, "series": series,
        "settings": _settings_table(settings, settings_of, cases, module.settings if module else (), everything=everything),
    }


def summary(case: dict[str, Any]) -> list[str]:
    """The differences of a case in a few words, for its box."""
    out = [f"Keeps the values of {case['kept']['at'][:10]}"] if case.get("kept") else []
    for change in case["changes"]:
        name = change.get("series") or (row_label(change["key"]) if "key" in change else change["sheet"])
        if change["op"] == CHANGE and "key" in change:
            out += [f"{name}: {c} = {'blank' if blank(v) else _word(v)}" for c, v in change["values"].items()]
        else:
            out.append(f"{name}: {'rows of its own' if change['op'] == TABLE else {ADD: 'added', CHANGE: 'changed', REMOVE: 'removed'}[change['op']]}")
    for key, value in case["settings"].items():
        out += [f"{key}.{f} = {'blank' if blank(v) else v}" for f, v in value.items()] if isinstance(value, dict) else [f"{key} = {'blank' if blank(value) else value}"]
    return out or ["Follows the project"]
