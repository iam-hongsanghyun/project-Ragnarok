"""Everything that would stop a run, found before it begins, and what a user should know about the inputs.

``problems`` stop a run; ``notes`` do not. All of them are listed, not only the first. Only what a stage that runs needs is asked for, and where a
stage is off the notes say what the later ones take in its place.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable, Collection
from typing import Any

import pandas as pd

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use as from_table

from ..market_baseline.inputs import settings_of
from ..market_baseline.line_answer import lacking as lines_lack
from ..market_dispatch import settings as day_rules
from ..market_dispatch.supply import unheld
from ..market_pasa import read as pasa_rules
from ..market_price_outlook import lacking as lacking_days
from . import optimised_check, pack
from .answer import KINDS
from .calendar import END, OPEN, plan, step_row, year_sheets
from .parts import TABLE, connected, decides_lines, not_connected
from .parts import needed as needed_parts
from .resolution import coarser
from .runner import rules_of
from .seen import OF_PLANTS, first_prices, published_after
from .settings import (
    DECIDING,
    STAGES,
    ahead,
    deciding,
    every,
    is_once,
    missing,
    optimised,
    pasa_alone,
    period,
    running,
    simulated,
    stand_in,
    step_hours,
)
from .state import OPENING, assets_of, opening_rows, plant_links, state_tables

make_noncyclic = from_table("engine.make_noncyclic")
policy_choice = from_table("policy_choice.package")
COMPONENTS = from_table("retirement_app.COMPONENTS")
unused_note = from_table("retirement_app.unused_note")
OUTSIDE = from_table("exchange.OUTSIDE")
check = from_table("exchange.check")
unfit_cells = from_table("exchange.unfit_cells")
find_name = from_table("exchange.find_name")
market_cell = from_table("exchange.market_cell")
definitions = from_table("exchange.definitions")
is_blank = from_table("exchange.is_blank")
Shapes = from_table("exchange.Shapes")
base_demand = from_table("exchange.base_demand")
ASSET_SHEETS = from_table("exchange.ASSET_SHEETS")
PLANT_SHEETS = from_table("exchange.PLANT_SHEETS")
days_in = from_table("exchange.days_in")
market_value = from_table("exchange.market_value")
number = from_table("exchange.number")
deciders = from_table("exchange.deciding")
choices = from_table("exchange.choices")
needed = from_table("exchange.needed")
check_year = from_table("support.check_year")
acting = from_table("support.acting")
rows_of_set = from_table("support.rows_of_set")
switched_on = from_table("support.switched_on")
faults = from_table("support.faults")
ties = from_table("support.ties")
refunds_lack = from_table("contracts_market.refund_rules_lacking")
RULES = from_table("contracts_market.tariff_rules_RULES")
of_policy = from_table("contracts_market.of_policy")
words = from_table("contracts_market.words")
tariffs_lack = from_table("contracts_market.tariff_rules_lacking")
Tariffs = from_table("contracts_market.Tariffs")
in_force = from_table("market_ledger.in_force")
unit_of = from_table("market_ledger.unit_of")
instruments = from_table("support.entries")
policy_cell = from_table("support.cell")
groups = from_table("market_ledger.groups")
without_price = from_table("project_finance.without_price")
without_outlook = from_table("project_finance.without_outlook")
STANDING = from_table("project_finance.STANDING")
grid_lacks = from_table("project_finance.grid_lacking")
OUTLOOK_DAYS = from_table("project_finance.OUTLOOK_DAYS")
lacking_carbon = from_table("project_finance.lacking_carbon")
lacking_certificates = from_table("project_finance.lacking_certificates")
OUTLOOK_VALUES = from_table("project_finance.OUTLOOK_VALUES")
lacking = from_table("project_finance.outlook_lacking")
unstated = from_table("project_finance.unstated")
mw_used = from_table("build_limits.mw_used")
Totals = from_table("build_limits.Totals")
limit_faults = from_table("build_limits.faults")
unsaid_queues = from_table("build_limits.unsaid_queues")

SCHEDULE = "RAGNAROK_MaintenanceSchedule"
#: Market rules that may be left out and are looked at with those that may not.
_OPTIONAL = ("payment_rule", "offer_rule", "price_setting")
#: Rules of what the grid holds back after a market, which an optimised ST does not have.
_CONSTRAINED = ("constrained_on", "constrained_off")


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


def _with_every_cell(sheets: Tables) -> Tables:
    """``sheets`` where a required cell that a row does not have at all is there and blank, so it is named as missing like any other blank one."""
    out = dict(sheets)
    for name, table in definitions().items():
        if table["part"] == "input" and sheets.get(name):
            blank = {c["name"]: None for c in table["columns"] if c["need"] == "yes" and not c["name"].startswith("<")}
            out[name] = [r if blank.keys() <= r.keys() else blank | r for r in sheets[name]]
    return out


def check_inputs(sheets: Tables, settings: dict[str, Any]) -> dict[str, Any]:
    """Check the tables and settings of a project for a market run."""
    found, sheets = _Found(), _with_every_cell(sheets)
    found.problems += missing(settings)
    stages, companies = running(settings), _with_companies(sheets, settings)
    for name, by in (("RAGNAROK_SimActors", companies), ("RAGNAROK_SimMarket", ("ST",)), ("snapshots", STAGES), ("buses", STAGES)):
        if not sheets.get(name) and (who := [s for s in by if s in stages]):
            found.problems.append(f"{name}: the sheet has no rows" + ("" if stages == STAGES else f" ({', '.join(who)} needs it)"))
    counts = {}
    for name, table in definitions().items():
        if table["part"] == "input" and sheets.get(name):
            counts[name] = len(sheets[name])
            found.attempt(lambda name=name: check(name, sheets[name]))  # type: ignore[misc]
            needs = [c["name"] for c in table["columns"] if c["need"] == "yes" and not c["name"].startswith("<")]
            blank = [f"{name}, row {i}: {c} is blank" for i, r in enumerate(sheets[name], start=1) for c in needs if is_blank(r.get(c))]
            found.problems += [t for t in (*blank, *unfit_cells(name, sheets[name])) if t not in found.problems]
    _market_rules(sheets, found)
    found.attempt(lambda: switched_on(sheets.get("RAGNAROK_SimPolicies", [])))
    if sheets.get("RAGNAROK_SimActors") or companies:
        _links(sheets, found)
    wrong, odd = limit_faults(sheets)
    found.problems += wrong.values()
    found.notes += odd.values()
    if not found.problems and "LT" in stages:  # it reads numbers that are checked above
        found.notes += found.attempt(lambda: unsaid_queues(sheets)) or []
    _opening(sheets, stages, companies, found, settings.get("fromYear") or 0)
    if "LT" in simulated(settings):
        _orders(sheets, found)
    _storage(sheets, settings, found)
    found.notes += [note] if (note := unused_note(sheets, COMPONENTS)) else []
    _loads_too(sheets, found)
    if "ST" in simulated(settings):
        first = settings.get("fromYear")
        years = (int(first), int(settings.get("toYear") or first)) if first else None
        found.notes += found.attempt(lambda: unheld(sheets, planning="MT" in optimised(settings), years=years)) or []
        if (burners := plant_links(sheets)) and any(r.get("name") == "offer_rule" and r.get("value") == "offer" for r in sheets.get("RAGNAROK_SimMarket", [])):
            found.problems.append(f"RAGNAROK_SimMarket (offer_rule): {', '.join(sorted(burners))} is a link, which has no offer. Use offer_rule = cost, or model it as a generator")
    steps = _steps(sheets, settings, found)
    there = connected()
    _connections(sheets, there, settings, found)
    if stages and stages != STAGES:
        _in_place(sheets, settings, there, found)
    return {"ok": not found.problems, "stages": list(stages), "optimised": list(optimised(settings)), "problems": found.problems, "notes": found.notes, "tables": counts, "steps": steps, "connected": there}


def _market_rules(sheets: Tables, found: _Found) -> None:
    """The values of ``RAGNAROK_SimMarket``, those that only some runs read among them. A name that is not known is said elsewhere."""
    for i, r in enumerate(sheets.get("RAGNAROK_SimMarket", []), start=1):
        name = "" if is_blank(r.get("name")) else str(r["name"])
        if find_name(name) is not None and not is_blank(r.get("value")):
            try:
                market_cell(name, r["value"])
            except ValueError as why:
                found.problems.append(f"RAGNAROK_SimMarket, row {i}: {why}")


def _must(sheets: Tables, name: str, step: dict[str, Any], settings: dict[str, Any]) -> bool:
    """Whether a run needs this market rule: always, or because of the other rules of the step."""
    if name in needed():
        return True
    if "ST" not in simulated(settings):
        return False
    if name == "payment_rule":
        return market_value(sheets, "offer_rule", step, needed=False) == "offer"
    return name == "offer_rule" or market_value(sheets, "price_rule", step, needed=False) == "uniform"


def _with_companies(sheets: Tables, settings: dict[str, Any]) -> tuple[str, ...]:
    """The stages that need the companies: those in which they decide, ST, which pays them, and an optimised LT, which builds for them."""
    asked, solved = deciding(settings), optimised(settings)
    return tuple(s for s in DECIDING if s in asked or (s in solved and (s == "ST" or (s == "LT" and sheets.get("RAGNAROK_SimProjects")))))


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
        ("RAGNAROK_SimDemandPath", "demand", demands, "RAGNAROK_SimDemands"),
        ("RAGNAROK_SimLines", "actor", actors, "RAGNAROK_SimActors"),
        ("RAGNAROK_SimMustRun", "owner", actors, "RAGNAROK_SimActors"),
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


def _opening(sheets: Tables, stages: tuple[str, ...], companies: tuple[str, ...], found: _Found, since: int) -> None:
    """The opening states, and what the books need of them."""
    actors = {r.get("actor") for r in sheets.get("RAGNAROK_SimActors", [])}
    stated = {name: found.attempt(lambda name=name: opening_rows(sheets, name)) or [] for name in (*state_tables(), "seen", "decisions")}  # type: ignore[misc]
    assets = stated["state_assets"] or found.attempt(lambda: assets_of(sheets)) or []
    for a in assets:
        if a["actor"] not in actors and companies:
            found.problems.append(f"{'state_assets' if stated['state_assets'] else a['component']}: owner {a['actor']} of {a['asset']} is not in RAGNAROK_SimActors")
    if not limit_faults(sheets)[0]:
        totals = Totals(sheets)
        found.notes += found.attempt(lambda: totals.exceeded(totals.standing(assets), since)) or []
    if "ST" not in stages:
        return  # without income no balance is worked out
    accounts = {(r["actor"], r["account"]): (i, r) for i, r in enumerate(stated["state_accounts"], start=1)}
    sheet = f"{OPENING}state_accounts"
    for (actor, account), (i, r) in accounts.items():
        if actor not in actors:
            found.problems.append(f"{sheet}, row {i}: {actor} is not in RAGNAROK_SimActors")
        if account not in ("cash", "debt"):
            found.notes.append(f"{sheet}, row {i}: no part reads the account {account} of {actor}; cash and debt are read")
        if account == "cash" and (actor, "debt") not in accounts:
            found.problems.append(f"{sheet}, row {i}: {actor} has cash and no debt row; what does not fit in cash goes to debt")
        if account == "debt" and is_blank(r.get("rate")):
            found.problems.append(f"{sheet}, row {i}: rate is blank (interest on the debt of {actor}; 0 = none)")
    without = sorted(str(a) for a in actors if a and (a, "cash") not in accounts)
    if without:
        found.notes.append(f"{', '.join(without)}: no cash row in {sheet}, so payments are kept and no balance is")


def _orders(sheets: Tables, found: _Found) -> None:
    """Builders of one project that do not know of each other: together they may want more than it has, and then the step stops."""
    builders, kinds = deciders(sheets, "LT", "build"), {str(a.get("actor")): a.get("type") for a in sheets.get("RAGNAROK_SimActors", [])}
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


def _rules(sheets: Tables, settings: dict[str, Any], found: _Found) -> None:
    """What the rules of the power pack miss in the project, of the stages that run."""
    sheets = sheets | {"RAGNAROK_SimRules": rules_of(sheets.get("RAGNAROK_SimRules", []), simulated(settings))}
    said = found.attempt(lambda: pack.rules(sheets))
    if said is None:
        return
    lacks, asks = said
    found.problems += lacks
    _results_before(sheets, settings, asks, found)
    _offer_limits(sheets, found)
    late = [i for i, r in enumerate(sheets.get("RAGNAROK_SimMarket", []), start=1)
            if r.get("name") == "offers_published_after_days" and str(r.get("value")) not in ("1", "1.0")]
    for actor, (i, r) in deciders(sheets, "ST", "offer").items():
        if late and "offered_mw" in asks.get(str(r.get("rule")), ()):
            found.problems.append(f"RAGNAROK_SimMarket, row {late[0]}, column value: {r['rule']} of {actor} (RAGNAROK_SimRules, row {i}) needs the offers of the "
                                  "day before from its second day on, and they are published later")
    if deciders(sheets, "ST", "demand") and not first_prices(sheets.get(f"{OPENING}seen", [])):
        found.notes.append(f"demand is not decided on the first day, because no price of an earlier day is stated ({OPENING}seen, name price, time a snapshot)")


def _without_offer(sheets: Tables, settings: dict[str, Any], step: dict[str, Any], found: _Found) -> None:
    """Generators for which nobody makes an offer although they are dispatched by it: the first day would stop at them."""
    if market_value(sheets, "offer_rule", step, needed=False) != "offer" or market_value(sheets, "missing_price", step, needed=False) == "at_cost":
        return
    runs = {str(r["asset"]): r.get("status") == "running" for r in opening_rows(sheets, "state_assets")}
    units = [g for g in sheets.get("generators", []) if not is_blank(g.get("name")) and not is_blank(g.get("p_nom")) and float(g["p_nom"]) > 0 and runs.get(str(g["name"]), True)]
    if settings.get("actors") == TABLE:
        there = {str(d.get("subject")) for d in opening_rows(sheets, "decisions") if d.get("kind") == "offer" and not is_blank(d.get("price"))}
        silent, how = [str(g["name"]) for g in units if str(g["name"]) not in there], f"State an offer with a price in {OPENING}decisions"
    elif settings.get("actors") == pack.NAME:
        offering = deciders(sheets, "ST", "offer")
        silent, how = [str(g["name"]) for g in units if g.get("owner") not in offering], "Give the owner a rule for stage ST and decision offer in RAGNAROK_SimRules"
    else:
        return  # what another source of decisions will say is not known here
    if silent:
        found.problems.append(f"RAGNAROK_SimMarket: offer_rule is offer, and nobody makes an offer for {', '.join(silent)}. {how}, or state missing_price = at_cost in RAGNAROK_SimMarket")


def _offer_limits(sheets: Tables, found: _Found) -> None:
    """Rules of companies that can lead to an offer beyond ``price_cap`` or ``price_floor``, which stops the run."""
    offers = deciders(sheets, "ST", "offer")
    stated = {n: [float(r["value"]) for r in sheets.get("RAGNAROK_SimMarket", []) if r.get("name") == n and not is_blank(r.get("value"))] for n in ("price_cap", "price_floor")}
    if not offers:
        return
    if stated["price_cap"]:
        cap = min(stated["price_cap"])
        for i, r in enumerate(sheets.get("RAGNAROK_SimRuleValues", []), start=1):
            if r.get("decision") == "offer" and r.get("name") == "price_cap" and not is_blank(r.get("value")) and float(r["value"]) > cap:
                found.notes.append(f"RAGNAROK_SimRuleValues, row {i}: price_cap {float(r['value']):g} of {r.get('applies_to')} is above price_cap {cap:g} of RAGNAROK_SimMarket. "
                                   "An offer between the two stops the run")
    if stated["price_floor"]:
        floor, series = max(stated["price_floor"]), (sheets.get("generators-marginal_cost") or [{}])[0]
        below = [str(g["name"]) for g in sheets.get("generators", []) if not is_blank(g.get("name")) and g["name"] not in series and
                 (0.0 if is_blank(g.get("marginal_cost")) else float(g["marginal_cost"])) < floor]
        if below:
            found.notes.append(f"RAGNAROK_SimMarket: price_floor is {floor:g}, and {', '.join(below)} cost(s) less. A rule that offers at cost, or not enough above it, stops the run")


def _results_before(sheets: Tables, settings: dict[str, Any], asks: dict[str, set[str]], found: _Found) -> None:
    """Who decides outages by what a plant did in earlier months needs it stated for every plant, until the run has a year of its own."""
    if "MT" not in simulated(settings) or not settings.get("fromYear"):
        return
    first = int(settings["fromYear"])
    assets = found.attempt(lambda: opening_rows(sheets, "state_assets") or assets_of(sheets)) or []
    rows = found.attempt(lambda: opening_rows(sheets, "seen")) or []
    burners = plant_links(sheets)
    there = {(r["actor"], r["name"], r["item"]) for r in rows if len(str(r.get("time"))) == 7 and str(r["time"]) < str(first)}
    for actor, (i, r) in deciders(sheets, "MT", "outage").items():
        for name in sorted(asks.get(str(r.get("rule")), set()) & set(OF_PLANTS)):
            without = [str(a["asset"]) for a in assets if a["actor"] == actor and (a["component"] in PLANT_SHEETS or a["asset"] in burners)
                       and a["status"] == "running" and float(a.get("mw") or 0) > 0
                       and (is_blank(a.get("online_year")) or int(a["online_year"]) < first) and (actor, name, a["asset"]) not in there]
            if without:
                found.problems.append(f"{OPENING}seen: no {name} of {', '.join(without)} in a month before {first}. {r['rule']} of {actor} (RAGNAROK_SimRules, row {i}) decides by it")


def _steps(sheets: Tables, settings: dict[str, Any], found: _Found) -> dict[str, Any] | None:
    """The size of the plan and which days it covers, with the checks that need a date."""
    if missing(settings) or not sheets.get("snapshots"):
        return None
    entries = found.attempt(lambda: plan(sheets, settings))
    if entries is None:
        return None
    stages = running(settings)
    needs = tuple(n for n in needed() if "ST" not in optimised(settings) or n not in _CONSTRAINED)
    names = (*needs, *_OPTIONAL) if "ST" in stages else ("price_rule",) if "LT" in stages and sheets.get("RAGNAROK_SimOutlooks") else ()
    for name in names:
        for e in entries:
            if e.stage in ("LT", OPEN):
                step = step_row(e, "check", settings)
                found.attempt(lambda name=name, step=step: market_value(sheets, name, step, choices(name), needed=_must(sheets, name, step, settings)))  # type: ignore[misc]
                if "ST" in simulated(settings):
                    found.attempt(lambda e=e: day_rules.read(sheets.get("RAGNAROK_SimMarket", []), pd.Timestamp(f"{e.start[:10]}"), priced=False))  # type: ignore[misc]
                if not any(p.startswith("RAGNAROK_SimContracts") for p in found.problems):  # a cell that is blank or does not fit is said already
                    found.attempt(lambda e=e: in_force(sheets, e.year, settings.get("policy")))  # type: ignore[misc]
                found.attempt(lambda e=e: check_year(sheets, e.year))  # type: ignore[misc]
                found.attempt(lambda e=e: _tariffs(sheets, e.year))  # type: ignore[misc]
    if "ST" in simulated(settings) and (day := next((e for e in entries if e.stage == "ST"), None)):
        found.attempt(lambda: _without_offer(sheets, settings, step_row(day, "check", settings), found))
    for r in sheets.get("RAGNAROK_SimMarket", []):
        if r.get("name") in ("offers_published", "offers_published_after_days") and "ST" in simulated(settings):
            other = "offers_published" if r["name"] == "offers_published_after_days" else "offers_published_after_days"
            there = other == "offers_published" or any(x.get("name") == other for x in sheets["RAGNAROK_SimMarket"])  # the wait has a check of its own
            rows = [{"name": other, "value": "yes" if other == "offers_published" else 1}] if there else []
            found.attempt(lambda r=r, rows=rows: published_after({"RAGNAROK_SimMarket": [*rows, r]}, "9999-12-31"))  # type: ignore[misc]
    _grid_and_tariffs(sheets, settings, entries, found)
    pool = next((r.get("value") for r in sheets.get("RAGNAROK_SimMarket", []) if r.get("name") == "buyer"), None)
    if pool and (_with_companies(sheets, settings) or sheets.get("RAGNAROK_SimActors")) and pool not in {r.get("actor") for r in sheets.get("RAGNAROK_SimActors", [])}:
        found.problems.append(f"RAGNAROK_SimMarket: buyer {pool} is not in RAGNAROK_SimActors")
    policy = settings.get("policy")
    sets = {str(r.get("policy")) for r in sheets.get("RAGNAROK_SimPolicies", [])}
    for table in ("RAGNAROK_SimPolicyRules", "RAGNAROK_SimPolicyPairs", "RAGNAROK_SimPolicyLimits"):
        found.notes += [f"{table}, row {i}: policy {r['policy']} has no row in RAGNAROK_SimPolicies, so the row does nothing"
                        for i, r in enumerate(sheets.get(table, []), start=1) if not is_blank(r.get("policy")) and str(r["policy"]) not in sets]
    _shapes(sheets, settings, entries, found)
    if policy and not rows_of_set(sheets, policy):
        found.problems.append(f"policy: {policy} is not in RAGNAROK_SimPolicies")
    elif policy and (rows := found.attempt(lambda: acting(sheets, policy))) is not None:
        wrong, said = found.attempt(lambda: policy_choice.problems(sheets, policy, [e.year for e in entries if e.stage == "LT"])) or ([], [])
        found.problems += [p for p in wrong if p not in found.problems]
        found.notes += said
        found.problems += _policy_values(rows)
        if not rows:
            found.notes.append(f"policy: every row of {policy} in RAGNAROK_SimPolicies is off (active), so it changes nothing")
        if wrong := faults(sheets, rows):
            found.problems += wrong.values()
        else:
            for year in dict.fromkeys(e.year for e in entries):
                found.problems += [t for t in found.attempt(lambda year=year: ties(sheets, policy, year)) or [] if t not in found.problems]  # type: ignore[misc]
                found.problems += [t for t in found.attempt(lambda year=year: lacking_certificates(sheets, policy, year)) or [] if t not in found.problems]  # type: ignore[misc]
                found.problems += [t for t in found.attempt(lambda year=year: lacking_carbon(sheets, policy, year)) or [] if t not in found.problems]  # type: ignore[misc]
    years = {}
    for e in entries:
        if "ST" not in stages:
            break
        y = years.setdefault(str(e.year), {"days": 0, "standFor": 0.0, "daysInYear": 366 if calendar.isleap(e.year) else 365})
        if e.stage == "ST":
            y["days"] += e.days
            y["standFor"] += e.weight * e.days
    for year, y in years.items():
        if like := stand_in(settings, int(year)):
            y["runAs"] = like
            found.notes.append(f"{year} is not run: LT does not decide in it, and the payments and results of the days of {like} stand for its own. Plants come into "
                               "service and retire, and fixed cost, building and loans are paid, by its own date")
        elif abs(y["standFor"] - y["daysInYear"]) > 1e-9:
            found.notes.append(f"{year}: {y['days']} simulated days stand for {y['standFor']:g} of its {y['daysInYear']} days, so energy, money and use of the "
                               "year are for those days, and yearly costs are for the whole year")
    if "ST" in stages:
        _hours(sheets, entries, settings, found)
    for i, r in enumerate(sheets.get("generators", []) if "ST" in stages else [], start=1):
        if not is_blank(r.get("name")) and is_blank(r.get("marginal_cost")) and r["name"] not in (sheets.get("generators-marginal_cost") or [{}])[0]:
            found.notes.append(f"generators, row {i}: marginal_cost of {r['name']} is blank and counts as 0")
    if sheets.get("RAGNAROK_SimPolicies") and not policy:
        found.notes.append("RAGNAROK_SimPolicies has rows, but policy is not set, so none is applied")
    counts = {s: sum(e.stage == s for e in entries) for s in STAGES}
    length, unit = period(settings)
    _timing(sheets, settings, found)
    optimised_check.check(sheets, settings, entries, found)
    return {"total": len(entries), **counts, "years": years, "period": {"every": length, "unit": unit},
            "plan": [{"step": e.number, "stage": e.stage, "start": e.start, "end": e.end, "weight": e.weight} for e in entries if e.stage not in (END, OPEN)]}


def _shapes(sheets: Tables, settings: dict[str, Any], entries: list[Any], found: _Found) -> None:
    """Each shape a demand uses has a number for each snapshot of a simulated day."""
    used = {str(d["shape"]) for d in sheets.get("RAGNAROK_SimDemands", []) if not is_blank(d.get("shape"))}
    rows = sheets.get("RAGNAROK_SimShapes", [])
    for i, r in enumerate(rows, start=1):
        for name in sorted(used & r.keys()):
            value = found.attempt(lambda i=i, r=r, name=name: number("RAGNAROK_SimShapes", i, r, name))  # type: ignore[misc]
            if value is not None and value < 0:
                found.problems.append(f"RAGNAROK_SimShapes, row {i}: {name} is {value:g}; it must be at least 0")
    if not used or not rows:
        return
    for year in dict.fromkeys(e.year for e in entries if e.stage == "ST"):
        of_year = year_sheets({k: sheets.get(k, []) for k in ("snapshots", "RAGNAROK_SimShapes")}, year, settings.get("seriesYear"))
        there, days = {str(r["snapshot"]) for r in of_year["RAGNAROK_SimShapes"]}, [(e.start, e.end) for e in entries if e.stage == "ST" and e.year == year]
        lost = [t for r in of_year["snapshots"] if (t := str(r["snapshot"])) not in there and any(a <= t <= b for a, b in days)]
        if lost:
            found.problems.append(f"RAGNAROK_SimShapes: no row for {lost[0]}" + (f" and {len(lost) - 1} more snapshots" if len(lost) > 1 else ""))


def _policy_values(rows: list[tuple[int, Any]]) -> list[str]:
    """The values of the policies that act which their instrument cannot have."""
    out = []
    for i, r in rows:
        if str(r.get("instrument")) in instruments():
            try:
                policy_cell(str(r["instrument"]), r.get("value"), str(r.get("unit")))
            except ValueError as why:
                out.append(f"RAGNAROK_SimPolicies, row {i}: {why}")
    return out


def _grid_and_tariffs(sheets: Tables, settings: dict[str, Any], entries: list[Any], found: _Found) -> None:
    """What the finance of the grid, the lines, tariffs that follow cost and refunds miss, each only where a stage that runs reads it."""
    stages, policy = running(settings), settings.get("policy")
    if {"LT", "ST"} & set(stages):  # what stands is paid for in either
        found.problems += found.attempt(lambda: grid_lacks(sheets, "" if is_blank(policy) else str(policy), dict.fromkeys(e.year for e in entries))) or []
    if "ST" in stages:
        lost, said = found.attempt(lambda: tariffs_lack(sheets, policy)) or ([], [])
        found.problems += lost + (found.attempt(lambda: refunds_lack(sheets, policy)) or [])
        found.problems += _lines_without_cost(sheets, settings) if "LT" not in stages else []
        found.notes += said
    elif there := [t for t in ("RAGNAROK_SimTariffRules", "RAGNAROK_SimRefunds") if sheets.get(t)]:
        found.notes.append(f"{', '.join(there)}: without ST nobody knows what is used and earned, so no tariff follows cost and nothing is refunded")
    if "LT" not in stages:
        if sheets.get("RAGNAROK_SimLinePlan"):
            found.notes.append("RAGNAROK_SimLinePlan: LT is off, so no line is widened")
        return
    who = "yearly" if "LT" in optimised(settings) else decides_lines(settings.get("actors"))
    lost, said = found.attempt(lambda: lines_lack(sheets, who, dict.fromkeys(e.start[:10] for e in entries if e.stage in ("LT", OPEN)))) or ([], [])
    found.problems += lost
    found.notes += said


def _lines_without_cost(sheets: Tables, settings: dict[str, Any]) -> list[str]:
    """Owners whose lines a tariff has to cover, with no line that stands and no LT that would build one: their yearly cost is not known."""
    stand = {str(r.get("actor")) for r in [*sheets.get(STANDING, []), *opening_rows(sheets, "state_grid")]}
    return [f"{RULES}, row {i}: {r.get('seller')} covers the lines of {owner}, which have no yearly cost, because {STANDING} has no row of {owner} and LT, which builds lines, is off"
            for i, r in of_policy(sheets, RULES, settings.get("policy"), "seller").values() if "grid" in words(r.get("costs")) for owner in words(r.get("line_owners")) if owner not in stand]


def _timing(sheets: Tables, settings: dict[str, Any], found: _Found) -> None:
    """What the order, the look-ahead and the time steps do in this run, and time steps the snapshots cannot give."""
    stages, alone, solved = running(settings), pasa_alone(settings), optimised(settings)
    found.notes += optimised_check.timing(settings)
    if is_once(settings) and "ST" in stages:
        found.notes.append("order is once: LT decides all years before any day is run, so it sees no price, income or output of ST. It has the rows of "
                           f"{OPENING}seen, and the prices of {OUTLOOK_VALUES} or, where it has none, of the price outlook over the days of {OUTLOOK_DAYS}")
    for stage in stages:
        far = ahead(settings, stage)
        if stage in solved and stage != "ST":
            continue  # said above
        if stage == "LT" and (far or every(settings, stage) > 1):
            found.notes.append(f"LT looks at {far + every(settings, stage)} years: the last day is given to the finance part, the price outlook and the actors (look_to of "
                               "the step). It changes a decision only where one of them reads it; no rule of the power pack does so now")
        elif stage == "PASA" and far and not alone:
            found.notes.append("timing of PASA, ahead: has no effect, because PASA follows LT or MT; state it for MT")
        elif stage == "MT" and far:
            found.notes.append(f"timing of MT, ahead: PASA looks at {far} months after those that are decided, with the outages decided so far" if "PASA" in stages else
                               "timing of MT, ahead: only the last snapshot is given to the actors (look_to of the step), because PASA does not run")
        elif stage == "ST" and far and any(r.get("name") == "lookahead_hours" for r in sheets.get("RAGNAROK_SimMarket", [])):
            found.notes.append("timing of ST, ahead, and lookahead_hours of RAGNAROK_SimMarket are both stated; the longer one counts")
    if "PASA" in stages and "PASA" not in solved and not alone and "every" in settings.get("timing", {}).get("PASA", {}):
        found.notes.append("timing of PASA, every: has no effect, because PASA follows LT or MT")
    used: dict[float, list[str]] = {}
    for stage in stages:
        if hours := step_hours(settings, stage):
            used.setdefault(hours, []).append(stage)
        if stage in solved:
            continue
        if stage == "MT" and hours and "PASA" not in stages:
            found.notes.append("timing of MT, hours: has no effect, because only PASA reads hours in it, and PASA does not run")
        if stage == "LT" and hours and "ST" in stages and not is_once(settings):
            found.notes.append("timing of LT, hours: " + ("counts for PASA" if "PASA" in stages else "has no effect") + "; finance and the price outlook use the time steps of ST, "
                               "because they read its prices")
    for hours, by in used.items():
        said = found.attempt(lambda hours=hours, by=by: _coarser_peak(sheets, settings, hours, by))  # type: ignore[misc]
        if said:
            found.notes.append(said)


def _coarser_peak(sheets: Tables, settings: dict[str, Any], hours: float, stages: list[str]) -> str | None:
    """What longer time steps do to the highest demand of the first year."""
    first, base = settings["fromYear"], settings.get("seriesYear")
    peaks = []
    for year in range(first, settings["toYear"] + 1):
        fine = year_sheets(sheets, year, base)
        try:
            coarse = coarser(fine, hours)
        except ValueError as exc:
            raise ValueError(f"timing of {', '.join(stages)}, hours: {exc}") from None
        if year == first:
            if len(coarse["snapshots"]) == len(fine["snapshots"]):
                return None
            peaks = [_peak(t, year) for t in (fine, coarse)]
        if base:
            break  # every year has the same series
    before, after = peaks
    share = f" ({after / before - 1:+.1%})" if before else ""
    return (f"timing of {', '.join(stages)}, hours: every series is the mean over {hours:g} h, weighted by hours. Energy stays, and a peak or a low that is shorter is lost: the "
            f"highest demand of {first} is {after:g} MW instead of {before:g} MW{share}")


def _peak(tables: Tables, year: int) -> float:
    """The highest demand of a year (MW): the actors' before anything is moved, and the sheet ``loads``."""
    rows = tables["snapshots"]
    total = dict.fromkeys((str(r["snapshot"]) for r in rows), 0.0)
    step = {"step": 0, "stage": "LT", "start": rows[0]["snapshot"], "end": rows[-1]["snapshot"]}
    for use in (base_demand(tables, step, Shapes(tables, year)) if tables.get("RAGNAROK_SimDemands") else {}).values():
        for t, mw in use.items():
            total[t] += mw
    series = tables.get("loads-p_set") or []
    varies = set(series[0]) if series else set()
    for load in tables.get("loads", []):
        for t in total if str(load.get("name")) not in varies and not is_blank(load.get("p_set")) else ():
            total[t] += float(load["p_set"])
    for r in series:
        total[str(r["snapshot"])] += sum(float(v) for k, v in r.items() if k != "snapshot" and not is_blank(v))
    return max(total.values())


