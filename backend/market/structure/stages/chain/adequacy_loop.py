r"""The LT and PASA loop: LT builds until PASA measures the reliability the user asked for (docs/optimisation-chain.md §1.8, §2.2).

PASA draws outage samples on the capacities LT chose and measures the loss-of-load expectation. Above the target, LT is solved again
with one more row, its firm-capacity requirement.

Algorithm:
    Measure, with ``N`` samples:

    $$ LOLE = \frac{8760}{\sum_t w_t}\sum_t w_t\,\frac{1}{N}\sum_{n=1}^{N}\mathbb 1[G_{n,t} < L_t], \qquad
       \Delta R = \min\{x \ge 0 : LOLE(G + x) \le LOLE^{*}\} $$
    ASCII: LOLE = 8760/sum(w) * sum_t w[t] * share of samples with G < L; dR = smallest firm MW x with LOLE(G + x) <= target

    Requirement of LT in pass ``k + 1``:

    $$ \sum_{i \in F} \kappa_i P_i \ge R^{(k+1)}, \qquad R^{(k+1)} = \max\Big(R^{(k)},\ \sum_{i \in F} \kappa_i \hat P_i^{(k)} + \Delta R^{(k)}\Big) $$
    ASCII: sum_i kappa[i]*P[i] >= R_next; R_next = max(R, sum_i kappa[i]*P_hat[i] + dR)

    With the setting ``reliabilityMeasure`` = ``eue`` the target is on energy, and :math:`EUE` takes the place of :math:`LOLE` everywhere above:

    $$ EUE = \frac{8760}{\sum_t w_t}\sum_t w_t\,\frac{1}{N}\sum_{n=1}^{N}\max(L_t - G_{n,t},\,0) $$
    ASCII: EUE = 8760/sum(w) * sum_t w[t] * mean over samples of max(L - G, 0)  (MWh per year; target eueTarget)

    :math:`G_{n,t}`: available power in sample ``n``, storage included (MW), :math:`L_t`: load (MW), :math:`w_t`: snapshot weight (h),
    :math:`LOLE^*`: target (h per year), :math:`\Delta R`: shortfall (MW of firm capacity), :math:`F`: the assets LT can size,
    :math:`P_i` / :math:`\hat P_i`: capacity of asset ``i`` / the one LT chose (MW), :math:`\kappa_i`: capacity credit (per unit),
    :math:`R`: firm capacity the assets of ``F`` must give (MW). Fixed assets would add the same number to both sides, so they are left out.

    The credits are set once, after the first pass, and kept. :math:`R` can then only rise. The last word is always the LOLE measured on
    the capacities themselves, never the credits.

**Credits.** A unit that can be switched on: ``(1 - f) * a``, with ``f`` its forced outage rate and ``a`` its mean ``p_max_pu`` in the hours
at risk. Wind, solar and storage units: the firm MW that a block of :math:`\Delta R` MW of it replaces, by the search of the ELCC study,
which halves its range ``credit_steps`` times.
An asset with a number in the column ``capacity_credit`` (MW per MW) has that credit, whatever its kind.
Stores with links, lines and transformers: 0. They still count in what is measured.

**Size of one unit.** A row fails as one block unless ``outage_unit_mw`` says how large one unit is. More MW of such a row do not help in the hours
it is out, so a target below that may stay out of reach; the results name these rows (``largeUnitWarnPct``).

**Investment periods.** One LT run serves every period, so each period that misses the target has its own :math:`R` and credits, and its sum runs over
the assets of :math:`F` that exist in it (:func:`search`).

**Operating reserve.** With ``pasaReserve`` on, :math:`G_{n,t}` is what is left after the reserve (:mod:`.reserve_share`).

**Transmission.** To start with, PASA sees the electric system without its network, so it cannot see a shortfall behind a line. ST can. With ``pasaNetwork`` on, the
buses form regions (:mod:`.pasa_network`) and the shortfall is that of the worst cut between them (:mod:`backend.results.analysis.reliability.region_cuts`).
:math:`\Delta R` is then firm power that reaches every region, so it is the least that can be missing. The credit of an asset counts only the hours at risk
in which more power in its region helps, and an asset between two regions has one too. LT has one requirement for the whole system: it does not know in
which region the capacity is missing, except through the credits.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain.paths import Settings
from backend.results.analysis.reliability.adequacy import StorageFleet, StorageReserve
from backend.results.analysis.reliability.region_cuts import RegionCuts, Shortfall, Ties

from . import pasa_network, reserve_share
from .capacities import NOMINAL

compute_adequacy = use("reliability.compute_adequacy")
extract_storage_fleet = use("reliability.extract_storage_fleet")
reservoir_inflow = use("reliability.reservoir_inflow")
storage_dispatch = use("reliability.storage_dispatch")
_elcc_for_carrier = use("reliability._elcc_for_carrier")
smallest_firm_block = use("reliability.smallest_firm_block")
_per_member_metrics = use("reliability._per_member_metrics")
sample_outage_masks = use("outages_app.sample_outage_masks")
EPS_MW = use("reliability.EPS_MW")
ms = use("outages_app.maintenance_schedule")
build_components = use("network_engine.build_components")
run_times = use("network_engine.run_times")
electric_buses = use("utils.electric_buses")
electric_share = use("utils.electric_share")
store_link_pairs = use("utils.store_link_pairs")
is_variable_renewable = use("utils.is_variable_renewable")
is_shedding = use("utils.is_shedding")
maintenance = use("outages_app.maintenance")
outages = use("outages_app.units")

ROW = "chain-firm-capacity"
_log = logging.getLogger("pypsa_gui.chain")


class System:
    """Available power of the electric system in every outage sample, on the model's own snapshots.

    Args:
        model: the workbook, with capacities fixed and maintenance dated.
        options: the run's options (its window).
        settings: the chain settings (samples, seed, outage rates, steps of the credit search).
        drawn: the samples themselves, each the share of every failing row that is out, ``(component, name) -> (T,)``; they then take the
            place of ``lole_samples`` drawn from ``lole_seed``.
        measure: ``False`` stops after the regions are made (:attr:`regions`); nothing is sampled.
    """

    def __init__(
        self, model: dict[str, Any], options: dict[str, Any], settings: Settings,
        drawn: Iterable[dict[tuple[str, str], np.ndarray]] | None = None, measure: bool = True,
    ) -> None:
        #: Units that can fail; lines and transformers only where PASA counts what they carry.
        self.failing = {(u.component, u.name): u for u in (
            *outages.units(model), *(pasa_network.failing_lines(model) if settings.pasa_network != pasa_network.OFF else ()))}
        self._stated = _stated_credits(model)
        n, _ = build_components(model)
        n.set_snapshots(run_times(model, options))
        for sheet, attr in NOMINAL.items():
            static = n.components[sheet].static
            if len(static):  # not solved: what is installed is what there is
                static[f"{attr}_opt"] = static[attr]
        electric = electric_buses(n)
        # A store next to a fuel supply is a fuel tank: the link behind it is a power plant, not storage.
        # A reservoir is not: its inflow is given, so the turbine runs only on the water there is.
        _, water = reservoir_inflow(n)
        fuelled = set(n.generators.loc[~n.generators.index.isin(water), "bus"]) - electric
        n.remove("Store", list(n.stores.index[n.stores["bus"].isin(fuelled)]))
        n.remove("StorageUnit", list(n.storage_units.index[~n.storage_units["bus"].isin(electric)]))
        of_stores = {link for pair in store_link_pairs(n).values() for link in (*pair.discharge, *pair.charge)}

        #: MW on the electric buses per MW of capacity, before and after planned outages: (component, name) -> (T,)
        self.per_mw: dict[tuple[str, str], np.ndarray] = {}
        shares: dict[tuple[str, str], float] = {}
        for component in ms.COMPONENTS:
            static = n.components[component].static
            if static.empty:
                continue
            limit = n.get_switchable_as_dense(n.components[component].name, "p_max_pu")
            for name, row in static.iterrows():
                share = electric_share(n, component, name, electric)
                skip = (component == "links" and name in of_stores) or (component == "generators" and is_shedding(name, row.get("carrier")))
                if share > 0 and bool(row.get("active", True)) and not skip:
                    shares[component, str(name)] = share
                    self.per_mw[component, str(name)] = share * limit[name].to_numpy(dtype=float)
        self._shares = shares
        ms.apply_to_network(n, model, [])
        self.network, self.settings = n, settings
        self.hours = ms.step_hours(n.snapshots)
        self.weights = n.snapshot_weightings["generators"].to_numpy(dtype=float)
        loads = n.loads.index[n.loads["bus"].isin(electric) & n.loads["active"].astype(bool)]
        self.load = n.get_switchable_as_dense("Load", "p_set")[loads].sum(axis=1).to_numpy(dtype=float)
        self.fleet = extract_storage_fleet(n)
        #: The operating reserve that is taken from the power for load.
        self.share = reserve_share.of(n, model, options, settings)
        #: MW kept free, (T,). An hour without load has none to lose.
        self.reserve = None if self.share.mw is None else np.where(self.load > 0, self.share.mw, 0.0)
        #: Regions with limits between them; ``None`` = one bus.
        self.regions: pasa_network.Regions | None = None
        if settings.pasa_network != pasa_network.OFF:
            places = {key: (self._bus(*key, electric), self._mw(*key, share).max(initial=0.0)) for key, share in shares.items()}
            self.regions = pasa_network.make(n, model, settings, electric, places, self.fleet)
            self._region = {key: self.regions.of[bus] for key, (bus, _) in places.items()}
        if not measure:
            return
        given = None if drawn is None else list(drawn)
        power = self._generation(shares) if given is None else self._given(shares, given)  # (N, regions or 1, T)
        self.generation = power[:, 0] if self.regions is None else power.sum(axis=1)
        if self.reserve is not None:
            self.generation = self.generation - self.reserve
        if self.regions is None:
            self.available = self._with_storage(self.generation, self.fleet)
        else:
            self._by_region = power
            self._ties = self.regions.capacities(self._ties_up(given), len(power))
            self._cuts = self._all_cuts(self._ties)
            self.found = self._measure(detail=True)
            self.available = self.load[None, :] - self.found.missing

    # ── regions ──────────────────────────────────────────────────────────────

    def _bus(self, component: str, name: str, electric: set[str]) -> str:
        """The electric bus a unit gives most of its power to."""
        row = self.network.components[component].static.loc[name]
        if component == "generators":
            return str(row["bus"])
        ports = {"bus1": 1.0} if component == "links" else {c: maintenance._number(row.get(f"rate{c[3:]}"), 0.0) for c in row.index if c.startswith("bus") and c[3:].isdigit()}
        return str(row[max((c for c in ports if row[c] in electric), key=lambda c: ports[c])])

    def bus_of(self, component: str, name: str) -> str:
        """The electric bus a generator, link or storage gives its power to."""
        if component in ("storage_units", "stores"):
            return str(self.network.components[component].static.at[name, "bus"])
        return self._bus(component, name, electric_buses(self.network))

    def planned(self) -> Shortfall:
        """The shortfall by region when nothing fails: one sample, with planned outages, storage and reserve. Needs regions; :attr:`regions` tells how many cuts it takes."""
        assert self.regions is not None
        self._by_region = self._given(self._shares, [{}])
        self._ties = self.regions.capacities({}, 1)
        self._cuts = self._all_cuts(self._ties)
        return self._measure(detail=True)

    def _ties_up(self, given: list[dict[tuple[str, str], np.ndarray]] | None) -> dict[tuple[str, str], np.ndarray]:
        """Share of each link between regions that is up in every sample, ``(component, name) -> (N, T)``, for those that can fail."""
        assert self.regions is not None
        out = {}
        for tie in self.regions.ties:
            key = tie.component, tie.name
            unit = self.failing.get(key)
            if self.regions.between(tie) is None or unit is None or not unit.fails:
                continue
            out[key] = np.array([1.0 - one.get(key, np.zeros(len(self.load))) for one in given]) if given is not None else (
                self._up(unit))
        return out

    def _all_cuts(self, ties: Ties) -> RegionCuts:
        assert self.regions is not None
        try:
            return RegionCuts(self.regions.load, self.hours, ties)
        except (MemoryError, OverflowError, ValueError) as exc:
            raise RuntimeError(f"PASA cannot hold the {self.regions.cuts:,} cuts of {len(self.regions)} regions in memory. Make fewer regions "
                               f"(pasaRegions, or a coarser column in pasaRegionColumn). ({exc})") from exc

    def _measure(self, *, power: np.ndarray | None = None, fleet: StorageFleet | None = None, cuts: RegionCuts | None = None, firm: float = 0.0,
                 storage: bool = True, detail: bool = False, limit: bool = True) -> Shortfall:
        """The shortfall with the regions, for other generation, storage or ties than those of the system."""
        assert self.regions is not None
        fleet = fleet or self.fleet
        at = np.array([self.regions.of[b] for b in pasa_network.fleet_buses(self.network, fleet)], dtype=int) if storage and len(fleet) else None
        return (cuts or self._cuts).measure(
            self._by_region if power is None else power, None if at is None else fleet, at, firm=firm, reserve=self.reserve,
            held=None if at is None else self._held(fleet), detail=detail, limit=limit)

    def _risk_missing(self, missing: np.ndarray) -> float:
        return self._risk(self.load[None, :] - missing)

    def margin(self) -> np.ndarray:
        """``(N, T)`` power above load without storage (MW), the reserve taken off; with regions that of the worst cut."""
        return self.generation - self.load[None, :] if self.regions is None else -self._measure(storage=False, limit=False).missing

    def network_about(self) -> dict[str, Any] | None:
        """For the results: the regions, their unserved load and the cuts that bind (:func:`.pasa_network.said`); ``None`` on one bus."""
        if self.regions is None:
            return None
        assert self.found.cut is not None
        imports, column = np.zeros(self.found.cut.shape), {}
        for bits in np.unique(self.found.cut[self.found.cut > 0]):
            column[bits] = self._cuts.imports_of(int(bits), len(imports))
        for bits, mw in column.items():
            imports = np.where(self.found.cut == bits, mw, imports)
        return pasa_network.said(self.regions, self.found, self.weights, imports, self._lole(self._with_storage(self.generation, self.fleet)), len(imports))

    @property
    def peak(self) -> float:
        """Highest load (MW)."""
        return float(self.load.max(initial=0.0))

    def _mw(self, component: str, name: str, share: float) -> np.ndarray:
        """``(T,)`` power of one row when none of it fails (MW on the electric buses)."""
        c = self.network.components[component]
        series = c.dynamic["p_max_pu"]
        limit = series[name].to_numpy(dtype=float) if name in series.columns else np.full(len(self.load), float(c.static.at[name, "p_max_pu"]))
        return float(c.static.at[name, "p_nom"]) * share * limit

    def _given(self, shares: dict[tuple[str, str], float], drawn: list[dict[tuple[str, str], np.ndarray]]) -> np.ndarray:
        """:meth:`_generation` for samples that were drawn elsewhere."""
        power = {key: self._mw(*key, share) for key, share in shares.items()}
        out = []
        for region in range(1 if self.regions is None else len(self.regions)):
            mine = power if self.regions is None else {key: mw for key, mw in power.items() if self._region[key] == region}
            every = sum(mine.values(), np.zeros(len(self.load)))
            out.append([every - sum(gone * mine[key] for key, gone in one.items() if key in mine) for one in drawn])
        return np.array(out).transpose(1, 0, 2)

    def _generation(self, shares: dict[tuple[str, str], float]) -> np.ndarray:
        """``(N, R, T)`` power available without storage (MW), by region, or ``R = 1`` on one bus. ``shares``: MW on the electric buses per MW of each unit."""
        total = np.zeros((int(self.settings.lole_samples), 1 if self.regions is None else len(self.regions), len(self.load)))
        for (component, name), share in shares.items():
            mw = self._mw(component, name, share)
            unit = self.failing.get((component, name))
            if not mw.any():
                continue
            out = total[:, 0 if self.regions is None else self._region[component, name]]
            if unit is None or not unit.fails:
                out += mw
                continue
            out += self._up(unit) * mw
        return total

    def _up(self, unit: Any) -> np.ndarray:
        """``(N, T)`` share of a row that is up in samples 1 to N of ``loleSeed``. Another capacity or another unit leaves the outages of each single unit as they are."""
        return sample_outage_masks(
            [unit.name], np.array([unit.rate]), np.array([unit.repair_hours]), self.hours, n_members=int(self.settings.lole_samples),
            seed=int(self.settings.lole_seed), partial=outages.partial_of(unit), counts=np.array([unit.count]), component=unit.component,
        )[:, 0, :]

    def _with_storage(self, generation: np.ndarray, fleet: StorageFleet) -> np.ndarray:
        """Power for load (MW). With a reserve, ``generation`` is what is left after it, and the result is not below 0."""
        total = generation + self._storage(generation, fleet) if len(fleet) else generation
        return total if self.reserve is None else np.maximum(total, 0.0)

    def _storage(self, generation: np.ndarray, fleet: StorageFleet) -> np.ndarray:
        """What storage adds, ``(N, T)`` (MW)."""
        return storage_dispatch(generation, self.load, self.hours, fleet, self._held(fleet))

    def _held(self, fleet: StorageFleet) -> StorageReserve | None:
        """The storage units of a fleet that may hold the reserve."""
        if self.reserve is None or self.share.storage is None:
            return None
        units = self.network.storage_units
        # Storage units come first in a fleet, so a store of the same name is not taken for one.
        holds = np.array([name in units.index and bool(units.at[name, "active"]) and fleet.names.index(name) == i for i, name in enumerate(fleet.names)], dtype=bool)
        return StorageReserve(np.where(self.load > 0, self.share.storage, 0.0), holds, self.share.hours) if holds.any() else None

    def _lole(self, available: np.ndarray) -> float:
        return float(compute_adequacy(available, self.load, self.weights)["lole"])

    def _risk(self, available: np.ndarray) -> float:
        """What the target measures: LOLE (h per year) or EUE (MWh per year)."""
        return self._eue(available) if self.settings.reliability_measure == "eue" else self._lole(available)

    def _eue(self, available: np.ndarray) -> float:
        short = np.maximum(self.load[None, :] - available, 0.0)
        return float(short.mean(axis=0) @ self.weights) * 8760.0 / float(self.weights.sum())

    def eue(self) -> tuple[float, float | None]:
        """EUE and its standard error over the samples (MWh per year; ``None`` for one sample)."""
        _, each = _per_member_metrics(self.available, self.load, self.weights, annual_scale=8760.0 / float(self.weights.sum()))
        return self._eue(self.available), float(each.std(ddof=1) / math.sqrt(len(each))) if len(each) > 1 else None

    def lole(self) -> tuple[float, float | None]:
        """LOLE and its standard error over the samples (h per year; ``None`` for one sample)."""
        each, _ = _per_member_metrics(self.available, self.load, self.weights, annual_scale=8760.0 / float(self.weights.sum()))
        return self._lole(self.available), float(each.std(ddof=1) / math.sqrt(len(each))) if len(each) > 1 else None

    def _firm(self, block: float, lole: float, **search: Any) -> float:
        """Smallest firm MW, at most ``block``, that brings the measure (:meth:`_risk`) to ``lole`` or below."""
        if self.regions is not None:
            if len(self.fleet):
                return smallest_firm_block(lambda f: self._risk_missing(self._measure(firm=f).missing), block, lole, tolerance_hours=0.0, **search)
            missing = -self.margin()
            return smallest_firm_block(lambda f: self._risk_missing(missing - f), block, lole, tolerance_hours=0.0, **search)
        if self.settings.reliability_measure == "eue":
            return smallest_firm_block(lambda f: self._eue(self._with_storage(self.generation + f, self.fleet)), block, lole, tolerance_hours=0.0, **search)
        return _elcc_for_carrier(
            self.generation, self.load, self.weights, float(self.weights.sum()), block, lole, tolerance_hours=0.0,
            storage_fn=(lambda g: self._storage(g, self.fleet)) if len(self.fleet) else None, **search,
        )

    def shortfall(self, target: float) -> float:
        r"""Firm capacity that is missing (MW): $\Delta R$ of the module docstring. ASCII: dR; 0 when the measure is at the target or below.

        Args:
            target: the LOLE (h per year) or EUE (MWh per year) asked for.
        """
        # The deepest shortfall without storage is enough in every hour of every sample.
        return self._firm(float(max(0.0, -self.margin().min(initial=0.0))), target)

    def credits(self, assets: list[tuple[str, str]], block: float) -> list[dict[str, Any]]:
        """Capacity credit of each asset, MW of firm capacity per MW: ``[{component, name, credit}]``.

        Args:
            assets: ``(sheet, name)`` of what LT can size.
            block: MW of the asset that is tried, above 0.
        """
        n, steps = self.network, int(self.settings.credit_steps)
        risk = (self.available < self.load[None, :] - 1e-9).mean(axis=0) * self.weights
        searched = [a for a in assets if a not in self._stated]
        if len(searched) < len(assets):
            found = iter(self.credits(searched, block) if searched else [])
            return [{"component": s, "name": name, "credit": self._stated[s, name], "stated": True} if (s, name) in self._stated else next(found) for s, name in assets]
        if self.regions is not None:
            return self._credits_in_regions(assets, block, risk)
        out = []
        for sheet, name in assets:
            credit = 0.0
            if (sheet, name) in self.per_mw:
                power = self.per_mw[sheet, name]
                if sheet == "generators" and is_variable_renewable(str(n.generators.at[name, "carrier"])):
                    with_block = self._with_storage(self.generation + block * power, self.fleet)
                    credit = self._firm(block, self._risk(with_block), max_iters=steps) / block
                else:
                    unit = self.failing.get((sheet, name))
                    credit = (1.0 - (unit.mean_out if unit else 0.0)) * float(np.average(power, weights=risk if risk.any() else None))
            elif sheet == "storage_units" and name in n.storage_units.index and bool(n.storage_units.at[name, "active"]):
                before = float(n.storage_units.at[name, "p_nom_opt"])
                n.storage_units.at[name, "p_nom_opt"] = before + block
                larger = extract_storage_fleet(n)
                n.storage_units.at[name, "p_nom_opt"] = before
                credit = self._firm(block, self._risk(self._with_storage(self.generation, larger)), max_iters=steps) / block
            out.append({"component": sheet, "name": name, "credit": max(0.0, credit)})
        return out

    def standing(self, rows: list[dict[str, Any]], block: float) -> list[dict[str, Any]]:
        """:meth:`credits` of the units that LT cannot size, i.e. those not in ``rows``."""
        sized = {(r["component"], r["name"]) for r in rows}
        units = self.network.storage_units
        every = [*self.per_mw, *(("storage_units", str(s)) for s in units.index[units["active"].astype(bool)])]
        return self.credits([key for key in every if key not in sized and self.network.components[key[0]].static.at[key[1], "p_nom"] > 0], block)

    def _credits_in_regions(self, assets: list[tuple[str, str]], block: float, risk: np.ndarray) -> list[dict[str, Any]]:
        """:meth:`credits` with regions. A unit counts in the hours at risk in which more power in its region lowers the shortfall; an asset between two
        regions is searched like wind, by the firm MW that ``block`` MW more of it replace."""
        assert self.regions is not None and self.found.helps is not None
        n, steps, regions = self.network, int(self.settings.credit_steps), self.regions
        joins = {(t.component, t.name): t for t in regions.ties if regions.between(t)}

        def worth(**change: Any) -> float:
            return self._firm(block, self._risk_missing(self._measure(**change).missing), max_iters=steps) / block

        out = []
        for sheet, name in assets:
            credit, tie = 0.0, joins.get((sheet, name))
            if (sheet, name) in self.per_mw:
                power, region = self.per_mw[sheet, name], self._region[sheet, name]
                if sheet == "generators" and is_variable_renewable(str(n.generators.at[name, "carrier"])):
                    more = self._by_region.copy()
                    more[:, region] += block * power
                    credit = worth(power=more)
                else:
                    unit = self.failing.get((sheet, name))
                    up = 1.0 - (unit.mean_out if unit else 0.0)
                    helped = ((self.found.missing > EPS_MW) & ((self.found.helps >> region) & 1).astype(bool)).mean(axis=0) * self.weights
                    credit = up * (float(helped @ power / risk.sum()) if risk.any() else float(power.mean()))
            elif sheet == "storage_units" and name in n.storage_units.index and bool(n.storage_units.at[name, "active"]):
                before = float(n.storage_units.at[name, "p_nom_opt"])
                n.storage_units.at[name, "p_nom_opt"] = before + block
                try:
                    credit = worth(fleet=extract_storage_fleet(n))
                finally:
                    n.storage_units.at[name, "p_nom_opt"] = before
            elif tie is not None:
                limit = self._tie_per_mw(tie)
                pair = regions.between(tie)
                assert pair is not None
                credit = worth(cuts=self._all_cuts(self._ties.plus({pair: block * limit[0], pair[::-1]: block * limit[1]})))
            out.append({"component": sheet, "name": name, "credit": max(0.0, credit)})
        return out

    def _tie_per_mw(self, tie: pasa_network.Tie) -> tuple[np.ndarray, np.ndarray]:
        """What 1 MW (MVA) more of an asset between regions can carry each way, less its mean outage loss."""
        row = self.network.components[tie.component].static.loc[tie.name]
        unit = self.failing.get((tie.component, tie.name))
        up = 1.0 - (unit.mean_out if unit else 0.0)
        kind = self.network.components[tie.component].name
        if tie.component == "links":
            high, low = (self.network.get_switchable_as_dense(kind, f"p_{x}_pu")[tie.name].to_numpy(dtype=float) for x in ("max", "min"))
            return up * float(row["efficiency"]) * np.clip(high, 0.0, None), up * np.clip(-low, 0.0, None)
        limit = self.settings.pasa_power_factor * self.network.get_switchable_as_dense(kind, "s_max_pu")[tie.name].to_numpy(dtype=float)
        return up * limit, up * limit


def _stated_credits(model: dict[str, Any]) -> dict[tuple[str, str], float]:
    """The column ``capacity_credit`` of the component sheets (firm MW per MW). A cell that is not a number is a 400."""
    out: dict[tuple[str, str], float] = {}
    for sheet in (*NOMINAL, "processes"):
        for r in model.get(sheet) or []:
            raw = r.get("capacity_credit") if isinstance(r, dict) else None
            if ms.blank(raw):
                continue
            try:
                value = math.nan if isinstance(raw, bool) else float(raw)
            except (TypeError, ValueError):
                value = math.nan
            if not math.isfinite(value):
                raise HTTPException(status_code=400, detail=f"{sheet} {r.get('name')}: capacity_credit must be a number, got {raw!r}.")
            out[sheet, str(r.get("name"))] = value
    return out


def measured(settings: Settings) -> tuple[str, str, str, float]:
    """``(key, name, unit, target)`` of what the reliability target measures."""
    if settings.reliability_measure != "eue":
        if settings.lole_target is None:
            raise HTTPException(status_code=400, detail="Reliability target: loleTarget (hours per year in which load may exceed the available power) is not stated. Enter it in the chain settings under Build to a reliability target.")
        return "lole", "LOLE", "h/yr", settings.lole_target
    if settings.eue_target is None:
        raise HTTPException(status_code=400, detail="Reliability target: reliabilityMeasure is eue, but eueTarget (MWh of unserved energy per year) is not stated. Enter it in the chain settings under Build to a reliability target, or use lole.")
    return "eue", "EUE", "MWh/yr", settings.eue_target


@dataclass
class Pass:
    """One build and what PASA sees of it.

    Attributes:
        system: a :class:`System`; over investment periods one for each, ``{period: System}``. ``None`` when nothing is measured.
        rows: the capacities LT chose. ``periods`` of a row: those in which the asset exists.
        investment: their yearly cost (currency, run window; over periods the weighted sum).
        kept: whatever the caller needs of the pass it goes on with.
    """

    system: Any
    rows: list[dict[str, Any]]
    investment: float | None
    kept: Any = None


def _firm_mw(credits: list[dict[str, Any]], rows: list[dict[str, Any]]) -> float:
    """Firm capacity of what was built (MW)."""
    value = {(r["component"], r["name"]): float(r["value"]) for r in rows}
    return sum(c["credit"] * value[c["component"], c["name"]] for c in credits)


def _in(period: int | None) -> str:
    return "" if period is None else f" in {period}"


def search(build: Callable[[int, dict[str, Any] | None], Pass], settings: Settings, *, pays: bool = False) -> tuple[dict[str, Any], Pass]:
    r"""Build and measure until the target is met, what is missing is within the tolerance, or the rounds are used up.

    Over investment periods the target holds in each of them, and each is measured on the assets that exist in it. A period that misses the target
    gets a requirement and credits of its own, from its first miss on; a period that never misses has none. The loop ends when no period
    misses the target by more than the tolerance.

    Algorithm (the pass that goes on when the rounds are used up):
        $$ k^{*} = \operatorname{arg\,lexmin}_k \; \operatorname{sort}_{\downarrow}\big(\max(0,\ LOLE_p^{(k)} - LOLE^{*})\big)_p $$
        ASCII: the pass whose largest excess max(0, LOLE[p] - target) over the periods is smallest; a tie goes to the next largest excess, then to
        the earlier pass

        :math:`LOLE_p^{(k)}`: LOLE of period :math:`p` in pass :math:`k`, :math:`LOLE^{*}`: target (both h per year). With one year this is the
        pass with the lowest LOLE. Weights and years of the periods do not count: a year below the target is not made good by another one.

    Args:
        build: ``build(k, firm) -> Pass``: LT with the requirement ``firm`` (``None`` in the first pass), then PASA's maintenance. ``firm``:
            ``{need, credits}``; over periods ``{periods: [{period, need, credits}]}``, with the periods that have one.
        settings: ``lole_target`` (h per year), or ``eue_target`` (MWh per year) with ``reliability_measure`` = ``eue``; ``max_rounds``, ``tolerance_mw`` (MW), ``tolerance_pct`` (% of peak load).
        pays: a capacity market takes its price from this requirement, so ``firm`` also has the credits of the assets that stand (``fixed``). They are not in
            the row of LT.

    Returns:
        ``(report, pass to go on with)``. ``report["status"]``: ``met``; ``tolerance`` (what is missing is below the tolerance);
        ``rounds`` (the rounds are used up, and the best pass goes on); ``fixed`` (nothing can be built for what is missing). Over periods each
        pass has its figures in ``periods``, the credits state their ``period``, ``lole`` is the highest one, and ``periods`` has the figures of
        the pass that goes on.

    Raises:
        RuntimeError: LT has no solution with the requirement, or nothing that it can build is firm.
    """
    (key, measure, unit, target), rounds = measured(settings), int(settings.max_rounds)
    stated_as = "eueTarget" if key == "eue" else "loleTarget"
    passes: list[dict[int | None, dict[str, Any]]] = []
    costs: list[float | None] = []
    asked: dict[int | None, dict[str, Any]] = {}
    best: tuple[list[float], int, Pass] | None = None
    status = "rounds"

    def firm() -> dict[str, Any] | None:
        if None in asked:
            return asked[None]
        return {"periods": [{"period": p, **a} for p, a in sorted(asked.items(), key=lambda x: x[0] or 0)]} if asked else None

    for k in range(rounds + 1):
        try:
            made = build(k, firm())
        except RuntimeError as exc:
            if not asked or "infeasible" not in str(exc).lower():
                raise
            need = " and ".join(f"{a['need']:,.6g} MW of firm capacity{_in(p)}" for p, a in asked.items())
            last = "; ".join(f"{f[key]:g} {unit}{_in(p)} and lacks {f['shortfallMw']:,.6g} MW" for p, f in passes[-1].items() if p in asked)
            raise RuntimeError(
                f"The {measure} target of {target:g} {unit} cannot be reached: LT has no solution with {need} from the assets it "
                f"can size. The build before it has {'an' if key == 'eue' else 'a'} {measure} of {last}. Raise the upper limits of "
                f"the capacities, make more assets extendable, or raise {stated_as}. ({exc})"
            ) from exc
        systems: dict[int | None, Any] = made.system if isinstance(made.system, dict) else {None: made.system}
        rows = {p: [r for r in made.rows if p is None or p in r["periods"]] for p in systems}
        seen: dict[int | None, dict[str, Any]] = {}
        for p, system in systems.items():
            lole, error = system.lole()
            energy = {}
            if key == "eue":
                energy["eue"], error = system.eue()
            seen[p] = {
                "requiredMw": asked[p]["need"] if p in asked else None, "firmMw": _firm_mw(asked[p]["credits"], rows[p]) if p in asked else None,
                "lole": lole, **energy, "standardError": error, "shortfallMw": system.shortfall(target),
            }
            _log.info("LT and PASA, pass %d%s: LOLE %.3f h/yr, %.1f MW short", k + 1, _in(p), lole, seen[p]["shortfallMw"])
        passes.append(seen)
        costs.append(made.investment)
        rank = sorted((max(0.0, f[key] - target) for f in seen.values()), reverse=True)
        if best is None or rank < best[0]:
            best = (rank, k, made)
        missing = [
            p for p, f in seen.items()
            if f[key] > target and f["shortfallMw"] >= max(settings.tolerance_mw, settings.tolerance_pct / 100.0 * systems[p].peak)
        ]
        if not missing:
            status, best = "tolerance" if rank[0] > 0 else "met", (rank, k, made)
            break
        if not any(rows[p] for p in missing):
            status = "fixed"
            break
        if k == rounds:
            break
        for p in missing:
            if not rows[p]:  # nothing to size there; the other periods still can
                continue
            f = seen[p]
            if p not in asked:
                credits = systems[p].credits([(r["component"], r["name"]) for r in rows[p]], f["shortfallMw"])
                if not any(c["credit"] > 0 for c in credits):
                    raise RuntimeError(
                        f"The {measure} target of {target:g} {unit} cannot be reached: the build has {'an' if key == 'eue' else 'a'} {measure} of {f[key]:g} {unit}{_in(p)} and lacks "
                        f"{f['shortfallMw']:,.6g} MW, and no asset "
                        f"that LT can size gives power in the hours at risk. Make a dispatchable unit or a storage unit extendable, or raise {stated_as}."
                    )
                asked[p] = {"need": 0.0, "credits": credits, **({"fixed": systems[p].standing(rows[p], f["shortfallMw"])} if pays else {})}
                f["firmMw"] = _firm_mw(credits, rows[p])
            asked[p] = {**asked[p], "need": max(asked[p]["need"], f["firmMw"] + f["shortfallMw"])}
    assert best is not None  # the first pass always sets it
    _, used, made = best
    final = passes[used]
    systems = made.system if isinstance(made.system, dict) else {None: made.system}
    report = {
        "status": status, "met": all(f[key] <= target for f in final.values()), "target": target, "lole": max(f["lole"] for f in final.values()), "measure": key,
        **({"eue": max(f["eue"] for f in final.values())} if key == "eue" else {}),
        "network": None if None not in systems else systems[None].network_about(),
        "reserve": max((s.share.about() for s in systems.values()), key=lambda r: r["peakMw"]),
        "used": used + 1, "samples": int(settings.lole_samples), "seed": int(settings.lole_seed), "peakLoadMw": max(s.peak for s in systems.values()),
    }
    if None in final:
        report["passes"] = [{"pass": i, **seen[None], "investment": cost} for i, (seen, cost) in enumerate(zip(passes, costs), start=1)]
        report["credits"] = asked[None]["credits"] if asked else []
        return report, made
    report["passes"] = [
        {"pass": i, "investment": cost, "periods": [{"period": p, **f} for p, f in seen.items()]} for i, (seen, cost) in enumerate(zip(passes, costs), start=1)
    ]
    report["credits"] = [{"period": p, **c} for p, a in asked.items() for c in a["credits"]]
    report["periods"] = [{"period": p, **f, "met": f[key] <= target, "peakLoadMw": systems[p].peak, "network": systems[p].network_about()} for p, f in final.items()]
    return report, made


def _require(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    """Constraints hook: the firm-capacity row of an LT run, from ``options.chainStage.firm``. Over investment periods, one for each that has a requirement."""
    from .stages import OPTION_KEY, invests

    firm = ctx.options[OPTION_KEY].get("firm") if invests(ctx.options) else None
    if not firm:
        return None

    parts = firm.get("periods") or [firm]

    def contribute(net: Any, _snapshots: Any) -> None:
        for part in parts:
            terms = []
            for sheet, attr in NOMINAL.items():
                credit = {c["name"]: c["credit"] for c in part["credits"] if c["component"] == sheet and c["credit"] > 0}
                if credit:
                    size = net.model[f"{net.components[sheet].name}-{attr}"]
                    terms += [kappa * size.sel({size.dims[0]: name}, drop=True) for name, kappa in credit.items()]
            net.model.add_constraints(sum(terms[1:], 1 * terms[0]) >= part["need"], name=f"{ROW}-{part['period']}" if "period" in part else ROW)

    need = ", ".join(f"{part['need']:,.6g} MW of firm capacity{_in(part.get('period'))}" for part in parts)
    ctx.notes.append(f"LT: the assets it can size must give at least {need}, which PASA asked for.")
    return contribute


mh.register("constraints", "chain-firm-capacity", _require, module="chain", order=38)
