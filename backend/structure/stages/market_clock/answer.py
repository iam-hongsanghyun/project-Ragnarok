"""The checks of an answer (``docs/market-exchange.md``, section 4). Nothing is corrected: the first fault stops, with the actor and the decision."""

from __future__ import annotations

from collections import defaultdict
from functools import cached_property
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.exchange.demands import MonthlyUse, Shapes
from backend.app.hook_registry.table import use as from_table

ExchangeError = from_table("exchange.ExchangeError")
is_blank = from_table("exchange.is_blank")
check_table = from_table("exchange.check")
terms_of = from_table("contracts_market.read")
mw_used = from_table("build_limits.mw_used")
base_demand = from_table("exchange.base_demand")
decided_demand = from_table("exchange.decided_demand")
is_open = from_table("exchange.is_open")
is_named = from_table("exchange.is_named")
market_value = from_table("exchange.market_value")
number = from_table("exchange.number")
project_of = from_table("exchange.project_of")
step_year = from_table("exchange.step_year")
types = from_table("exchange.types")
when = from_table("exchange.when")
window = from_table("exchange.window")
unit_of = from_table("market_ledger.unit_of")

#: Stage -> kinds of decision, with the unit each quantity needs (``None``: the rule and the reader agree on it).
KINDS: dict[str, dict[str, tuple[str, ...] | None]] = {
    "LT": {"build": ("MW",), "retire": ("MW",), "annual_demand": ("MWh", "MWh/year"), "open_site": ("MW",), "close_site": None, "sign": None,
           "expand_line": None, "apply": ("MW",)},
    "MT": {"outage": None, "monthly_demand": ("MWh",), "monthly_fuel": None},
    "ST": {"demand": ("MW",), "offer": ("MW",), "sell_reduction": ("MW",)},
}
#: What the operator may decide about the assets of others when it is asked again because PASA is short.
RULED = ("outage", "retire")
_NEAR = 1e-6


def _say(r: Row, i: int) -> str:
    return f"decisions, row {i}: {r['actor']}, {r['kind']} of {r['subject']}"


