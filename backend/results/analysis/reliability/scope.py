"""What the reliability studies count, stated once for all of them (fields of ``options.outageMcConfig``).

* ``electricityOnly``: demand and units of the electricity buses only. A link that brings another carrier to an electricity bus (a
  gas turbine, a fuel cell) is then a unit of its own, with its output as capacity and the outage columns of the ``links`` sheet.
  Absent = the demand and the generators of every bus on one node.
* ``hoursPerYear``: hours a year has when a window is scaled to it. Absent = 8760.
* Weather-driven carriers (:func:`backend.app.utils.renewables.weather_driven`) follow their profile. One that states a
  ``forced_outage_rate`` or ``partial_outage_rate`` of its own is drawn like any other unit, and its profile stays.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use
from backend.results.analysis import is_given, listed, missing

electricity_bus_scope = use("results_engine.electricity_bus_scope")
HOURS_PER_YEAR = use("results_engine.HOURS_PER_YEAR")
is_on = use("utils.is_on")
is_shedding = use("utils.is_shedding")
number = use("utils.number")
partial_outages = use("outages_app.outage_rates_partial_outages")
PartialOutages = use("outages_app.PartialOutages")
stated = use("outages_app.stated")
store_link_pairs = use("utils.store_link_pairs")
unit_counts = use("outages_app.unit_counts")
unit_outage_rates = use("outages_app.unit_outage_rates")
weather_driven = use("utils.weather_driven")

#: Where the two outage inputs are entered, by the block of the study that asks.
_SCREEN = {"outageMcConfig": "Outage Monte Carlo", "elccConfig": "Capacity credit (ELCC)", "convergenceConfig": "Convergence"}


def outage_place(block: str, column: str, field_name: str) -> str:
    """Where an outage input is entered: per unit, or once for all units of the study."""
    return f"the column {column} of the generators sheet, or for all units in Results > Reliability > {_SCREEN[block]} ({block}.{field_name})"


def study_outages(cfg: dict[str, Any]) -> tuple[float | None, float | None]:
    """``(forced outage rate, mean time to repair in h)`` the study states for units without their own; ``None`` = not given."""
    return tuple(number(cfg[k]) if is_given(cfg.get(k)) else None for k in ("forcedOutageRate", "mttrHours"))  # type: ignore[return-value]


def check_outage_inputs(model: dict[str, Any] | None, cfg: dict[str, Any], block: str) -> None:
    """Refuse a study before the solve when a unit it draws has no outage rate, or no repair time.

    Raises:
        ValueError: names the units and where to enter the value.
    """
    rate, repair = study_outages(cfg)
    follows = weather_driven((model or {}).get("carriers"))
    units = [r for r in (model or {}).get("generators") or [] if isinstance(r, dict) and is_given(r.get("name"))
             and (number(r.get("p_nom")) > 0 or is_on(r.get("p_nom_extendable")))]
    no_rate, no_repair = [], []
    for r in units:
        own = r.get("forced_outage_rate")
        if not is_given(own) and follows(str(r.get("carrier") or "")):
            continue  # its profile only
        if not is_given(own) and rate is None:
            no_rate.append(str(r["name"]))
        elif number(own if is_given(own) else rate) > 0 and repair is None and not is_given(r.get("mean_time_to_repair")):
            no_repair.append(str(r["name"]))
    if no_rate:
        raise missing(f"The forced outage rate of {listed(no_rate)}", outage_place(block, "forced_outage_rate", "forcedOutageRate"))
    if no_repair:
        raise missing(f"The mean time to repair (h) of {listed(no_repair)}", outage_place(block, "mean_time_to_repair", "mttrHours"))


@dataclass
class Scope:
    """The rules of one run. ``notes`` collects what the user should know about them."""

    network: pypsa.Network
    model: dict[str, Any]
    electricity_only: bool = False
    hours_per_year: float = HOURS_PER_YEAR
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        electric = electricity_bus_scope(self.network)
        #: Buses that count; ``None`` = all.
        self.buses = electric if self.electricity_only else None
        if electric is not None and not self.electricity_only:
            self.notes.append("The demand and the generators of all buses are added up on one node, those of heat, fuel and hydrogen too. Electricity only is a setting of the outage Monte Carlo.")
        self._weather = weather_driven(self.model.get("carriers"))
        names = [str(g) for g in self.network.generators.index]
        rates = [stated(self.model, "generators", c, names, self.network).fillna(0.0) for c in ("forced_outage_rate", "partial_outage_rate")]
        self._fails = {n for n in names if any(r[n] > 0 for r in rates)}

    def leaves_out(self, generator: str) -> bool:
        """Whether a generator is on a bus that does not count."""
        return self.buses is not None and str(self.network.generators.at[generator, "bus"]) not in self.buses

    def weather(self, carrier: str) -> bool:
        """Whether a carrier's output follows the weather."""
        return self._weather(carrier)

    def follows_weather(self, generator: str, carrier: str) -> bool:
        """Whether a generator has its profile only; ``False`` = it is drawn with random outages."""
        return self._weather(carrier) and generator not in self._fails

    def load(self) -> np.ndarray:
        """(T,) demand that counts (MW)."""
        load = self.network.get_switchable_as_dense("Load", "p_set")
        if self.buses is not None:
            load = load.loc[:, self.network.loads.loc[load.columns, "bus"].astype(str).isin(self.buses).to_numpy()]
        return load.sum(axis=1).reindex(self.network.snapshots).fillna(0.0).to_numpy(dtype=float)

    def fleet(self, fleet: Any) -> Any:
        """The storage fleet without storage units on buses that do not count (stores are found from the electricity buses already)."""
        units = self.network.storage_units
        if self.buses is None or units.empty:
            return fleet
        out = {str(s) for s in units.index[~units["bus"].astype(str).isin(self.buses)]}
        return fleet.without_names(out) if out else fleet

    def converters(self) -> list[tuple[str, str, float, np.ndarray]]:
        """``(link, carrier, MW of electricity, (T,) availability)`` of the links that bring another carrier to an electricity bus."""
        links = self.network.links
        if self.buses is None or links.empty:
            return []
        of_stores = {str(x) for pair in store_link_pairs(self.network).values() for x in (*pair.discharge, *pair.charge)}
        pmax = self.network.get_switchable_as_dense("Link", "p_max_pu")
        out = []
        for name in links.index:
            if str(name) in of_stores or str(links.at[name, "bus0"]) in self.buses or not bool(links.at[name, "active"]):
                continue
            gives = sum(
                number(links.at[name, "efficiency" if c == "bus1" else f"efficiency{c[3:]}"])
                for c in links.columns if c.startswith("bus") and c[3:].isdigit() and c != "bus0" and str(links.at[name, c]) in self.buses
            )
            mw = float(links.at[name, "p_nom_opt"]) * gives
            if mw > 0:
                out.append((str(name), str(links.at[name, "carrier"]), mw, pmax[name].to_numpy(dtype=float)))
        return out