def _storage(sheets: Tables, settings: dict[str, Any], found: _Found) -> None:
    """Storage that must end each window as it began cannot carry its level from day to day."""
    who = [s for s in running(settings) if s == "ST" or (s == "MT" and s in optimised(settings))]
    if not who:
        return
    flags: dict[tuple[str, str], int] = {}
    for c in make_noncyclic(sheets)[1]:
        flags[c["sheet"], c["attribute"]] = flags.get((c["sheet"], c["attribute"]), 0) + 1
    for (sheet, column), rows in flags.items():
        found.problems.append(
            f"{sheet}, column {column}: true in {rows} row(s), but {' and '.join(who)} carries the level of storage from one window to the next. "
            "Set it to false, or run the step 'Make non-cyclic for rolling' (Forge, Operations)")


def _loads_too(sheets: Tables, found: _Found) -> None:
    """The sheet ``loads`` and the demands of the actors are both served, which counts twice when one is a copy of the other."""
    loads, demands = len(sheets.get("loads") or []), len(sheets.get("RAGNAROK_SimDemands") or [])
    if loads and demands:
        found.notes.append(f"loads has {loads} row(s) and RAGNAROK_SimDemands {demands}: both are served, one on top of the other. If they are the same use, empty one of them")


def _hours(sheets: Tables, entries: list[Any], settings: dict[str, Any], found: _Found) -> None:
    """Days whose snapshots do not add up to 24 hours."""
    hours: dict[str, float] = {}
    for i, r in enumerate(sheets["snapshots"], start=1):
        value = found.attempt(lambda i=i, r=r: number("snapshots", i, r, "generators", blank=1.0))  # type: ignore[misc]
        day = str(r.get("snapshot"))[:10]
        hours[day] = hours.get(day, 0.0) + (value or 0.0)
    base = settings.get("seriesYear")
    days = [f"{base:04d}{d[4:]}" if base else d for e in entries if e.stage == "ST" for d in days_in({"start": e.start, "end": e.end})]
    odd = [d for d in dict.fromkeys(days) if d in hours and abs(hours[d] - 24) > 1e-6]
    if odd:
        found.notes.append(f"snapshots: column generators gives {hours[odd[0]]:g} hours for {odd[0]}" + (f" and {len(odd) - 1} more days do not have 24 either" if len(odd) > 1 else ""))


