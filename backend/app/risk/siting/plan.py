"""One potential, the user's choices and the model: which plants would come out, and why what is missing is missing. Nothing is written here."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from scipy import sparse

from . import availability as av
from . import raster as rasters
from .cut import Piece, Slice, cut, order
from .potential import Mapping, Place, Places, PotentialError, Source, places_of
from .share import NEAREST, Bus, BusChoice, Left, Part, Sharing, choose_buses, share

EXPANSION, EXISTING, MARKET = "expansion", "existing", "market"
Model = dict[str, list[dict[str, Any]]]


class Cut(BaseModel):
    """How what a bus gets is cut into plants."""

    model_config = {"extra": "forbid"}

    sizeMw: dict[str, float] = Field({}, description="Carrier -> greatest size of one plant (MW). A carrier without one gets one plant per bus.")
    byClass: bool = Field(False, description="Plants hold places of one class only.")
    bestClass: Literal["", "lowest", "highest"] = Field("", description="Which class is the best, for the order of places with the same availability. Blank = the class says nothing.")
    wholeUnits: bool = Field(False, description="Expansion: a plant is built whole or not at all (p_nom_mod). Makes the run an integer problem.")


class Availability(BaseModel):
    """Hourly availability of the places."""

    model_config = {"extra": "forbid"}

    utcOffset: float | None = Field(None, ge=-14, le=14, description="Hours the model's clock is ahead of UTC. Blank = the file has the model's clock.")
    missing: Literal["", "leave_out", "flat"] = Field("", description="Places without an availability: leave them out, or take the flat value of their carrier.")
    flat: dict[str, float] = Field({}, description="Carrier -> flat availability (0-1) for missing = flat.")


class Weather(BaseModel):
    """Where availability that the file does not have can be taken from, on request (``/weather``)."""

    model_config = {"extra": "forbid"}

    source: str = ""
    dateFrom: str = ""
    dateTo: str = ""
    kinds: dict[str, Literal["", "solar", "wind"]] = Field({}, description="Carrier -> solar or wind, the conversion that fits it.")
    performanceRatio: float | None = Field(None, gt=0, le=1, description="Solar: share of the panel output that is left after losses.")
    gridPoints: int | None = Field(None, ge=1, description="Points of a grid over the places; each place takes the nearest. Blank = the weather of each place itself.")


class Standing(BaseModel):
    """Capacity that stands already."""

    model_config = {"extra": "forbid"}

    mode: Literal["", "none", "column", "model"] = Field("", description="none = the potential is what can still be added; column = take off the built column; model = take off the plants of the "
                                                         "same carrier at the bus in the model.")
    take: Literal["", "best", "share"] = Field("", description="Mode model: off the best places first, or off all in proportion.")


class Terms(BaseModel):
    """Costs and terms of one carrier. Blank stays blank."""

    model_config = {"extra": "forbid"}

    overnightCost: float | None = Field(None, ge=0, description="Overnight cost (currency/MW) where the file has none.")
    lifetime: float | None = Field(None, gt=0, description="Life (years).")
    fixedCost: float | None = Field(None, ge=0, description="Fixed cost (currency/MW/year).")
    marginalCost: float | None = Field(None, description="Variable cost (currency/MWh).")
    leadYears: int | None = Field(None, ge=0, description="Market: years from the decision to operation.")
    finance: str = Field("", description="Market: name in RAGNAROK_SimFinance.")
    owner: str = Field("", description="Existing: owner of the plants. Market: actor or type that can build them, blank = all.")
    buildingYears: int | None = Field(None, ge=0)
    debtEnergy: float | None = Field(None, ge=0, le=1)
    co2: float | None = Field(None, ge=0, description="Market: t/MWh of energy sold.")
    priority: str = ""


class Entry(BaseModel):
    """How the plants enter the model."""

    model_config = {"extra": "forbid"}

    way: Literal["", "expansion", "existing", "market"] = Field("", description="expansion = the run chooses the size; existing = they stand; market = projects of the market simulation.")
    years: list[int] = Field([], description="Expansion: years in which a plant can be built, one copy each. Its place is used once: the copies share the MW of the plant. Blank = no year.")
    terms: dict[str, Terms] = {}
    connectionCostPerMwKm: float | None = Field(None, ge=0, description="Cost of the connection (currency/MW/km), added by distance.")
    discountRate: float | None = Field(None, ge=0, lt=1, description="Expansion: fraction. Blank = the discount rate of the project.")


class Plan(BaseModel):
    """Everything a user states about one potential. Blank fields stay blank until they are stated."""

    model_config = {"extra": "forbid"}

    mapping: Mapping = Mapping()
    raster: rasters.Raster = rasters.Raster()
    sharing: Sharing = Sharing()
    buses: BusChoice = BusChoice()
    cut: Cut = Cut()
    availability: Availability = Availability()
    weather: Weather = Weather()
    standing: Standing = Standing()
    entry: Entry = Entry()


@dataclass
class Series:
    """Hourly availability that is stored with a potential."""

    #: From the user: UTC index; a column is the name of a place, or ``name:carrier``.
    own: pd.DataFrame | None = None
    #: From the weather: UTC index; a column is the row of a place.
    weather: pd.DataFrame | None = None
    #: Row -> latitude, longitude and conversion the weather was fetched for.
    weather_for: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class Result:
    """What a plan gives on a model."""

    places: list[Place]
    problems: list[dict[str, Any]]
    fingerprint: str
    notes: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    parts: list[tuple[Part, str]] = field(default_factory=list)
    pieces: list[Piece] = field(default_factory=list)
    left: list[dict[str, Any]] = field(default_factory=list)
    #: Snapshots x places with an hourly series; ``column`` finds the place.
    hourly: np.ndarray | None = None
    column: dict[int, int] = field(default_factory=dict)
    mean: dict[int, float] = field(default_factory=dict)
    #: (bus, carrier) -> MW that stand in the model.
    standing: dict[tuple[str, str], float] = field(default_factory=dict)
    buses: int = 0
    how: dict[str, int] = field(default_factory=dict)
    #: A raster: cells with capacity, and the area of each bus for the map.
    cells: int = 0
    outlines: list[tuple[str, Any]] = field(default_factory=list)

    def left_out(self, place: int | None, mw: float, reason: str) -> None:
        if mw > 0:
            p = self.places[place] if place is not None else None
            self.left.append({"row": p.row if p else None, "name": p.name if p else "", "carrier": p.carrier if p else "", "mw": mw, "reason": reason})

    def series(self) -> np.ndarray | None:
        """Availability of each plant in each snapshot (snapshots x plants), by MW over its places; NaN for a plant that is flat all year."""
        if self.hourly is None:
            return None
        hourly = np.full((self.hourly.shape[0], len(self.pieces)), np.nan)
        rows, cols, weights, flat = [], [], [], np.zeros(len(self.pieces))
        moving = [k for k, p in enumerate(self.pieces) if any(s.key in self.column for s, _ in p.holds)]
        for k in moving:
            for s, mw in self.pieces[k].holds:
                if s.key in self.column:
                    rows.append(self.column[s.key])
                    cols.append(k)
                    weights.append(mw / self.pieces[k].mw)
                else:
                    flat[k] += mw / self.pieces[k].mw * s.availability
        share_of = sparse.csr_matrix((weights, (cols, rows)), shape=(len(self.pieces), self.hourly.shape[1]))
        hourly[:, moving] = (share_of @ self.hourly.T).T[:, moving] + flat[moving]
        return hourly


def number(v: Any) -> float:
    """A cell as a number; blank or text = 0."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def text(v: Any) -> str:
    """A cell as text; blank = empty."""
    return "" if v is None or v != v else str(v).strip()


