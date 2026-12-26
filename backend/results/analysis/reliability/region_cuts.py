r"""Shortfall of a system of regions with limited transmission between them, without an optimisation (max-flow min-cut).

Algorithm:
    A cut is a set :math:`A` of regions, not empty. What it lacks when its imports are at their limit:

    $$ V_A = \sum_{r \in A} (L_r - G_r) - \sum_{a \notin A,\ b \in A} c_{ab}, \qquad U = \max\big(0,\ \max_A V_A\big) $$
    ASCII: V[A] = sum_{r in A} (L[r]-G[r]) - sum of c[a,b] over ties from outside A into A; U = max(0, max_A V[A])

    With transmission as transport (no voltage angles, no losses on the sending side), :math:`U` is the least load that must be shed (Gale 1957,
    Ford and Fulkerson 1956). ``n`` regions have :math:`2^n - 1` cuts. With DC power flow the shortfall can only be larger.

    Operating reserve :math:`R`, asked of the whole system, comes before load. Generators outside :math:`A` hold it first, as they cannot help :math:`A` more:

    $$ V^R_A = V_A + \max\Big(0,\ R - \sum_{r \notin A} G_r\Big), \qquad
       U = \min\Big(\max(0, \max_A V^R_A),\ \max_A \big(\textstyle\sum_{r \in A} L_r - \sum c_{ab}\big)\Big) $$
    ASCII: VR[A] = V[A] + max(0, R - G outside A); U is at most the shortfall without any generation

    Storage: 1 MW in region ``r`` lowers :math:`V_A` of every cut that contains ``r`` by 1 MW. With

    $$ \delta_r = \max_{A \ni r} V_A - \max\big(0, \max_{A \not\ni r} V_A\big) $$
    ASCII: delta[r] = max over cuts with r - max(0, max over cuts without r)

    a unit discharges at most :math:`\delta_r` when it is above 0 (more would not lower the shortfall) and may charge at most :math:`-\delta_r`
    when it is below 0 (more would raise it). Units take turns in the order of the fleet; all discharge before any charges. Power that charges
    is always generation that is left over: a flow that is made larger never takes back what a source already gives.

    Unlimited ties leave only the cut of all regions: :math:`U = \max(0, L - G)` and :math:`\delta = L - G`, the rule of
    :func:`backend.results.analysis.reliability.adequacy.storage_dispatch`.

    Shares of the regions: shedding is limited by the same rule. Region ``f`` sheds first, up to :math:`\min(\delta_f, L_f)`, then the others in turn; this
    is done with every region first, and the results are averaged with weights :math:`L_f / \sum L`. Each such share can happen, so their mean can too,
    and with unlimited ties it is the share of the load, as long as no region loses all of its own.

    :math:`L_r`: load (MW), :math:`G_r`: available generation (MW), :math:`c_{ab}`: what the ties from ``a`` can bring to ``b`` (MW), :math:`U`: unserved load (MW).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .adequacy import StorageFleet, StorageReserve

#: Capacity that stands for "no limit" (MW); infinity would give inf * 0 in the products.
_NO_LIMIT = 1e15
#: Shortfall below this is rounding (MW).
EPS_MW = 1e-6
#: Values of cuts held at once, to bound memory. Samples are taken in batches; the results do not depend on it.
_BATCH = 4_000_000


@dataclass(frozen=True)
class Ties:
    """What can pass between regions, by ordered pair.

    Attributes:
        pairs: ``(P, 2)`` region it leaves and region it enters.
        fixed: ``(P, T)`` capacity of what never fails (MW).
        failing: position of a pair -> ``(N, T)`` capacity of what is left of the links that can fail (MW).
    """

    pairs: np.ndarray
    fixed: np.ndarray
    failing: dict[int, np.ndarray]

    def plus(self, extra: dict[tuple[int, int], np.ndarray]) -> Ties:
        """With more capacity: ``(from, to) -> (T,)`` MW."""
        pairs, fixed = [tuple(map(int, p)) for p in self.pairs], list(self.fixed)
        for pair, mw in extra.items():
            if pair in pairs:
                fixed[pairs.index(pair)] = fixed[pairs.index(pair)] + mw
            else:
                pairs.append(pair)
                fixed.append(mw)
        return Ties(np.array(pairs, dtype=int).reshape(-1, 2), np.array(fixed, dtype=float).reshape(len(pairs), -1), self.failing)


@dataclass(frozen=True)
class Shortfall:
    """What :meth:`RegionCuts.measure` finds.

    Attributes:
        missing: ``(N, T)`` MW that the worst cut lacks, storage used; below 0 = what it has to spare.
        by_region: ``(R, N, T)`` unserved load of each region (MW); adds up to ``missing`` where that is above 0. ``None`` without ``detail``.
        cut: ``(N, T)`` the binding cut as bits (bit ``r`` = region ``r`` is in it), the largest one when several bind; 0 = no shortfall.
        helps: ``(N, T)`` the regions, as bits, in which one more MW lowers the shortfall.
    """

    missing: np.ndarray
    by_region: np.ndarray | None = None
    cut: np.ndarray | None = None
    helps: np.ndarray | None = None


class RegionCuts:
    """All cuts of a system of regions. Row ``i`` of a table of cuts is the set of regions whose bits are 1 in ``i``; row 0, no region, lacks 0.

    Args:
        load: ``(R, T)`` load (MW).
        hours: ``(T,)`` length of each snapshot (h).
        ties: capacities between the regions.
    """

    def __init__(self, load: np.ndarray, hours: np.ndarray, ties: Ties) -> None:
        self.load, self.hours, self.ties = load, hours, ties
        n = len(load)
        self.bits = np.arange(2**n, dtype=np.int64)
        self.member = ((self.bits[:, None] >> np.arange(n)) & 1).astype(float)  # (C, R)
        a, b = ties.pairs[:, 0], ties.pairs[:, 1]
        self.enter = self.member[:, b] * (1.0 - self.member[:, a])  # (C, P)
        self.fixed = np.minimum(ties.fixed, _NO_LIMIT)
        same = (self.fixed == self.fixed[:, :1]).all(axis=1) if self.fixed.shape[1] else np.ones(len(a), dtype=bool)
        self.constant = self.enter[:, same] @ self.fixed[same, 0] if same.any() else np.zeros(len(self.bits))
        self.varying = np.flatnonzero(~same)
        self.failing = sorted(ties.failing)

    def _imports(self, t: int, some: slice) -> np.ndarray:
        """``(C, 1 or M)`` what can enter each cut in one snapshot (MW)."""
        out = self.constant[:, None]
        if len(self.varying):
            out = out + (self.enter[:, self.varying] @ self.fixed[self.varying, t])[:, None]
        if self.failing:
            left = np.array([np.minimum(self.ties.failing[p][some, t], _NO_LIMIT) for p in self.failing])
            out = out + self.enter[:, self.failing] @ left
        return out

    def imports_of(self, bits: int, samples: int) -> np.ndarray:
        """``(N, T)`` what can enter one cut (MW)."""
        enter = self.enter[bits]
        out = np.tile(enter @ self.fixed, (samples, 1))
        for p in self.failing:
            out += enter[p] * np.minimum(self.ties.failing[p], _NO_LIMIT)
        return out

    def measure(
        self, generation: np.ndarray, fleet: StorageFleet | None = None, at: np.ndarray | None = None, *, firm: float = 0.0,
        reserve: np.ndarray | None = None, held: StorageReserve | None = None, detail: bool = False, limit: bool = True,
    ) -> Shortfall:
        """The shortfall in every sample and snapshot.

        Args:
            generation: ``(N, R, T)`` power available without storage, the reserve not taken off (MW).
            fleet: storage; ``at``: ``(S,)`` the region of each unit.
            firm: MW that are there for every region, whatever the ties carry.
            reserve: ``(T,)`` operating reserve asked of the whole system (MW).
            held: the storage units that may hold it, and how much of it (MW).
            limit: with a reserve, no more is missing than without any generation; ``False`` leaves the missing reserve in.
            detail: also the shares of the regions and the binding cuts.
        """
        samples, regions, steps = generation.shape
        out = Shortfall(np.empty((samples, steps)), *((np.zeros((regions, samples, steps)), np.zeros((samples, steps), np.int64), np.zeros((samples, steps), np.int64))
                                                      if detail else ()))
        size = max(1, _BATCH // len(self.bits))
        for first in range(0, samples, size):
            self._batch(out, slice(first, min(samples, first + size)), generation, fleet, at, firm, reserve, held, limit)
        return out

    def _batch(
        self, out: Shortfall, some: slice, generation: np.ndarray, fleet: StorageFleet | None, at: np.ndarray | None, firm: float,
        reserve: np.ndarray | None, held: StorageReserve | None, limit: bool,
    ) -> None:
        units = 0 if fleet is None else len(fleet)
        if fleet is not None and at is not None and units:
            stored = np.tile(fleet.initial_soc_mwh[:, None], (1, some.stop - some.start))  # (S, M)
            eta_c, eta_d = np.clip(fleet.eta_charge, 1e-9, None), np.clip(fleet.eta_discharge, 1e-9, None)
            keep = np.maximum(0.0, 1.0 - fleet.standing_loss)
            turns = _turns(at)
        for t, w in enumerate(self.hours):
            power, load = generation[some, :, t].T, self.load[:, t, None]  # (R, M), (R, 1)
            imports = self._imports(t, some)
            lacks = self.member @ (load - power) - imports  # (C, M)
            lacks[1:] -= firm
            asked = 0.0 if reserve is None else float(reserve[t])
            elsewhere = power.sum(axis=0) - self.member @ power if asked > 0 else 0.0
            if units and w > 0:
                assert fleet is not None
                stored *= (keep**w)[:, None]
                if fleet.inflow_mw is not None:
                    stored = np.maximum(stored + (fleet.inflow_mw[:, t] * w)[:, None], 0.0)
                free, locked = np.tile(fleet.discharge_mw[:, t, None], (1, stored.shape[1])), np.zeros_like(stored)
                left: np.ndarray | float = asked
                first: np.ndarray | float = 0.0
                if asked > 0 and held is not None and held.mw[t] > 0:
                    # Load and what only generators may hold first, then the reserve from standstill, as storage_dispatch does.
                    first = np.maximum(0.0, max(0.0, asked - float(held.mw[t])) - elsewhere)
                    lacks[1:] += first[1:]
                    self._discharge(lacks, turns, stored, free, locked, eta_d, w)
                    may = np.full(stored.shape[1], min(asked, float(held.mw[t])))  # the rest is for generators only
                    left = np.full(stored.shape[1], asked)
                    for s in np.flatnonzero(held.holds):
                        h = np.clip(np.minimum(may, np.minimum(free[s], stored[s] * eta_d[s] / held.hours)), 0.0, None)
                        may -= h
                        left -= h
                        free[s] -= h
                        locked[s] = np.minimum(h * held.hours / eta_d[s], stored[s])
                if asked > 0:
                    lacks[1:] += (np.maximum(0.0, left - elsewhere) - first)[1:]
                self._discharge(lacks, turns, stored, free, locked, eta_d, w)
                worst = lacks[1:].max(axis=0)
                self._record(out, some, t, lacks, worst, load, imports, limit and asked > 0)
                self._charge(lacks, turns, stored, fleet, eta_c, w)
                if fleet.inflow_mw is not None:
                    stored = np.minimum(stored, fleet.energy_mwh[:, None])  # spill
            else:
                if asked > 0:
                    lacks[1:] += np.maximum(0.0, asked - elsewhere)[1:]
                self._record(out, some, t, lacks, lacks[1:].max(axis=0), load, imports, limit and asked > 0)

    @staticmethod
    def _split(lacks: np.ndarray, region: int) -> np.ndarray:
        """A view ``(.., 2, .., M)``: ``[:, 1]`` are the cuts with ``region``, ``[:, 0]`` those without it."""
        return lacks.reshape(-1, 2, 1 << region, lacks.shape[1])

    def _delta(self, lacks: np.ndarray, region: int) -> np.ndarray:
        """``(M,)`` delta of the module docstring (MW). Row 0 gives the 0 in it."""
        most = self._split(lacks, region).max(axis=0).max(axis=1)  # one axis at a time is several times faster than both
        return most[1] - most[0]

    def _discharge(
        self, lacks: np.ndarray, turns: list[tuple[int, list[int]]], stored: np.ndarray, free: np.ndarray, locked: np.ndarray, eta: np.ndarray, w: float,
    ) -> None:
        """Every unit gives what lowers the shortfall. Changes ``lacks``, ``stored`` and ``free``."""
        short = np.flatnonzero((lacks > 0).any(axis=0))
        if not len(short):
            return
        all_ = lacks, stored, free
        lacks, stored, free, locked = lacks[:, short], stored[:, short], free[:, short], locked[:, short]
        for region, units in turns:
            need = np.clip(self._delta(lacks, region), 0.0, None)
            if not need.any():
                continue
            before = need.copy()
            for s in units:
                d = np.clip(np.minimum(need, np.minimum(free[s], (stored[s] - locked[s]) * eta[s] / w)), 0.0, None)
                stored[s] -= d * w / eta[s]
                free[s] -= d
                need -= d
            self._split(lacks, region)[:, 1] -= before - need
        for whole, part in zip(all_, (lacks, stored, free)):
            whole[:, short] = part

    def _charge(self, lacks: np.ndarray, turns: list[tuple[int, list[int]]], stored: np.ndarray, fleet: StorageFleet, eta: np.ndarray, w: float) -> None:
        """Every unit takes what does not raise the shortfall. Changes ``lacks`` and ``stored``."""
        for region, units in turns:
            open_ = [s for s in units if fleet.charge_mw[s] > 0 and (stored[s] < fleet.energy_mwh[s]).any()]
            if not open_:
                continue
            spare = np.clip(-self._delta(lacks, region), 0.0, None)
            before = spare.copy()
            for s in open_:
                room = np.clip(fleet.energy_mwh[s] - stored[s], 0.0, None)
                c = np.minimum(spare, np.minimum(fleet.charge_mw[s], room / (eta[s] * w)))
                stored[s] += c * eta[s] * w
                spare -= c
            self._split(lacks, region)[:, 1] += before - spare

    def _record(
        self, out: Shortfall, some: slice, t: int, lacks: np.ndarray, worst: np.ndarray, load: np.ndarray, imports: np.ndarray, limit: bool,
    ) -> None:
        most = None
        if limit:  # no more can be missing than without any generation
            most = self.member @ load - imports
            out.missing[some, t] = np.minimum(worst, np.maximum(most.max(axis=0), 0.0))
        else:
            out.missing[some, t] = worst
        if out.by_region is None or out.cut is None or out.helps is None:
            return
        short = np.flatnonzero(out.missing[some, t] > EPS_MW)
        if not len(short):
            return
        lacks, worst, where = lacks[:, short], worst[short], some.start + short
        binds = lacks >= worst - EPS_MW
        out.cut[where, t] = np.bitwise_or.reduce(np.where(binds, self.bits[:, None], 0), axis=0)
        out.helps[where, t] = np.bitwise_and.reduce(np.where(binds, self.bits[:, None], -1), axis=0)
        if most is not None:
            most = np.broadcast_to(most, (len(most), some.stop - some.start))[:, short]
            lacks = np.where(worst > most.max(axis=0), most, lacks)
        out.by_region[:, where, t] = self._shares(lacks, load[:, 0])

    def _shares(self, lacks: np.ndarray, load: np.ndarray) -> np.ndarray:
        """``(R, M)`` unserved load of each region (MW)."""
        n, most = len(load), np.clip(load, 0.0, None)
        out = np.zeros((n, lacks.shape[1]))
        for first in np.flatnonzero(most):
            left = lacks.copy()
            for region in ((first + k) % n for k in range(n)):
                shed = np.clip(np.minimum(self._delta(left, region), most[region]), 0.0, None)
                self._split(left, region)[:, 1] -= shed
                out[region] += shed * (most[first] / most.sum())
        return out


def _turns(at: np.ndarray) -> list[tuple[int, list[int]]]:
    """Units in the order of the fleet, neighbours of one region together: ``[(region, units)]``."""
    out: list[tuple[int, list[int]]] = []
    for s, region in enumerate(map(int, at)):
        if out and out[-1][0] == region:
            out[-1][1].append(s)
        else:
            out.append((region, [s]))
    return out
