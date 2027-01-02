"""The register of the modules (``backend/data/config/modules.json``), and the address of each value a module takes in.

The file is made by ``scripts/hook_tree/modules.py`` from what every module states itself; how and why: ``docs/module-register.md``. It stands beside
``backend.paths`` because the app and :mod:`backend.mcp` read it, and the MCP server never imports ``backend.app``. Standard library only.

An address names one input of a model, so that a case can hold another value for it::

    generators / Gas 1 / marginal_cost                 a cell: sheet / name of the row / column
    RAGNAROK_BuyTariffs / T | energy / price           the same where two columns name a row (``key`` of the sheet, in its order)
    loads-p_set / Load A                               a series: sheet / name
    RAGNAROK_Rolling                                   a whole sheet: one that has no naming column
    carbonPrice                                        a run setting
    generators / Gas 1 / marginal_cost @ dear gas      any of them, in the case "dear gas"

The case belongs to the address alone: no name in the model ever gets a suffix.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

from backend.experimental import experimental_study_ids
from backend.paths import BACKEND_DIR, REPO_ROOT

PATH = BACKEND_DIR / "data" / "config" / "modules.json"


class AddressError(ValueError):
    """An address that names no input; the message says what is wrong."""


@lru_cache(maxsize=1)
def _read(_written: int) -> dict[str, Any]:
    return json.loads(PATH.read_text(encoding="utf-8"))


def load() -> dict[str, Any]:
    """The whole file, the functions whose folder is gone left out."""
    register = _read(PATH.stat().st_mtime_ns)
    here = [fn for fn in register["functions"] if fn["backend"] is None or (REPO_ROOT / fn["backend"]).is_dir()]
    studies = {name: study for name, study in register["studies"].items() if (REPO_ROOT / study["backend"]).is_dir()}
    if len(here) == len(register["functions"]) and len(studies) == len(register["studies"]):
        return register
    return {**_only(register, here), "studies": studies}


def _only(register: Mapping[str, Any], functions: list[dict[str, Any]]) -> dict[str, Any]:
    """The register with these functions, and with the sheets that one of them has."""
    taken = [item["inputs"] for fn in functions for item in fn["items"] if item["inputs"]]
    used = {name for inputs in taken for where in ("sheets", "columns", "series", "rows") for name in inputs.get(where, ())}
    held = settings({"functions": functions}) | (frozenset(register["scenarioBlocks"]) - settings(register))
    return {**register, "functions": functions, "sheets": {name: sheet for name, sheet in register["sheets"].items() if name in used},
            "scenarioBlocks": [name for name in register["scenarioBlocks"] if name in held]}


def gone() -> frozenset[str]:
    """The sheets and the settings of functions whose folder is not there, so a list written elsewhere can leave them out."""
    whole, here = _read(PATH.stat().st_mtime_ns), load()
    return frozenset((whole["sheets"].keys() | settings(whole)) - (here["sheets"].keys() | settings(here)))


def shown(experimental: bool) -> dict[str, Any]:
    """The register as a project sees it.

    Args:
        experimental: Whether the switch of the project is on. Off: without the experimental pages, and without a function or a sheet that has only such.
    """
    register = load()
    if experimental:
        return register
    functions = []
    for fn in register["functions"]:
        if fn["experimental"]:
            continue
        rest = {k: v for k, v in fn.items() if k != "hintWithoutExperimental"}
        functions.append({**rest, "hint": fn.get("hintWithoutExperimental", fn["hint"]), "items": [i for i in fn["items"] if not i["experimental"]]})
    marked = experimental_study_ids()
    return {**_only(register, functions), "studies": {name: study for name, study in register["studies"].items() if name not in marked}}


def function_of(register: Mapping[str, Any], function_id: str) -> dict[str, Any]:
    """One function with the sheets that it names: ``{function, sheets}``.

    Raises:
        KeyError: no function has this id; the message lists the ids.
    """
    found = next((fn for fn in register["functions"] if fn["id"] == function_id), None)
    if found is None:
        raise KeyError(f"no function {function_id!r}; there are: {', '.join(fn['id'] for fn in register['functions'])}")
    return {"function": found, "sheets": _only(register, [found])["sheets"]}


def settings(register: Mapping[str, Any]) -> frozenset[str]:
    """Every run setting of the register."""
    return frozenset(s for fn in register["functions"] for item in fn["items"] if item["inputs"] for s in item["inputs"].get("settings", ()))


# ── addresses ────────────────────────────────────────────────────────────────

_ESCAPED = re.compile(r"\\(.)", re.S)


def _out(name: str) -> str:
    """A name inside an address: the signs of the address, and a space at either end, get a backslash before them."""
    last = len(name) - 1
    return "".join(f"\\{c}" if c in "\\/|@" or (i in (0, last) and c.isspace()) else c for i, c in enumerate(name))


def _in(text: str) -> str:
    """The name that :func:`_out` wrote."""
    text = text.lstrip()
    end = len(text.rstrip())
    if end < len(text) and (len(text[:end]) - len(text[:end].rstrip("\\"))) % 2:  # the last space belongs to the name
        end += 1
    return _ESCAPED.sub(r"\1", text[:end])


def _split(text: str, sign: str) -> list[str]:
    """``text`` cut at every ``sign`` that has no backslash before it."""
    out, start, at = [], 0, 0
    while at < len(text):
        if text[at] == "\\":
            at += 1
        elif text[at] == sign:
            out.append(text[start:at])
            start = at + 1
        at += 1
    return [*out, text[start:]]


def cell_text(value: Any) -> str:
    """The value of a naming column as it stands in an address: blank is empty, and 2030.0 is ``2030``."""
    if value is None or value != value:
        return ""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


@dataclass(frozen=True)
class Address:
    """Where one input of a model stands. ``row`` and ``column`` are empty for a setting and a whole sheet; a series has a ``row`` of one name."""

    sheet: str
    row: tuple[str, ...] = ()
    column: str = ""
    case: str = ""

    def __str__(self) -> str:
        parts = [_out(self.sheet)]
        if self.row:
            parts.append(" | ".join(_out(name) for name in self.row))
        if self.column:
            parts.append(_out(self.column))
        return " / ".join(parts) + (f" @ {_out(self.case)}" if self.case else "")

    def in_case(self, case: str) -> Address:
        """The same input in a case; ``""`` is the project itself."""
        return replace(self, case=case)


def parse(text: str) -> Address:
    """The address that ``text`` states.

    Raises:
        AddressError: it is written in none of the forms.
    """
    where, *cases = _split(text, "@")
    if len(cases) > 1:
        raise AddressError(f"{text!r} has two cases; put a backslash before an @ that belongs to a name")
    parts = _split(where, "/")
    if len(parts) > 3 or not _in(parts[0]) or (cases and not _in(cases[0])) or (len(parts) == 3 and not _in(parts[2])):
        raise AddressError(f"{text!r} is no address; the forms are: sheet / row / column, sheet / name of a series, and the name of a setting or a sheet, each with @ case")
    row = tuple(_in(name) for name in _split(parts[1], "|")) if len(parts) > 1 else ()
    return Address(_in(parts[0]), row, _in(parts[2]) if len(parts) == 3 else "", _in(cases[0]) if cases else "")


def address_of(sheet: str, row: Mapping[str, Any], column: str, *, case: str = "") -> Address:
    """The address of a cell of a model: ``row`` is the whole row, of which the naming columns of the sheet are taken."""
    return Address(sheet, tuple(cell_text(row.get(name)) for name in _sheet(load(), sheet)["key"]), column, case)


@lru_cache(maxsize=1)
def _keys(written: int) -> dict[str, tuple[str, ...]]:
    return {name: tuple(sheet["key"]) for name, sheet in _read(written)["sheets"].items() if not sheet.get("series")}


def key_of(sheet: str) -> tuple[str, ...] | None:
    """The columns that name a row of a sheet; empty for one that is addressed whole, ``None`` for a series and for a sheet that is not in the register."""
    return _keys(PATH.stat().st_mtime_ns).get(sheet)


def row_at(address: Address, rows: Iterable[Mapping[str, Any]]) -> int | None:
    """The position of the row that an address names, in the rows of its sheet; ``None`` when it is not there.

    Raises:
        AddressError: several rows have this name, so the address does not say which one.
    """
    key = _sheet(load(), address.sheet)["key"]
    found = [i for i, row in enumerate(rows) if tuple(cell_text(row.get(name)) for name in key) == address.row]
    if len(found) > 1:
        raise AddressError(f"{address}: {len(found)} rows of {address.sheet} have the same {', '.join(key)}")
    return found[0] if found else None


def _sheet(register: Mapping[str, Any], name: str) -> dict[str, Any]:
    try:
        return register["sheets"][name]
    except KeyError:
        raise AddressError(f"{name!r} is no sheet of the register") from None


def kind_of(address: Address, register: Mapping[str, Any] | None = None) -> str:
    """What an address names, after it is checked against the register: ``cell``, ``series``, ``sheet`` or ``setting``.

    Raises:
        AddressError: there is no such sheet or setting, or it is addressed in another way; the message says how.
    """
    register = load() if register is None else register
    if not address.row and not address.column and address.sheet in settings(register):
        return "setting"
    sheet = _sheet(register, address.sheet)
    key = sheet["key"]
    if sheet.get("series"):
        if len(address.row) == 1 and not address.column:
            return "series"
        raise AddressError(f"{address}: {address.sheet} is a series; its address is {address.sheet} / <name>")
    if not key:
        if not address.row and not address.column:
            return "sheet"
        raise AddressError(f"{address}: the rows of {address.sheet} have no name, so it is addressed whole")
    if len(address.row) != len(key) or not address.column:
        raise AddressError(f"{address}: the address of a cell of {address.sheet} is {address.sheet} / {' | '.join(f'<{k}>' for k in key)} / <column>")
    return "cell"
