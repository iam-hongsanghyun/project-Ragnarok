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

    :math:`G_{n,t}`: available power in sample ``n``, storage included (MW), :math:`L_t`: load (MW), :math:`w_t`: snapshot weight (h),
    :math:`LOLE^*`: target (h per year), :math:`\Delta R`: shortfall (MW of firm capacity), :math:`F`: the assets LT can size,
    :math:`P_i` / :math:`\hat P_i`: capacity of asset ``i`` / the one LT chose (MW), :math:`\kappa_i`: capacity credit (per unit),
    :math:`R`: firm capacity the assets of ``F`` must give (MW). Fixed assets would add the same number to both sides, so they are left out.

    The credits are set once, after the first pass, and kept. :math:`R` can then only rise. The last word is always the LOLE measured on
    the capacities themselves, never the credits.

**Credits.** A unit that can be switched on: ``(1 - f) * a``, with ``f`` its forced outage rate and ``a`` its mean ``p_max_pu`` in the hours
at risk. Wind, solar and storage units: the firm MW that a block of :math:`\Delta R` MW of it replaces, by the search of the ELCC study,
which halves its range ``credit_steps`` times.
Stores with links, lines and transformers: 0. They still count in what is measured.

**Size of one unit.** A row fails as one block unless ``outage_unit_mw`` says how large one unit is. More MW of such a row do not help in the hours
it is out, so a target below that may stay out of reach; the results name these rows (``largeUnitWarnPct``).