class _Check:
    def __init__(self, tables: Tables, step: Row, ruler: str | None) -> None:
        self.ruler = ruler
        self.tables, self.step, self.year = tables, step, step_year(step)
        self.kinds = types(tables)
        self.sites = {s["site"]: (i, s) for i, s in enumerate(tables.get("RAGNAROK_SimSites", []), start=1)}
        self.demands = {d["demand"]: (i, d) for i, d in enumerate(tables.get("RAGNAROK_SimDemands", []), start=1)}
        self.projects = {p["project"]: (i, p) for i, p in enumerate(tables.get("RAGNAROK_SimProjects", []), start=1)}
        self.contracts = {c["contract"]: (i, c) for i, c in enumerate(tables.get("RAGNAROK_SimContracts", []), start=1)}
        self.assets = {a["asset"]: a for a in tables.get("state_assets", [])}

    def row(self, i: int, r: Row) -> None:
        """What one row must keep to on its own."""
        say, stage = _say(r, i), self.step["stage"]
        if r["step"] != self.step["step"]:
            raise ExchangeError(f"{say}: answers step {r['step']}, but step {self.step['step']} was asked")
        if r["actor"] not in self.kinds:
            raise ExchangeError(f"{say}: {r['actor']} is not in RAGNAROK_SimActors")
        if r["kind"] not in KINDS[stage]:
            raise ExchangeError(f"{say}: {stage} decides {', '.join(KINDS[stage])}")
        if number("decisions", i, r, "quantity") < 0:
            raise ExchangeError(f"{say}: quantity is below 0")
        units = KINDS[stage][r["kind"]]
        if units is not None and unit_of(r["unit"]) not in units:
            raise ExchangeError(f"{say}: unit is {r['unit']!r}, not {' or '.join(units)}")
        if stage == "LT" and not is_blank(r.get("time")) and not str(r["time"])[:4].isdigit():
            raise ExchangeError(f"{say}: time is {r['time']!r}; it must be a year")
        getattr(self, f"_{r['kind']}")(say, r)

    def _owner(self, say: str, r: Row, owner: Any) -> None:
        if owner != r["actor"] and not (r["actor"] == self.ruler and r["kind"] in RULED):
            raise ExchangeError(f"{say}: the owner is {owner}")

    def _asset(self, say: str, r: Row) -> Row:
        asset = self.assets.get(r["subject"])
        if asset is None:
            raise ExchangeError(f"{say}: not in state_assets")
        self._owner(say, r, asset["actor"])
        if asset["status"] != "running":
            raise ExchangeError(f"{say}: it is {asset['status']}, not running")
        return asset

    def _demand_row(self, say: str, r: Row) -> Row:
        if r["subject"] not in self.demands:
            raise ExchangeError(f"{say}: not in RAGNAROK_SimDemands")
        demand = self.demands[r["subject"]][1]
        self._owner(say, r, self.sites[demand["site"]][1]["actor"])
        return demand

    def _site(self, say: str, r: Row) -> Row:
        if r["subject"] not in self.sites:
            raise ExchangeError(f"{say}: not in RAGNAROK_SimSites")
        site = self.sites[r["subject"]][1]
        self._owner(say, r, site["actor"])
        return site

    def _this_year(self, say: str, r: Row) -> None:
        if not is_blank(r.get("time")) and str(r["time"])[:4] != f"{self.year:04d}":
            raise ExchangeError(f"{say}: time is {r['time']}; a year is decided in its own step")

    def _build(self, say: str, r: Row) -> None:
        if r["subject"] not in self.projects:
            raise ExchangeError(f"{say}: not in RAGNAROK_SimProjects")
        i, project = self.projects[r["subject"]]
        if not is_named(project.get("actor"), r["actor"], self.kinds):
            raise ExchangeError(f"{say}: RAGNAROK_SimProjects, row {i} leaves it to {project['actor']}")

    def _apply(self, say: str, r: Row) -> None:
        self._build(say, r)
        self._this_year(say, r)
        if is_blank(r.get("combination")):
            raise ExchangeError(f"{say}: combination is blank (one of policy_options, or none)")

        if any(d["kind"] == "build" and (d["actor"], d["subject"]) == (r["actor"], r["subject"]) for d in self.tables["decisions"]):
            raise ExchangeError(f"{say}: there is a build of it too. An application that is selected is built")

    def _retire(self, say: str, r: Row) -> None:
        asset = self.assets.get(r["subject"])
        if asset is None:
            raise ExchangeError(f"{say}: not in state_assets")
        self._owner(say, r, asset["actor"])
        if asset["status"] == "retired":
            raise ExchangeError(f"{say}: it is retired already")
        if abs(float(r["quantity"]) - float(asset["mw"])) > float(asset["mw"]) * _NEAR:
            raise ExchangeError(f"{say}: {r['quantity']:g} MW, but it has {asset['mw']:g} MW; a plant retires as a whole")

    def _annual_demand(self, say: str, r: Row) -> None:
        self._demand_row(say, r)
        self._this_year(say, r)

    def _open_site(self, say: str, r: Row) -> None:
        self._site(say, r)
        self._from_now(say, r)

    def _close_site(self, say: str, r: Row) -> None:
        self._site(say, r)
        self._from_now(say, r)

    def _from_now(self, say: str, r: Row) -> None:
        if not is_blank(r.get("time")):
            text = str(r["time"])[:4]
            if not text.isdigit() or int(text) < self.year:
                raise ExchangeError(f"{say}: time is {r['time']}, before {self.year}")

    def _sign(self, say: str, r: Row) -> None:
        if r["subject"] not in self.contracts:
            raise ExchangeError(f"{say}: not in RAGNAROK_SimContracts")
        i, contract = self.contracts[r["subject"]]
        if contract.get("status") != "offered":
            raise ExchangeError(f"{say}: RAGNAROK_SimContracts, row {i} is not offered (status)")
        if r["actor"] != contract["seller"] and not is_named(contract["buyer"], r["actor"], self.kinds):
            raise ExchangeError(f"{say}: it is between {contract['seller']} and {contract['buyer']}")
        if r["actor"] == contract["seller"] and contract["buyer"] not in self.kinds:
            raise ExchangeError(f"{say}: the buyer {contract['buyer']!r} is not one actor, so each buyer signs for itself")
        if unit_of(r["unit"]) not in ("MW", "MWh/year"):
            raise ExchangeError(f"{say}: unit is {r['unit']!r}, not MW or MWh/year")
        least = terms_of(contract, i).min_mw
        if least is not None and unit_of(r["unit"]) == "MW" and 0 < float(r["quantity"]) < least:
            raise ExchangeError(f"{say}: {r['quantity']:g} MW, below min_mw of {least:g} (RAGNAROK_SimContracts, row {i})")

    def _expand_line(self, say: str, r: Row) -> None:
        """Who may widen it, and by how much, is checked by the finance part, which applies it."""

    def _outage(self, say: str, r: Row) -> None:
        self._asset(say, r)
        if is_blank(r.get("time")):
            raise ExchangeError(f"{say}: time is blank (the month of the outage)")

    def _monthly_demand(self, say: str, r: Row) -> None:
        self._demand_row(say, r)
        self._which_month(say, r)
        if not is_blank(r.get("time")) and not str(self.step["start"])[:7] <= str(r["time"])[:7] <= str(self.step["end"])[:7]:
            raise ExchangeError(f"{say}: time is {r['time']}; a month is decided in its own step")

    def _which_month(self, say: str, r: Row) -> None:
        first, last = str(self.step["start"])[:7], str(self.step["end"])[:7]
        if is_blank(r.get("time")) and first != last:
            raise ExchangeError(f"{say}: time is blank, and the step has the months {first} to {last}; state one row for each month")

    def _monthly_fuel(self, say: str, r: Row) -> None:
        self._which_month(say, r)
        if r["subject"] in self.assets:
            self._asset(say, r)
        elif r["subject"] not in {str(c.get("name")) for c in self.tables.get("RAGNAROK_FuelContracts", [])}:
            raise ExchangeError(f"{say}: neither an asset nor a contract of RAGNAROK_FuelContracts")

    def _demand(self, say: str, r: Row) -> None:
        demand = self._demand_row(say, r)
        if is_blank(r.get("place")) or r["place"] == demand["site"]:
            return
        if r["place"] not in self.sites:
            raise ExchangeError(f"{say}: {r['place']} is not in RAGNAROK_SimSites")
        i, site = self.sites[r["place"]]
        if site["actor"] != r["actor"]:
            raise ExchangeError(f"{say}: {r['place']} belongs to {site['actor']}; demand stays in its company")
        if not is_open(site, i, self.year):
            raise ExchangeError(f"{say}: {r['place']} is not open in {self.year}")
        if (r["subject"], r["place"]) not in {(m["demand"], m["to_site"]) for m in self.tables.get("RAGNAROK_SimMoves", [])}:
            raise ExchangeError(f"{say}: no row of RAGNAROK_SimMoves lets it go to {r['place']}")

    def _offer(self, say: str, r: Row) -> None:
        asset = self._asset(say, r)
        self._time_of_day(say, r)
        if float(r["quantity"]) > float(asset["mw"]) * (1 + _NEAR):
            raise ExchangeError(f"{say}: {r['quantity']:g} MW is more than its {asset['mw']:g} MW")
        if is_blank(r.get("price")) and market_value(self.tables, "offer_rule", self.step, needed=False) == "offer":
            raise ExchangeError(f"{say}: price is blank, and offer_rule is offer")

    def _sell_reduction(self, say: str, r: Row) -> None:
        self._demand_row(say, r)
        self._time_of_day(say, r)
        if is_blank(r.get("price")):
            raise ExchangeError(f"{say}: price is blank")

    def _time_of_day(self, say: str, r: Row) -> None:
        if not is_blank(r.get("time")) and str(r["time"]) not in self._times:
            raise ExchangeError(f"{say}: {r['time']} is not in the step")

    @cached_property
    def _times(self) -> set[str]:
        """The snapshots of the step, looked up once: ``snapshots`` has a row for each hour of the year, and an answer one for each plant and hour."""
        return {t for t, _ in window(self.tables, self.step)}


