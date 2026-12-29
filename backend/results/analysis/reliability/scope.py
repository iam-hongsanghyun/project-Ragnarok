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

electricity_bus_scope = use("results_engine.electricity_bus_scope")
HOURS_PER_YEAR = use("results_engine.HOURS_PER_YEAR")
is_shedding = use("utils.is_shedding")
number = use("utils.number")
partial_outages = use("outages_app.outage_rates_partial_outages")
PartialOutages = use("outages_app.PartialOutages")
stated = use("outages_app.stated")
store_link_pairs = use("utils.store_link_pairs")
unit_counts = use("outages_app.unit_counts")
unit_outage_rates = use("outages_app.unit_outage_rates")
weather_driven = use("utils.weather_driven")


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
    #: Units without a rate of their own, that have the one of the study.
    assumed: int


def drawn_units(
    scope: Scope, names: list[str], capacity: list[float], carriers: list[str], pmax: pd.DataFrame | None, *, default_rate: float, default_repair_hours: float,
) -> DrawnUnits:
    """Outage data of the drawn generators ``names`` and of the converters of ``scope``. A converter that states no rate never fails."""
    network, model, T = scope.network, scope.model, len(scope.network.snapshots)
    if not (0 <= default_rate < 1):
        raise ValueError(f"the forced outage rate {default_rate:g} is a share of time: 0 or above and below 1, since a unit that is always out has no repair")
    if not default_repair_hours > 0:
        raise ValueError(f"the mean time to repair {default_repair_hours:g} h must be above 0: the chance of a repair is the step over it")
    sheets = [("generators", names, np.asarray(capacity, dtype=float), np.zeros((T, 0)) if pmax is None or not names else pmax[names].to_numpy(dtype=float), default_rate)]
    links = scope.converters()
    if links:
        sheets.append(("links", [x[0] for x in links], np.array([x[2] for x in links]), np.column_stack([x[3] for x in links]), 0.0))
    parts = []
    for sheet, units, cap, profile, rate in sheets:
        if not units:
            continue
        rates, repairs = unit_outage_rates(network, model, units, default_rate=rate, default_repair_hours=default_repair_hours, sheet=sheet)
        third = partial_outages(network, model, units, rates, repairs, sheet=sheet) or PartialOutages(np.zeros(len(units)), np.ones(len(units)), repairs.copy())
        parts.append((units, cap, profile, rates, repairs, third, unit_counts(network, model, units, cap, sheet=sheet)))
    if not parts:
        return DrawnUnits([], [], np.zeros(0), np.zeros((T, 0)), np.zeros(0), np.zeros(0), None, np.zeros(0, dtype=int), 0)
    third = PartialOutages(*(np.concatenate([getattr(p[5], a) for p in parts]) for a in ("rate", "capacity", "repair_hours")))
    blank = int(stated(model, "generators", "forced_outage_rate", names, network).isna().sum()) if names else 0
    return DrawnUnits(
        names=[n for p in parts for n in p[0]], carriers=[*carriers, *(x[1] for x in links)],
        capacity=np.concatenate([p[1] for p in parts]), pmax=np.concatenate([p[2] for p in parts], axis=1),
        rates=np.concatenate([p[3] for p in parts]), repair_hours=np.concatenate([p[4] for p in parts]),
        partial=third if (third.rate > 0).any() else None, counts=np.concatenate([p[6] for p in parts]), assumed=blank,
    )


def positive(value: Any, default: int, name: str) -> int:
    """A count the user states; the default where it is blank. Below 1 there is nothing to calculate."""
    out = int(number(value, default))
    if out < 1:
        raise ValueError(f"{name} is {out}: at least 1 is needed")
    return out