def labels_and_weights(model: Model) -> tuple[list[Any], np.ndarray]:
    """The snapshots of the model in order, with their weights (h)."""
    rows = [r for r in model.get("snapshots") or [] if text(r.get("snapshot"))]
    w = [r.get("generators") if text(r.get("generators")) else r.get("objective") if text(r.get("objective")) else 1.0 for r in rows]
    return [r["snapshot"] for r in rows], np.array([number(x) for x in w], float)


def mean_load(model: Model) -> dict[str, float]:
    """Bus -> mean load (MW) of its loads, with the weights of the snapshots."""
    out: dict[str, float] = defaultdict(float)
    rows = model.get("loads-p_set") or []
    frame = pd.DataFrame(rows).apply(pd.to_numeric, errors="coerce") if rows else pd.DataFrame()
    weights = labels_and_weights(model)[1]
    w = weights if len(weights) == len(frame) and weights.sum() > 0 else np.ones(len(frame))
    for r in model.get("loads") or []:
        name = text(r.get("name"))
        value = float(np.average(frame[name].fillna(0.0), weights=w)) if name in frame.columns and len(frame) else number(r.get("p_set"))
        out[text(r.get("bus"))] += value
    return dict(out)


def standing_in(model: Model) -> tuple[dict[tuple[str, str], float], dict[tuple[str, str], int]]:
    """``(MW, number of extendable plants)`` by bus and carrier: generators and storage units, and links by the electricity they give."""
    mw: dict[tuple[str, str], float] = defaultdict(float)
    grow: dict[tuple[str, str], int] = defaultdict(int)
    for sheet, bus, gives in (("generators", "bus", False), ("storage_units", "bus", False), ("links", "bus1", True)):
        for r in model.get(sheet) or []:
            if text(r.get("active")).lower() in ("false", "0", "0.0"):
                continue
            at = (text(r.get(bus)), text(r.get("carrier")))
            size = number(r.get("p_nom")) * ((number(r.get("efficiency")) if text(r.get("efficiency")) else 1.0) if gives else 1.0)
            if size > 0:
                mw[at] += size
            if text(r.get("p_nom_extendable")).lower() in ("true", "1", "1.0"):
                grow[at] += 1
    return dict(mw), dict(grow)