def _built(sheets: Tables) -> dict[str, float]:
    """MW each project has when the run begins."""
    own = [{**a, "mw": number("state_assets", i, a, "mw")} for i, a in enumerate(opening_rows(sheets, "state_assets"), start=1)
           if a["status"] != "retired" and not is_blank(a.get("project"))]
    return {p: mw_used(p, own) for p in dict.fromkeys(a["project"] for a in own)}


def _adequacy(sheets: Tables, settings: dict[str, Any], found: _Found) -> None:
    """The rules of PASA in every year, what it looks at, and who is asked when it finds a shortage."""
    if missing(settings) or not sheets.get("snapshots"):
        return
    stages = running(settings)
    said: dict[str, None] = {f"PASA looks at {looked_at(stages)}": None}
    asked = [s for s in deciding(settings) if s != "ST"]
    actors = {r.get("actor") for r in sheets.get("RAGNAROK_SimActors", [])}
    for year in range(settings["fromYear"], settings["toYear"] + 1):
        step = {"start": f"{year:04d}-01-01"}
        rules = found.attempt(lambda step=step: pasa_rules(sheets, step))  # type: ignore[misc]
        if rules is not None and rules.regions is None:
            names = {str(b.get(rules.column or "name")) for b in sheets.get("buses", []) if not is_blank(b.get(rules.column or "name"))}
            said[f"PASA: {'each bus is a region' if rules.column is None else f'the values of {rules.column} in buses are the regions'}: {len(names)} region(s), so "
                 f"2^{len(names)} - 1 cuts between them for every snapshot. One more region doubles the work; pasa_region_column or pasa_regions in "
                 "RAGNAROK_SimMarket makes fewer"] = None
        if not asked:
            who = "nobody decides in LT or MT" if {"LT", "MT"} & set(stages) else "neither LT nor MT runs"
            said[f"PASA: {who}, so a shortage is reported and nobody is asked about it"] = None
            continue
        operator = found.attempt(lambda step=step: market_value(sheets, "operator", step, needed=False))  # type: ignore[misc]
        if operator is None:
            said["PASA: no operator is named in RAGNAROK_SimMarket, so a shortage is reported and nobody is asked about it"] = None
        elif operator not in actors:
            problem = f"RAGNAROK_SimMarket: operator {operator} is not in RAGNAROK_SimActors"
            found.problems += [problem] if problem not in found.problems else []
        elif settings.get("actors") == pack.NAME and not any(operator in deciders(sheets, *k) for k in (("LT", "retire"), ("LT", "build"), ("MT", "outage")) if k[0] in asked):
            said[f"PASA: operator {operator} has no active rule in RAGNAROK_SimRules for retire, build (LT) or outage (MT), so a shortage is only reported"] = None
    found.notes += said


