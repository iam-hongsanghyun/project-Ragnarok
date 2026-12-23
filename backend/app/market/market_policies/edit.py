"""A choice about a policy set as edits of ``RAGNAROK_SimPolicies``. Nothing is written here, and rows that are not named stay as they are."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..exchange import OUTSIDE, ExchangeError, Row, Tables, is_blank
from ..exchange import policy_instruments as listed
from ..exchange.market_names import NO, YES
from ..exchange.sheet_plan import SheetPlan, only
from .view import ACTORS, CONTRACTS, POLICIES, targets, text


def _refuse(why: str) -> ExchangeError:
    return ExchangeError(f"{POLICIES}: {why}")


def _plan(sheets: Tables) -> SheetPlan:
    return SheetPlan(POLICIES, sheets.get(POLICIES) or [])


def _year(where: str, value: Any) -> int | None:
    """A year, ``None`` where it is blank."""
    if is_blank(value) or not str(value).strip():
        return None
    try:
        out = float(value)
        if isinstance(value, bool) or not out.is_integer():
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise _refuse(f"{where}: {value!r} is not a year") from None
    return int(out)


def _of(sheets: Tables, given: dict[str, Any]) -> tuple[str, list[tuple[int, Row]]]:
    policy = "" if is_blank(given.get("policy")) else str(given["policy"])
    if not policy.strip():
        raise _refuse("policy: name the policy set")
    return policy, listed.rows_of_set(sheets, policy)


def _there(rows: list[tuple[int, Row]], parts: tuple[str, ...], whom: str | None, since: Any) -> list[tuple[int, Row]]:
    """Rows of these instruments for a target and a first year; ``None`` is any of them, a blank year those without one."""
    first = None if since is None else (_year("from_year", since),)
    return [(i, r) for i, r in rows if text(r.get("instrument")) in parts and (whom is None or str(r.get("applies_to")) == whom)
            and (first is None or _year(f"row {i}, from_year", r.get("from_year")) == first[0])]


def _parts(name: str) -> tuple[str, ...]:
    """The instruments a name stands for: those of a block, or the one it is."""
    return listed.blocks().get(name, (name,))


def _target(sheets: Tables, whom: str, parts: tuple[str, ...]) -> None:
    """Refuse a target that no project (and, for a price on emissions, no plant) has."""
    there = {t["name"]: t for t in targets(sheets)}
    plants = all(listed.entry(p).get("plants") for p in parts if p in listed.entries())
    if whom not in there or (there[whom]["plants"] and not plants):
        raise _refuse(f"applies_to: {whom!r} names nothing of the project; there are {', '.join(n for n, t in there.items() if plants or not t['plants'])}")


def _checked(plan: SheetPlan, policy: str) -> dict[str, Any]:
    """The plan, once it makes nothing the other parts refuse: years in order, and no two rows for one target in the same year.

    What was wrong before and is not made by this choice stays for the user to see: a choice that only changes a value is not stopped by it.
    """
    after = {i: r for i, r in enumerate(plan.rows, start=1)}
    touched: dict[int | str, Row | None] = {}
    for k, change in enumerate(plan.changes):
        key = change["row"] if change["row"] is not None else f"new {k}"
        if change["after"] is None:
            after.pop(key)
        else:
            after[key] = change["after"]
            touched[key] = change["before"]

    def years(key: Any, r: Row) -> tuple[float, float]:
        first, last = (_year(f"row {key}, {c}", r.get(c)) for c in ("from_year", "to_year"))
        return -float("inf") if first is None else first, float("inf") if last is None else last

    for key, before in touched.items():
        r = after[key]
        moved = before is None or any(text(before.get(c)) != text(r.get(c)) for c in ("applies_to", "from_year", "to_year"))
        if not moved and (not _on(r, key) or _on(before or {}, key)):
            continue
        first, last = years(key, r)
        if first > last:
            raise _refuse(f"{r['instrument']} for {r['applies_to']}: from_year {first:g} is after to_year {last:g}")
        for other, o in after.items():
            if other == key or str(o.get("policy")) != str(r["policy"]) or any(text(o.get(c)) != text(r.get(c)) for c in ("instrument", "applies_to")):
                continue
            begins, ends = years(other, o)
            if (moved and begins == first) or (begins <= last and first <= ends and _on(r, key) and _on(o, other)):
                raise _refuse(f"{r['instrument']} for {r['applies_to']} would have two rows in the same year (the other is row {other}). State other years, or switch one off")
    return plan.said() | {"policy": policy}


def _on(row: Row, number: Any) -> bool:
    try:
        return listed.is_on(row, number)
    except ExchangeError:
        return False  # a word that is neither: the row acts for nobody until it is put right


def _cell(sheets: Tables, name: str, value: Any, unit: str) -> Any:
    """The value as the sheet holds it, a name only where the project has it."""
    out = listed.cell(name, value, unit)
    kind = listed.entry(name)["kind"]
    if kind in ("contract", "actor"):
        sheet, more = (CONTRACTS, []) if kind == "contract" else (ACTORS, [OUTSIDE])
        there = [n for r in sheets.get(sheet) or [] if (n := text(r.get(kind)))] + more
        if out not in there:
            raise ValueError(f"{name}: {out!r} is not in {sheet}; there are {', '.join(there) or 'none'}")
    return out


def values(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """State instruments of a set for one target from a year on; the set begins with its first row.

    ``values`` = ``{instrument: value}``, ``None`` removes the row. ``units`` = ``{instrument: unit}``, needed for a new row where the instrument has more than
    one. ``applies_to`` (blank: all) and ``from_year`` (blank: no first year) name the rows. ``to_year``, ``source`` and ``terms`` go to every row that is stated; one
    that is not given stays, and a blank text clears it. What the rows have besides is kept.
    """
    only(given, "policy", "applies_to", "from_year", "to_year", "values", "units", "source", "terms")
    policy, rows = _of(sheets, given)
    whom, since = text(given.get("applies_to")) or "all", _year("from_year", given.get("from_year"))
    asked, units, plan = given.get("values") or {}, given.get("units") or {}, _plan(sheets)
    if not asked:
        raise _refuse("values: state at least one instrument")
    if odd := sorted(set(units) - set(asked)):
        raise _refuse(f"units: {', '.join(odd)} has no value")
    policy = policy if rows else policy.strip()
    if not rows:
        rows = listed.rows_of_set(sheets, policy)
    more: Row = {}
    if given.get("to_year") is not None:
        more["to_year"] = _year("to_year", given["to_year"])
    if given.get("source") is not None:
        more["source"] = text(given["source"]) or None
    terms = None if given.get("terms") is None else text(given["terms"])
    if terms not in (None, "", "real", "nominal"):
        raise _refuse(f"terms is {terms!r}; it can be real, nominal")
    if terms and not any(listed.entries().get(n, {}).get("rate") for n, v in asked.items() if v is not None):
        raise _refuse("terms: only a rate is real or nominal, and none is stated here")
    for name, value in asked.items():
        there = _there(rows, (name,), whom, "" if since is None else since)
        if value is None:
            if not there:
                raise _refuse(f"{policy} has no row of {name} for {whom}{f' from {since}' if since else ''} to remove")
            plan.remove(there[0][0])
            continue
        if name not in listed.entries():
            raise _refuse(f"no part reads the instrument {name!r}; there are {', '.join(listed.entries())}")
        known = listed.entry(name)
        old = there[0][1] if there else {}
        unit = text(units.get(name)) or text(old.get("unit")) or (known["units"][0] if len(known["units"]) == 1 else "")
        if not unit:
            raise _refuse(f"{name}: state its unit in units, one of {', '.join(known['units'])}")
        try:
            cells: Row = {"value": _cell(sheets, name, value, unit), "unit": listed.unit_of(unit), **more}
        except ValueError as exc:
            raise _refuse(str(exc)) from None
        if known.get("rate") and terms is not None:
            cells["terms"] = terms or None
        if not there:
            _target(sheets, whom, (name,))
            plan.add(policy=policy, instrument=name, applies_to=whom, from_year=since, **cells)
            continue
        if text(old.get("unit")) and listed.unit_of(old["unit"]) == cells["unit"]:
            del cells["unit"]  # the user's own spelling stays
            if _same(sheets, name, old, cells["value"]):
                del cells["value"]
        plan.change(there[0][0], **cells)
    return _checked(plan, policy)


def _same(sheets: Tables, name: str, row: Row, value: Any) -> bool:
    try:
        return _cell(sheets, name, row.get("value"), row["unit"]) == value
    except ValueError:
        return False


def _named(sheets: Tables, given: dict[str, Any]) -> tuple[str, tuple[str, ...], list[tuple[int, Row]]]:
    """The set, the instruments and the rows that ``policy``, ``instrument``, ``applies_to`` and ``from_year`` name."""
    policy, rows = _of(sheets, given)
    parts = _parts(text(given.get("instrument")))
    whom = text(given.get("applies_to")) or None
    there = _there(rows, parts, whom, given.get("from_year"))
    if not there:
        has = ", ".join(dict.fromkeys(f"{r.get('instrument')} for {r.get('applies_to')}" for _, r in rows))
        raise _refuse(f"{policy} has no row of {given.get('instrument')}{f' for {whom}' if whom else ''}" + (f"; it has {has}" if has else "; there is no such set"))
    return policy, parts, there


def switch(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """Switch rows on or off; one that is off keeps its numbers.

    ``instrument`` is an instrument or a block (``guarantee`` is all of its parts). Without ``applies_to`` or ``from_year`` it is every target or year; a blank
    text for ``from_year`` is the row without one.
    """
    only(given, "policy", "instrument", "applies_to", "from_year", "active")
    policy, _, there = _named(sheets, given)
    on = text(given.get("active")).lower()
    if on not in (*YES, *NO):
        raise _refuse(f"active: {given.get('active')!r} is not yes or no")
    plan = _plan(sheets)
    for i, row in there:
        try:
            changes = listed.is_on(row, i) != (on in YES)
        except ExchangeError:
            changes = True
        if changes:
            plan.change(i, active="yes" if on in YES else "no")
    return _checked(plan, policy)


def move(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """Give rows another target or other years: ``to`` has ``applies_to``, ``from_year`` and ``to_year``; what it has not stays, a blank year is cleared."""
    only(given, "policy", "instrument", "applies_to", "from_year", "to")
    policy, _, there = _named(sheets, given)
    to = given.get("to") or {}
    only(to, "applies_to", "from_year", "to_year")
    cells: Row = {k: _year(k, to[k]) for k in ("from_year", "to_year") if to.get(k) is not None}
    if whom := text(to.get("applies_to")):
        _target(sheets, whom, tuple(text(r["instrument"]) for _, r in there))
        cells["applies_to"] = whom
    if not cells:
        raise _refuse("to: state applies_to, from_year or to_year")
    plan = _plan(sheets)
    for i, _ in there:
        plan.change(i, **cells)
    return _checked(plan, policy)


def _new_name(sheets: Tables, given: dict[str, Any]) -> str:
    name = text(given.get("new_name"))
    if not name:
        raise _refuse("new_name: name the policy set")
    if listed.rows_of_set(sheets, name):
        raise _refuse(f"there is a policy set {name} already")
    return name


def _whole(sheets: Tables, given: dict[str, Any]) -> tuple[str, list[tuple[int, Row]]]:
    policy, rows = _of(sheets, given)
    if not rows:
        has = dict.fromkeys(str(r["policy"]) for r in sheets.get(POLICIES) or [] if not is_blank(r.get("policy")))
        raise _refuse(f"there is no policy set {policy}; there are {', '.join(has) or 'none'}")
    return policy, rows


def copy(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """All rows of a set again under ``new_name``, those that are off and those no part reads among them."""
    only(given, "policy", "new_name")
    _, rows = _whole(sheets, given)
    name, plan = _new_name(sheets, given), _plan(sheets)
    for _, r in rows:
        plan.add(**r | {"policy": name})
    return plan.said() | {"policy": name}


def rename(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """Another name for a set. ``renamed`` (``from``, ``to``) is for the run setting ``policy``, which follows where it names the set."""
    only(given, "policy", "new_name")
    policy, rows = _whole(sheets, given)
    name, plan = _new_name(sheets, given), _plan(sheets)
    for i, _ in rows:
        plan.change(i, policy=name)
    return plan.said() | {"policy": name, "renamed": {"from": policy, "to": name}}


def delete(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """Take all rows of a set away. A contract that only this set opened is then in force without a policy, which is noted."""
    only(given, "policy")
    policy, rows = _whole(sheets, given)
    plan = _plan(sheets)
    for i, _ in rows:
        plan.remove(i)
    gone = {i for i, _ in rows}
    left = {str(r.get("value")) for i, r in enumerate(plan.rows, start=1) if i not in gone and r.get("instrument") == "long_contract"}
    if freed := sorted({str(r.get("value")) for _, r in rows if r.get("instrument") == "long_contract"} - left):
        plan.notes.append(f"No other set names {', '.join(freed)}, so it is then in force without a policy. Remove it from {CONTRACTS} where that is not meant.")
    return plan.said() | {"policy": policy}


KIND: dict[str, Callable[[Tables, dict[str, Any]], dict[str, Any]]] = {"values": values, "switch": switch, "move": move, "copy": copy, "rename": rename, "delete": delete}