def check(tables: Tables, step: Row, decisions: list[Row], shapes: Shapes, monthly: MonthlyUse, ruler: str | None = None) -> list[Row]:
    """Check an answer. ``tables`` holds ``decisions`` too; ``ruler``: the operator, asked again. Returns the ``demand`` table of a day; empty for another stage."""
    check_table("decisions", decisions)
    one = _Check(tables, step, ruler)
    for i, r in enumerate(decisions, start=1):
        one.row(i, r)
    if step["stage"] == "LT":
        _building_limits(one, decisions)
        return []
    if step["stage"] == "MT":
        return []
    base = base_demand(tables, step, shapes, monthly)
    demand = decided_demand(tables, step, shapes, monthly)
    decided = {r["subject"]: r["actor"] for r in decisions if r["kind"] == "demand"}
    hours = dict(window(tables, step))
    for name, actor in decided.items():
        _use_is_kept(one, name, actor, base[name], [r for r in demand if r["demand"] == name], hours)
    _reductions_fit(one, decisions, demand)
    _sites_fit(one, demand)
    return demand


def _building_limits(one: _Check, decisions: list[Row]) -> None:
    """No project above ``max_mw``, with what is standing, waiting and being built."""
    names = {p: r for p, (_, r) in one.projects.items()}
    asked_for = {r["subject"] for r in decisions if r["kind"] in ("build", "apply")}
    sums = {p: mw_used(p, one.assets.values(), lambda a: (project_of(a, names),)) for p in asked_for}
    asked: dict[tuple[str, str], float] = defaultdict(float)  # by the choices of one application, of which one at most is built
    for i, r in enumerate(decisions, start=1):
        if r["kind"] in ("build", "apply"):
            row, project = one.projects[r["subject"]]
            before = asked[r["actor"], r["subject"]] if r["kind"] == "apply" else 0.0
            more = max(float(r["quantity"]) - before, 0.0)
            asked[r["actor"], r["subject"]] = before + more
            sums[r["subject"]] += more
            most = number("RAGNAROK_SimProjects", row, project, "max_mw")
            if sums[r["subject"]] > most * (1 + _NEAR):
                raise ExchangeError(f"{_say(r, i)}: {sums[r['subject']]:g} MW with what exists is more than max_mw {most:g}")