def _connections(sheets: Tables, there: dict[str, bool], settings: dict[str, Any], found: _Found) -> None:
    stages = running(settings)
    for name in needed_parts(stages, optimised(settings)):
        if not there[name]:
            found.problems.append(f"{name}: the part is not connected")
    actors = settings.get("actors") if deciding(settings) else None
    if actors and not there.get(f"actors.{actors}"):
        found.problems.append(not_connected(actors))
    elif actors == pack.NAME:
        _rules(sheets, settings, found)
    if not there["finance"]:
        found.notes += ["finance: not connected; a decision to build or retire stops the run"] if "LT" in stages else []
    elif settings.get("fromYear") and sheets.get("RAGNAROK_SimProjects") and stages:
        found.attempt(lambda: _prices(sheets, settings, stages, there["outlook"], found))
        found.attempt(lambda: _blanks(sheets, settings, found))
    if "PASA" not in stages:
        pass
    elif not there["pasa"]:
        found.notes.append("PASA: not connected; adequacy is not checked")
    else:
        _adequacy(sheets, settings, found)
    if actors == TABLE:
        found.notes.append(f"decisions come from the sheet {OPENING}decisions; a step without rows decides nothing")
        _stated_decisions(sheets, settings, found)


def _stated_decisions(sheets: Tables, settings: dict[str, Any], found: _Found) -> None:
    """What can be known of the stated decisions before the run: the step they are for, who decides what, and the thing it is about."""
    if missing(settings) or not sheets.get("snapshots"):
        return
    rows, entries = found.attempt(lambda: opening_rows(sheets, "decisions")) or [], found.attempt(lambda: plan(sheets, settings)) or []
    asked = {e.number: e.stage for e in entries if e.stage in KINDS and e.stage in simulated(settings)}

    def names(*of: tuple[str, str]) -> set[str]:
        return {str(r[c]) for table, c in of for r in sheets.get(table, []) if not is_blank(r.get(c))}

    actors, projects, demands = names(("RAGNAROK_SimActors", "actor")), names(("RAGNAROK_SimProjects", "project")), names(("RAGNAROK_SimDemands", "demand"))
    sites = names(("RAGNAROK_SimSites", "site"))
    plants = projects | names(*((s, "name") for s in ASSET_SHEETS), (f"{OPENING}state_assets", "asset"))
    subjects = {"build": (projects, "RAGNAROK_SimProjects"), "apply": (projects, "RAGNAROK_SimProjects"), "sign": (names(("RAGNAROK_SimContracts", "contract")), "RAGNAROK_SimContracts"),
                "open_site": (sites, "RAGNAROK_SimSites"), "close_site": (sites, "RAGNAROK_SimSites"), "expand_line": (names(("RAGNAROK_SimLines", "line")), "RAGNAROK_SimLines"),
                **dict.fromkeys(("annual_demand", "monthly_demand", "demand", "sell_reduction"), (demands, "RAGNAROK_SimDemands")),
                **dict.fromkeys(("offer", "retire", "outage"), (plants, "the plants and projects"))}
    for i, r in enumerate(rows, start=1):
        where, stage = f"{OPENING}decisions, row {i}", asked.get(float(r["step"]))
        if stage is None:
            found.notes.append(f"{where}: step {r['step']} is no step of this run in which somebody decides, so the row does nothing")
            continue
        if r["actor"] not in actors:
            found.problems.append(f"{where}: {r['actor']} is not in RAGNAROK_SimActors")
        if r["kind"] not in KINDS[stage]:
            found.problems.append(f"{where}: kind is {r['kind']!r}; {stage} decides {', '.join(KINDS[stage])}")
            continue
        units = KINDS[stage][r["kind"]]
        if units is not None and unit_of(r["unit"]) not in units:
            found.problems.append(f"{where}: unit is {r['unit']!r}, not {' or '.join(units)}")
        if stage == "LT" and not is_blank(r.get("time")) and not str(r["time"])[:4].isdigit():
            found.problems.append(f"{where}: time is {r['time']!r}; it must be a year")
        known, sheet = subjects.get(r["kind"], (None, ""))
        if known is not None and str(r["subject"]) not in known:
            found.problems.append(f"{where}: {r['subject']} is not in {sheet}")
        if r["kind"] == "demand" and not is_blank(r.get("place")) and r["place"] not in sites:
            found.problems.append(f"{where}: {r['place']} is not in RAGNAROK_SimSites")