def scope_of(network: pypsa.Network, options: dict[str, Any] | None, model: dict[str, Any] | None) -> Scope:
    """The scope a run's options state."""
    cfg = (options or {}).get("outageMcConfig") or {}
    hours = number(cfg.get("hoursPerYear"), HOURS_PER_YEAR)
    if hours <= 0:
        raise ValueError("outageMcConfig.hoursPerYear must be above 0: a window is scaled to the year with it.")
    return Scope(network, model or {}, bool(cfg.get("electricityOnly")), hours)


@dataclass(frozen=True)
class DrawnUnits:
    """The units that fail at random: generators, then converters. ``(G,)`` arrays, ``pmax`` (T, G)."""

    names: list[str]
    carriers: list[str]
    capacity: np.ndarray
    pmax: np.ndarray
    rates: np.ndarray
    repair_hours: np.ndarray
    partial: Any
    counts: np.ndarray
    #: Units without a rate of their own, that have the one the user stated for the study.
    from_study: int


def drawn_units(
    scope: Scope, names: list[str], capacity: list[float], carriers: list[str], pmax: pd.DataFrame | None, *, study_rate: float | None, study_repair_hours: float | None, block: str,
) -> DrawnUnits:
    """Outage data of the drawn generators ``names`` and of the converters of ``scope``. A converter that states no rate never fails.

    ``study_rate`` and ``study_repair_hours`` are what the user stated in ``options[block]`` for units without a value of their own.

    Raises:
        ValueError: a unit has no rate, or one that fails has no repair time; the message names the units and the place to enter it.
    """
    network, model, T = scope.network, scope.model, len(scope.network.snapshots)
    if study_rate is not None and not (0 <= study_rate < 1):
        raise ValueError(f"the forced outage rate {study_rate:g} is a share of time: 0 or above and below 1, since a unit that is always out has no repair")
    if study_repair_hours is not None and not study_repair_hours > 0:
        raise ValueError(f"the mean time to repair {study_repair_hours:g} h must be above 0: the chance of a repair is the step over it")
    if study_rate is None and names and (blank := stated(model, "generators", "forced_outage_rate", names, network)).isna().any():
        raise missing(f"The forced outage rate of {listed(blank.index[blank.isna()])}", outage_place(block, "forced_outage_rate", "forcedOutageRate"))
    sheets = [("generators", names, np.asarray(capacity, dtype=float), np.zeros((T, 0)) if pmax is None or not names else pmax[names].to_numpy(dtype=float), study_rate or 0.0)]
    links = scope.converters()
    if links:
        sheets.append(("links", [x[0] for x in links], np.array([x[2] for x in links]), np.column_stack([x[3] for x in links]), 0.0))
    parts = []
    for sheet, units, cap, profile, rate in sheets:
        if not units:
            continue
        rates, repairs = unit_outage_rates(network, model, units, default_rate=rate, default_repair_hours=study_repair_hours or np.nan, sheet=sheet)
        if no_repair := [u for u, f, h in zip(units, rates, repairs) if f > 0 and np.isnan(h)]:
            raise missing(f"The mean time to repair (h) of {listed(no_repair)}", outage_place(block, "mean_time_to_repair", "mttrHours").replace("generators", sheet))
        third = partial_outages(network, model, units, rates, repairs, sheet=sheet) or PartialOutages(np.zeros(len(units)), np.ones(len(units)), repairs.copy())
        if no_repair := [u for u, q, h in zip(units, third.rate, third.repair_hours) if q > 0 and np.isnan(h)]:
            raise missing(f"The mean length of a partial outage (h) of {listed(no_repair)}", f"the column partial_outage_repair_hours of the {sheet} sheet")
        # A unit that never fails needs no repair time; 1 h keeps the chain defined and changes nothing.
        repairs = np.where(np.isnan(repairs), 1.0, repairs)
        third = PartialOutages(third.rate, third.capacity, np.where(np.isnan(third.repair_hours), 1.0, third.repair_hours))
        parts.append((units, cap, profile, rates, repairs, third, unit_counts(network, model, units, cap, sheet=sheet)))
    if not parts:
        return DrawnUnits([], [], np.zeros(0), np.zeros((T, 0)), np.zeros(0), np.zeros(0), None, np.zeros(0, dtype=int), 0)
    third = PartialOutages(*(np.concatenate([getattr(p[5], a) for p in parts]) for a in ("rate", "capacity", "repair_hours")))
    from_study = int(stated(model, "generators", "forced_outage_rate", names, network).isna().sum()) if names else 0
    return DrawnUnits(
        names=[n for p in parts for n in p[0]], carriers=[*carriers, *(x[1] for x in links)],
        capacity=np.concatenate([p[1] for p in parts]), pmax=np.concatenate([p[2] for p in parts], axis=1),
        rates=np.concatenate([p[3] for p in parts]), repair_hours=np.concatenate([p[4] for p in parts]),
        partial=third if (third.rate > 0).any() else None, counts=np.concatenate([p[6] for p in parts]), from_study=from_study,
    )


def positive(value: Any, default: int, name: str) -> int:
    """A count of the study's settings; the default of the setting where it is blank. Below 1 there is nothing to calculate."""
    out = int(number(value, default))
    if out < 1:
        raise ValueError(f"{name} is {out}: at least 1 is needed")
    return out
