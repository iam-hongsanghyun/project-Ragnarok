"""The outage and maintenance columns of the workbook by part, read as lists and written back (screen and MCP)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use
from backend.app.outages import maintenance_schedule as ms
from backend.app.outages import partial_outages, parts, samples
from backend.app.outages.maintenance import SOURCES
from backend.app.outages.outage_rates import (
    PARTIAL_COLUMNS,
    RATE_COLUMN,
    REPAIR_COLUMN,
    SIZE_COLUMN,
    stated,
    unit_outage_rates,
)

yes_no = use("utils.yes_no")

RANDOM = (RATE_COLUMN, REPAIR_COLUMN, SIZE_COLUMN, *PARTIAL_COLUMNS)
PLANNED = ("maintainable", "maintenance_duration", "maintenance_events", "maintenance_pu", "maintenance_source")


def _can(sheet: str, fails: str) -> tuple[str, ...]:
    """The columns that do something for an asset."""
    return (*(RANDOM if sheet in samples.COMPONENTS and fails != parts.NEVER else ()), *(PLANNED if sheet in ms.COMPONENTS else ()))


def _asset(assets: parts.Assets, sheet: str, row: dict[str, Any], dates: dict[parts.Key, list[dict[str, Any]]]) -> dict[str, Any]:
    fails = parts.fails(assets, sheet, row)
    can = _can(sheet, fails)
    return {
        "component": sheet, "name": str(row["name"]), "carrier": None if ms.blank(row.get("carrier")) else str(row["carrier"]),
        "fails": fails if sheet in samples.COMPONENTS else parts.NEVER, "columns": list(can),
        "values": {c: None if ms.blank(row.get(c)) else row[c] for c in can}, "schedule": dates.get((sheet, str(row["name"])), []),
    }


def seen(model: dict[str, Any], settings: list[dict[str, Any]], key: str | None = None) -> dict[str, Any]:
    """The parts (or one of them) with their assets, what can be set for each asset, its dates, and the settings that act on it.

    Args:
        model: the workbook rows.
        settings: the settings of the chain, one row each with its ``key``.
        key: only this part. ``None``: all, and the assets that have no part.
    """
    assets, dates = parts.Assets(model), {}
    for o in ms.read(model):
        dates.setdefault((o.component, o.name), []).append(o.row())
    chosen = parts.registered() if key is None else [parts.get(key)]
    out: dict[str, Any] = {"parts": [
        {"part": p.key, "note": p.note, "assets": [_asset(assets, s, r, dates) for (s, _), r in parts.members(model, p.key).items()],
         "settings": [s for s in settings if s["key"] in p.settings]}
        for p in chosen
    ]}
    if key is None:
        out["withoutPart"] = [_asset(assets, s, r, dates) for s in dict.fromkeys((*samples.COMPONENTS, *ms.COMPONENTS)) for r in assets.rows(s)
                              if r.get("name") and parts.owner(assets, s, r) is None and parts.fails(assets, s, r) != parts.NEVER]
    return out


def of_part(model: dict[str, Any], key: str | None, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The ``rows`` (each with ``component`` and ``name``) that are about assets of one part; all without a ``key``."""
    if key is None:
        return rows
    mine = parts.members(model, key)
    return [r for r in rows if _key(r) in mine]


def with_part(model: dict[str, Any], key: str | None, old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``new`` in place of the rows of one part in ``old``; the rows of the others stay. Without a ``key`` it is ``new``.

    Raises:
        ValueError: a new row about an asset that is not of this part.
    """
    if key is None:
        return new
    mine = parts.members(model, key)
    wrong = [" ".join(_key(r)).strip() or "a row without a name" for r in new if any(not ms.blank(v) for v in r.values()) and _key(r) not in mine]
    if wrong:
        raise ValueError(f"not an asset of {key}: {', '.join(wrong)}.")
    return [r for r in old if _key(r) not in mine] + new


def _key(row: dict[str, Any]) -> parts.Key:
    return str(row.get("component") or "").strip().lower(), str(row.get("name") or "").strip()


def write(model: dict[str, Any], key: str, rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The sheets that change when assets of one part get new values. A column that a row does not name stays; ``None`` clears it.

    Args:
        model: the workbook rows; not changed.
        key: the part.
        rows: ``{component, name, <column>: value}``.

    Raises:
        ValueError: an asset of another part, a column that does nothing for it, or a value that a run would refuse.
    """
    mine, assets = parts.members(model, key), parts.Assets(model)
    changed: dict[parts.Key, dict[str, Any]] = {}
    for row in rows:
        at = _key(row)
        if at not in mine:
            raise ValueError(f"{' '.join(at).strip() or 'a row without a name'}: not an asset of {key}.")
        values = {c: v for c, v in row.items() if c not in ("component", "name")}
        can = _can(at[0], parts.fails(assets, at[0], mine[at]))
        if none := [c for c in values if c not in can]:
            raise ValueError(f"{' '.join(at)}: {', '.join(none)} cannot be set here. " + (f"It has: {', '.join(can)}." if can else "It has no outages and no maintenance."))
        changed.setdefault(at, {}).update({c: planned(at, c, v) if c in PLANNED else v for c, v in values.items()})
    sheets = {
        sheet: [{**r, **changed.get((sheet, str(r.get("name"))), {})} if isinstance(r, dict) else r for r in model.get(sheet) or []]
        for sheet in dict.fromkeys(s for s, _ in changed)
    }
    for sheet, new in sheets.items():
        names = [n for s, n in changed if s == sheet]
        for column in RANDOM if sheet in samples.COMPONENTS else ():  # numbers typed as text become numbers
            for name, value in stated({sheet: new}, sheet, column, names).dropna().items():
                if column == SIZE_COLUMN and value <= 0:
                    raise ValueError(f"{sheet} {name}: {SIZE_COLUMN} = {value:g} must be above 0 MW.")
                next(r for r in new if str(r.get("name")) == name)[column] = float(value)
        if sheet in samples.COMPONENTS:
            unit_outage_rates(None, {sheet: new}, names, default_rate=0.0, default_repair_hours=1.0, sheet=sheet)
    partial_outages.check({**model, **sheets})
    return sheets


def planned(at: parts.Key, column: str, value: Any) -> Any:
    """A maintenance cell, checked."""
    if ms.blank(value):
        return None
    if column == "maintainable":
        return yes_no(value, f"{' '.join(at)}: {column}")
    if column == "maintenance_source":
        if str(value).strip().lower() not in SOURCES:
            raise ValueError(f"{' '.join(at)}: {column} must be one of {', '.join(SOURCES)}, got {value!r}.")
        return str(value).strip().lower()
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{' '.join(at)}: {column} = {value!r} is not a number.") from None
    if not (0 <= number < float("inf")) or (column == "maintenance_pu" and number > 1):
        raise ValueError(f"{' '.join(at)}: {column} = {number:g} must be {'a share from 0 to 1' if column == 'maintenance_pu' else 'at least 0'}.")
    return int(number) if column == "maintenance_events" else number