def looked_at(stages: Collection[str]) -> str:
    """The periods PASA looks at in a run of these stages."""
    months = "each month that has a simulated day, after the decisions of MT" if "ST" in stages else "each month that has snapshots, after the decisions of MT"
    out = ["every snapshot of each year in which LT decides, after its decisions"] if "LT" in stages else []
    out += [months] if "MT" in stages else []
    return " and ".join(out) or "every snapshot of each year, with the fleet and the outages the project states"


def _blanks(sheets: Tables, settings: dict[str, Any], found: _Found) -> None:
    """What the finance of a project needs because of its loan, its policy or its contracts, and is blank: of what LT may build, and of what waits to begin."""
    if missing(settings) or not sheets.get("snapshots"):
        return
    solved, there = "LT" in optimised(settings), _built(sheets)
    policy = "" if is_blank(settings.get("policy")) else str(settings["policy"])
    if solved and settings_of(sheets).word("project_cost") != "policy":
        policy = ""
    states = {name: opening_rows(sheets, name) for name in ("state_assets", "state_awards")}
    states["state_assets"] = states["state_assets"] or assets_of(sheets)
    waiting = {str(a.get("project") or a["asset"]) for a in states["state_assets"] if a["status"] == "waiting"}
    free = {str(p["project"]) for i, p in enumerate(sheets["RAGNAROK_SimProjects"], start=1)
            if number("RAGNAROK_SimProjects", i, p, "max_mw") > there.get(str(p["project"]), 0.0)}
    decided: dict[int, set[str]] = {}
    for e in plan(sheets, settings):
        if e.stage in ("LT", OPEN):
            decided.setdefault(e.year, set()).update(waiting, free if e.stage == "LT" else ())
    for year, projects in decided.items():
        if projects:
            tables = year_sheets(sheets, year, settings.get("seriesYear")) | states
            found.problems += [t for t in policy_choice.blanks(tables, policy, year, projects, choose=not solved) if t not in found.problems]
            if year == settings["fromYear"] or "ST" not in running(settings) or is_once(settings):  # later years have the price that was found
                gaps = without_price(tables, year, projects)
                if solved:
                    gaps = [f"{t}. An optimised LT does not read it, but a loan is sized with it: the run stops if LT begins to build a project with certificates then" for t in gaps]
                into = found.notes if solved else found.problems
                into += [t for t in gaps if t not in into]


