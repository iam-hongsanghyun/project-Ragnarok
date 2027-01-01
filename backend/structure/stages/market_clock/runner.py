"""The clock: one call of :meth:`Simulation.advance` does the next step of the plan. It reads and writes no file.

LT: finance (what fell due, prices for the actors), actors, finance again with their decisions, PASA, and the answer of the line owners. MT: actors, PASA. ST: actors, dispatch,
ledger. End of the year: ledger with the year's LT step. A step that fails leaves the state as it was.

A stage that does not run gives nothing, and the later ones take what the project states. Without LT the year is opened by finance alone, which
carries out what is due; without LT and MT PASA looks at each year in a step of its own; without ST no day is dispatched, so there is no income,
and the balances of the companies stay as they are stated.

With ``order`` = ``once`` the LT steps of all years come first. What each decided is kept in the state (``decided``), and the state goes back to where the run
began; every year then begins by taking its fleet, loans, payments, books and memory from there.

A stage that is optimised is solved in the place of asking the actors (:mod:`.optimised`): LT gives decisions of every year up to the next LT, and those of
a later year wait in the state (``coming``); PASA places the outages of a year when it begins; MT gives the plans that the days follow (``paths``); ST gives the
results of its days, which are settled one by one. Finance, the checks of the answers, the states and the ledger are the same.

A year that is not run (``years`` of the settings) has its own begin and end: plants come into service, retire and are paid for, and loans go on, by its own
date. Only what the days pay is not worked out: the ledger books the payments of the year that stands for it, and later steps see that year's results.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.exchange.demands import Shapes
from backend.app.hook_registry.table import use
from backend.market.market.companies.market_ledger import stand_in as books

from ..market_baseline import line_answer
from ..market_dispatch.limits import RUN_DAYS
from ..market_dispatch.supply import unheld
from ..market_optimise import settle
from . import answer, apply, optimised, seen
from .calendar import END, OPEN, Entry, moved, plan, step_row, year_sheets
from .parts import Parts
from .resolution import coarser
from .settings import STAGES, running, simulated, stand_in, step_hours
from .settings import optimised as optimised_in
from .state import merge_memory, opening, opening_rows, plant_links, state_tables

policy_choice = use("policy_choice.package")
WRITES = use("exchange.WRITES")
ExchangeError = use("exchange.ExchangeError")
definitions = use("exchange.definitions")
is_blank = use("exchange.is_blank")
run_part = use("exchange.run_part")
check_table = use("exchange.check")
PLANT_SHEETS = use("exchange.PLANT_SHEETS")
Plants = use("exchange.Plants")
days_in = use("exchange.days_in")
market_value = use("exchange.market_value")
number = use("exchange.number")
window = use("exchange.window")
POLICIES = use("support.SHEET")
switched_on = use("support.switched_on")
in_force = use("market_ledger.in_force")
name_projects = use("project_finance.name_projects")
is_held = use("project_finance.is_held")
start_years = use("project_finance.start_years")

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
#: What LT changes of the state; ``short`` is what PASA found after it.
_DECIDED = ("state_assets", "state_loans", "state_loan_payments", "state_grid", *policy_choice.STATES)
#: What a step that is no stage is called in a message.
APPLIED = "dispatch: "
SAID = {OPEN: "begin of", END: "end of"}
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
        # Where only chosen days are solved, a limit over a longer time is shared among them.
        self._run_days = [{"day": day, "weight": e.weight} for e in self.plan if e.stage == "ST" for day in days_in({"start": e.start, "end": e.end})] if settings.get("days") == "periods" else []
        self._stages, self._simulated, self._solved = running(settings), simulated(settings), optimised_in(settings)
        if "PASA" not in self._solved:
            self._sheets = optimised.without_needs(sheets)
        self.state = state or opening(sheets)
        self._opening_seen = opening_rows(sheets, "seen")
        self._said: list[str] = []  # remarks of the step being done, for its notes
        self._year: tuple[int, dict[float | None, tuple[Tables, Shapes]]] | None = None
        self._stood_for = "ST" in self._stages and any(e.like is not None for e in self.plan)

    @property
    def finished(self) -> bool:
        return self.state["next"] >= len(self.plan)

    def advance(self) -> Done:
        """Do the next step and move the state on."""
        index = self.state["next"]
        entry = self.plan[index]
        done, self._said = Done(index, entry, {}), []
        state = {**self.state, "tables": dict(self.state["tables"]), "next": index + 1}
        if entry.early and "decided" not in state:
            state["decided"] = {"base": {k: state[k] for k in ("tables", "books", "short", "standing")}, "years": {}}
        try:
            {"LT": self._year_begins, OPEN: self._year_opens, "PASA": self._look, "MT": self._month, "ST": self._day, END: self._year_ends}[entry.stage](entry, state, done)
        except ExchangeError as exc:
            raise ExchangeError(f"{SAID.get(entry.stage, entry.stage)} {entry.start[:10]} (step {entry.number}): {exc}") from exc
        if entry.early:
            self._keep(entry, state, index)
        fresh = [n for n in dict.fromkeys([*done.notes, *self._said]) if n not in state["notes"]]
        state["notes"] = state["notes"] + [n for n in fresh if n.startswith(("no ", APPLIED)) or optimised.is_note(n)]
        done.notes = fresh
        self.state = state
        _log.info("market run: %s %s, %s", entry.stage, entry.start[:10], {k: len(v) for k, v in done.results.items()})
        return done

    def _keep(self, entry: Entry, state: dict[str, Any], index: int) -> None:
        """What LT decided for a year that runs later. After the last one the state is again what it was before the first."""
        def mark(r: Row) -> str:
            return repr(sorted((k, v) for k, v in r.items() if not is_blank(v)))

        before = {mark(r) for r in self.state["tables"]["state_memory"]}
        own = {"tables": {n: state["tables"][n] for n in _DECIDED}, "books": state["books"], "short": state["short"],
               "standing": [d for d in state["standing"] if d not in self.state["standing"]],
               "memory": [r for r in state["tables"]["state_memory"] if mark(r) not in before]}
        state["decided"] = {**state["decided"], "years": {**state["decided"]["years"], str(entry.year): own}}
        if not self.plan[index + 1].early:
            state |= state["decided"]["base"]

    # tables

    def _of_year(self, year: int, hours: float | None = None) -> tuple[Tables, Shapes]:
        """The sheets of a year with time steps of ``hours`` (blank: the project's), and its shapes as the demands of the run use them."""
        if self._year is None or self._year[0] != year:
            self._year = (year, {})
        kept = self._year[1]
        if hours not in kept:
            sheets = year_sheets(self._sheets, year, self._settings.get("seriesYear")) if hours is None else coarser(self._of_year(year)[0], hours)
            kept[hours] = (sheets, Shapes(sheets, year))
        return kept[hours]

    def _hours(self, entry: Entry) -> float | None:
        """The time steps of the series a step gets. LT gets those of ST where it sees ST's prices, so that both are about the same times."""
        if entry.stage not in ("LT", OPEN, "ST"):
            return None
        after_days = "ST" in (self._stages if entry.stages is None else entry.stages)
        own = step_hours(self._settings, "LT")
        if after_days and entry.stage != "ST" and own is not None and own != step_hours(self._settings, "ST"):
            self._said.append(f"no use is made of the {own:g} h time steps of LT: it sees the prices of the days, so its series have the time steps of ST")
        return step_hours(self._settings, "ST" if entry.stage == "ST" or after_days else "LT")

    def _tables(self, entry: Entry, state: dict[str, Any], step: Row) -> Tables:
        """Everything a part may read, before anyone was asked."""
        planned = {optimised.PLANS: state["paths"]} if "paths" in state else {}
        return self._of_year(entry.year, self._hours(entry))[0] | planned | state["books"] | state["tables"] | {"step": [step]}

    def _for_pasa(self, entry: Entry, state: dict[str, Any], step: Row) -> Tables:
        """The same for PASA, on its own time steps or on those of the stage it follows."""
        hours = step_hours(self._settings, "PASA") or (step_hours(self._settings, entry.stage) if entry.stage in ("LT", "MT") else None)
        return self._of_year(entry.year, hours)[0] | state["books"] | state["tables"] | {"step": [step]}

    def _part(self, name: str, run: Any, tables: Tables, step: Row, state: dict[str, Any]) -> Tables:
        """Call a part; its states replace the old ones, and its results are returned."""
        given = run_part(name, run, tables, step)
        for table in state_tables():
            if table in given:
                state["tables"][table] = tables[table] = given[table]
        return given

    def _show(self, tables: Tables, step: Row, entry: Entry, state: dict[str, Any], more: list[Row]) -> list[Row]:
        # Without ST nobody works out newer values, so the stated ones stay all there is.
        first = self._opening_seen if entry.year == self._settings["fromYear"] or "ST" not in (self._stages if entry.stages is None else entry.stages) else []
        own = seen.gather(tables, step, state["past"], first, self._of_year(entry.year, self._hours(entry))[1], state["monthly"])
        if any(r["name"] == "under_construction" for r in more):
            own = [r for r in own if r["name"] != "under_construction"]
        rows = own + more
        if lost := seen.replaced(first, rows):
            self._said.append(f"no stated opening value is seen where the run works one out for the same time: {', '.join(lost)}")
        check_table("seen", rows)
        seen.check(tables, step, rows)
        return rows

    def _ask(self, tables: Tables, step: Row, more: Tables | None = None) -> Tables:
        assert self._parts.actors is not None
        return run_part("actors", self._parts.actors, self._for_actors(tables, step) | (more or {}), step)

    def _for_actors(self, tables: Tables, step: Row) -> Tables:
        """What the actors get: their sheets, the states, ``step`` and ``seen``, and nothing else.

        For a year also the buses with their regions; for a month only the assets that are plants; for a day its snapshots with their hours, and the bus and stated carrier of each generator,
        the running ones built from projects among them. Costs and series stay out.
        """
        names = (*ACTOR_SHEETS, *state_tables(), "step", "seen")
        given = {n: tables.get(n, []) for n in names} | {"step": [step]}
        if step["stage"] == "LT" and "policy_options" in tables:
            given |= {n: tables[n] for n in (*policy_choice.OFFERED, *_CHOICE_SHEETS) if n in tables}
        else:  # nothing to choose: they get what they always got
            given = {n: rows for n, rows in given.items() if n not in policy_choice.STATES}
        given[POLICIES] = switched_on(given[POLICIES])  # a rule of the user may read them
        if self._simulated != STAGES:
            given["RAGNAROK_SimRules"] = rules_of(given["RAGNAROK_SimRules"], self._simulated)
        if step["stage"] == "LT":
            given["buses"] = tables.get("buses", [])  # which region a project is in
        if step["stage"] == "MT":  # an outage is of a plant: the grid has no margin or output its owner could go by
            burners = plant_links(self._sheets)
            given["state_assets"] = [r for r in given["state_assets"] if r["component"] in PLANT_SHEETS or r["asset"] in burners]
        if step["stage"] == "ST":
            given["snapshots"] = [{"snapshot": t, "generators": h} for t, h in window(tables, step)]
            given["generators"] = _generators(tables)
            if not seen.first_prices(tables["seen"]):  # still listed, so that the rows of the table keep their numbers
                given["RAGNAROK_SimRules"] = [r | {"active": False} if (r.get("stage"), r.get("decision")) == ("ST", "demand") else r
                                              for r in given["RAGNAROK_SimRules"]]
        return given

    def _check(self, tables: Tables, step: Row, decisions: list[Row], state: dict[str, Any], entry: Entry, ruler: str | None = None) -> list[Row]:
        return answer.check(tables | {"decisions": decisions}, step, decisions, self._of_year(entry.year, self._hours(entry))[1], state["monthly"], ruler)

    def _remember(self, state: dict[str, Any], tables: Tables, changed: list[Row]) -> None:
        state["tables"]["state_memory"] = tables["state_memory"] = merge_memory(state["tables"]["state_memory"], changed)

    # steps

    def _year_begins(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        step = step_row(entry, self._run, self._settings)
        state["standing"] = [d for d in state["standing"] if str(d["time"])[:4] >= f"{entry.year:04d}"]
        tables = self._tables(entry, state, step)
        prices: list[Row] = []
        worked_out: list[Row] = []
        if self._parts.finance is not None:
            tables |= self._prices_for(entry, tables, step, done)
            given = self._part("project_finance", self._parts.finance, tables, step, state)
            prices, worked_out = given.get("seen", []), given.get("project_finance", [])
            blind = sorted({f"{r['project']} ({r['actor']})" for r in worked_out if not is_blank(r.get("needed_price")) and is_blank(r.get("expected_price"))})
            if blind:
                done.notes.append(f"{entry.year}: no expected price is available for {', '.join(blind)}: it has a WACC and a needed price, and a rule that reads the "
                                  "expected price leaves it out")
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
            # Where LT is solved nobody chooses, but what is built has the policies that come by themselves, and their limits count.
            by_plan = "LT" in self._solved and policy_choice.active(tables, step) and any(d["kind"] == "build" for d in wanted)
            shared = "policy_options" in tables or by_plan or any(d["kind"] == policy_choice.APPLY for d in wanted)
            if self._parts.finance is not None:
                self._begin(tables, step, decisions, after, done, shared)
                after["books"][CONTRACTS] = policy_choice.with_plants(after["books"][CONTRACTS], after["tables"]["state_assets"], {str(c["contract"]) for c in self._sheets.get(CONTRACTS, [])})
            return after

        (self._solve if "LT" in self._solved else self._decide)(entry, state, done, tables, step, carry_out)
        self._answer_lines(entry, state, done, tables, step, "yearly" if "LT" in self._solved else getattr(self._parts.actors, "decides_lines", None))
        check_table("project_finance", worked_out)
        done.results |= ({"project_finance": worked_out} if worked_out else {}) | _standing_in(state["tables"], entry.year)

    def _begin(self, tables: Tables, step: Row, decisions: list[Row], after: dict[str, Any], done: Done, shared: bool) -> None:
        """Let the finance part carry the decisions out, with the policies of the year shared out before where ``shared``. The new states go into ``after``.

        A plant that no total capacity leaves room for never begins, so it may not hold a policy, a part of a yearly limit or a contract: all is shared out again
        without it, and only its row is kept, with the reason. Each round takes at least one away.
        """
        finance, states, books = self._parts.finance, after["tables"], after["books"]
        never: dict[tuple[str, str], Row] = {}
        while True:
            after["tables"], after["books"] = dict(states), books
            orders = self._share_out(tables, step, decisions, after, done, never) if shared else decisions
            self._part("project_finance", finance, tables | after["tables"] | after["books"] | {"decisions": orders}, step, after)
            assets = after["tables"]["state_assets"]
            more = policy_choice.never_began(assets, states["state_assets"], int(str(step["start"])[:4])) if shared else {}
            if not more:
                break
            never |= more
        taken = {a["asset"] for a in assets}
        after["tables"]["state_assets"] = [*assets, *(a if a["asset"] not in taken else a | {"asset": f"{a['asset']} ({a['actor']})"} for a in never.values())]

    def _share_out(self, tables: Tables, step: Row, decisions: list[Row], after: dict[str, Any], done: Done, never: Mapping[tuple[str, str], Row]) -> list[Row]:
        """Give out the policies of the year among the builds and applications. The awards and new contracts go into ``after``; the decisions as they are carried out are returned."""
        settled = policy_choice.settle(tables | after["books"], step, decisions, self._parts.matcher, never)
        found = run_part("policy_choice", lambda _tables, _step: settled.tables, tables, step)
        after["tables"] = after["tables"] | {n: found[n] for n in policy_choice.STATES}
        after["books"] = {**after["books"], CONTRACTS: [*after["books"][CONTRACTS], *settled.contracts]}
        done.results |= {n: rows for n, rows in found.items() if n not in policy_choice.STATES} | {n: tables.get(n, []) for n in policy_choice.OFFERED}
        return settled.decisions

    def _year_opens(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        """A year without LT: nobody decides, and what was decided or stated before is carried out on its date."""
        step = step_row(entry, self._run, self._settings)
        state["standing"] = [d for d in state["standing"] if str(d["time"])[:4] >= f"{entry.year:04d}"]
        if entry.given:
            own = state["decided"]["years"][str(entry.year)]
            state["tables"] |= own["tables"] | {"state_memory": merge_memory(state["tables"]["state_memory"], own["memory"])}
            state |= {"books": own["books"], "short": own["short"], "standing": state["standing"] + own.get("standing", [])}
            return
        tables = self._tables(entry, state, step)
        if self._parts.finance is None:
            _nothing_to_carry(tables, entry.year, self._settings["fromYear"])
            return
        before, decided = tables["state_assets"], optimised.due(state.get("coming", []), step)
        if decided:
            state["books"] = apply.yearly(state["books"], decided, entry.year)
            tables |= state["books"]
        if decided or any(a["status"] == "waiting" for a in before):  # one that begins now may take a loan, which is sized at a price
            tables |= self._prices_for(entry, tables, step, done, waiting=not decided)
        self._begin(tables, step, decided, state, done, policy_choice.active(tables, step) and any(d["kind"] == "build" for d in decided))
        tables |= state["books"] | state["tables"]
        done.notes += _carried_out(before, state["tables"]["state_assets"], entry.year)
        if "LT" in self._stages:
            done.results |= {"decisions": decided} if decided else {}
            # The lines go on between two yearly decisions: a stated plan has its years, and what a debt limit held back of a plan solved before is asked for again.
            by_plan = "LT" in self._solved or getattr(self._parts.actors, "decides_lines", None) is not None
            self._answer_lines(entry, state, done, tables, step, "once" if by_plan else None, stated_only=True)
            done.results |= _standing_in(state["tables"], entry.year)

    def _past(self, first: int, last: int) -> Tables:
        """ST's results of these years; a year that was not run has those of the year that stands for it, moved to its dates."""
        out = self._history(first, last)
        for year in range(max(first, self._settings["fromYear"]), last + 1) if self._stood_for else ():
            like = stand_in(self._settings, year)
            if like is None:
                continue
            found = self._history(like, like)
            out = {**out, "step": [*out.get("step", []), *(r | {k: moved(str(r[k]), year) or f"{year:04d}-02-28" for k in ("start", "end")} for r in found.get("step", [])
                                                           if str(r["start"])[5:10] != "02-29" or moved(str(r["start"]), year))],
                   **{name: [*out.get(name, []), *(r | {"snapshot": t} for r in found.get(name, []) if (t := moved(str(r["snapshot"]), year)))]
                      for name in ("prices", "dispatch")}}
        return out

    def _prices_for(self, entry: Entry, tables: Tables, step: Row, done: Done, waiting: bool = False) -> Tables:
        """What the finance part reads prices from: ST's results of earlier years, and what the part ``outlook`` expects of the start-up years of the
        projects that neither those nor the user's own values serve. ``waiting``: only of those that wait to be built."""
        past = self._past(entry.year - _years_back(tables), entry.year - 1)
        out: Tables = {**past, "step": [*past.get("step", []), step]}
        known = {int(str(r["start"])[:4]) for r in past.get("step", [])}
        if self._parts.outlook is None:
            return out
        assets = [dict(a) for a in tables["state_assets"]]
        name_projects(tables, assets)
        wait = {a.get("project") for a in assets if a["status"] == "waiting"}
        years = [y for y, names in start_years(tables, entry.year, assets, known).items() if not waiting or wait & set(names)]
        if not years:
            return out
        given, remarks = self._parts.outlook(tables | out, step, years)
        foreign = sorted(set(given) - {"prices", "dispatch", "step"})
        if foreign:
            raise ExchangeError(f"outlook does not write {', '.join(foreign)}")
        for name in ("prices", "dispatch"):
            check_table(name, given.get(name, []))
        for name, column in (("step", "start"), ("prices", "snapshot"), ("dispatch", "snapshot")):
            if odd := {int(str(r[column])[:4]) for r in given.get(name, [])} - set(years):
                raise ExchangeError(f"outlook: {name} has rows of {min(odd)}, and it was asked for {', '.join(map(str, years))}")
        out |= {name: [*out.get(name, []), *given.get(name, [])] for name in ("prices", "dispatch")}
        out["step"] = [*past.get("step", []), *given.get("step", []), step]
        done.notes += remarks
        return out

    def _look(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        """PASA by itself: the fleet of the year with the outages the project states, over every snapshot of the year. An optimised one places the
        maintenance of the year first. Nobody is asked about a shortage."""
        step = step_row(entry, self._run, self._settings)
        short, looked = self._short(entry, state, step, [], done)
        state["short"] = [_short_text(r) for r in short]
        self._leave(state, step, [], looked, done)

    def _leave(self, state: dict[str, Any], step: Row, decisions: list[Row], looked: list[Row], done: Done) -> None:
        """The results of a step that asked nobody: what was solved, with the outages that PASA placed in it."""
        rows = decisions + (optimised.placed(state["standing"], step) if "PASA" in self._solved else [])
        done.results |= ({"decisions": rows} if rows else {}) | ({"pasa": looked} if looked else {})

    def _solve(self, entry: Entry, state: dict[str, Any], done: Done, tables: Tables, step: Row, carry_out: Callable[[list[Row]], dict[str, Any]]) -> None:
        """LT solved in the place of asking: check, carry out, and let PASA look at the result. Nobody is asked about a shortage."""
        everything = coarser(self._sheets, step_hours(self._settings, "LT")) | state["books"] | state["tables"]
        decisions, coming, memory, said = optimised.years(everything, step, self._settings)
        done.notes += said
        self._check(tables, step, decisions, state, entry)
        self._remember(state, tables, memory)
        state["coming"] = coming
        after = carry_out(decisions)
        short, looked = self._short(entry, after, step, decisions, done)
        state.update(after)
        state["short"] = [_short_text(r) for r in short]
        done.results |= {"seen": tables["seen"]}
        self._leave(state, step, decisions, looked, done)

    def _answer_lines(self, entry: Entry, state: dict[str, Any], done: Done, tables: Tables, step: Row, solved: str | None, stated_only: bool = False) -> None:
        """The owners of the lines answer what everybody decided (:mod:`..market_baseline.line_answer`), and the finance part begins it. Actors see it in the next year.

        Then what a debt limit held back this year, of lines and of plants, is noted. ``solved`` and ``stated_only``: as in :func:`..market_baseline.line_answer.answer`.
        """
        if self._parts.finance is None:
            return
        rows, notes = line_answer.answer(optimised.with_series_year({**self._sheets, **state["books"], **state["tables"]}, self._settings), step, done.results.get("decisions", []), solved, stated_only)
        done.notes += notes
        if rows:
            self._check(tables, step, rows, state, entry)
            done.results["decisions"] = [*done.results.get("decisions", []), *rows]
            # Only the lines: what was decided before is in the state, and with the policies shared out it may be less than what was asked for.
            self._part("project_finance", self._parts.finance, tables | state["books"] | state["tables"] | {"decisions": rows}, step, state)
        done.notes += [str(r["note"]) for r in state["tables"].get("state_grid", []) if r["status"] == "held" and r["begun"] == entry.year]
        done.notes += [str(a["note"]) for a in state["tables"]["state_assets"] if is_held(a)]

    def _month(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        step = step_row(entry, self._run, self._settings)
        tables = self._tables(entry, state, step)
        if "MT" in self._solved:
            fine = self._of_year(entry.year)[0]  # the plan has time steps of its own
            state["paths"], said = optimised.plans(tables | {n: rows for n, rows in fine.items() if n not in state["books"]} | {"decisions": state["standing"]} | ({RUN_DAYS: self._run_days} if self._run_days else {}), step, self._settings)
            done.notes += said
            short, looked = self._short(entry, state, step, [], done)
            if "PASA" in self._stages:
                state["short"] = [_short_text(r) for r in short]
            done.results = {"pasa": looked} if looked else {}
            return
        tables["seen"] = self._show(tables, step, entry, state, [])

        def carry_out(decisions: list[Row]) -> dict[str, Any]:
            return {**state, "tables": dict(state["tables"]), "monthly": apply.monthly(state["monthly"], decisions, entry.months),
                    "standing": state["standing"] + apply.standing(decisions, entry.months)}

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
            due = apply.due(state["standing"], entry.months) if entry.stage == "MT" else []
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
        if entry.stage == "MT" or "MT" not in self._stages:
            state["short"] = [_short_text(r) for r in short]
        done.results |= {"decisions": decisions, "seen": tables["seen"]} | ({"pasa": looked} if looked else {})
        if "PASA" in self._solved and entry.stage == "LT":
            self._leave(state, step, decisions, looked, done)

    def _placed(self, entry: Entry, state: dict[str, Any], step: Row, decisions: list[Row]) -> list[Row]:
        """The decisions as the operator is shown them: an outage with the region PASA counts its plant in."""
        out = [d["subject"] for d in decisions if d["kind"] == "outage"]
        if not out or self._parts.places is None:
            return decisions
        where = self._parts.places(self._for_pasa(entry, state, step) | {"decisions": state["standing"]}, step, out)
        return [d | {"place": where[d["subject"]]} if d["kind"] == "outage" else d for d in decisions]

    def _short(self, entry: Entry, state: dict[str, Any], step: Row, decisions: list[Row], done: Done, still: str = "") -> tuple[list[Row], list[Row]]:
        """What PASA says is short with the decisions in it, and all its rows. An optimised one places the maintenance of the year first; after MT it only looks."""
        if "PASA" not in self._stages:
            return [], []
        if self._parts.pasa is None:
            done.notes.append("no PASA is connected: adequacy is not checked")
            return [], []
        new = [d for d in decisions if d["kind"] not in apply.STANDING]  # the others are in ``standing`` by now
        about = {"asked": 2 if still else 1, "time": entry.month if entry.stage == "MT" else f"{entry.year:04d}"}
        tables = self._for_pasa(entry, state, step) | {"decisions": new + state["standing"]}
        if "PASA" in self._solved and entry.stage != "MT":
            outages, rows, said = optimised.maintenance(tables, step)
            state["standing"] = state["standing"] + outages
            done.notes += [n for n in said if n not in done.notes]
        else:
            rows = self._parts.pasa(tables, step)
        found = [about | r for r in rows]
        check_table("pasa", found)
        short = [r for r in found if number("pasa", 1, r, "value") > 0]
        done.notes += [f"PASA: {_short_text(r, still)}" for r in short]
        return short, found

    def _day(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        step, tables = self._morning(entry, state)
        asked = "ST" in self._simulated
        if asked and not seen.first_prices(tables["seen"]) and any((r.get("stage"), r.get("decision")) == ("ST", "demand") for r in tables.get("RAGNAROK_SimRules", [])):
            done.notes.append("no price of an earlier day: nobody is asked where to use power, and all demand stays as it is")
        if asked:
            done.notes += unheld(tables, years=(self.plan[0].year, self.plan[-1].year))
        given = self._ask(tables, step) if asked else {}
        decisions = given.get("decisions", [])
        tables = self._carry_out_day(entry, state, tables, step, decisions, given.get("state_memory", []), done.notes)
        state["past"] = seen.record_day(state["past"], tables, step, entry.year)
        if self._stood_for:
            state["paid"] = _paid(state.get("paid"), tables, step, entry.year)
        done.results = ({"decisions": decisions} if asked else {}) | {k: tables[k] for k in ("seen", "demand", *_OF_A_DAY) if k in tables}
        done.info = figures(tables, step)

    def _morning(self, entry: Entry, state: dict[str, Any]) -> tuple[Row, Tables]:
        """A day before anyone was asked: its step, and its tables with what is seen."""
        step = step_row(entry, self._run, self._settings)
        tables = self._tables(entry, state, step)
        if self._run_days:
            tables[RUN_DAYS] = self._run_days
        if "ST" in self._simulated:
            tables["seen"] = self._show(tables, step, entry, state, [])
        return step, tables

    def _carry_out_day(self, entry: Entry, state: dict[str, Any], tables: Tables, step: Row, decisions: list[Row], memory: list[Row], said: list[str] | None = None) -> Tables:
        """Check, dispatch and settle a day. The new states go into ``state``, notes to ``said``; the tables with the results are returned."""
        demand = self._check(tables, step, decisions, state, entry)
        check_table("demand", demand)
        self._remember(state, tables, memory)
        tables = tables | {"decisions": decisions + state["standing"], "demand": demand}

        def solve(given: Tables, at: Row) -> Tables:
            found, texts = optimised.days(given, at)
            if said is not None:
                said.extend(texts)
            return found

        def day_of(given: Tables, at: Row) -> Tables:
            """The connected dispatch, with what it applied in the place of what is stated where it says so (its attribute ``with_notes``)."""
            part = self._parts.dispatch
            if (told := getattr(part, "with_notes", None)) is None:
                return part(given, at)  # type: ignore[misc]
            found, texts = told(given, at)
            if said is not None:
                said.extend(f"{APPLIED}{t}" for t in texts)
            return found

        dispatch, ledger = (solve, settle) if "ST" in self._solved else (None if self._parts.dispatch is None else day_of, self._parts.ledger)
        assert dispatch is not None and ledger is not None
        try:
            supply = self._part("market_dispatch", dispatch, tables, step, state)
        except ExchangeError as exc:
            here = [s for s in state.get("short", []) if any(f" in {m}" in s for m in entry.months)]
            if not here:
                raise
            raise ExchangeError(f"{exc} PASA found for {'this month' if len(entry.months) == 1 else 'these months'}: {'; '.join(here)}") from exc
        for name in ("dispatch", "prices"):
            if name not in supply:
                raise ExchangeError(f"market_dispatch returned no {name}")
        tables |= supply
        return tables | self._part("market_ledger", ledger, tables, step, state)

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
        if entry is None or entry.stage != "ST" or "ST" not in self._simulated:
            raise ExchangeError("the next step of the plan is no simulated day")
        return entry

    def _year_ends(self, entry: Entry, state: dict[str, Any], done: Done) -> None:
        if not {"LT", "ST"} & set(self._stages):
            return  # neither decisions nor days: there is nothing to pay
        assert self._parts.ledger is not None
        step = step_row(entry, self._run, self._settings)
        tables = self._tables(entry, state, step)
        stands = "like" in step
        if stands:
            paid = state["paid"]
            tables |= paid.get("states", {}) | {"ledger": paid["rows"]}
            state["past"] = seen.as_in(state["past"], paid["year"], entry.year)
            done.notes += _stood_for(paid, tables, step, entry.year)
        elif self._stood_for and "paid" in state:
            state["paid"] = state["paid"] | {"states": books.handed_over(tables)}
        money = self._part("market_ledger", self._parts.ledger, tables, step, state)
        if not stands:  # the past of a year that is not run has it already, from the year that stands for it
            state["past"] = seen.record_year(state["past"], money["ledger"], entry.year)
            if self._stood_for and "paid" in state:
                state["paid"] = state["paid"] | {"rows": [*state["paid"]["rows"], *books.of_close(money["ledger"])]}
        done.results = {"ledger": money["ledger"], "retirements": money.get("retirements", [])}
        done.notes += [f"{entry.year}: {r['asset']} ({r['actor']}, {r['mw']:g} MW) closed by {r['rule']}; a fixed cost of {r['fixed_cost_ends']:g} per year ends" for r in done.results["retirements"]]
        done.notes += [f"refund {r['note']}" for r in state["tables"].get("state_refunds", []) if r["year"] == entry.year and r.get("note")]


def rules_of(rules: list[Row], stages: Collection[str]) -> list[Row]:
    """The rules with those of the stages that do not run switched off. They stay listed, so the rows keep their numbers."""
    return [r if r.get("stage") not in STAGES or r["stage"] in stages else r | {"active": False} for r in rules]


def _paid(paid: dict[str, Any] | None, tables: Tables, step: Row, year: int) -> dict[str, Any]:
    """The payments of the days of a year, added up by month, with the plants that ran and the contracts that held at the last of them."""
    rows = {} if paid is None or paid["year"] != year else {tuple(r[k] for k in ("time", "payer", "receiver", "reason", "subject")): r for r in paid["rows"]}
    for r in books.of_days(tables["ledger"]):
        key = (str(r["time"])[:7], r["payer"], r["receiver"], r["reason"], r.get("subject"))
        old = rows.get(key)
        rows[key] = r | {"time": key[0]} | ({} if old is None else {k: None if r.get(k) is None else r[k] + (old[k] or 0.0) for k in ("amount", "quantity")})
    return {"year": year, "rows": list(rows.values()), "running": _running(tables), "contracts": _holding(tables, step, year)}


def _running(tables: Tables) -> dict[str, float]:
    return {str(a["asset"]): float(a["mw"]) for a in tables["state_assets"] if a["status"] == "running"}


def _holding(tables: Tables, step: Row, year: int) -> list[str]:
    return sorted({c.name for c in in_force(tables, year, step.get("policy"))})


def _stood_for(paid: dict[str, Any], tables: Tables, step: Row, year: int) -> list[str]:
    """What the payments of another year do not know of a year that is not run."""
    out = [f"{year}: its days are not run. What the days of {paid['year']} paid is booked as its own, by month; fixed cost, building and loans are its own"]
    out += books.remarks(tables, year, paid["year"], step.get("policy"))
    now, then = _running(tables), paid["running"]
    odd = [f"{n} ({now.get(n, 0.0):g} MW, {then.get(n, 0.0):g} MW in {paid['year']})" for n in dict.fromkeys([*then, *now]) if now.get(n, 0.0) != then.get(n, 0.0)]
    if odd:
        out.append(f"{year}: the plants that run are not those of {paid['year']}, and the income and fuel of its days are: {', '.join(odd)}")
    held = _holding(tables, step, year)
    if held != paid["contracts"]:
        out.append(f"{year}: the contracts in force are not those of {paid['year']}, and the payments of its days are: {', '.join(sorted(set(held) ^ set(paid['contracts'])))}")
    return out


def _generators(tables: Tables) -> list[Row]:
    """Name, bus and stated carrier of each generator: those of the sheet, then the running ones built from projects, as their projects state them."""
    rows = list(tables.get("generators", []))
    there, plants = {str(g["name"]) for g in rows}, Plants(tables)
    built = (plants.get(a["asset"], "generators") for a in tables.get("state_assets", [])
             if a["component"] == "generators" and a["status"] == "running" and str(a["asset"]) not in there)
    rows += [{"name": p.name, "bus": p.bus, "carrier": p.values.get("carrier")} for p in built]
    return [{"name": g["name"], "bus": g["bus"]} | ({} if is_blank(g.get("carrier")) else {"carrier": g["carrier"]}) for g in rows]


def _standing_in(tables: Tables, year: int) -> Tables:
    """The tables ``fleet`` and ``loans`` of a year, those with rows."""
    kept = {"fleet": _fleet(tables, year), "loans": _loans(tables, year)}
    for name, rows in kept.items():
        check_table(name, rows)
    return {k: v for k, v in kept.items() if v}


def _fleet(tables: Tables, year: int) -> list[Row]:
    columns = ("asset", "component", "actor", "status", "mw", "project", "decided_year", "online_year", "retire_year")
    return [{"time": year} | {c: a[c] for c in columns if not is_blank(a.get(c))} for a in tables["state_assets"]]


def _loans(tables: Tables, year: int) -> list[Row]:
    """Every loan on the first day of a year and what it moves in the year; one that is over is left out."""
    moves = {str(r["loan"]): r for r in tables["state_loan_payments"] if int(r["year"]) == year}
    return [{"time": year} | {c: r[c] for c in ("loan", "borrower", "lender", "asset", "rate", "end_year", "balance") if not is_blank(r.get(c))}
            | {c: moves[str(r["loan"])][c] for c in ("drawn", "interest", "repaid") if str(r["loan"]) in moves}
            for r in tables["state_loans"] if str(r["loan"]) in moves or float(r["balance"]) > 0]


def _carried_out(before: list[Row], after: list[Row], year: int) -> list[str]:
    """What changed by date, in words."""
    now, out = {str(a["asset"]): a for a in after}, []
    for a in before:
        name, held = str(a["asset"]), now.get(str(a["asset"]))
        if held is None:
            out.append(f"{year}: {a['mw']:g} MW more of {a.get('project')} came into service ({a['actor']}), as stated or decided before")
        elif held["status"] != a["status"]:
            said = {"running": "came into service", "building": f"began to be built and comes into service in {held.get('online_year')}", "retired": "was retired"}
            out.append(f"{year}: {name} ({a['actor']}, {a['mw']:g} MW) {said[held['status']]}, as stated or decided before")
    return out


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
