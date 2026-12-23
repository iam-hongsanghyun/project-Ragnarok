"""The policy sets of the project, their rows, and what holds for each candidate project and why."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..exchange import OUTSIDE, ExchangeError, Row, Tables, check, definitions, is_blank
from ..exchange import policy_instruments as listed
from ..project_finance.formulas import FORMULAS
from ..project_finance.inputs import (
    ACTORS,
    CONTRACTS,
    FINANCE,
    PLACES,
    POLICIES,
    PROJECTS,
    Case,
    Cells,
    actors_of,
    basis,
    finance_row,
    follows_risk,
    in_years,
    lacking_parts,
    row_for,
    rows_of,
    switched_on,
    value_of,
)

#: Plants that exist: a price on what they emit also reaches them, by their own name.
GENERATORS = "generators"
_TERMS = ("real", "nominal")


def text(value: Any) -> str:
    """A cell as a word; nothing where it is blank."""
    return "" if is_blank(value) else str(value).strip()


def filled(sheets: Tables) -> Tables:
    """The sheets with every column of the definition in every row, blank where the project has none, so that an unfinished row can be shown."""
    out = dict(sheets)
    for name in (POLICIES, PROJECTS, ACTORS, FINANCE, CONTRACTS):
        columns = {c["name"]: None for c in definitions()[name]["columns"]}
        out[name] = [columns | r for r in sheets.get(name) or []]
    return out


def targets(sheets: Tables) -> list[dict[str, Any]]:
    """What ``applies_to`` can name, from wide to narrow: ``name``, ``kind`` and ``plants`` (only what holds for plants that exist can use it)."""
    projects, actors = sheets.get(PROJECTS) or [], sheets.get(ACTORS) or []
    found: dict[str, dict[str, Any]] = {}

    def put(kind: str, rows: list[Row], column: str, plants: bool = False) -> None:
        for name in filter(None, (text(r.get(column)) for r in rows)):
            found.setdefault(name, {"name": name, "kind": kind, "plants": plants})

    found["all"] = {"name": "all", "kind": "all", "plants": False}
    put("carrier", projects, "carrier")
    put("type", actors, "type")
    put("actor", actors, "actor")
    put("project", projects, "project")
    put("carrier", sheets.get(GENERATORS) or [], "carrier", plants=True)
    put("plant", sheets.get(GENERATORS) or [], "name", plants=True)
    return list(found.values())


def sets(sheets: Tables) -> list[dict[str, Any]]:
    """Every policy set with its number of rows and how many of them are on."""
    out: dict[str, dict[str, Any]] = {}
    for i, r in enumerate(sheets.get(POLICIES) or [], start=1):
        if is_blank(r.get("policy")):
            continue
        one = out.setdefault(str(r["policy"]), {"policy": str(r["policy"]), "rows": 0, "on": 0})
        one["rows"] += 1
        one["on"] += _on(r, i) is True
    return list(out.values())


def _on(row: Row, number: int) -> bool | None:
    """Whether a row is on; ``None``: its word is neither yes nor no."""
    try:
        return listed.is_on(row, number)
    except ExchangeError:
        return None


def _said(ask: Callable[[], object]) -> str | None:
    """Why something is refused; ``None``: it is not."""
    try:
        ask()
    except ValueError as exc:
        return str(exc)
    return None


def _wrong(c: Cells, reach: dict[str, dict[str, Any]], contracts: set[str], lenders: set[str]) -> str | None:
    """Why a row cannot act as it stands."""
    if why := _said(lambda: listed.is_on(c.row, c.number)):
        return why
    name = text(c.row["instrument"])
    if name == listed.EQUITY_RETURN:
        return "equity_return is no policy: policies are compared at the same required return of equity"
    known = listed.entries().get(name)
    if known is None:
        return None
    if why := _said(lambda: listed.cell(name, c.row["value"], text(c.row["unit"]))):
        return why
    if known["kind"] == "contract" and text(c.row["value"]) not in contracts:
        return f"{c.row['value']} is not in {CONTRACTS}"
    if known["kind"] == "actor" and text(c.row["value"]) not in lenders:
        return f"{c.row['value']} is not in {ACTORS}"
    target = reach.get(str(c.row["applies_to"]))
    if target is None or (target["plants"] and not known.get("plants")):
        return f"applies_to {c.row['applies_to']!r} names nothing of the project"
    if c.has("terms") and text(c.row["terms"]) not in _TERMS:
        return f"terms is {c.row['terms']!r}; it can be {', '.join(_TERMS)}"
    return _said(lambda: _years(c))


def _years(c: Cells) -> None:
    first, last = (c.number_in(k) if c.has(k) else None for k in ("from_year", "to_year"))
    if first is not None and last is not None and first > last:
        raise ExchangeError(f"from_year {first:g} is after to_year {last:g}")


def _held(case: Case, rows: list[Cells]) -> dict[str, Any]:
    """The row that holds of each instrument, its place and the wider rows it goes before, what a block still needs, and what stops the project."""
    found: dict[str, Cells] = {}
    said, wrong = [], []
    for name in dict.fromkeys(str(c.row["instrument"]) for c in rows):
        try:
            c = row_for(case, rows, name)
        except ExchangeError as exc:
            wrong.append(str(exc))
            continue
        if c is None:
            continue
        found[name] = c
        fits = [(place, o) for place, names in zip(PLACES, case.places()) for o in rows
                if str(o.row["instrument"]) == name and in_years(o, case.year) and str(o.row["applies_to"]) in names]
        said.append({"instrument": name, "row": c.number, "place": next(p for p, o in fits if o is c), "applies_to": str(c.row["applies_to"]), "value": c.row["value"],
                     "unit": c.row["unit"], "over": list(dict.fromkeys(o.number for _, o in fits if o is not c)), "read": name in listed.entries(), "unused": False})
    loan_terms, missing = None, {}
    try:
        finance = finance_row(case)
        from_risk = follows_risk(finance)
        loan_terms = "from_risk" if from_risk else "stated"
        for h in said:
            h["unused"] = h["read"] and listed.use_of(h["instrument"], from_risk) == "unused"
        missing = lacking_parts(case, found)
        for h in said:
            a_number = h["read"] and listed.entry(h["instrument"])["kind"] in ("number", "whole")
            if a_number and not h["unused"] and (why := _said(lambda n=h["instrument"]: value_of(found, n, basis(finance)[0]))):
                wrong.append(why)
    except ExchangeError as exc:
        wrong.append(str(exc))
    return {"loan_terms": loan_terms, "held": said, "missing": missing, "wrong": wrong}


def holding(sheets: Tables, policy: str, year: int) -> list[dict[str, Any]]:
    """What holds for each candidate project in the year of the decision. Actors for whom the same holds share one entry (``actors``)."""
    rows = [c for c in switched_on(sheets, policy) if c.has("instrument") and c.has("applies_to")]
    out: list[dict[str, Any]] = []
    for project in rows_of(sheets, PROJECTS):
        if not project.has("project"):
            continue
        name = str(project.row["project"])
        try:
            may = actors_of(sheets, project)
        except ExchangeError as exc:
            out.append({"project": name, "actors": [], "loan_terms": None, "held": [], "missing": {}, "wrong": [str(exc)]})
            continue
        own: list[dict[str, Any]] = []
        for actor, kind in may:
            one = _held(Case(sheets, project, actor, kind, year, policy), rows)
            same = next((o for o in own if all(o[k] == one[k] for k in one)), None)
            if same:
                same["actors"].append(actor)
            else:
                own.append({"project": name, "actors": [actor], **one})
        out += own
    return out


def asks(sheets: Tables) -> list[dict[str, Any]]:
    """What a block needs, by how the loan terms of a project are found: ``loan_terms``, its ``projects``, and block -> ``needed``, ``optional``, ``unused``."""
    whose: dict[bool, list[str]] = {False: [], True: []}
    for p in rows_of(sheets, PROJECTS):
        try:
            whose[follows_risk(finance_row(Case(sheets, p, "", "", 0)))].append(str(p.row["project"]))
        except ExchangeError:
            continue  # it is said beside the project
    return [{"loan_terms": "from_risk" if risk else "stated", "projects": names,
             "blocks": {b: {use: [p for p in parts if listed.use_of(p, risk) == use] for use in ("needed", "optional", "unused")} for b, parts in listed.blocks().items()}}
            for risk, names in whose.items()]


def policies(sheets: Tables, policy: str = "", year: int | None = None) -> dict[str, Any]:
    """The instruments with what is known of them, the policy sets, and one set in full.

    Args:
        sheets: The sheets of the project; series are not read.
        policy: The set to show; blank = the first.
        year: Year of the decision. It can be blank where no row of the set has years.

    Returns:
        ``groups``, ``blocks``, ``instruments`` (the list), ``formulas`` (the names of its formulas that are in the registry), ``targets``, ``contracts`` and ``actors``
        (what can be chosen), ``sets``, ``asks``; and of the set: ``policy``, ``rows`` (with ``block``: ``None`` = no part reads the instrument, ``on`` and ``wrong``),
        ``projects`` (see :func:`holding`), ``unreached`` (projects no row that is on reaches), ``year`` and ``problems``.
    """
    sheets = filled(sheets)
    names = sets(sheets)
    policy = policy or (names[0]["policy"] if names else "")
    reach = {t["name"]: t for t in targets(sheets)}
    contracts = [{k: r[k] for k in ("contract", "kind", "seller", "buyer", "subject", "price", "price_unit", "status")} for r in sheets[CONTRACTS] if text(r["contract"])]
    actors = [text(r["actor"]) for r in sheets[ACTORS] if text(r["actor"])]
    offered, lenders = {text(c["contract"]) for c in contracts}, {*actors, OUTSIDE}
    rows = []
    for i, r in listed.rows_of_set(sheets, policy):
        known = listed.entries().get(text(r["instrument"]))
        rows.append({"row": i, **{k: v for k, v in r.items() if k not in ("policy", "active")}, "block": known["block"] if known else None, "on": _on(r, i),
                     "target": reach.get(str(r["applies_to"]), {}).get("kind"), "wrong": _wrong(Cells(POLICIES, i, r), reach, offered, lenders)})
    problems = [why for why in (_said(lambda: check(POLICIES, sheets[POLICIES])),) if why]
    dated = any(r["on"] and not (is_blank(r["from_year"]) and is_blank(r["to_year"])) for r in rows)
    projects: list[dict[str, Any]] = []
    if year is None and dated:
        problems.append("Some rows hold in certain years only: state the year of the decision to see what holds.")
    elif policy:
        try:
            projects = holding(sheets, policy, 0 if year is None else year)
        except ExchangeError as exc:
            problems.append(str(exc))
    reached = {p["project"] for p in projects if p["held"]}
    return {
        **listed.listed(), "formulas": sorted({f for e in listed.entries().values() for f in e["formulas"] if f in FORMULAS}),
        "targets": list(reach.values()), "contracts": contracts, "actors": [*actors, OUTSIDE], "sets": names, "asks": asks(sheets),
        "policy": policy, "year": year, "rows": rows, "projects": projects,
        "unreached": [n for n in dict.fromkeys(p["project"] for p in projects) if n not in reached], "problems": problems,
    }