def _use_is_kept(one: _Check, name: str, actor: str, base: dict[str, float], rows: list[Row], hours: dict[str, float]) -> None:
    """The work of a demand after moving equals the work before, within the shares, hours and powers it may move."""
    say = f"decisions: {actor}, demand of {name}"
    index, demand = one.demands[name]
    pairs = {m["to_site"]: (i, m) for i, m in enumerate(one.tables.get("RAGNAROK_SimMoves", []), start=1) if m["demand"] == name}
    share = number("RAGNAROK_SimDemands", index, demand, "move_share", blank=0.0)
    work: dict[str, float] = dict.fromkeys(base, 0.0)
    home: dict[str, float] = dict.fromkeys(base, 0.0)
    for r in rows:
        t, mw = r["snapshot"], float(r["mw"])
        if r["site"] == demand["site"]:
            work[t] += mw
            home[t] += mw
        elif mw > 0:
            i, pair = pairs[r["site"]]
            moved = mw / number("RAGNAROK_SimMoves", i, pair, "factor", blank=1.0)
            most = number("RAGNAROK_SimMoves", i, pair, "max_mw")
            if moved > most * (1 + _NEAR):
                raise ExchangeError(f"{say}: {moved:g} MW goes to {r['site']} at {t}, more than max_mw {most:g} (RAGNAROK_SimMoves, row {i})")
            work[t] += moved
    need = sum(mw * hours[t] for t, mw in base.items())
    done = sum(mw * hours[t] for t, mw in work.items())
    if abs(done - need) > max(need, 1.0) * _NEAR:
        raise ExchangeError(f"{say}: {done:g} MWh of use is decided and {need:g} MWh is needed (what is not used must be sold as a reduction)")
    for t, mw in base.items():
        if home[t] < mw * (1 - share) - max(mw, 1.0) * _NEAR:
            raise ExchangeError(f"{say}: {mw - home[t]:g} of {mw:g} MW is moved away at {t}, more than move_share {share:g}")
    longest = number("RAGNAROK_SimDemands", index, demand, "shift_hours", blank=0.0)
    far = _longest_shift([(t, base[t] * hours[t]) for t in base], [(t, work[t] * hours[t]) for t in base], max(need, 1.0) * _NEAR)
    if far > longest + 1e-9:
        raise ExchangeError(f"{say}: use is shifted by {far:g} h, more than shift_hours {longest:g}")


