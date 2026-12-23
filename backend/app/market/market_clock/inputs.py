"""Everything that would stop a run, found before it begins, and what a user should know about the inputs.

``problems`` stop a run; ``notes`` do not. All of them are listed, not only the first.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable
from typing import Any

from ..exchange import OUTSIDE, Tables, check, definitions, is_blank
from ..exchange.lookups import PLANT_SHEETS, market_value, number
from ..market_ledger.contracts import in_force
from ..market_ledger.statement import groups
from .calendar import plan, step_row
from .parts import TABLE, connected
from .seen import publish_days
from .settings import missing
from .state import OPENING, assets_of, opening_rows, state_tables

_NEEDED = ("RAGNAROK_SimActors", "RAGNAROK_SimMarket", "snapshots", "buses")
_RULES = {"price_rule": ("uniform", "zonal"), "constrained_on": ("cost", "price", "none"), "constrained_off": ("lost_margin", "none"), "buyer": ()}
#: Rules that may be left out.
_OPTIONAL = {"payment_rule": ("market_price", "as_offered"), "offer_rule": ("cost", "offer")}


class _Found:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.notes: list[str] = []

    def attempt(self, work: Callable[[], Any]) -> Any:
        """The result, or ``None`` with the reason on the list."""
        try:
            return work()
        except ValueError as exc:
            if str(exc) not in self.problems:
                self.problems.append(str(exc))
            return None


def check_inputs(sheets: Tables, settings: dict[str, Any]) -> dict[str, Any]:
    """Check the tables and settings of a project for a market run."""
    found = _Found()
    found.problems += missing(settings)
    for name in _NEEDED:
        if not sheets.get(name):
            found.problems.append(f"{name}: the sheet has no rows")
    counts = {}
    for name, table in definitions().items():
        if table["part"] == "input" and sheets.get(name):
            counts[name] = len(sheets[name])
            found.attempt(lambda name=name: check(name, sheets[name]))  # type: ignore[misc]
    _links(sheets, found)
    _opening(sheets, found)
    steps = _steps(sheets, settings, found)
    there = connected()
    _connections(there, settings, found)
    return {"ok": not found.problems, "problems": found.problems, "notes": found.notes, "tables": counts, "steps": steps, "connected": there}


def _links(sheets: Tables, found: _Found) -> None:
    """Names in one table that must exist in another."""
    def names(table: str, column: str) -> set[str]:
        return {str(r[column]) for r in sheets.get(table, []) if not is_blank(r.get(column))}

    actors, kinds = names("RAGNAROK_SimActors", "actor"), names("RAGNAROK_SimActors", "type")
    sites, demands, projects = names("RAGNAROK_SimSites", "site"), names("RAGNAROK_SimDemands", "demand"), names("RAGNAROK_SimProjects", "project")
    buses, plants = names("buses", "name"), {n for s in PLANT_SHEETS for n in names(s, "name")}
    shapes = {c for r in sheets.get("RAGNAROK_SimShapes", [])[:1] for c in r if c != "snapshot"}
    who = actors | kinds
    for table, column, known, where in (
        ("RAGNAROK_SimActors", "parent", actors, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimRules", "applies_to", who, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimRuleValues", "applies_to", who, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimSites", "actor", actors, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimSites", "bus", buses, "buses"),
        ("RAGNAROK_SimDemands", "site", sites, "RAGNAROK_SimSites"),
        ("RAGNAROK_SimDemands", "shape", shapes, "the columns of RAGNAROK_SimShapes"),
        ("RAGNAROK_SimMoves", "demand", demands, "RAGNAROK_SimDemands"),
        ("RAGNAROK_SimMoves", "to_site", sites, "RAGNAROK_SimSites"),
        ("RAGNAROK_SimProjects", "actor", who, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimProjects", "bus", buses, "buses"),
        ("RAGNAROK_SimProjects", "finance", names("RAGNAROK_SimFinance", "finance"), "RAGNAROK_SimFinance"),
        ("RAGNAROK_SimContracts", "seller", who | {"all", OUTSIDE}, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimContracts", "buyer", who | {OUTSIDE}, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimContracts", "subject", plants | projects | demands, "the plants, projects and demands"),
    ):
        for i, r in enumerate(sheets.get(table, []), start=1):
            if not is_blank(r.get(column)) and str(r[column]) not in known:
                found.problems.append(f"{table}, row {i}: {column} {r[column]} is not in {where}")
    owner = {r.get("site"): r.get("actor") for r in sheets.get("RAGNAROK_SimSites", [])}
    home = {r.get("demand"): r.get("site") for r in sheets.get("RAGNAROK_SimDemands", [])}
    for i, r in enumerate(sheets.get("RAGNAROK_SimMoves", []), start=1):
        here, there = owner.get(home.get(r.get("demand"))), owner.get(r.get("to_site"))
        if here and there and here != there:
            found.problems.append(f"RAGNAROK_SimMoves, row {i}: {r['to_site']} belongs to {there} and {r['demand']} to {here}; demand stays in its company")
    found.attempt(lambda: groups(sheets.get("RAGNAROK_SimActors", [])))


def _opening(sheets: Tables, found: _Found) -> None:
    """The opening states, and what the books need of them."""
    actors = {r.get("actor") for r in sheets.get("RAGNAROK_SimActors", [])}
    stated = {name: found.attempt(lambda name=name: opening_rows(sheets, name)) or [] for name in (*state_tables(), "seen", "decisions")}  # type: ignore[misc]
    assets = stated["state_assets"] or found.attempt(lambda: assets_of(sheets)) or []
    for a in assets:
        if a["actor"] not in actors:
            found.problems.append(f"{'state_assets' if stated['state_assets'] else a['component']}: owner {a['actor']} of {a['asset']} is not in RAGNAROK_SimActors")
    accounts = {(r["actor"], r["account"]): (i, r) for i, r in enumerate(stated["state_accounts"], start=1)}
    sheet = f"{OPENING}state_accounts"
    for (actor, account), (i, r) in accounts.items():
        if actor not in actors:
            found.problems.append(f"{sheet}, row {i}: {actor} is not in RAGNAROK_SimActors")
        if account == "cash" and (actor, "debt") not in accounts:
            found.problems.append(f"{sheet}, row {i}: {actor} has cash and no debt row; what does not fit in cash goes to debt")
        if account == "debt" and is_blank(r.get("rate")):
            found.problems.append(f"{sheet}, row {i}: rate is blank (interest on the debt of {actor}; 0 = none)")
    without = sorted(str(a) for a in actors if a and (a, "cash") not in accounts)
    if without:
        found.notes.append(f"{', '.join(without)}: no cash row in {sheet}, so payments are kept and no balance is")


def _steps(sheets: Tables, settings: dict[str, Any], found: _Found) -> dict[str, Any] | None:
    """The size of the plan and which days it covers, with the checks that need a date."""
    if missing(settings) or not sheets.get("snapshots"):
        return None
    entries = found.attempt(lambda: plan(sheets, settings))
    if entries is None:
        return None
    for name, choices in (_RULES | _OPTIONAL).items():
        for e in entries:
            if e.stage == "LT":
                step = step_row(e, "check", settings)
                found.attempt(lambda name=name, step=step, choices=choices: market_value(sheets, name, step, choices, needed=name in _RULES))  # type: ignore[misc]
                found.attempt(lambda e=e: in_force(sheets, e.year, settings.get("policy")))  # type: ignore[misc]
    for r in sheets.get("RAGNAROK_SimMarket", []):
        if r.get("name") == "publish_offers":
            found.attempt(lambda r=r: publish_days({"RAGNAROK_SimMarket": [r]}, "9999-12-31"))  # type: ignore[misc]
    pool = next((r.get("value") for r in sheets.get("RAGNAROK_SimMarket", []) if r.get("name") == "buyer"), None)
    if pool and pool not in {r.get("actor") for r in sheets.get("RAGNAROK_SimActors", [])}:
        found.problems.append(f"RAGNAROK_SimMarket: buyer {pool} is not in RAGNAROK_SimActors")
    policy = settings.get("policy")
    if policy and policy not in {r.get("policy") for r in sheets.get("RAGNAROK_SimPolicies", [])}:
        found.problems.append(f"policy: {policy} is not in RAGNAROK_SimPolicies")
    years = {}
    for e in entries:
        y = years.setdefault(str(e.year), {"days": 0, "standFor": 0.0, "daysInYear": 366 if calendar.isleap(e.year) else 365})
        if e.stage == "ST":
            y["days"] += 1
            y["standFor"] += e.weight
    for year, y in years.items():
        if abs(y["standFor"] - y["daysInYear"]) > 1e-9:
            found.notes.append(f"{year}: {y['days']} simulated days stand for {y['standFor']:g} of its {y['daysInYear']} days, so energy, money and use of the "
                               "year are for those days, and yearly costs are for the whole year")
    _hours(sheets, entries, settings, found)
    for i, r in enumerate(sheets.get("generators", []), start=1):
        if not is_blank(r.get("name")) and is_blank(r.get("marginal_cost")) and r["name"] not in (sheets.get("generators-marginal_cost") or [{}])[0]:
            found.notes.append(f"generators, row {i}: marginal_cost of {r['name']} is blank and counts as 0")
    if sheets.get("RAGNAROK_SimPolicies") and not policy:
        found.notes.append("RAGNAROK_SimPolicies has rows, but policy is not set, so none is applied")
    counts = {s: sum(e.stage == s for e in entries) for s in ("LT", "MT", "ST")}
    return {"total": len(entries), **counts, "years": years,
            "plan": [{"step": e.number, "stage": e.stage, "start": e.start, "end": e.end, "weight": e.weight} for e in entries if e.stage != "END"]}


def _hours(sheets: Tables, entries: list[Any], settings: dict[str, Any], found: _Found) -> None:
    """Days whose snapshots do not add up to 24 hours."""
    hours: dict[str, float] = {}
    for i, r in enumerate(sheets["snapshots"], start=1):
        value = found.attempt(lambda i=i, r=r: number("snapshots", i, r, "generators", blank=1.0))  # type: ignore[misc]
        day = str(r.get("snapshot"))[:10]
        hours[day] = hours.get(day, 0.0) + (value or 0.0)
    base = settings.get("seriesYear")
    days = [f"{base:04d}{e.start[4:10]}" if base else e.start[:10] for e in entries if e.stage == "ST"]
    odd = [d for d in dict.fromkeys(days) if d in hours and abs(hours[d] - 24) > 1e-6]
    if odd:
        found.notes.append(f"snapshots: column generators gives {hours[odd[0]]:g} hours for {odd[0]}" + (f" and {len(odd) - 1} more days do not have 24 either" if len(odd) > 1 else ""))


def _connections(there: dict[str, bool], settings: dict[str, Any], found: _Found) -> None:
    for name in ("dispatch", "ledger"):
        if not there[name]:
            found.problems.append(f"{name}: the part is not connected")
    actors = settings.get("actors")
    if actors and not there.get(f"actors.{actors}"):
        found.problems.append(f"actors: {actors!r} is not connected; connected: {', '.join(sorted(n[7:] for n, ok in there.items() if n.startswith('actors.') and ok))}")
    if not there["finance"]:
        found.notes.append("finance: not connected; a decision to build or retire stops the run")
    if not there["pasa"]:
        found.notes.append("PASA: not connected; adequacy is not checked")
    if actors == TABLE:
        found.notes.append(f"decisions come from the sheet {OPENING}decisions; a step without rows decides nothing")