def find_series(places: list[Place], series: Series, plan: Plan, notes: list[str]) -> tuple[dict[int, str], dict[int, str]]:
    """Place -> its column in the user's file, and in the weather."""
    own: dict[int, str] = {}
    fetched: dict[int, str] = {}
    if series.own is not None:
        columns, kinds = {str(c).strip(): str(c) for c in series.own.columns}, defaultdict(set)
        for p in places:
            kinds[p.name].add(p.carrier)
        unclear = set()
        for i, p in enumerate(places):
            if f"{p.name}:{p.carrier}" in columns:
                own[i] = columns[f"{p.name}:{p.carrier}"]
            elif p.name in columns:
                if len(kinds[p.name]) > 1:
                    unclear.add(p.name)
                else:
                    own[i] = columns[p.name]
        if unclear:
            notes.append(f"The hourly series of {', '.join(sorted(unclear)[:6])} fit(s) places of several carriers and is not used. Name the columns like {sorted(unclear)[0]}:solar.")
        if spare := set(columns.values()) - set(own.values()):
            notes.append(f"{len(spare)} hourly series belong(s) to no place: {', '.join(sorted(spare)[:6])}{' ...' if len(spare) > 6 else ''}.")
    if series.weather is not None:
        for i, p in enumerate(places):
            made = series.weather_for.get(str(p.row))
            if i not in own and made and made["kind"] == plan.weather.kinds.get(p.carrier) and abs(made["lat"] - p.lat) < 1e-6 and abs(made["lon"] - p.lon) < 1e-6:
                fetched[i] = str(p.row)
    return own, fetched


