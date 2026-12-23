"""The clock: one call of :meth:`Simulation.advance` does the next step of the plan. It reads and writes no file.

LT: finance (what fell due, prices for the actors), actors, finance again with their decisions, PASA. MT: actors, PASA. ST: actors, dispatch,
ledger. End of the year: ledger with the year's LT step. A step that fails leaves the state as it was.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .. import policy_choice
from ..exchange import (
    WRITES,
    ExchangeError,
    Row,
    Tables,
    definitions,
    is_blank,
    run_part,
)
from ..exchange import check as check_table
from ..exchange.demands import Shapes
from ..exchange.lookups import market_value, number, window
from ..exchange.policy_instruments import SHEET as POLICIES
from ..exchange.policy_instruments import switched_on
from . import answer, apply, seen
from .calendar import END, Entry, plan, step_row, year_sheets
from .parts import Parts
from .state import merge_memory, opening, opening_rows, state_tables

_log = logging.getLogger("pypsa_gui.market_clock")

#: Sheets the actors get besides the states, ``step`` and ``seen``. Series, plants and results are not among them.
ACTOR_SHEETS = ("RAGNAROK_SimActors", "RAGNAROK_SimRules", "RAGNAROK_SimRuleValues", "RAGNAROK_SimSites", "RAGNAROK_SimDemands", "RAGNAROK_SimMoves",
                "RAGNAROK_SimProjects", "RAGNAROK_SimFinance", "RAGNAROK_SimContracts", "RAGNAROK_SimPolicies", "RAGNAROK_SimMarket",
                "RAGNAROK_SimRuleDocuments")
#: Sheets they get besides where they choose among policies.
_CHOICE_SHEETS = ("RAGNAROK_SimPolicyRules", "RAGNAROK_SimPolicyPairs", "RAGNAROK_SimPolicyLimits")
CONTRACTS = "RAGNAROK_SimContracts"
#: Results of the dispatch and the ledger that a run keeps for a day.
_OF_A_DAY = tuple(t for part in ("market_dispatch", "market_ledger") for t in WRITES[part] if definitions()[t]["part"] != "state")
#: ``(first year, last year) -> prices, dispatch and step`` (the days with their weights): what a finance part looks back at.
History = Callable[[int, int], Tables]


@dataclass
class Done:
    """What a step left: result tables, how it stands in the plan, and remarks."""

    index: int
    entry: Entry
    results: Tables
    notes: list[str] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)


class Simulation:
    """A run in memory. ``state`` is JSON; a new object with the same sheets, settings and state goes on exactly where it was."""

    def __init__(self, sheets: Tables, settings: dict[str, Any], parts: Parts, run: str, state: dict[str, Any] | None = None,
                 history: History | None = None) -> None:
        self._sheets, self._settings, self._parts, self._run = sheets, settings, parts, run
        self._history = history or (lambda first, last: {})
        self.plan = plan(sheets, settings)
        self.state = state or opening(sheets)
        self._opening_seen = opening_rows(sheets, "seen")
        self._year: tuple[int, Tables, Shapes] | None = None

    @property
    def finished(self) -> bool:
        return self.state["next"] >= len(self.plan)

    def advance(self) -> Done:
        """Do the next step and move the state on."""
        index = self.state["next"]
        entry = self.plan[index]
        done = Done(index, entry, {})
        state = {**self.state, "tables": dict(self.state["tables"]), "next": index + 1}
        try:
            {"LT": self._year_begins, "MT": self._month, "ST": self._day, END: self._year_ends}[entry.stage](entry, state, done)
        except ExchangeError as exc:
            raise ExchangeError(f"{entry.stage} {entry.start[:10]} (step {entry.number}): {exc}") from exc
        fresh = [n for n in done.notes if n not in state["notes"]]
        state["notes"] = state["notes"] + [n for n in fresh if n.startswith("no ")]
        done.notes = fresh
        self.state = state
        _log.info("market run: %s %s, %s", entry.stage, entry.start[:10], {k: len(v) for k, v in done.results.items()})
        return done

    # tables

    def _of_year(self, year: int) -> tuple[Tables, Shapes]:
        """The sheets of a year, and its shapes as the demands of the run use them."""
        if self._year is None or self._year[0] != year:
            sheets = year_sheets(self._sheets, year, self._settings.get("seriesYear"))
            self._year = (year, sheets, Shapes(sheets, year))
        return self._year[1], self._year[2]

    def _tables(self, entry: Entry, state: dict[str, Any], step: Row) -> Tables:
        """Everything a part may read, before anyone was asked."""
        return self._of_year(entry.year)[0] | state["books"] | state["tables"] | {"step": [step]}

    def _part(self, name: str, run: Any, tables: Tables, step: Row, state: dict[str, Any]) -> Tables:
        """Call a part; its states replace the old ones, and its results are returned."""
        given = run_part(name, run, tables, step)
        for table in state_tables():
            if table in given:
                state["tables"][table] = tables[table] = given[table]
        return given

    def _show(self, tables: Tables, step: Row, entry: Entry, state: dict[str, Any], more: list[Row]) -> list[Row]:
        first = self._opening_seen if entry.year == self._settings["fromYear"] else []
        own = seen.gather(tables, step, state["past"], first, self._of_year(entry.year)[1], state["monthly"])
        if any(r["name"] == "under_construction" for r in more):
            own = [r for r in own if r["name"] != "under_construction"]
        rows = own + more
        check_table("seen", rows)
        seen.check(tables, step, rows)
        return rows

    def _ask(self, tables: Tables, step: Row, more: Tables | None = None) -> Tables:
        return run_part("actors", self._parts.actors, self._for_actors(tables, step) | (more or {}), step)

    def _for_actors(self, tables: Tables, step: Row) -> Tables:
        """What the actors get: their sheets, the states, ``step`` and ``seen``, and nothing else.

        For a year also the buses with their regions; for a day its snapshots with their hours, and the bus of each generator. Costs and series stay out.
        """
        names = (*ACTOR_SHEETS, *state_tables(), "step", "seen")
        given = {n: tables.get(n, []) for n in names} | {"step": [step]}
        if step["stage"] == "LT" and "policy_options" in tables:
            given |= {n: tables[n] for n in (*policy_choice.OFFERED, *_CHOICE_SHEETS) if n in tables}
        else:  # nothing to choose: they get what they always got
            given = {n: rows for n, rows in given.items() if n not in policy_choice.STATES}
        given[POLICIES] = switched_on(given[POLICIES])  # a rule of the user may read them
        if step["stage"] == "LT":
            given["buses"] = tables.get("buses", [])  # which region a project is in
        if step["stage"] == "ST":
            given["snapshots"] = [{"snapshot": t, "generators": h} for t, h in window(tables, step)]
            given["generators"] = [{"name": g["name"], "bus": g["bus"]} for g in tables.get("generators", [])]
            if not seen.first_prices(tables["seen"]):  # still listed, so that the rows of the table keep their numbers
                given["RAGNAROK_SimRules"] = [r | {"active": False} if (r.get("stage"), r.get("decision")) == ("ST", "demand") else r
                                              for r in given["RAGNAROK_SimRules"]]
        return given

    def _check(self, tables: Tables, step: Row, decisions: list[Row], state: dict[str, Any], entry: Entry, ruler: str | None = None) -> list[Row]:
        return answer.check(tables | {"decisions": decisions}, step, decisions, self._of_year(entry.year)[1], state["monthly"], ruler)

    def _remember(self, state: dict[str, Any], tables: Tables, changed: list[Row]) -> None:
        state["tables"]["state_memory"] = tables["state_memory"] = merge_memory(state["tables"]["state_memory"], changed)

    # steps

    def _year_begins(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        step = step_row(entry, self._run, self._settings)
        state["standing"] = [d for d in state["standing"] if str(d["time"])[:4] >= f"{entry.year:04d}"]
        tables = self._tables(entry, state, step)
        prices: list[Row] = []
        if self._parts.finance is not None:
            tables |= self._history(entry.year - _years_back(tables), entry.year - 1)
            tables["step"] = [*tables.get("step", []), step]
            prices = self._part("project_finance", self._parts.finance, tables, step, state).get("seen", [])
        else:
            _nothing_to_carry(tables, entry.year, self._settings["fromYear"])
            done.notes.append("no finance part is connected: nothing can be built or retired, and no loan is taken")
        tables["seen"] = self._show(tables, step, entry, state, prices)
        if self._parts.finance is not None and policy_choice.asked(tables, step):
            tables |= run_part("policy_choice", lambda t, s: policy_choice.offer(t, s, self._parts.matcher), tables, step)
            tables["seen"] = policy_choice.open_to_applicants(tables, tables["seen"], tables["policy_options"])

        def carry_out(decisions: list[Row]) -> dict[str, Any]:
            wanted = [d for d in decisions if d["kind"] in (*apply.FINANCE, policy_choice.APPLY) and d["quantity"]]
            if self._parts.finance is None and wanted:
                raise ExchangeError(f"decisions: {wanted[0]['actor']}, {wanted[0]['kind']} of {wanted[0]['subject']}: no finance part is connected to carry it out")
            after = {**state, "tables": dict(state["tables"])}
            after["books"] = apply.yearly(state["books"], decisions, entry.year)
            if "policy_options" in tables or any(d["kind"] == policy_choice.APPLY for d in wanted):
                settled = policy_choice.settle(tables | after["books"], step, decisions, self._parts.matcher)
                found = run_part("policy_choice", lambda _tables, _step: settled.tables, tables, step)
                after["tables"] |= {n: found[n] for n in policy_choice.STATES}
                after["books"][CONTRACTS] += settled.contracts
                decisions = settled.decisions
                done.results = {n: rows for n, rows in found.items() if n not in policy_choice.STATES} | {n: tables.get(n, []) for n in policy_choice.OFFERED}
            if self._parts.finance is not None:
                self._part("project_finance", self._parts.finance, tables | after["tables"] | after["books"] | {"decisions": decisions}, step, after)
                after["books"][CONTRACTS] = policy_choice.with_plants(after["books"][CONTRACTS], after["tables"]["state_assets"], {str(c["contract"]) for c in self._sheets.get(CONTRACTS, [])})
            return after

        self._decide(entry, state, done, tables, step, carry_out)

    def _month(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        step = step_row(entry, self._run, self._settings)
        tables = self._tables(entry, state, step)
        tables["seen"] = self._show(tables, step, entry, state, [])

        def carry_out(decisions: list[Row]) -> dict[str, Any]:
            return {**state, "tables": dict(state["tables"]), "monthly": apply.monthly(state["monthly"], decisions, entry.month),
                    "standing": state["standing"] + apply.standing(decisions, entry.month)}

        self._decide(entry, state, done, tables, step, carry_out)

    def _decide(self, entry: Entry, state: dict[str, Any], done: Done, tables: Tables, step: Row, carry_out: Callable[[list[Row]], dict[str, Any]]) -> None:
        """Ask, check, carry out, and let PASA look at the result. When it is short the operator is asked once more, and only its answer counts."""
        given = self._ask(tables, step)
        decisions = given.get("decisions", [])
        self._check(tables, step, decisions, state, entry)
        self._remember(state, tables, given.get("state_memory", []))
        after = carry_out(decisions)
        short, looked = self._short(entry, after, step, decisions, done)
        operator = market_value(tables, "operator", step, needed=False) if short else None
        if short and operator is None:
            done.notes.append("no operator is named in RAGNAROK_SimMarket: nobody was asked about the shortage")
        if operator is not None:
            tables["seen"] = tables["seen"] + [{"actor": operator, "name": "capacity_short", "item": r.get("item"), "time": r["time"], "value": r["value"], "unit": "MW"}
                                               for r in short]
            check_table("seen", tables["seen"])
            seen.check(tables, step, tables["seen"])
            due = apply.due(state["standing"], entry.month) if entry.stage == "MT" else []
            again = self._ask(tables, step, {"decisions": self._placed(entry, after, step, decisions + due)})
            self._check(tables, step, [d for d in again.get("decisions", []) if d["actor"] == operator], state, entry, operator)
            before = decisions
            decisions, notes = apply.with_operator(decisions, again.get("decisions", []), operator)
            done.notes += notes or ([f"{operator} was asked about the shortage and changed nothing"] if decisions == before else [])
            self._remember(state, tables, [r for r in again.get("state_memory", []) if r["actor"] == operator])
            ruled = {r["subject"] for r in again.get("decisions", []) if r["actor"] == operator and r["kind"] == "outage"}
            state["standing"] = [d for d in state["standing"] if d not in due or d["subject"] not in ruled]
            done.notes += [f"{operator} replaced outage of {d['subject']} decided before by {d['actor']}" for d in due if d["subject"] in ruled]
            after = carry_out(decisions)
            short, second = self._short(entry, after, step, decisions, done, "still ")
            looked += second
        state.update(after)
        if entry.stage == "MT":
            state["short"] = [_short_text(r) for r in short]
        done.results |= {"decisions": decisions, "seen": tables["seen"]} | ({"pasa": looked} if looked else {})

    def _placed(self, entry: Entry, state: dict[str, Any], step: Row, decisions: list[Row]) -> list[Row]:
        """The decisions as the operator is shown them: an outage with the region PASA counts its plant in."""
        out = [d["subject"] for d in decisions if d["kind"] == "outage"]
        if not out or self._parts.places is None:
            return decisions
        where = self._parts.places(self._tables(entry, state, step) | {"decisions": state["standing"]}, step, out)
        return [d | {"place": where[d["subject"]]} if d["kind"] == "outage" else d for d in decisions]

    def _short(self, entry: Entry, state: dict[str, Any], step: Row, decisions: list[Row], done: Done, still: str = "") -> tuple[list[Row], list[Row]]:
        """What PASA says is short with the decisions in it, and all its rows."""
        if self._parts.pasa is None:
            done.notes.append("no PASA is connected: adequacy is not checked")
            return [], []
        new = [d for d in decisions if d["kind"] not in apply.STANDING]  # the others are in ``standing`` by now
        about = {"asked": 2 if still else 1, "time": f"{entry.year:04d}" if entry.stage == "LT" else entry.month}
        found = [about | r for r in self._parts.pasa(self._tables(entry, state, step) | {"decisions": new + state["standing"]}, step)]
        check_table("pasa", found)
        short = [r for r in found if number("pasa", 1, r, "value") > 0]
        done.notes += [f"PASA: {_short_text(r, still)}" for r in short]
        return short, found

    def _day(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        step, tables = self._morning(entry, state)
        if not seen.first_prices(tables["seen"]) and any((r.get("stage"), r.get("decision")) == ("ST", "demand") for r in tables.get("RAGNAROK_SimRules", [])):
            done.notes.append("no price of an earlier day: nobody is asked where to use power, and all demand stays as it is")
        given = self._ask(tables, step)
        decisions = given.get("decisions", [])
        tables = self._carry_out_day(entry, state, tables, step, decisions, given.get("state_memory", []))
        state["past"] = seen.record_day(state["past"], tables, step, entry.year)
        done.results = {"decisions": decisions} | {k: tables[k] for k in ("seen", "demand", *_OF_A_DAY) if k in tables}
        done.info = figures(tables, step)

    def _morning(self, entry: Entry, state: dict[str, Any]) -> tuple[Row, Tables]:
        """A day before anyone was asked: its step, and its tables with what is seen."""
        step = step_row(entry, self._run, self._settings)
        tables = self._tables(entry, state, step)
        tables["seen"] = self._show(tables, step, entry, state, [])
        return step, tables

    def _carry_out_day(self, entry: Entry, state: dict[str, Any], tables: Tables, step: Row, decisions: list[Row], memory: list[Row]) -> Tables:
        """Check, dispatch and settle a day. The new states go into ``state``; the tables with the results are returned."""
        demand = self._check(tables, step, decisions, state, entry)
        check_table("demand", demand)
        self._remember(state, tables, memory)
        tables = tables | {"decisions": decisions + state["standing"], "demand": demand}
        try:
            supply = self._part("market_dispatch", self._parts.dispatch, tables, step, state)
        except ExchangeError as exc:
            if not state.get("short"):
                raise
            raise ExchangeError(f"{exc} PASA found for this month: {'; '.join(state['short'])}") from exc
        for name in ("dispatch", "prices"):
            if name not in supply:
                raise ExchangeError(f"market_dispatch returned no {name}")
        tables |= supply
        return tables | self._part("market_ledger", self._parts.ledger, tables, step, state)

    # one day again and again, for whoever compares sets of decisions

    def ask_day(self) -> Tables:
        """What the actors get for the next step, which is a day. Nothing is decided and the state stays."""
        step, tables = self._morning(self._next_day(), self.state)
        return self._for_actors(tables, step)

    def try_day(self, decisions: list[Row]) -> Tables:
        """The next day as it would be with these decisions: its tables with ``demand``, dispatch, prices and ledger. The state stays."""
        entry = self._next_day()
        state = {**self.state, "tables": dict(self.state["tables"])}
        step, tables = self._morning(entry, state)
        return self._carry_out_day(entry, state, tables, step, [d | {"step": step["step"]} for d in decisions], [])

    def _next_day(self) -> Entry:
        entry = None if self.finished else self.plan[self.state["next"]]
        if entry is None or entry.stage != "ST":
            raise ExchangeError("the next step of the plan is no day")
        return entry

    def _year_ends(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        step = step_row(entry, self._run, self._settings)
        money = self._part("market_ledger", self._parts.ledger, self._tables(entry, state, step), step, state)
        done.results = {"ledger": money["ledger"]}


def _short_text(r: Row, still: str = "") -> str:
    """One shortage in words: where, how much, in which month, and what is used up."""
    out = f"{'the system' if is_blank(r.get('item')) else r['item']} is {still}{r['value']:g} MW short in {r['time']}"
    more = [f"most at {r['snapshot']}"] if not is_blank(r.get("snapshot")) else []
    more += [f"{r['mwh']:g} MWh"] if not is_blank(r.get("mwh")) else []
    more += [f"nothing more fits through {r['limits']}"] if not is_blank(r.get("limits")) else []
    return out + (f" ({', '.join(more)})" if more else "")


def figures(tables: Tables, step: Row) -> dict[str, Any]:
    """The mean prices of a day by place (blank = the whole system) and its use, to draw a run without reading its rows."""
    hours = dict(window(tables, step))
    total = sum(hours.values())
    price: dict[str, float] = {}
    for r in tables["prices"]:
        if r["name"] in ("smp", "zone"):
            place = "" if is_blank(r.get("place")) else str(r["place"])
            price[place] = price.get(place, 0.0) + r["value"] * hours[str(r["snapshot"])] / total
    return {"price": price, "use_mwh": sum(r["mw"] * hours[str(r["snapshot"])] for r in tables["demand"])}


def _years_back(tables: Tables) -> int:
    """How many years of results the outlooks of the finance part look at; last year at least."""
    rows = tables.get("RAGNAROK_SimOutlooks", [])
    return max([1, *(int(number("RAGNAROK_SimOutlooks", i, r, "years", blank=1)) for i, r in enumerate(rows, start=1))])


def _nothing_to_carry(tables: Tables, year: int, first: int) -> None:
    """Without a finance part a plant cannot come into service or retire and a loan cannot go on, so neither may be due."""
    for i, r in enumerate(tables["state_assets"], start=1):
        due = {"waiting": r.get("decided_year"), "building": r.get("online_year")}.get(r["status"], r.get("retire_year"))
        if r["status"] != "retired" and not is_blank(due) and int(due) <= year:
            raise ExchangeError(f"state_assets, row {i}: {r['asset']} is {r['status']} and due in {due}, and no finance part is connected")
    if year > first and any(number("state_loans", i, r, "balance") > 0 for i, r in enumerate(tables["state_loans"], start=1)):
        raise ExchangeError("state_loans: loans go on into a second year, and no finance part is connected")