def _prices(sheets: Tables, settings: dict[str, Any], stages: tuple[str, ...], outlook: bool, found: _Found) -> None:
    """The prices LT looks at, and those that size the loans of plants that wait to be built."""
    first, last, there = int(settings["fromYear"]), int(settings.get("toYear", settings["fromYear"])), _built(sheets)
    works_out = outlook and bool(sheets.get(OUTLOOK_DAYS))

    def days(year: int) -> list[str]:
        """What is wrong with the stated days of the price outlook, if one is needed in ``year``."""
        if not works_out or missing(settings) or not sheets.get("snapshots"):
            return []
        assets = opening_rows(sheets, "state_assets") or assets_of(sheets)
        return lacking_days(year_sheets(sheets, year, settings.get("seriesYear")) | {"state_assets": assets}, year, ())

    if "LT" not in simulated(settings):
        # Nobody decides by a price. It sizes the loans: of what waits to be built, and of what an optimised LT begins.
        solved = "LT" in stages
        rows = [a for a in opening_rows(sheets, "state_assets") if a["status"] == "waiting"] if not solved else [{"asset": "", **p} for p in sheets["RAGNAROK_SimProjects"]]
        debt = {str(f.get("finance")) for f in sheets.get("RAGNAROK_SimFinance", []) if not is_blank(f.get("max_debt_share")) and float(f["max_debt_share"]) > 0}
        borrow = {str(p["project"]) for p in sheets["RAGNAROK_SimProjects"] if str(p.get("finance")) in debt}
        only = {str(a.get("project") or a["asset"]) for a in rows} & borrow
        if only and (gaps := lacking(sheets, first, there, only=only)):
            asked = lacking(sheets, first, there, only=only, outlook=True) if works_out else gaps
            if solved:
                found.notes += [f"{text}. An optimised LT does not read it, but a loan is sized at it: the run stops if LT begins to build the project then" for text in asked]
            else:
                found.problems += [f"{text}. {OPENING}state_assets has it waiting, and its loan is sized at that price when it begins to be built" for text in asked]
            found.problems += days(first)
        return
    if without_row := without_outlook(sheets, first, there):
        found.notes.append(f"RAGNAROK_SimOutlooks has no row for {', '.join(without_row)}, so there is no expected price: a rule that reads it, or a loan, stops the run")
    if "ST" in stages and not is_once(settings):
        found.problems += lacking(sheets, first, there, outlook=works_out) + days(first)
        # ST gives the later years every price but a stated one. Whether a project is still to be built then is not known yet, so it is said and not refused.
        for year in range(first + every(settings, "LT"), last + 1, every(settings, "LT")):
            found.notes += [f"{text}. The run stops there if the project can still be built" for text in lacking(sheets, year, there, outlook=True)]
        return
    without: dict[int, dict[str, set[int]]] = {}
    for year in range(first, last + 1, every(settings, "LT")):
        for name, y, _, _ in unstated(sheets, year, there, outlook=works_out):
            without.setdefault(year, {}).setdefault(name, set()).add(y)
        found.problems += [t for t in days(year) if t not in found.problems]
    if without:
        said = "; ".join(f"for decisions in {year}: {', '.join(f'{n} in ' + ', '.join(map(str, sorted(y))) for n, y in names.items())}" for year, names in without.items())
        found.notes.append(f"LT: no expected price is available, because {'ST runs after it' if 'ST' in stages else 'ST does not run'} and {OUTLOOK_VALUES} (columns applies_to, year and price) has no row {said}. "
                           "LT gives the WACC and the needed price of these projects; a rule that reads the expected price leaves them out, and a plant "
                           "that begins to be built with a loan stops the run, because its loan is sized at that price"
                           + ("" if works_out else f". State the prices there, or state days in {OUTLOOK_DAYS}, and the price of the start-up year is worked out from the "
                              "costs of the plants (not for a project whose price in RAGNAROK_SimOutlooks is stated)"))