def _availability(out: Result, series: Series, plan: Plan, model: Model) -> set[int]:
    """Give each place its availability; returns the places that have none."""
    labels, weights = labels_and_weights(model)
    own, fetched = find_series(out.places, series, plan, out.notes)
    found: list[np.ndarray] = []
    for of, frame, what in ((own, series.own, "the uploaded series"), (fetched, series.weather, "the weather")):
        if not of or frame is None:
            continue
        columns = list(dict.fromkeys(of.values()))
        if labels:
            got = av.align(frame[columns], plan.availability.utcOffset or 0.0, labels)
            values = got.values
            if got.unmatched:
                blank = ~np.isfinite(values)
                if len(frame) == len(labels) and pd.isna(av.times_of(labels)).all():
                    values = frame[columns].to_numpy(float)
                    out.notes.append(f"The snapshots of the model are no times, so {what} was taken in its order.")
                if (bad := ~np.isfinite(values)).any():
                    lost = {columns[k] for k in np.flatnonzero(bad.any(axis=0))}
                    out.notes.append(f"{int(blank.sum())} value(s) of {what} fit no snapshot ({', '.join(sorted(lost)[:4])}); these places count as without hourly availability.")
                    of = {i: c for i, c in of.items() if c not in lost}
            for key, n in got.counts.items():
                out.how[key] = out.how.get(key, 0) + n
            means = av.weighted_mean(np.nan_to_num(values), weights)
        else:
            values = np.zeros((0, len(columns)))
            means = np.nanmean(frame[columns].to_numpy(float), axis=0)
        first = sum(f.shape[1] for f in found)
        found.append(values)
        for i, c in of.items():
            if labels:
                out.column[i] = first + columns.index(c)
            out.mean[i] = float(means[columns.index(c)])
    if found and labels:
        out.hourly = np.hstack(found)
    if out.mean and not labels:
        out.notes.append("The model has no snapshots, so the mean of each hourly series is used as a flat availability.")
    if fetched:
        out.notes.append(f"{len(fetched)} place(s) have no hourly availability in the file and take that of the weather.")
    other = [f"{n} from {av.HOW[k]}" for k, n in out.how.items() if n and k != "exact"]
    if other:
        out.notes.append(f"Hourly values that the series do not have at the time of the snapshot: {', '.join(other)}.")
    flat = 0
    for i, p in enumerate(out.places):
        if i not in out.mean and p.availability is not None:
            out.mean[i] = p.availability
            flat += 1
    if flat:
        out.notes.append(f"{flat} place(s) have no hourly availability; their mean from the file is used flat in every snapshot.")
    none = {i for i in range(len(out.places)) if i not in out.mean}
    if none and plan.availability.missing == "flat":
        given = plan.availability.flat
        for i in [i for i in none if out.places[i].carrier in given]:
            out.mean[i] = float(given[out.places[i].carrier])
            none.discard(i)
        if short := sorted({out.places[i].carrier for i in none}):
            out.missing.append(f"The flat availability (0-1) of {', '.join(short)}.")
    if any(not 0 <= x <= 1 for x in plan.availability.flat.values()):
        raise PotentialError("A flat availability must be 0 to 1.")
    return none


def _take_off(slices: list[Slice], out: Result, plan: Plan) -> list[Slice]:
    """The slices without what stands in the model at their bus."""
    groups: dict[tuple[str, str], list[Slice]] = defaultdict(list)
    for s in slices:
        groups[s.bus, s.carrier].append(s)
    kept: list[Slice] = []
    for at, own in groups.items():
        stands, total = out.standing.get(at, 0.0), sum(s.mw for s in own)
        off = min(stands, total)
        if stands > total * (1 + 1e-9):
            out.notes.append(f"{at[0]}, {at[1]}: {stands:,.6g} MW stand in the model, more than the {total:,.6g} MW of its potential. Nothing is left to add there.")
        own.sort(key=order(plan.cut.bestClass))
        for s in own:
            cutoff = s.mw * off / total if plan.standing.take == "share" else min(off, s.mw)
            if plan.standing.take != "share":
                off -= cutoff
            out.left_out(s.key, cutoff, "already built (plants in the model)")
            if s.mw - cutoff > 1e-9 * s.mw:
                kept.append(replace(s, mw=s.mw - cutoff))
    return kept


