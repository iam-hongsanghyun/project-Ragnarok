"""How the policies of a set apply, which go together and their yearly limits: what is stated, and a choice as edits of the three sheets. Nothing is written here."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.app.exchange import ExchangeError, Row, Tables
from backend.app.exchange.sheet_plan import SheetPlan
from backend.app.hook_registry.table import use

from .. import policy_instruments as listed
from ..policy_bids import bid_for, unit_asked, with_bids
from ..policy_choice import problems
from ..policy_choice.outlay import COSTED
from ..policy_rules import (
    ALLOCATIONS,
    BASES,
    COUNTS,
    LIMITS,
    MANDATORY,
    MEASURES,
    MODES,
    NEEDS,
    PAIRS,
    PAYS,
    RULES,
    STATED,
    WHOLE,
    rules_of,
)

is_blank = use("exchange.is_blank")
name_of = use("exchange.name_of")
NO = use("exchange.NO")
YES = use("exchange.YES")
only = use("exchange.only")

#: The sheets that belong to a set besides its instruments.
SHEETS = (RULES, PAIRS, LIMITS)
_WORDS = {"applies": MODES, "allocation": ALLOCATIONS, "budget_counts": COUNTS, "carry_over": ("yes", "no"), "pays": PAYS, "cost_basis": BASES}
#: Numbers of a policy, and whether they may be below 0.
_NUMBERS = {"highest_bid": False, "fallback_worth": True}


def rules(sheets: Tables, policy: str, year: int | None) -> dict[str, Any]:
    """The rules of a set as stated.

    Returns:
        ``blocks`` in the order of the list, without those for lines, which only apply as they are stated (``block``, ``on``: some row of it is switched on, ``applies``, ``allocation``, ``budget_counts``, ``carry_over``, ``costed``: its cost is
        known, ``pays``, ``highest_bid``, ``can_bid``: a project can be paid its bid, ``bid_unit``: of the bids for it, ``limits`` with ``year``, ``cost``, ``mw``, ``mwh``, ``projects``, ``cost_basis``, ``fallback_worth``), ``max_policies``, ``forbidden`` (pairs), ``needs`` (pairs: the first is only had with the second), ``active`` (some policy that is on is not
        mandatory), the words each column can have, ``problems`` and ``notes``.
    """
    words = {"modes": list(MODES), "allocations": list(ALLOCATIONS), "counts": list(COUNTS), "payments": list(PAYS), "bases": list(BASES)}
    try:
        found = rules_of(sheets, policy)
    except ExchangeError as exc:
        return {"blocks": [], "max_policies": None, "forbidden": [], "needs": [], "active": False, **words, "problems": [str(exc)], "notes": []}
    on = {b for b, parts in listed.blocks().items() if any(_is_on(sheets, policy, p) for p in parts)}
    limits: dict[str, list[Row]] = {b: [] for b in found.rules}
    for (b, y), of in found.limits.items():
        limits[b].append({"year": y, **{m: of.get(m) for m in MEASURES}})
    try:
        wrong, notes = problems(sheets, policy, [] if year is None else [year])
    except ExchangeError as exc:
        wrong, notes = [str(exc)], []
    return {
        "blocks": [{"block": b, "on": b in on, "applies": r.applies, "allocation": r.allocation, "budget_counts": r.counts,
                    "carry_over": None if r.carries is None else "yes" if r.carries else "no", "costed": b in COSTED,
                    "pays": r.pays, "highest_bid": r.highest, "can_bid": bid_for(b) is not None, "bid_unit": _bid_unit(sheets, policy, b),  # of every bid for it, paid or not
                    "cost_basis": r.basis, "fallback_worth": r.fallback,
                    "limits": sorted(limits[b], key=lambda x: (x["year"] is not None, x["year"] or 0))} for b, r in found.rules.items() if not listed.pays_lines(b)],
        "max_policies": found.most, "forbidden": [sorted(p, key=list(found.rules).index) for p in found.forbidden], "needs": sorted(map(list, found.needs)),
        "active": any(b in on for b in found.order), **words, "problems": wrong, "notes": notes if year is not None else []}


def _is_on(sheets: Tables, policy: str, instrument: str) -> bool:
    try:
        return bool(listed.acting(sheets, policy, instrument))
    except ExchangeError:
        return False


def _bid_unit(sheets: Tables, policy: str, block: str) -> str | None:
    """The unit of the bids for a policy; ``None``: no row of it is on, or its rows cannot be read."""
    try:
        return unit_asked(sheets, policy, block)
    except ExchangeError:
        return None


def _refuse(sheet: str, why: str) -> ExchangeError:
    return ExchangeError(f"{sheet}: {why}")


def _set(sheets: Tables, given: dict[str, Any], sheet: str) -> str:
    policy = "" if is_blank(given.get("policy")) else str(given["policy"])
    if not listed.rows_of_set(sheets, policy):
        raise _refuse(sheet, f"there is no policy set {policy!r}; state its first instrument first")
    return policy


def _block(sheet: str, name: Any) -> str:
    """A policy by its name, or by one of its instruments."""
    said = name_of(name)
    block = listed.entries().get(said, {}).get("block", said)
    if block not in listed.blocks():
        raise _refuse(sheet, f"{said!r} is no policy; there are {', '.join(listed.blocks())}")
    return block


def _number(sheet: str, name: str, value: Any, whole: bool = False, below: bool = False) -> float | None:
    if is_blank(value) or not str(value).strip():
        return None
    try:
        out = float(value)
        if isinstance(value, bool) or not (float("-inf") if below else 0) <= out < float("inf") or out == float("-inf") or (whole and not out.is_integer()):
            raise ValueError
    except (TypeError, ValueError):
        raise _refuse(sheet, f"{name} is {value!r}; it must be a {'whole ' if whole else ''}number{'' if below else ' of at least 0'}, or blank for none") from None
    return int(out) if out.is_integer() else out


def _put(plan: SheetPlan, key: Row, cells: Row) -> None:
    """Set cells of the row with this key, or add the row."""
    at = next((i for i, r in enumerate(plan.rows, start=1) if all(name_of(r.get(k)) == name_of(v) for k, v in key.items())), None)
    if at is not None:
        plan.change(at, **cells)
    elif any(not is_blank(v) for v in cells.values()):
        plan.add(**key, **cells)


def _checked(sheets: Tables, plan: SheetPlan, policy: str) -> dict[str, Any]:
    """The plan, with what the rules then lack as notes."""
    gone = {i + 1 for i in plan.gone}
    changed = {c["row"]: c["after"] for c in plan.changes if c["row"] is not None and c["after"] is not None}
    rows = [changed.get(i, r) for i, r in enumerate(plan.rows, start=1) if i not in gone] + plan.new
    try:
        plan.notes += rules(sheets | {plan.sheet: rows}, policy, None)["problems"]
    except ValueError as exc:
        plan.notes.append(str(exc))
    return plan.said() | {"policy": policy}


def apply(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """How one policy applies (``block``), or with ``max_policies`` the most policies a project may have (blank = no limit).

    ``applies`` (mandatory, automatic, chosen), ``allocation`` (bids, priority, pro_rata), ``budget_counts`` (spending, commitment), ``carry_over`` (yes, no), and for
    bids ``pays`` (stated, own_bid, last_bid), ``highest_bid`` and ``fallback_worth`` (currency/MW a seller weighing a ppa expects from it), and ``cost_basis`` (gross, net). What is not given stays, and a blank text clears it.
    """
    only(given, "policy", "block", "applies", "allocation", "budget_counts", "carry_over", "pays", "highest_bid", "max_policies", *_NUMBERS, "cost_basis")
    policy, plan = _set(sheets, given, RULES), SheetPlan(RULES, sheets.get(RULES) or [])
    cells: Row = {}
    for column, words in _WORDS.items():
        if given.get(column) is None:
            continue
        word = "yes" if given[column] is True else "no" if given[column] is False else name_of(given[column]).lower()
        if column == "carry_over" and word in (*YES, *NO):
            word = "yes" if word in YES else "no"
        if word and word not in words:
            raise _refuse(RULES, f"{column} is {given[column]!r}; it can be {', '.join(words)}")
        cells[column] = word or None
    cells |= {c: _number(RULES, c, given[c], below=below) for c, below in _NUMBERS.items() if c in given}
    if cells.get("pays") not in (None, STATED) and bid_for(block := _block(RULES, given.get("block"))) is None:
        raise _refuse(RULES, f"pays is {cells['pays']}, and a bid has no meaning for {block}: it states a rate, a share or terms of a loan, not an amount of money. "
                             f"What can be paid by a bid: {', '.join(with_bids())}")
    if "max_policies" in given:
        _put(plan, {"policy": policy, "block": WHOLE}, {"max_policies": _number(RULES, "max_policies", given["max_policies"], whole=True)})
    if cells:
        _put(plan, {"policy": policy, "block": _block(RULES, given.get("block"))}, cells)
    elif "max_policies" not in given:
        raise _refuse(RULES, f"state {', '.join(_WORDS)}, {', '.join(_NUMBERS)} or max_policies")
    return _checked(sheets, plan, policy)


def order(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """The order in which automatic policies are taken where they clash: ``order`` names policies, the first first. The others follow in the order they have."""
    only(given, "policy", "order")
    policy, plan = _set(sheets, given, RULES), SheetPlan(RULES, sheets.get(RULES) or [])
    named = list(dict.fromkeys(_block(RULES, b) for b in given.get("order") or []))
    if not named:
        raise _refuse(RULES, "order: name the policies, the first first")
    for k, b in enumerate([*named, *(b for b in rules_of(sheets, policy).rules if b not in named)], start=1):
        _put(plan, {"policy": policy, "block": b}, {"order": k})
    return _checked(sheets, plan, policy)


def pair(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """Whether two policies (``first``, ``second``) go ``together`` (yes or no), or with ``needs`` whether the first is only had with the second (yes or no)."""
    only(given, "policy", "first", "second", "together", "needs")
    policy, plan = _set(sheets, given, PAIRS), SheetPlan(PAIRS, sheets.get(PAIRS) or [])
    a, b = _block(PAIRS, given.get("first")), _block(PAIRS, given.get("second"))
    if needs := not is_blank(given.get("needs")):
        given = given | {"together": given["needs"]}
    word = name_of(given.get("together")).lower()
    if a == b:
        raise _refuse(PAIRS, f"first and second are both {a}")
    if word not in (*YES, *NO):
        raise _refuse(PAIRS, f"{'needs' if needs else 'together'} is {given.get('together')!r}, not yes or no")
    there = [i for i, r in enumerate(plan.rows, start=1) if name_of(r.get("policy")) == policy and (name_of(r.get("relation")) == NEEDS) == needs
             and ((name_of(r.get("first")), name_of(r.get("second"))) == (a, b) if needs else {name_of(r.get("first")), name_of(r.get("second"))} == {a, b})]
    if (word in YES) != needs:
        for i in there:
            plan.remove(i)
    elif not there:
        plan.add(policy=policy, first=a, second=b, **({"relation": NEEDS} if needs else {}))
    said = _checked(sheets, plan, policy)
    if mandatory := [x for x in (a, b) if rules_of(sheets, policy).applies(x) == MANDATORY]:
        said["notes"].append(f"{', '.join(mandatory)} is mandatory, so the pair has no effect until it is automatic or chosen")
    return said


def limit(sheets: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """The limit of one policy (``block``) in a ``year`` (blank = every year without a row of its own) on ``cost``, ``mw``, ``mwh`` and ``projects``.

    What is not given stays, and a blank text clears it: a year with a row and nothing in it has no limit. ``remove`` takes the row away.
    """
    only(given, "policy", "block", "year", "remove", *MEASURES)
    policy, block, plan = _set(sheets, given, LIMITS), _block(LIMITS, given.get("block")), SheetPlan(LIMITS, sheets.get(LIMITS) or [])
    key = {"policy": policy, "block": block, "year": _number(LIMITS, "year", given.get("year"), whole=True)}
    there = [i for i, r in enumerate(plan.rows, start=1) if all(name_of(r.get(k)) == name_of(v) for k, v in key.items())]
    if given.get("remove"):
        if not there:
            raise _refuse(LIMITS, f"{policy} has no limit of {block} for {given.get('year') or 'every year'} to remove")
        for i in there:
            plan.remove(i)
        return _checked(sheets, plan, policy)
    cells = {m: _number(LIMITS, m, given[m]) for m in MEASURES if m in given}
    if not cells:
        raise _refuse(LIMITS, f"state {', '.join(MEASURES)}")
    if there:
        plan.change(there[0], **cells)
    else:
        plan.add(**key, **cells)
    return _checked(sheets, plan, policy)


def with_set(sheets: Tables, policy: str, work: Callable[[SheetPlan, int, Row], None]) -> list[dict[str, Any]]:
    """The plans of the other sheets of a set when all of it is copied, renamed or deleted: ``work`` for each of its rows."""
    out = []
    for sheet in SHEETS:
        plan = SheetPlan(sheet, sheets.get(sheet) or [])
        for i, r in enumerate(plan.rows, start=1):
            if str(r.get("policy")) == policy:
                work(plan, i, r)
        if plan.changes:
            out.append(plan.said())
    return out


KIND: dict[str, Callable[[Tables, dict[str, Any]], dict[str, Any]]] = {"rules": apply, "order": order, "pair": pair, "limit": limit}

__all__ = ["KIND", "SHEETS", "rules", "with_set"]
