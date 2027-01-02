"""The inputs of a case by their addresses (:mod:`backend.module_register`): ``sheet / row / column``, ``sheet / series``, a whole sheet, or a setting, each with ``@ case``.

A case stores what it changes by row, for a row is there or not there as one; each value in it has one address, whichever page or agent wrote it.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from backend import module_register
from backend.module_register import Address, AddressError

from .schema import FlowValidationError


def read(text: str) -> Address:
    """The address that ``text`` states, checked against the register.

    Raises:
        FlowValidationError: it is written in none of the forms, or the register has no such input.
    """
    try:
        found = module_register.parse(text)
        sheet = module_register.load()["sheets"].get(found.sheet)
        if not (sheet and found.row and not found.column and not sheet.get("series")):  # a whole row, which has no value of its own, but can be taken back
            module_register.kind_of(found)
    except AddressError as exc:
        raise FlowValidationError(str(exc)) from exc
    return found


def _is_setting(address: Address) -> bool:
    return address.sheet in module_register.settings(module_register.load()) and not address.row


def _row(address: Address) -> dict[str, str]:
    key = module_register.key_of(address.sheet) or ("name",)
    if len(key) != len(address.row):
        raise FlowValidationError(f"{address}: a row of {address.sheet} is named by {' | '.join(key)}.")
    return dict(zip(key, address.row, strict=True))


def _is_series(address: Address) -> bool:
    return bool(module_register.load()["sheets"][address.sheet].get("series"))


def ref_of(text: str) -> dict[str, Any]:
    """What ``takeBack`` of a case takes, for an address."""
    at = read(text)
    if _is_setting(at):
        return {"setting": at.sheet}
    if not at.row:
        return {"sheet": at.sheet}
    if _is_series(at):
        return {"sheet": at.sheet, "series": at.row[0]}
    return {"sheet": at.sheet, "row": _row(at), **({"column": at.column} if at.column else {})}


def edits_of(values: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any], list[str], str]:
    """``(changes, settings, reset, case)`` for ``{address: value}``. ``None`` is blank; ``case``: the one that the addresses name, empty when none does.

    Raises:
        FlowValidationError: an address that names no value, or addresses of several cases.
    """
    changes: list[dict[str, Any]] = []
    settings: dict[str, Any] = {}
    reset: list[str] = []
    cases: set[str] = set()
    rows: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for text, value in values.items():
        at = read(text)
        cases |= {at.case} - {""}
        if _is_setting(at):
            if value is None:
                reset.append(at.sheet)
            else:
                settings[at.sheet] = value
        elif not at.row:
            changes.append({"sheet": at.sheet, "rows": value})
        elif _is_series(at):
            changes.append({"sheet": at.sheet, "series": at.row[0], **({"remove": True} if value is None else {"values": value})})
        elif not at.column:
            raise FlowValidationError(f"{at}: this names a row. Name a column too, or state the row in changes.")
        else:
            if (at.sheet, at.row) not in rows:
                rows[at.sheet, at.row] = {"sheet": at.sheet, "row": _row(at), "values": {}}
                changes.append(rows[at.sheet, at.row])
            rows[at.sheet, at.row]["values"][at.column] = value
    if len(cases) > 1:
        raise FlowValidationError(f"These addresses are of {len(cases)} cases ({', '.join(sorted(cases))}). Change one case at a time.")
    return changes, settings, reset, next(iter(cases), "")


def of_case(case: dict[str, Any]) -> Iterator[Address]:
    """The address of everything that a case states. A row that it removes, and a sheet that it holds whole, have one for the row or the sheet."""
    for change in case["changes"]:
        row = tuple(module_register.cell_text(v) for v in (change.get("key") or {}).values())
        if "series" in change:
            yield Address(change["sheet"], (change["series"],))
        elif "key" not in change or change["op"] == "remove":
            yield Address(change["sheet"], row)
        else:
            yield from (Address(change["sheet"], row, column) for column in change["values"] if column not in change["key"])
    for name in case["settings"]:
        yield Address(name)


def over(above: Address, below: Address) -> bool:
    """Whether both name the same value, or one of them has the other in it."""
    return above.sheet == below.sheet and (not above.row or not below.row or (above.row == below.row and (not above.column or not below.column or above.column == below.column)))