def _asked(out: Result, plan: Plan, rate: float | None) -> None:
    """What the chosen way still needs."""
    way, carriers = plan.entry.way, sorted({p.carrier for p in out.pieces})
    if not way:
        out.missing.append("The way the plants enter the model: expansion, existing or market.")
        return
    for c in carriers:
        t, own = plan.entry.terms.get(c, Terms()), [p for p in out.pieces if p.carrier == c]
        if way == EXISTING:
            continue
        if any(p.mean("cost") is None for p in own):
            out.missing.append(f"The overnight cost of {c} (currency/MW). 0 can be stated.")
        priced = any((p.mean("cost") or 0) > 0 for p in own) or bool(plan.entry.connectionCostPerMwKm)
        if t.lifetime is None and (way == MARKET or priced or plan.entry.years):
            out.missing.append(f"The life of {c} (years).")
        if way == MARKET:
            for name, value in (("fixed cost (currency/MW/year)", t.fixedCost), ("variable cost (currency/MWh)", t.marginalCost), ("lead time (years)", t.leadYears),
                                ("terms of finance (a name in RAGNAROK_SimFinance)", t.finance or None)):
                if value is None:
                    out.missing.append(f"The {name} of {c}.")
    if way == EXPANSION and rate is None:
        out.missing.append("The discount rate: PyPSA turns an overnight cost into a yearly one with it. State it here or in the settings of the project.")
    if plan.cut.wholeUnits and way == EXPANSION:
        if short := [c for c in carriers if not plan.cut.sizeMw.get(c)]:
            out.missing.append(f"The size of a plant (MW) of {', '.join(short)}: whole units need one.")


def _say(out: Result, plan: Plan, grow: dict[tuple[str, str], int], periods: list[int]) -> None:
    """What the user should know about the plants."""
    way, at = plan.entry.way, {(p.bus, p.carrier) for p in out.pieces}
    if way == EXPANSION:
        if plan.cut.wholeUnits:
            out.notes.append("Whole units: each plant is built whole or not at all. The run becomes an integer problem and takes longer.")
        elif any(p.number > 1 for p in out.pieces):
            alike = len(out.pieces) - len({(p.bus, p.carrier, p.klass, round(p.mean("availability"), 9), round(p.mean("km"), 6), p.mean("cost")) for p in out.pieces})
            out.notes.append("Plants of one bus that are alike do not change the result of a linear run and only make it slower"
                             + (f"; {alike} plant(s) here have the same availability, distance and cost as another one" if alike else "")
                             + ". A size matters where the places differ, or with whole units.")
        if plan.entry.years and (other := sorted(set(plan.entry.years) - set(periods))) and periods:
            out.notes.append(f"{', '.join(map(str, other))} is no investment period of the project ({', '.join(map(str, periods))}); a plant can be built only in a year that is one.")
        if not plan.entry.years and len(periods) > 1:
            out.notes.append(f"The project has investment periods ({', '.join(map(str, periods))}). Without years each plant gets one size for all of them; state the years to let the run choose when.")
        if others := sorted(f"{b} {c}" for (b, c), n in grow.items() if n and (b, c) in at):
            out.notes.append(f"Other plants that the run can enlarge stand at {', '.join(others[:6])}{' ...' if len(others) > 6 else ''}. This potential does not limit them.")
    if way != MARKET and plan.standing.mode == "none" and (stands := {k: v for k, v in out.standing.items() if k in at}):
        out.notes.append(f"{sum(stands.values()):,.6g} MW of the same carriers stand at these buses and are not taken off, as chosen.")


def _buses(model: Model, plan: Plan) -> tuple[list[Bus], list[str]]:
    by_region = plan.sharing.method == "region"
    return choose_buses(model.get("buses") or [], plan.buses, plan.sharing.regionColumn if by_region else "", mean_load(model) if by_region and plan.sharing.within == "load" else {})


def locate(source: Source, model: Model, plan: Plan) -> Places:
    """The places of the files: its rows, or for a raster what each bus gets of its cells.

    Raises:
        PotentialError: something that is needed to read them is not stated.
    """
    if source.raster is None:
        return places_of(source, plan.mapping)
    buses = _buses(model, plan)[0]
    why = "" if plan.sharing.method == NEAREST else "How the raster is shared: by nearest bus. Its cells have no region." if plan.sharing.method else "How the potential is shared: a raster by nearest bus."
    if not why and not buses:
        why = "No bus with coordinates takes part."
    return rasters.places(source.raster, plan.raster, plan.mapping.carrierValue.strip(), [] if why else buses, plan.sharing.maxDistanceKm, why)


