"""The rules of the market: what can be chosen, what the project states and what is missing. Also the readers of a cell and of the actors
that the rules of companies (:mod:`..companies.rules_view`) use too."""

from __future__ import annotations

from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
is_blank = use("exchange.is_blank")
names = use("exchange.market_names")
reserve_items = None
with mh.part_may_be_absent():
    reserve_items = use("market_dispatch.reserve_items")

#: The sheet of the actors, which the market names an actor of and the rules of companies are stated for.
ACTORS = "RAGNAROK_SimActors"


def text(value: Any) -> str:
    """A cell as a word; nothing where it is blank."""
    return "" if is_blank(value) else str(value).strip()


def is_on(row: Row) -> bool:
    """Whether a row of ``RAGNAROK_SimRules`` is switched on: a blank is on."""
    return is_blank(row.get("active")) or str(row["active"]).strip().lower() in names.YES


def listed() -> dict[str, dict[str, Any]]:
    """The names a user can state: the list without what the reserves module of this version does not take and what no cell can hold."""
    items = reserve_items() if reserve_items is not None else set()
    return {n: e for n, e in names.entries().items()
            if e["kind"] != names.ROWS and (not n.startswith(names.RESERVE) or n[len(names.RESERVE):] in items)}


def types(sheets: Tables) -> dict[str, str]:
    """Actor -> type."""
    return {text(r.get("actor")): text(r.get("type")) for r in sheets.get(ACTORS, []) if text(r.get("actor"))}


def market(sheets: Tables) -> dict[str, Any]:
    """The names of ``RAGNAROK_SimMarket`` by group, the rows the project has, and the names without which no run starts and that have no row.

    ``rows``: ``row`` (from 1), ``name``, ``value``, ``unit``, ``from_date``, ``source``, ``of`` (the name of the list it belongs to; ``None`` = no
    part of the market reads it) and ``wrong`` (why the value does not fit).
    """
    known, rows = listed(), []
    for i, r in enumerate(sheets.get(names.SHEET, []), start=1):
        name, wrong = text(r.get("name")), None
        entry = names.find(name)
        of = entry["name"] if entry and entry["name"] in known else None
        if of:
            try:
                names.cell(name, "" if is_blank(r.get("value")) else r["value"])
            except ValueError as exc:
                wrong = str(exc)
        rows.append({"row": i, "name": name, **{k: r.get(k) for k in ("value", "unit", "from_date", "source")}, "of": of, "wrong": wrong})
    stated = {r["name"] for r in rows if not is_blank(r["value"])}
    return {"groups": names.groups(), "names": list(known.values()), "rows": rows, "missing": [n for n in names.needed() if n not in stated]}