def _longest_shift(before: list[tuple[str, float]], after: list[tuple[str, float]], tolerance: float) -> float:
    """The longest time a unit of use is moved when the first unit before is the first after, and so on; no other pairing needs less."""
    far, i, j = 0.0, 0, 0
    left, room = before[0][1], after[0][1]
    while i < len(before) and j < len(after):
        part = min(left, room)
        if part > tolerance:
            far = max(far, abs((when(after[j][0]) - when(before[i][0])).total_seconds()) / 3600)
        left, room = left - part, room - part
        if left <= room:
            i += 1
            left = before[i][1] if i < len(before) else 0.0
        else:
            j += 1
            room = after[j][1] if j < len(after) else 0.0
    return far


def _reductions_fit(one: _Check, decisions: list[Row], demand: list[Row]) -> None:
    use: dict[tuple[str, str], float] = defaultdict(float)
    for r in demand:
        use[r["demand"], r["snapshot"]] += float(r["mw"])
    offered: dict[tuple[str, str], float] = defaultdict(float)
    for i, r in enumerate(decisions, start=1):
        if r["kind"] != "sell_reduction":
            continue
        for t in {t for d, t in use if d == r["subject"]} if is_blank(r.get("time")) else [str(r["time"])]:
            offered[r["subject"], t] += float(r["quantity"])
            if offered[r["subject"], t] > use[r["subject"], t] * (1 + _NEAR):
                raise ExchangeError(f"{_say(r, i)}: {offered[r['subject'], t]:g} MW is more than the {use[r['subject'], t]:g} MW it uses at {t}")


def _sites_fit(one: _Check, demand: list[Row]) -> None:
    """All use at a site, moved or not, within its connection and its equipment."""
    sums: dict[tuple[str, str], float] = defaultdict(float)
    for r in demand:
        sums[r["site"], r["snapshot"]] += float(r["mw"])
    for (site, t), mw in sums.items():
        i, row = one.sites[site]
        for column in ("connection_mw", "capacity_mw"):
            if not is_blank(row.get(column)) and mw > number("RAGNAROK_SimSites", i, row, column) * (1 + _NEAR):
                raise ExchangeError(f"demand at {site} of {row['actor']}: {mw:g} MW at {t} is more than {column} {row[column]:g} (RAGNAROK_SimSites, row {i})")