def compute(found: Places, series: Series, model: Model, plan: Plan, *, discount_rate: float | None = None, periods: list[int] | None = None) -> Result:
    """The plants a plan makes from a potential on a model.

    Args:
        found: The places of the file (:func:`.potential.places_of`).
        series: Hourly availability stored with the potential.
        model: Sheets of the model; without the plants of an earlier application that is being replaced.
        plan: The user's choices. What is still blank and needed is listed in ``missing`` and stops nothing here.
        discount_rate: The rate that will be used (fraction).
        periods: Investment periods of the project.

    Returns:
        The plants, what is left out with its MW and reason, and what is missing. The MW attached and left out add up to what the usable places have.

    Raises:
        PotentialError: a choice does not fit the file or the model.
    """
    out = Result(found.places, found.problems, found.fingerprint(), list(found.notes), cells=found.cells, outlines=found.outlines)
    if any(x <= 0 or not math.isfinite(x) for x in plan.cut.sizeMw.values()):
        raise PotentialError("The size of a plant must be above 0 MW. Leave it blank for one plant per bus.")
    buses, said = _buses(model, plan)
    out.notes += said
    out.buses = len(buses)
    without = _availability(out, series, plan, model)
    if found.shared:
        without -= {x.place for x in found.shared[1]}
    if without and plan.availability.missing == "":
        kinds = sorted({out.places[i].carrier for i in without})
        out.missing.append(f"The availability of {len(without)} place(s) ({', '.join(kinds)}): upload hourly series, fill them from the weather, leave these places out, or state a flat value.")
    try:
        parts, left = found.shared or share(out.places, buses, plan.sharing)
        out.missing += found.missing
    except PotentialError as exc:
        out.missing.append(str(exc))
        parts, left = [], [Left(i, 1.0, "not shared yet") for i in range(len(out.places))]
    built = any(p.built > 0 for p in out.places)
    net = [max(p.mw - p.built, 0.0) if plan.standing.mode == "column" else p.mw for p in out.places]
    if plan.standing.mode == "column":
        if not plan.mapping.built:
            out.missing.append("The column with the capacity already built, which is to be taken off.")
        over = [p.name for p in out.places if p.built > p.mw]
        if over:
            out.notes.append(f"{len(over)} place(s) have more built than their potential and add nothing: {', '.join(over[:6])}{' ...' if len(over) > 6 else ''}.")
        for i, p in enumerate(out.places):
            if i not in without:
                out.left_out(i, p.mw - net[i], "already built (column of the file)")
    for i in sorted(without):
        out.left_out(i, out.places[i].mw, "no availability")
    for x in left:
        if x.place not in without:
            out.left_out(x.place, net[x.place] * x.share, x.reason)
    terms, slices = plan.entry.terms, []
    for part in parts:
        p, bus = out.places[part.place], buses[part.bus].name
        out.parts.append((part, bus))
        if part.place not in without and net[part.place] > 0:
            cost = p.cost if p.cost is not None else terms[p.carrier].overnightCost if p.carrier in terms else None
            slices.append(Slice(part.place, bus, p.carrier, p.klass, net[part.place] * part.share, out.mean[part.place], part.km, cost, p.row, p.availability or 0.0))
    out.standing, grow = standing_in(model)
    at = {(s.bus, s.carrier) for s in slices}
    if plan.standing.mode == "" and (built or any(k in at for k in out.standing)):
        stands = sum(v for k, v in out.standing.items() if k in at)
        out.missing.append("What to do with capacity that stands already (" + " and ".join(filter(None, [
            "the file has a column for it" if built else "", f"{stands:,.6g} MW of these carriers stand at these buses" if stands else ""])) + "): take it off, or say that the potential is what can still be added.")
    if plan.standing.mode == "model":
        if not plan.standing.take:
            out.missing.append("Where the standing capacity is taken off: the best places first, or all in proportion.")
        slices = _take_off(slices, out, plan)
    if plan.cut.byClass and not plan.mapping.klass and plan.raster.second != "class":
        out.missing.append("The column with the class, for plants by class.")
    out.pieces = cut(slices, plan.cut.sizeMw, plan.cut.byClass, plan.cut.bestClass)
    _asked(out, plan, discount_rate)
    _say(out, plan, grow, periods or [])
    return out