def _in_place(sheets: Tables, settings: dict[str, Any], there: dict[str, bool], found: _Found) -> None:
    """What the later stages take in the place of a stage that is off."""
    stages = running(settings)
    if missing(settings):
        return
    first, last = settings["fromYear"], settings["toYear"]
    if "LT" not in stages:
        rows = found.attempt(lambda: opening_rows(sheets, "state_assets")) or []
        due = [f"{a['asset']} {said} in {int(a[c])}" for a in rows for c, said, status in (("online_year", "comes into service", "building"), ("retire_year", "retires", None))
               if not is_blank(a.get(c)) and int(a[c]) <= last and a["status"] in ((status,) if status else ("building", "running", "mothballed"))]
        waits = [str(a["asset"]) for a in rows if a["status"] == "waiting"]
        found.notes.append(f"LT does not run: nobody decides to build or to retire. The fleet is the one of {OPENING if rows else 'the component sheets, without '}"
                           f"{'state_assets' if rows else OPENING + 'state_assets'}; " + (f"on their date {', '.join(due)}" if due else "nothing in it is due")
                           + (f"; {', '.join(waits)} wait to be built and begin in their turn" if waits else ""))
    if "MT" not in stages and {"PASA", "ST"} & set(stages):
        years = [str(y) for y in range(first, last + 1)]
        rows = [r for r in sheets.get(SCHEDULE, []) if not is_blank(r.get("start"))]
        within = {y: sum(str(r["start"])[:4] <= y <= str(r.get("end") or r["start"])[:4] for r in rows) for y in years}
        found.notes.append("MT does not run: nobody decides an outage or the use of a month. Outages are the rows of "
                           f"{SCHEDULE} on their own dates ({', '.join(f'{n} in {y}' for y, n in within.items())}), and the use is that of the yearly energy and its shape")
    if "ST" not in stages:
        found.notes.append("ST does not run: no day is dispatched, so there are no prices, no dispatch and no income of a company, and the balances stay as they are stated")
        if "MT" in simulated(settings):
            found.notes.append(f"MT without ST: nobody works out what a plant earned in earlier months; a rule that reads it finds the rows of {OPENING}seen only")
