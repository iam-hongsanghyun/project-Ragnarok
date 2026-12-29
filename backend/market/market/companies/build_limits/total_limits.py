r"""The greatest total capacity at a place: rows of ``RAGNAROK_SimBuildLimits`` with ``kind`` ``total``.

Algorithm:
    A row :math:`k` names a carrier or ``all``, a bus, regions or neither (everywhere), a capacity :math:`\bar C_k` and years. The assets it counts:

    $$ C_{k,y} = \sum_{i \in k:\ on_i \le y < off_i} P_i, \qquad R(p, Y) = \min_{k \ni p}\ \min_{y \ge Y,\ y \in k} \left( \bar C_k - C_{k,y} \right) $$
    ASCII: C[k,y] = sum of P[i] over the assets of k with on[i] <= y < off[i];  R(p, Y) = min over the rows of p and their years y >= Y of (Cmax[k] - C[k,y])

    A plant of project :math:`p` that comes online in :math:`Y` begins only when its capacity is at most :math:`R(p, Y)`: it has to fit in every year in which it
    would stand, the later years of a limit that falls included.

    :math:`P_i`: capacity (MW); :math:`on_i`: the first year of operation (a plant that stands: always); :math:`off_i`: the year it retires, from which its place is free;
    :math:`\bar C_k`: the limit (MW); :math:`R`: room left (MW), below 0 where what stands is more than the limit. Then nothing is torn down and nothing new begins.

What counts: what runs or is mothballed, what is being built, and what is decided and waits. Each counts from the first year it can be online. So a plant that retires
by then leaves its place to the new one. A storage counts with the MW of its output (``p_nom``), a link that makes power with its electric output (``p_nom`` x
``efficiency``): each part states it for its own assets (:mod:`backend.app.expansion.parts`). Lines, and links that make no power on an electric bus, are no plants.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use
from backend.market.market.companies.project_finance.inputs import LIMITS, PROJECTS
from backend.market.policy.support.policy_reach import Reach

electric_names = use("utils.electric_names")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
PLANT_SHEETS = use("exchange.PLANT_SHEETS")
name_of = use("exchange.name_of")
names_in = use("exchange.names_in")
rows_of = use("exchange.rows_of")
parts = use("expansion_app.parts")
NEAR = use("expansion_app.NEAR")
stands_in_later_years = use("expansion_app.stands_in_later_years")

TOTAL, YEARLY = "total", ("building", "connection")
#: What happens behind a plant that does not fit in what is left of a year.
IN_ORDER, NEXT_THAT_FITS = "in_order", "next_that_fits"
KINDS = (*YEARLY, TOTAL)
_EVER = math.inf


@dataclass(frozen=True)
class Spot:
    """What a limit looks at: the carrier and the bus of a plant or a project."""

    carrier: str
    bus: str


@dataclass(frozen=True)
class Held:
    """Capacity that counts from ``first`` (year) until before ``until``."""

    spot: Spot
    mw: float
    first: float
    until: float
    name: str = ""
    status: str = ""


@dataclass(frozen=True)
class TotalLimit:
    """One row of the sheet."""

    cells: Cells
    carrier: str  # or ``all``
    buses: frozenset[str] | None  # None = everywhere
    place: str
    mw: float
    first: float
    last: float

    def counts(self, spot: Spot) -> bool:
        return self.carrier in ("all", spot.carrier) and (self.buses is None or spot.bus in self.buses)

    @property
    def item(self) -> str:
        """The row as an actor sees it: ``solar@bus:A``, ``all@region:north``, ``wind@everywhere``."""
        return f"{self.carrier}@{self.place}"

    def used(self, held: Iterable[Held], year: float) -> float:
        return sum(h.mw for h in held if h.first <= year < h.until and self.counts(h.spot))

    def years(self, held: Iterable[Held], since: float) -> list[float]:
        """The years from ``since`` on in which the limit holds and what it counts can be greatest: its first, and those in which something comes online."""
        start = max(self.first, since)
        if start > self.last:
            return []
        return sorted({start, *(h.first for h in held if start < h.first <= self.last and self.counts(h.spot))})

    def tightest(self, held: list[Held], since: float) -> tuple[float, float] | None:
        """``(room, year)`` where the least is left from ``since`` on; ``None``: it holds in none of these years."""
        return min(((self.mw - self.used(held, y), y) for y in self.years(held, since)), default=None)


def yearly_rows(tables: Tables) -> list[Cells]:
    """The rows that limit what may begin in one year. A place has no meaning in them, so one that is stated is refused."""
    out = [c for c in rows_of(tables, LIMITS) if name_of(c.row.get("kind")) != TOTAL]
    for c in out:
        if stated := [k for k in ("bus", "region") if c.has(k)]:
            raise c.stop(f"{stated[0]} is for kind total only; {c.row.get('kind')} takes its {'bus' if c.row.get('kind') == 'connection' else 'carrier'} from applies_to")
        if c.has("queue"):
            c.text("queue", (IN_ORDER, NEXT_THAT_FITS))
    return out


def limit_of(c: Cells, reach: Reach) -> TotalLimit:
    """A ``total`` row, or why it is none."""
    where = f"{LIMITS}, row {c.number}"
    if c.has("bus") and c.has("region"):
        raise c.stop("bus and region are both stated; a total is for one bus or for regions")
    if c.has("queue"):
        raise c.stop("queue is for building and connection only; a total never holds up one that fits behind another")
    buses, place = None, "everywhere"
    if c.has("bus"):
        bus = name_of(c.row["bus"])
        if bus not in {name_of(b.get("name")) for b in reach.sheet("buses")}:
            raise c.stop(f"bus {bus} is not in buses")
        buses, place = frozenset((bus,)), f"bus:{bus}"
    elif names := names_in(c.row.get("region")):
        buses, place = reach.buses(names, where), f"region:{', '.join(names)}"
    first = c.whole("from_year") if c.has("from_year") else -_EVER
    last = c.whole("to_year") if c.has("to_year") else _EVER
    if first > last:
        raise c.stop(f"from_year {first} is after to_year {last}")
    return TotalLimit(c, name_of(c.text("applies_to")), buses, place, c.number_in("mw", 0), first, last)


def total_rows(tables: Tables) -> list[TotalLimit]:
    """The rows that limit the total."""
    reach = Reach(tables)
    return [limit_of(c, reach) for c in rows_of(tables, LIMITS) if name_of(c.row.get("kind")) == TOTAL]


def carriers(tables: Tables) -> set[str]:
    """The names ``applies_to`` can have for a carrier."""
    return {"all", *(name_of(r.get("name")) for r in tables.get("carriers") or []),
            *(name_of(r.get("carrier")) for sheet in (PROJECTS, *PLANT_SHEETS, "links") for r in tables.get(sheet) or [])}


def faults(tables: Tables) -> tuple[dict[int, str], dict[int, str]]:
    """``(problems, remarks)`` by row: what stops a ``total`` row, and a name in a yearly row that is nowhere, which only means that the row holds for nothing."""
    reach, known, buses = Reach(tables), carriers(tables), {"all", *(name_of(b.get("name")) for b in tables.get("buses") or [])}
    wrong: dict[int, str] = {}
    odd: dict[int, str] = {}
    for c in rows_of(tables, LIMITS):
        try:
            kind, whom = c.text("kind", KINDS), name_of(c.text("applies_to"))
            c.number_in("mw", 0)
            if kind == TOTAL:
                limit_of(c, reach)
                if whom not in known:
                    raise c.stop(f"applies_to {whom} is no carrier of the plants and projects, and not all")
                continue
            yearly_rows({LIMITS: [c.row]})
        except ExchangeError as exc:
            wrong[c.number] = str(exc).replace(f"{LIMITS}, row 1:", f"{LIMITS}, row {c.number}:")
            continue
        if whom not in (known if kind == "building" else buses):
            odd[c.number] = f"{LIMITS}, row {c.number}: applies_to {whom} is no {'carrier of the plants and projects' if kind == 'building' else 'bus'}, so the row limits nothing"
    return wrong, odd


class Totals:
    """The limits on the total and what each counts. False where the sheet has none: then nothing here is read or changes anything."""

    def __init__(self, tables: Tables) -> None:
        self.limits = total_rows(tables)
        self._projects = {str(p.row["project"]): p for p in rows_of(tables, PROJECTS)} if self.limits else {}
        self._sheets = {s: {name_of(r.get("name")): r for r in tables.get(s) or []} for s in (*PLANT_SHEETS, "links")} if self.limits else {}
        kinds = {name_of(b.get("name")): name_of(b.get("carrier")).lower() for b in tables.get("buses") or []}
        self._grid = electric_names(kinds)

    def __bool__(self) -> bool:
        return bool(self.limits)

    def of_project(self, project: Cells) -> Spot:
        return Spot(name_of(project.row["carrier"]), name_of(project.row["bus"]))

    def _held(self, a: Row, first: float) -> Held | None:
        """A row of ``state_assets`` as capacity; ``None``: it is no plant."""
        if a["component"] not in self._sheets:
            return None
        until = _EVER if is_blank(a.get("retire_year")) else float(a["retire_year"])
        name, mw = str(a["asset"]), float(a["mw"])
        project = self._projects.get(str(a.get("project")))
        if project is not None:
            return Held(self.of_project(project), mw, first, until, name, str(a["status"]))
        row = self._sheets[a["component"]].get(name)
        if row is None:
            raise ExchangeError(f"state_assets: {name} is in neither {a['component']} nor {PROJECTS}, so its bus and carrier are not known")
        factor = parts.part_of(a["component"], row, self._grid).electric(a["component"], row, self._grid)
        if factor is None:
            return None
        bus = name_of(row.get("bus1" if a["component"] == "links" else "bus"))
        return Held(Spot(name_of(row.get("carrier")), bus), mw * factor, first, until, name, str(a["status"]))

    def standing(self, assets: list[Row]) -> list[Held]:
        """What stands and what is being built."""
        rows = (a for a in assets if a["status"] in ("running", "mothballed", "building"))
        return [h for a in rows if (h := self._held(a, -_EVER if is_blank(a.get("online_year")) else float(a["online_year"])))]

    def _tightest(self, spot: Spot, online: float, held: list[Held]) -> tuple[float, float, TotalLimit] | None:
        found = [(*t, x) for x in self.limits if x.counts(spot) and (t := x.tightest(held, online))]
        return min(found, key=lambda f: f[:2], default=None)

    def room(self, spot: Spot, online: float, held: list[Held]) -> float:
        """MW that still fit when they come online in ``online`` and stay; below 0 where the limit is exceeded, infinite without a limit."""
        found = self._tightest(spot, online, held)
        return _EVER if found is None else found[0]

    def _over(self, spot: Spot, mw: float, online: float, held: list[Held]) -> tuple[float, float, TotalLimit] | None:
        """The limit that ``mw`` more would break."""
        return next(((left, y, x) for x in self.limits if x.counts(spot) and (t := x.tightest(held, online)) for left, y in (t,) if not stands_in_later_years(mw, left, x.mw)), None)

    def begins(self, spot: Spot, mw: float, year: int, lead: int, held: list[Held]) -> tuple[int | None, str]:
        """The first year from ``year`` on in which a plant may begin, and why it is not ``year``; ``None``: no known retirement and no end of a limit makes room."""
        over = self._over(spot, mw, year + lead, held)
        if over is None:
            return year, ""
        left, y, x = over
        stated = f"at most {x.mw:g} MW of {x.item}"
        why = f"{LIMITS}, row {x.cells.number}: {stated} in {max(y, year):g}, {max(left, 0.0):g} MW are left, and it has {mw:g} MW"
        changes = {h.until - lead for h in held} | {x.last + 1 - lead for x in self.limits}
        later = (int(s) for s in sorted(changes) if year < s < _EVER)
        return next((s for s in later if self._over(spot, mw, s + lead, held) is None), None), why

    def queue(self, assets: list[Row], waiting: list[Row], year: int) -> tuple[list[Held], list[tuple[int | None, str]]]:
        """What counts for one more decision, and for each plant that waits (in the order of the queue) when it may begin and why not now.

        One that has to wait keeps its place from the first year it can be online, and nobody behind it is held up: whoever fits beside it goes on.
        """
        held, turns = self.standing(assets), []
        for a in waiting:
            project = self._projects.get(str(a.get("project")))
            if project is None:
                raise ExchangeError(f"state_assets: {a['asset']} is waiting, but its project {a.get('project')!r} is not in {PROJECTS}")
            spot, lead = self.of_project(project), project.whole("lead_years")
            begin, why = self.begins(spot, float(a["mw"]), year, lead, held)
            if begin is not None:
                held.append(Held(spot, float(a["mw"]), begin + lead, _EVER, str(a["asset"]), "waiting"))
            turns.append((begin, why))
        return held, turns

    def left(self, held: list[Held], year: int) -> dict[str, float]:
        """Limit as an actor sees it -> MW that may still stand there from ``year`` on; 0 where it is full or exceeded."""
        out: dict[str, float] = {}
        for x in self.limits:
            if t := x.tightest(held, year):
                out[x.item] = max(min(t[0], out.get(x.item, _EVER)), 0.0)
        return out

    def exceeded(self, held: list[Held], year: int) -> list[str]:
        """Limits that what stands or is decided is above, from ``year`` on."""
        out = []
        for x in self.limits:
            t = x.tightest(held, year)
            if t and t[0] < -NEAR * max(x.mw, 1.0):
                out.append(f"{LIMITS}, row {x.cells.number}: {x.mw - t[0]:g} MW of {x.item} stand or are decided in {t[1]:g}, more than its {x.mw:g} MW. "
                           "Nothing is torn down for it, and nothing new begins there")
        return out

    def rows(self, held: list[Held], year: int) -> list[dict[str, Any]]:
        """Each limit with what it counts in ``year``, or in its first year where that comes later, by state, and the room from then on."""
        out = []
        for x in self.limits:
            at = max(year, x.first)
            t = x.tightest(held, at)
            by = dict.fromkeys(("standing", "building", "waiting"), 0.0)
            for h in held:
                if at < h.until and x.counts(h.spot):
                    by[h.status if h.status in by else "standing"] += h.mw
            out.append({"row": x.cells.number, "item": x.item, "year": None if t is None else int(at), **by, "left": None if t is None else max(t[0], 0.0),
                        "tightest_year": None if t is None else int(t[1])})
        return out
