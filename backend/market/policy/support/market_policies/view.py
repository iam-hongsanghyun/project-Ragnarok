"""The policy sets of the project, their rows, and what holds for each candidate project and why."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use as from_table
from backend.market.market.companies.project_finance.inputs import Case

from .. import policy_instruments as listed
from ..policy_reach import (
    Fit,
    Reach,
    Subject,
    acts_on,
    faults,
    holds_in,
    leaves_out,
    not_on_plants,
    standing,
    ties,
    year_for,
)
from .rules import rules

OUTSIDE = from_table("exchange.OUTSIDE")
ExchangeError = from_table("exchange.ExchangeError")
check = from_table("exchange.check")
definitions = from_table("exchange.definitions")
is_blank = from_table("exchange.is_blank")
name_of = from_table("exchange.name_of")
names_in = from_table("exchange.names_in")
rows_of = from_table("exchange.rows_of")
OFFERS = from_table("market_contracts.OFFERS")
FORMULAS = from_table("finance.FORMULAS")
line_subjects = from_table("project_finance.line_subjects")
ACTORS = from_table("project_finance.ACTORS")
CONTRACTS = from_table("project_finance.CONTRACTS")
FINANCE = from_table("project_finance.FINANCE")
POLICIES = from_table("project_finance.POLICIES")
PROJECTS = from_table("project_finance.PROJECTS")
actors_of = from_table("project_finance.actors_of")
basis = from_table("project_finance.basis")
finance_row = from_table("project_finance.finance_row")
follows_risk = from_table("project_finance.follows_risk")
lacking_parts = from_table("project_finance.lacking_parts")
own_equity_return = from_table("project_finance.own_equity_return")
return_from_risk = from_table("project_finance.return_from_risk")
return_twice = from_table("project_finance.return_twice")
row_for = from_table("project_finance.row_for")
switched_on = from_table("project_finance.switched_on")
value_of = from_table("project_finance.value_of")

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
    """What ``applies_to`` can name, from wide to narrow: ``name``, ``kind`` and ``plants`` (the component sheet of what only plants that stand have; blank = projects too)."""
    projects, actors = sheets.get(PROJECTS) or [], sheets.get(ACTORS) or []
    found: dict[str, dict[str, Any]] = {}

    def put(kind: str, names: Iterable[Any], plants: str = "") -> None:
        for name in filter(None, map(name_of, names)):
            found.setdefault(name, {"name": name, "kind": kind, "plants": plants})

    there = standing(sheets)
    put("all", ["all"])
    put("carrier", (r.get("carrier") for r in projects))
    for s, sheet, _ in there:
        put("carrier", [s.carrier], sheet)
    put("type", (r.get("type") for r in actors))
    put("actor", (r.get("actor") for r in actors))
    put("project", (r.get("project") for r in projects))
    put("line", (s.name for s in line_subjects(sheets)), "lines")
    for s, sheet, _ in there:
        put("plant", [s.name], sheet)
    return list(found.values())


def suits(target: dict[str, Any], instrument: str) -> bool:
    """Whether an instrument can act on a target."""
    if listed.for_lines(instrument):
        return target["kind"] in ("line", "actor", "type", "all")
    return not target["plants"] or acts_on(instrument, target["plants"])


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


def _wrong(c: Cells, reach: dict[str, dict[str, Any]], contracts: set[str], lenders: set[str], offers: list[str]) -> str | None:
    """Why a row cannot act as it stands."""
    if why := _said(lambda: listed.is_on(c.row, c.number)):
        return why
    name = text(c.row["instrument"])
    known = listed.entries().get(name)
    if known is None:
        return None
    if why := _said(lambda: listed.cell(name, c.row["value"], text(c.row["unit"]))):
        return why
    if known["kind"] == "contract" and text(c.row["value"]) not in contracts:
        return f"{c.row['value']} is not in {CONTRACTS}"
    if known["kind"] == "offer" and (lost := [n for n in names_in(c.row["value"]) if n not in offers]):
        return f"{', '.join(lost)} is not in {OFFERS}"
    if known["kind"] == "actor" and text(c.row["value"]) not in lenders:
        return f"{c.row['value']} is not in {ACTORS}"
    target = reach.get(name_of(c.row["applies_to"]))
    if target is None:
        return f"applies_to {c.row['applies_to']!r} names nothing of the project"
    if not suits(target, name) and listed.for_lines(name):
        return f"{name} is for lines of the grid: applies_to names a line of RAGNAROK_SimLines, its owner, a type or all"
    if not suits(target, name):
        return not_on_plants(name, target["name"])
    if c.has("terms") and text(c.row["terms"]) not in _TERMS:
        return f"terms is {c.row['terms']!r}; it can be {', '.join(_TERMS)}"
    return _said(lambda: _years(c))


def _years(c: Cells) -> None:
    first, last = (c.number_in(k) if c.has(k) else None for k in ("from_year", "to_year"))
    if first is not None and last is not None and first > last:
        raise ExchangeError(f"from_year {first:g} is after to_year {last:g}")


def _said_of(fits: list[Fit]) -> dict[str, Any]:
    """The row that holds, why, and the wider ones it goes before."""
    f = fits[0]
    name = text(f.row["instrument"])
    return {"instrument": name, "row": f.number, "place": f.place, "applies_to": name_of(f.row["applies_to"]), "region": name_of(f.row["region"]) if f.order[1] == 0 else None,
            "value": f.row["value"], "unit": f.row["unit"], "over": [o.number for o in fits[1:]], "read": name in listed.entries(), "unused": False}


def _held(case: Case, rows: list[Cells], reach: Reach) -> dict[str, Any]:
    """The row that holds of each instrument, its place and the wider rows it goes before, what a block still needs, and what stops the project.

    The required return of equity also has ``without``: the one of the project itself, which holds without the policy, or ``from risk``.
    """
    found: dict[str, Cells] = {}
    said, wrong = [], []
    for name in dict.fromkeys(str(c.row["instrument"]) for c in rows):
        try:
            c = row_for(case, rows, name, reach)
        except ExchangeError as exc:
            wrong.append(str(exc))
            continue
        if c is None:
            continue
        found[name] = c
        said.append(_said_of(reach.fits([(o.number, o.row) for o in rows if str(o.row["instrument"]) == name], case.subject(), case.year)))
    loan_terms, missing = None, {}
    try:
        finance = finance_row(case)
        from_risk = follows_risk(finance)
        loan_terms = "from_risk" if from_risk else "stated"
        for h in said:
            if h["instrument"] == listed.EQUITY_RETURN:
                h["without"] = "from risk" if (own := own_equity_return(finance)) is None else own
            h["unused"] = h["read"] and listed.use_of(h["instrument"], from_risk) == "unused"
            if h["instrument"] == "risk_free_rate" and not return_from_risk(finance, found):
                h |= {"unused": True, "why_unused": "the required return of equity is stated"}
        wrong += [why] if (why := return_twice(found)) else []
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
    reach = Reach(sheets)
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
            one = _held(Case(sheets, project, actor, kind, year, policy), rows, reach)
            same = next((o for o in own if all(o[k] == one[k] for k in one)), None)
            if same:
                same["actors"].append(actor)
            else:
                own.append({"project": name, "actors": [actor], **one})
        out += own
    return out


def on_plants(sheets: Tables, policy: str, year: int) -> list[dict[str, Any]]:
    """What holds for each plant that stands, of the instruments that act on one, in the year of operation. Plants no row reaches are left out."""
    rows, reach, out = listed.acting(sheets, policy), Reach(sheets), []
    names = [n for n in dict.fromkeys(text(r["instrument"]) for _, r in rows) if listed.entries().get(n, {}).get("plants")]
    for s, sheet, decided in standing(sheets) if names else ():
        held = []
        for name in names:
            if acts_on(name, sheet) and (fits := reach.fits([(i, r) for i, r in rows if text(r["instrument"]) == name], s, year_for(name, decided, year))):
                held.append(_said_of(fits))
        if held:
            out.append({"plant": s.name, "actor": s.actor, "held": held})
    return out


def reached(sheets: Tables, row: Row, instruments: Iterable[str], number: int = 0) -> list[dict[str, Any]]:
    """Whom a row is for by its target and region: ``name``, ``kind`` (project, plant or line) and ``out`` (the row leaves it out). Its years do not count here."""
    reach, out = Reach(sheets), dict[tuple[str, str], bool]()
    subjects: list[tuple[str, Subject]] = []
    instruments = tuple(instruments)
    grid = any(map(listed.for_lines, instruments))
    if grid:
        subjects += [("line", s) for s in line_subjects(sheets)]
    for p in () if grid else rows_of(sheets, PROJECTS):
        try:
            may = actors_of(sheets, p) if p.has("project") else []
        except ExchangeError:
            continue  # it is said beside the project
        subjects += [("project", Case(sheets, p, actor, kind, 0).subject()) for actor, kind in may]
    subjects += [("plant", s) for s, sheet, _ in standing(sheets) if any(acts_on(i, sheet) for i in instruments)]
    for kind, s in subjects:
        if reach.order(number, row, s) is not None:
            out[kind, str(s)] = leaves_out(row, s)
    return [{"name": n, "kind": k, "out": left} for (k, n), left in out.items()]


def _beaten(rows: list[dict[str, Any]], projects: list[dict[str, Any]], plants: list[dict[str, Any]]) -> None:
    """Beside each thing a row reaches: ``by``, the narrower row that holds there instead."""
    wins: dict[tuple[str, str, str], set[int]] = {}
    for kind, one in [*(("project", p) for p in projects), *(("plant", p) for p in plants)]:
        for h in one["held"]:
            wins.setdefault((kind, one[kind], h["instrument"]), set()).add(h["row"])
    for r in rows:
        for t in r["reaches"]:
            there = wins.get((t["kind"], t["name"], text(r["instrument"])), set())
            t["by"] = min(there) if r["on"] and r["in_year"] and not t["out"] and there and r["row"] not in there else None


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


def policies(sheets: Tables, policy: str = "", year: int | None = None, look: Row | None = None) -> dict[str, Any]:
    """The instruments with what is known of them, the policy sets, and one set in full.

    Args:
        sheets: The sheets of the project; series are not read.
        policy: The set to show; blank = the first.
        year: Year of the decision, and of operation for plants that stand. It can be blank where no row of the set has years.
        look: A target not stated yet (``instrument`` or block, ``applies_to``, ``region``), to see whom it would reach.

    Returns:
        ``groups``, ``blocks``, ``instruments`` (the list), ``formulas`` (the names of its formulas that are in the registry), ``targets``, ``contracts``, ``offers`` and ``actors``
        (what can be chosen), ``sets``, ``asks``; and of the set: ``policy``, ``rows`` (with ``block``: ``None`` = no part reads the instrument, ``on``, ``wrong``
        and ``reaches``, see :func:`reached`), ``plants`` (see :func:`on_plants`), ``regions`` (``name``, ``buses``) with ``region_columns`` and ``region_hint`` (what to fill in), ``look``,
        ``rules`` (see :func:`.rules.rules`), ``projects`` (see :func:`holding`: the rows that are for it, also of a policy its company would have to choose), ``unreached`` (projects no row that is on reaches), ``year`` and ``problems``.
    """
    sheets = filled(sheets)
    names = sets(sheets)
    policy = policy or (names[0]["policy"] if names else "")
    reach = {t["name"]: t for t in targets(sheets)}
    contracts = [{k: r[k] for k in ("contract", "kind", "seller", "buyer", "subject", "price", "price_unit", "status")} for r in sheets[CONTRACTS] if text(r["contract"])]
    offers = [n for r in sheets.get(OFFERS) or [] if (n := text(r.get("offer")))]
    actors = [text(r["actor"]) for r in sheets[ACTORS] if text(r["actor"])]
    offered, lenders = {text(c["contract"]) for c in contracts}, {*actors, OUTSIDE}
    rows, trouble = [], faults(sheets, listed.rows_of_set(sheets, policy))
    for i, r in listed.rows_of_set(sheets, policy):
        known = listed.entries().get(text(r["instrument"]))
        rows.append({"row": i, **{k: v for k, v in r.items() if k not in ("policy", "active")}, "block": known["block"] if known else None, "on": _on(r, i),
                     "region": ", ".join(names_in(r["region"])) or None, "leave_out": list(names_in(r["leave_out"])),
                     "target": reach.get(name_of(r["applies_to"]), {}).get("kind"), "wrong": _wrong(Cells(POLICIES, i, r), reach, offered, lenders, offers) or trouble.get(i),
                     "in_year": _said(lambda i=i, r=r: holds_in(i, r, 0)) is None and (year is None or holds_in(i, r, year)),
                     "reaches": [] if i in trouble else reached(sheets, r, (text(r["instrument"]),), i)})
    problems = [why for why in (_said(lambda: check(POLICIES, sheets[POLICIES])),) if why]
    dated = any(r["on"] and not (is_blank(r["from_year"]) and is_blank(r["to_year"])) for r in rows)
    projects: list[dict[str, Any]] = []
    plants: list[dict[str, Any]] = []
    if year is None and dated:
        problems.append("Some rows hold in certain years only: state the year of the decision to see what holds.")
    elif policy:
        try:
            projects, plants = holding(sheets, policy, year or 0), on_plants(sheets, policy, year or 0)
            problems += ties(sheets, policy, year or 0)
        except ExchangeError as exc:
            problems.append(str(exc))
    _beaten(rows, projects, plants)
    has_a_row = {p["project"] for p in projects if p["held"]}
    where = Reach(sheets)
    return {
        "rules": rules(sheets, policy, year),
        **listed.listed(), "formulas": sorted({f for e in listed.entries().values() for f in e["formulas"] if f in FORMULAS}),
        "targets": list(reach.values()), "contracts": contracts, "offers": offers, "actors": [*actors, OUTSIDE], "sets": names, "asks": asks(sheets),
        "policy": policy, "year": year, "rows": rows, "projects": projects,
        "unreached": [n for n in dict.fromkeys(p["project"] for p in projects) if n not in has_a_row], "problems": problems,
        "plants": plants, "regions": [{"name": n, "buses": len(b)} for n, b in where.regions.items() if b is not None], "region_columns": list(where.columns), "region_hint": where.hint,
        "look": None if look is None else reached(sheets, look, listed.blocks().get(text(look.get("instrument")), (text(look.get("instrument")),))),
    }