**One bus.** PASA sees the electric system without its network, so it cannot see a shortfall behind a line. ST can.
"""
from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backend.app import module_hooks as mh
from backend.app.adequacy.adequacy import (
    StorageFleet,
    compute_adequacy,
    extract_storage_fleet,
    reservoir_inflow,
    storage_dispatch,
    store_link_pairs,
)
from backend.app.adequacy.elcc import _elcc_for_carrier
from backend.app.adequacy.outage_mc import (
    _is_variable_renewable,
    _per_member_metrics,
    sample_outage_masks,
)
from backend.pypsa import maintenance_schedule as ms
from backend.pypsa.chain.paths import Settings
from backend.pypsa.network import build_components
from backend.pypsa.utils.shedding import is_shedding

from . import maintenance, outages
from .capacities import NOMINAL

ROW = "chain-firm-capacity"
_log = logging.getLogger("pypsa_gui.chain")


def _seed(seed: int, component: str, name: str, unit: int) -> int:
    """Own random stream of one unit, so that another capacity or another unit leaves its outages as they are."""
    return int.from_bytes(hashlib.sha256(f"{seed}/{component}/{name}/{unit}".encode()).digest()[:8], "big")


class System:
    """Available power of the electric system in every outage sample, on the model's own snapshots.

    Args:
        model: the workbook, with capacities fixed and maintenance dated.
        options: the run's options (its window).
        settings: the chain settings (samples, seed, outage rates, steps of the credit search).
        drawn: the samples themselves, each the share of every failing row that is out, ``(component, name) -> (T,)``; they then take the
            place of ``lole_samples`` drawn from ``lole_seed``.
    """

    def __init__(
        self, model: dict[str, Any], options: dict[str, Any], settings: Settings,
        drawn: Iterable[dict[tuple[str, str], np.ndarray]] | None = None,
    ) -> None:
        self.failing = {(u.component, u.name): u for u in outages.units(model, settings)}
        n, _ = build_components(model)
        n.set_snapshots(outages.run_times(model, options))
        for sheet, attr in NOMINAL.items():
            static = n.components[sheet].static
            if len(static):  # not solved: what is installed is what there is
                static[f"{attr}_opt"] = static[attr]
        electric = maintenance.electric_buses(n)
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
                share = maintenance.electric_share(n, component, name, electric)
                skip = (component == "links" and name in of_stores) or (component == "generators" and is_shedding(name, row.get("carrier")))
                if share > 0 and bool(row.get("active", True)) and not skip:
                    shares[component, str(name)] = share
                    self.per_mw[component, str(name)] = share * limit[name].to_numpy(dtype=float)
        ms.apply_to_network(n, model, [])
        start, end = ms.spans(n.snapshots)
        self.network, self.settings = n, settings
        self.hours = np.asarray((end - start) / pd.Timedelta(hours=1), dtype=float)
        self.weights = n.snapshot_weightings["generators"].to_numpy(dtype=float)
        loads = n.loads.index[n.loads["bus"].isin(electric) & n.loads["active"].astype(bool)]
        self.load = n.get_switchable_as_dense("Load", "p_set")[loads].sum(axis=1).to_numpy(dtype=float)
        self.fleet = extract_storage_fleet(n)
        self.generation = self._generation(shares) if drawn is None else self._given(shares, drawn)
        self.available = self._with_storage(self.generation, self.fleet)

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

    def _given(self, shares: dict[tuple[str, str], float], drawn: Iterable[dict[tuple[str, str], np.ndarray]]) -> np.ndarray:
        """:meth:`_generation` for samples that were drawn elsewhere."""
        power = {key: self._mw(*key, share) for key, share in shares.items()}
        every = sum(power.values(), np.zeros(len(self.load)))
        return np.array([every - sum(out * power[key] for key, out in one.items() if key in power) for one in drawn])

    def _generation(self, shares: dict[tuple[str, str], float]) -> np.ndarray:
        """``(N, T)`` power available without storage (MW). ``shares``: MW on the electric buses per MW of each unit."""
        samples, seed = int(self.settings.lole_samples), int(self.settings.lole_seed)
        out = np.zeros((samples, len(self.load)))
        for (component, name), share in shares.items():
            mw = self._mw(component, name, share)
            unit = self.failing.get((component, name))
            if not mw.any():
                continue
            if unit is None or unit.rate <= 0:
                out += mw
                continue
            for i in range(unit.count):
                up = sample_outage_masks(
                    np.array([unit.rate]), np.array([unit.repair_hours]), self.hours, n_members=samples, seed=_seed(seed, component, name, i),
                )[:, 0, :]
                out += up * (mw / unit.count)
        return out

    def _with_storage(self, generation: np.ndarray, fleet: StorageFleet) -> np.ndarray:
        return generation + storage_dispatch(generation, self.load, self.hours, fleet) if len(fleet) else generation

    def _lole(self, available: np.ndarray) -> float:
        return float(compute_adequacy(available, self.load, self.weights)["lole"])

    def lole(self) -> tuple[float, float | None]:
        """LOLE and its standard error over the samples (h per year; ``None`` for one sample)."""
        each, _ = _per_member_metrics(self.available, self.load, self.weights, annual_scale=8760.0 / float(self.weights.sum()))
        return self._lole(self.available), float(each.std(ddof=1) / math.sqrt(len(each))) if len(each) > 1 else None

    def _firm(self, block: float, lole: float, **search: Any) -> float:
        """Smallest firm MW, at most ``block``, that brings LOLE to ``lole`` or below."""
        return _elcc_for_carrier(
            self.generation, self.load, self.weights, float(self.weights.sum()), block, lole, tolerance_hours=0.0,
            storage_fn=(lambda g: storage_dispatch(g, self.load, self.hours, self.fleet)) if len(self.fleet) else None, **search,
        )

    def shortfall(self, target: float) -> float:
        r"""Firm capacity that is missing (MW): $\Delta R$ of the module docstring. ASCII: dR; 0 when LOLE is at the target or below.

        Args:
            target: the LOLE asked for (h per year).
        """
        # The deepest shortfall without storage is enough in every hour of every sample.
        return self._firm(float((self.load[None, :] - self.generation).max(initial=0.0)), target)

    def credits(self, assets: list[tuple[str, str]], block: float) -> list[dict[str, Any]]:
        """Capacity credit of each asset, MW of firm capacity per MW: ``[{component, name, credit}]``.

        Args:
            assets: ``(sheet, name)`` of what LT can size.
            block: MW of the asset that is tried, above 0.
        """
        n, steps = self.network, int(self.settings.credit_steps)
        risk = (self.available < self.load[None, :] - 1e-9).mean(axis=0) * self.weights
        out = []
        for sheet, name in assets:
            credit = 0.0
            if (sheet, name) in self.per_mw:
                power = self.per_mw[sheet, name]
                if sheet == "generators" and _is_variable_renewable(str(n.generators.at[name, "carrier"])):
                    with_block = self._with_storage(self.generation + block * power, self.fleet)
                    credit = self._firm(block, self._lole(with_block), max_iters=steps) / block
                else:
                    unit = self.failing.get((sheet, name))
                    credit = (1.0 - (unit.rate if unit else 0.0)) * float(np.average(power, weights=risk if risk.any() else None))
            elif sheet == "storage_units" and name in n.storage_units.index and bool(n.storage_units.at[name, "active"]):
                before = float(n.storage_units.at[name, "p_nom_opt"])
                n.storage_units.at[name, "p_nom_opt"] = before + block
                larger = extract_storage_fleet(n)
                n.storage_units.at[name, "p_nom_opt"] = before
                credit = self._firm(block, self._lole(self._with_storage(self.generation, larger)), max_iters=steps) / block
            out.append({"component": sheet, "name": name, "credit": max(0.0, credit)})
        return out


@dataclass
class Pass:
    """One build and what PASA sees of it.

    Attributes:
        system: a :class:`System`; ``None`` when nothing is measured.
        rows: the capacities LT chose.
        investment: their yearly cost (currency, run window).
        kept: whatever the caller needs of the pass it goes on with.
    """

    system: Any
    rows: list[dict[str, Any]]
    investment: float | None
    kept: Any = None


def search(build: Callable[[int, dict[str, Any] | None], Pass], settings: Settings) -> tuple[dict[str, Any], Pass]:
    """Build and measure until the target is met, what is missing is within the tolerance, or the rounds are used up.

    Args:
        build: ``build(k, firm) -> Pass``: LT with the requirement ``firm`` (``None`` in the first pass), then PASA's maintenance.
        settings: ``lole_target`` (h per year), ``max_rounds``, ``tolerance_mw`` (MW), ``tolerance_pct`` (% of peak load).

    Returns:
        ``(report, pass to go on with)``. ``report["status"]``: ``met``; ``tolerance`` (what is missing is below the tolerance);
        ``rounds`` (the rounds are used up, and the pass with the lowest LOLE goes on); ``fixed`` (nothing can be built).

    Raises:
        RuntimeError: LT has no solution with the requirement, or nothing that it can build is firm.
    """
    target, rounds = settings.lole_target, int(settings.max_rounds)
    seen: list[dict[str, Any]] = []
    credits: list[dict[str, Any]] = []
    firm: dict[str, Any] | None = None
    best: tuple[float, int, Pass] | None = None
    status = "rounds"

    def firm_mw(made: Pass) -> float:
        value = {(r["component"], r["name"]): float(r["value"]) for r in made.rows}
        return sum(c["credit"] * value[c["component"], c["name"]] for c in credits)

    for k in range(rounds + 1):
        try:
            made = build(k, firm)
        except RuntimeError as exc:
            if firm is None or "infeasible" not in str(exc).lower():
                raise
            last = seen[-1]
            raise RuntimeError(
                f"The LOLE target of {target:g} h/yr cannot be reached: LT has no solution with {firm['need']:,.6g} MW of firm capacity from the assets it "
                f"can size. The build before it has a LOLE of {last['lole']:g} h/yr and lacks {last['shortfallMw']:,.6g} MW. Raise the upper limits of "
                f"the capacities, make more assets extendable, or raise loleTarget. ({exc})"
            ) from exc
        lole, error = made.system.lole()
        short = made.system.shortfall(target)
        seen.append({
            "pass": k + 1, "requiredMw": firm["need"] if firm else None, "firmMw": firm_mw(made) if firm else None, "lole": lole, "standardError": error,
            "shortfallMw": short, "investment": made.investment,
        })
        _log.info("LT and PASA, pass %d: LOLE %.3f h/yr, %.1f MW short", k + 1, lole, short)
        if best is None or lole < best[0]:
            best = (lole, k, made)
        if lole <= target or short < max(settings.tolerance_mw, settings.tolerance_pct / 100.0 * made.system.peak):
            status, best = "met" if lole <= target else "tolerance", (lole, k, made)
            break
        if not made.rows:
            status = "fixed"
            break
        if k == rounds:
            break
        if firm is None:
            credits = made.system.credits([(r["component"], r["name"]) for r in made.rows], short)
            if not any(c["credit"] > 0 for c in credits):
                raise RuntimeError(
                    f"The LOLE target of {target:g} h/yr cannot be reached: the build has a LOLE of {lole:g} h/yr and lacks {short:,.6g} MW, and no asset "
                    "that LT can size gives power in the hours at risk. Make a dispatchable unit or a storage unit extendable, or raise loleTarget."
                )
            seen[-1]["firmMw"] = firm_mw(made)
        firm = {"need": max(firm["need"] if firm else 0.0, firm_mw(made) + short), "credits": credits}
    assert best is not None  # the first pass always sets it
    return {
        "status": status, "met": best[0] <= target, "target": target, "lole": best[0], "used": best[1] + 1, "passes": seen, "credits": credits,
        "samples": int(settings.lole_samples), "seed": int(settings.lole_seed), "peakLoadMw": best[2].system.peak,
    }, best[2]


def _require(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    """Constraints hook: the firm-capacity row of an LT run, from ``options.chainStage.firm``."""
    from .stages import OPTION_KEY, invests

    firm = ctx.options[OPTION_KEY].get("firm") if invests(ctx.options) else None
    if not firm:
        return None

    def contribute(net: Any, _snapshots: Any) -> None:
        terms = []
        for sheet, attr in NOMINAL.items():
            credit = {c["name"]: c["credit"] for c in firm["credits"] if c["component"] == sheet and c["credit"] > 0}
            if credit:
                size = net.model[f"{net.components[sheet].name}-{attr}"]
                terms += [kappa * size.sel({size.dims[0]: name}, drop=True) for name, kappa in credit.items()]
        net.model.add_constraints(sum(terms[1:], 1 * terms[0]) >= firm["need"], name=ROW)

    ctx.notes.append(f"LT: the assets it can size must give at least {firm['need']:,.6g} MW of firm capacity, which PASA asked for.")
    return contribute


mh.register("constraints", "chain-firm-capacity", _require, module="chain", order=38)
