"""Everything that would stop a run, found before it begins, and what a user should know about the inputs.

``problems`` stop a run; ``notes`` do not. All of them are listed, not only the first.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable
from typing import Any

from ..exchange import OUTSIDE, Tables, check, definitions, is_blank
from ..exchange.lookups import PLANT_SHEETS, market_value, number
from ..exchange.market_names import choices, needed
from ..exchange.obligations import check_year
from ..exchange.policy_instruments import acting, rows_of_set, switched_on
from ..exchange.policy_reach import faults, ties
from ..exchange.refund_rules import lacking as refunds_lack
from ..exchange.tariff_rules import lacking as tariffs_lack
from ..exchange.tariff_rules import words
from ..exchange.tariffs import Tariffs
from ..market_baseline.line_answer import lacking as lines_lack
from ..market_ledger.contracts import in_force
from ..market_ledger.statement import groups
from ..market_pasa import read as pasa_rules
from ..project_finance.grid import lacking as grid_lacks
from ..project_finance.inputs import lacking_certificates
from ..project_finance.outlook import lacking
from . import pack
from .calendar import plan, step_row
from .parts import TABLE, connected, decides_lines, not_connected
from .seen import first_prices, published_after
from .settings import missing
from .state import OPENING, assets_of, opening_rows, state_tables

_NEEDED = ("RAGNAROK_SimActors", "RAGNAROK_SimMarket", "snapshots", "buses")
#: Market rules that may be left out and are looked at with those that may not.
_OPTIONAL = ("payment_rule", "offer_rule")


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
    found.attempt(lambda: switched_on(sheets.get("RAGNAROK_SimPolicies", [])))
    _links(sheets, found)
    _opening(sheets, found)
    _orders(sheets, found)
    steps = _steps(sheets, settings, found)
    there = connected()
    _connections(sheets, there, settings, found)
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
        ("RAGNAROK_SimContracts", "grid_charge_to", actors | {OUTSIDE}, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimContracts", "other_charge_to", actors | {OUTSIDE}, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimContracts", "on_site", sites, "RAGNAROK_SimSites"),
        ("RAGNAROK_SimTariffs", "contract", names("RAGNAROK_SimContracts", "contract"), "RAGNAROK_SimContracts"),
        ("RAGNAROK_SimPpaOffers", "seller", who, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimPpaOffers", "buyer", who, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimPpaOffers", "on_site", sites, "RAGNAROK_SimSites"),
        ("RAGNAROK_SimCertificates", "applies_to", who | plants | projects | {"all"} | names("generators", "carrier") | names("links", "carrier") | names("RAGNAROK_SimProjects", "carrier"),
         "the actors, plants, projects and carriers"),
        ("RAGNAROK_SimGridFinance", "line", {"all"} | names("RAGNAROK_SimLines", "line") | names("RAGNAROK_SimGridAssets", "asset"), "RAGNAROK_SimLines or RAGNAROK_SimGridAssets, nor all"),
        ("RAGNAROK_SimGridFinance", "provider", actors | {OUTSIDE}, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimGridAssets", "actor", actors, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimDebtLimits", "actor", actors, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimTariffRules", "seller", actors, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimTariffGroups", "seller", actors, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimRefunds", "payer", actors, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimRefunds", "rest_payer", actors | {OUTSIDE}, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimContracts", "subject", plants | projects | demands, "the plants, projects and demands"),
    ):
        for i, r in enumerate(sheets.get(table, []), start=1):
            if not is_blank(r.get(column)) and str(r[column]) not in known:
                found.problems.append(f"{table}, row {i}: {column} {r[column]} is not in {where}")
    for i, r in enumerate(sheets.get("RAGNAROK_SimTariffRules", []), start=1):
        found.problems += [f"RAGNAROK_SimTariffRules, row {i}: line_owners {n} is not in RAGNAROK_SimActors" for n in words(r.get("line_owners")) if n not in actors]
    owner = {r.get("site"): r.get("actor") for r in sheets.get("RAGNAROK_SimSites", [])}
    _on_site(sheets, found)
    home = {r.get("demand"): r.get("site") for r in sheets.get("RAGNAROK_SimDemands", [])}
    for i, r in enumerate(sheets.get("RAGNAROK_SimMoves", []), start=1):
        here, there = owner.get(home.get(r.get("demand"))), owner.get(r.get("to_site"))
        if here and there and here != there:
            found.problems.append(f"RAGNAROK_SimMoves, row {i}: {r['to_site']} belongs to {there} and {r['demand']} to {here}; demand stays in its company")
    found.attempt(lambda: groups(sheets.get("RAGNAROK_SimActors", [])))


def _on_site(sheets: Tables, found: _Found) -> None:
    """An on-site ppa names a plant at the bus of its site."""
    at = {str(r.get("site")): str(r.get("bus")) for r in sheets.get("RAGNAROK_SimSites", [])}
    bus = {str(r.get(key)): str(r["bus"]) for sheet, key in (*((s, "name") for s in PLANT_SHEETS), ("RAGNAROK_SimProjects", "project"))
           for r in sheets.get(sheet, []) if not is_blank(r.get("bus"))}
    for i, r in enumerate(sheets.get("RAGNAROK_SimContracts", []), start=1):
        site, plant = str(r.get("on_site")), str(r.get("subject"))
        if site in at and plant in bus and bus[plant] != at[site]:
            found.problems.append(f"RAGNAROK_SimContracts, row {i}: {plant} is at {bus[plant]}, not at the site {site} ({at[site]})")


def _tariffs(sheets: Tables, year: int) -> None:
    """Every tariff with rows by hour has one price for each snapshot of a year in which it holds."""
    if not sheets.get("RAGNAROK_SimTariffs"):
        return
    tariffs = Tariffs(sheets)
    labels = [str(r["snapshot"]) for r in sheets.get("snapshots", [])]
    for i, c in enumerate(sheets.get("RAGNAROK_SimContracts", []), start=1):
        if tariffs.has(str(c.get("contract"))) and c.get("kind") == "tariff" and number("RAGNAROK_SimContracts", i, c, "from_year", blank=year) <= year <= number(
                "RAGNAROK_SimContracts", i, c, "to_year", blank=year):
            tariffs.prices(str(c["contract"]), labels, year)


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


def _deciding(sheets: Tables, stage: str, decision: str) -> dict[str, tuple[int, dict[str, Any]]]:
    """Actor -> the row of ``RAGNAROK_SimRules`` it decides by; a row for its name goes before one for its type."""
    rows = {str(r.get("applies_to")): (i, r) for i, r in enumerate(sheets.get("RAGNAROK_SimRules", []), start=1)
            if r.get("stage") == stage and r.get("decision") == decision}
    out = {}
    for a in sheets.get("RAGNAROK_SimActors", []):
        row = rows.get(str(a.get("actor"))) or rows.get(str(a.get("type")))
        if row and (is_blank(row[1].get("active")) or str(row[1]["active"]).strip().lower() in ("true", "yes", "1", "1.0")):
            out[str(a.get("actor"))] = row
    return out


def _orders(sheets: Tables, found: _Found) -> None:
    """Builders of one project that do not know of each other: together they may want more than it has, and then the step stops."""
    builders, kinds = _deciding(sheets, "LT", "build"), {str(a.get("actor")): a.get("type") for a in sheets.get("RAGNAROK_SimActors", [])}
    for i, p in enumerate(sheets.get("RAGNAROK_SimProjects", []), start=1):
        same: dict[str, list[str]] = {}
        for actor, (_, rule) in builders.items():
            if is_blank(p.get("actor")) or p["actor"] in (actor, kinds[actor]):
                same.setdefault("" if is_blank(rule.get("order")) else str(float(rule["order"])), []).append(actor)
        for order, actors in same.items():
            if len(actors) > 1:
                rows = sorted({builders[a][0] for a in actors})
                found.notes.append(f"RAGNAROK_SimRules, row {', '.join(map(str, rows))}, column order: {', '.join(actors)} may all build {p.get('project')} "
                                   f"(RAGNAROK_SimProjects, row {i}) and {'have no order' if not order else 'have the same order'}, so none knows what another takes; "
                                   "a step in which they want more than max_mw together stops. Give each a row with an order of its own")


def _rules(sheets: Tables, found: _Found) -> None:
    """What the rules of the power pack miss in the project."""
    said = found.attempt(lambda: pack.rules(sheets))
    if said is None:
        return
    lacks, asks = said
    found.problems += lacks
    late = [i for i, r in enumerate(sheets.get("RAGNAROK_SimMarket", []), start=1)
            if r.get("name") == "offers_published_after_days" and str(r.get("value")) not in ("1", "1.0")]
    for actor, (i, r) in _deciding(sheets, "ST", "offer").items():
        if late and "offered_mw" in asks.get(str(r.get("rule")), ()):
            found.problems.append(f"RAGNAROK_SimMarket, row {late[0]}, column value: {r['rule']} of {actor} (RAGNAROK_SimRules, row {i}) needs the offers of the "
                                  "day before from its second day on, and they are published later")
    if _deciding(sheets, "ST", "demand") and not first_prices(sheets.get(f"{OPENING}seen", [])):
        found.notes.append(f"demand is not decided on the first day, because no price of an earlier day is stated ({OPENING}seen, name price, time a snapshot)")


def _steps(sheets: Tables, settings: dict[str, Any], found: _Found) -> dict[str, Any] | None:
    """The size of the plan and which days it covers, with the checks that need a date."""
    if missing(settings) or not sheets.get("snapshots"):
        return None
    entries = found.attempt(lambda: plan(sheets, settings))
    if entries is None:
        return None
    for name in (*needed(), *_OPTIONAL):
        for e in entries:
            if e.stage == "LT":
                step = step_row(e, "check", settings)
                found.attempt(lambda name=name, step=step: market_value(sheets, name, step, choices(name), needed=name in needed()))  # type: ignore[misc]
                found.attempt(lambda e=e: in_force(sheets, e.year, settings.get("policy")))  # type: ignore[misc]
                found.attempt(lambda e=e: check_year(sheets, e.year))  # type: ignore[misc]
                found.attempt(lambda e=e: _tariffs(sheets, e.year))  # type: ignore[misc]
    for r in sheets.get("RAGNAROK_SimMarket", []):
        if r.get("name") in ("offers_published", "offers_published_after_days"):
            rows = [{"name": "offers_published", "value": "yes"}] if r["name"] == "offers_published_after_days" else []
            found.attempt(lambda r=r, rows=rows: published_after({"RAGNAROK_SimMarket": [*rows, r]}, "9999-12-31"))  # type: ignore[misc]
    found.problems += found.attempt(lambda: grid_lacks(sheets, "" if is_blank(settings.get("policy")) else str(settings["policy"]), dict.fromkeys(e.year for e in entries))) or []
    lost, said = found.attempt(lambda: tariffs_lack(sheets, settings.get("policy"))) or ([], [])
    found.problems += lost + (found.attempt(lambda: refunds_lack(sheets, settings.get("policy"))) or [])
    found.notes += said
    lost, said = found.attempt(lambda: lines_lack(sheets, decides_lines(settings.get("actors")), dict.fromkeys(e.start[:10] for e in entries if e.stage == "LT"))) or ([], [])
    found.problems += lost
    found.notes += said
    pool = next((r.get("value") for r in sheets.get("RAGNAROK_SimMarket", []) if r.get("name") == "buyer"), None)
    if pool and pool not in {r.get("actor") for r in sheets.get("RAGNAROK_SimActors", [])}:
        found.problems.append(f"RAGNAROK_SimMarket: buyer {pool} is not in RAGNAROK_SimActors")
    policy = settings.get("policy")
    if policy and not rows_of_set(sheets, policy):
        found.problems.append(f"policy: {policy} is not in RAGNAROK_SimPolicies")
    elif policy and (rows := found.attempt(lambda: acting(sheets, policy))) is not None:
        if not rows:
            found.notes.append(f"policy: every row of {policy} in RAGNAROK_SimPolicies is off (active), so it changes nothing")
        if wrong := faults(sheets, rows):
            found.problems += wrong.values()
        else:
            for year in dict.fromkeys(e.year for e in entries):
                found.problems += [t for t in found.attempt(lambda year=year: ties(sheets, policy, year)) or [] if t not in found.problems]  # type: ignore[misc]
                found.problems += [t for t in found.attempt(lambda year=year: lacking_certificates(sheets, policy, year)) or [] if t not in found.problems]  # type: ignore[misc]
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


def _built(sheets: Tables) -> dict[str, float]:
    """MW each project has when the run begins."""
    out: dict[str, float] = {}
    for i, a in enumerate(opening_rows(sheets, "state_assets"), start=1):
        if a["status"] != "retired" and not is_blank(a.get("project")):
            out[a["project"]] = out.get(a["project"], 0.0) + number("state_assets", i, a, "mw")
    return out


def _adequacy(sheets: Tables, settings: dict[str, Any], found: _Found) -> None:
    """The rules of PASA in every year, and who is asked when it finds a shortage."""
    if missing(settings) or not sheets.get("snapshots") or not sheets.get("RAGNAROK_SimMarket"):
        return
    said: dict[str, None] = {}
    actors = {r.get("actor") for r in sheets.get("RAGNAROK_SimActors", [])}
    for year in range(settings["fromYear"], settings["toYear"] + 1):
        step = {"start": f"{year:04d}-01-01"}
        rules = found.attempt(lambda step=step: pasa_rules(sheets, step))  # type: ignore[misc]
        if rules is not None and rules.regions is None:
            names = {str(b.get(rules.column or "name")) for b in sheets.get("buses", []) if not is_blank(b.get(rules.column or "name"))}
            said[f"PASA: {'each bus is a region' if rules.column is None else f'the values of {rules.column} in buses are the regions'}: {len(names)} region(s), so "
                 f"2^{len(names)} - 1 cuts between them for every snapshot. One more region doubles the work; pasa_region_column or pasa_regions in "
                 "RAGNAROK_SimMarket makes fewer"] = None
        operator = found.attempt(lambda step=step: market_value(sheets, "operator", step, needed=False))  # type: ignore[misc]
        if operator is None:
            said["PASA: no operator is named in RAGNAROK_SimMarket, so a shortage is reported and nobody is asked about it"] = None
        elif operator not in actors:
            problem = f"RAGNAROK_SimMarket: operator {operator} is not in RAGNAROK_SimActors"
            found.problems += [problem] if problem not in found.problems else []
        elif settings.get("actors") == pack.NAME and not any(operator in _deciding(sheets, *k) for k in (("LT", "retire"), ("LT", "build"), ("MT", "outage"))):
            said[f"PASA: operator {operator} has no active rule in RAGNAROK_SimRules for retire, build (LT) or outage (MT), so a shortage is only reported"] = None
    found.notes += said


def _connections(sheets: Tables, there: dict[str, bool], settings: dict[str, Any], found: _Found) -> None:
    for name in ("dispatch", "ledger"):
        if not there[name]:
            found.problems.append(f"{name}: the part is not connected")
    actors = settings.get("actors")
    if actors and not there.get(f"actors.{actors}"):
        found.problems.append(not_connected(actors))
    elif actors == pack.NAME:
        _rules(sheets, found)
    if not there["finance"]:
        found.notes.append("finance: not connected; a decision to build or retire stops the run")
    elif settings.get("fromYear") and sheets.get("RAGNAROK_SimProjects"):
        found.problems += found.attempt(lambda: lacking(sheets, int(settings["fromYear"]), _built(sheets))) or []
    if not there["pasa"]:
        found.notes.append("PASA: not connected; adequacy is not checked")
    else:
        _adequacy(sheets, settings, found)
    if actors == TABLE:
        found.notes.append(f"decisions come from the sheet {OPENING}decisions; a step without rows decides nothing")
