r"""The best mix of places within a stated total: how many MW of each place are taken.

Algorithm:
    $$ \min_P \; -\alpha \frac{G(P)}{G^{u} - G^{n}} + \beta \frac{F(P)}{F^{n} - F^{u}}, \qquad 0 \le P_i \le \bar P_i, \qquad \sum_{i \in g} P_i = T_g \;\; \forall g $$
    $$ G = \sum_t h_t\, w^1_t \sum_i a_{i,t} P_i, \qquad R_{b,t} = L_{b,t} - S_{b,t} - \sum_{i \in b} a_{i,t} P_i $$
    $$ F = \sum_{b,t} h_t w^2_t R_{b,t}^2 \;\;\text{(squares)}, \quad F = \sum_{b,t} h_t w^2_t \max(R_{b,t}, 0) \;\;\text{(above zero)}, \quad F = \sum_b \max(0, \max_t w^2_t R_{b,t}) \;\;\text{(peak)} $$
    ASCII: min -alpha G / (Gu - Gn) + beta F / (Fn - Fu);  0 <= P[i] <= Pmax[i];  sum of P[i] in group g = T[g]
           G = sum of h[t] w1[t] a[i,t] P[i];  R[b,t] = L[b,t] - S[b,t] - sum of a[i,t] P[i] over the places i of b
           F = sum of h w2 R^2 | sum of h w2 max(R, 0) | sum over b of the greatest w2[t] R[b,t], at least 0

    :math:`P_i`: MW taken of place i; :math:`\bar P_i`: its potential (MW); :math:`g`: a carrier, or a carrier in a region; :math:`T_g`: its stated total (MW); :math:`a_{i,t}`: availability (0-1);
    :math:`h_t`: weight of the snapshot (h); :math:`w^1, w^2`: the user's weights by month and hour (no unit); :math:`b`: the whole system, or a region; :math:`L`: load (MW);
    :math:`S`: generation that is there whatever is chosen (MW); :math:`\alpha, \beta`: the user's weights of the two terms (no unit). G is in MWh, F in MW2h, MWh or MW.
    For the peak the weight scales the MW of an hour: with 0.5, 100 MW count like 50 MW elsewhere. An hour of weight 0 does not count, and the length of a snapshot does not matter.

    Ranges. :math:`G^u` and :math:`F^n` are the values where only generation counts, :math:`F^u` and :math:`G^n` those where only the residual load counts. Of several solutions that are equally good in one term
    the one that is best in the other is meant: for generation exactly, for the residual load by counting generation with ``TIE`` of its size. Where a range is zero one solution is the best in both terms and is taken.

    Solution. Generation alone fills the places in order of their value. All else is a linear problem, or a convex quadratic one for the squares, that HiGHS solves on a working set: the places near the margin, and the
    hours that can bind. The prices :math:`y_{b,t}` of the hours then value every place, :math:`v_i = c_i + \sum_t a_{i,t} y_{b,t}`, and filling the places by :math:`v` gives a bound that no choice can beat. Places and hours
    that break it join the set until solution and bound meet (``gap``).
    ASCII: v[i] = c[i] + sum of a[i,t] y[b,t];  gap = value of the solution - bound
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

SQUARES, PEAK, ABOVE = "squares", "peak", "above_zero"
#: Share of its size with which generation decides between solutions that are equally good for the residual load.
TIE = 1e-6
#: Gap (share of the objective) at which a solution counts as the best one, and below which a range counts as zero.
EXACT, ZERO = 1e-8, 1e-7
#: Places and hours that join the working set in one round. They change the time, not the result.
_PLACES, _HOURS = 100, 300


@dataclass
class Case:
    """What is chosen from, in MW. ``series`` is snapshots x columns, ``rest`` (load less what is there anyway) snapshots x scopes."""

    mw: np.ndarray
    group: np.ndarray
    total: np.ndarray
    series: np.ndarray
    column: np.ndarray
    scope: np.ndarray
    rest: np.ndarray
    hours: np.ndarray
    generation_weight: np.ndarray
    residual_weight: np.ndarray
    shape: str = ""

    def residual(self, chosen: np.ndarray) -> np.ndarray:
        """Residual load (MW), snapshots x scopes."""
        by = np.zeros((self.series.shape[1], self.rest.shape[1]))
        np.add.at(by, (self.column, self.scope), chosen)
        return self.rest - self.series @ by

    def value(self) -> np.ndarray:
        """Weighted generation of one MW of each place (MWh/MW)."""
        return ((self.hours * self.generation_weight) @ self.series)[self.column]

    def measure(self, chosen: np.ndarray) -> float:
        """The residual-load term F of a choice."""
        r, w = self.residual(chosen), self.residual_weight[:, None]
        if self.shape == PEAK:
            return float(np.maximum((w * r).max(axis=0), 0.0).sum())
        return float((self.hours[:, None] * w * (r**2 if self.shape == SQUARES else np.maximum(r, 0.0))).sum())


@dataclass
class Best:
    """MW taken of each place, and G and F of the mix and of the two single-objective solutions."""

    mw: np.ndarray
    values: dict[str, dict[str, float]] = field(default_factory=dict)
    #: What a better solution could still gain at most, as a share of the objective.
    gap: float = 0.0
    #: The term that has no range, so that one solution is the best in both.
    same: bool = False


def fill(value: np.ndarray, case: Case) -> np.ndarray:
    """MW of each place when the totals go to the places of the highest value; equal ones in their order."""
    out = np.zeros(len(value))
    for g, total in enumerate(case.total):
        own = np.flatnonzero(case.group == g)
        own = own[np.argsort(-value[own], kind="stable")]
        before = np.cumsum(case.mw[own]) - case.mw[own]
        out[own] = np.clip(total - before, 0.0, case.mw[own])
    return out


def _highs(lower: np.ndarray, upper: np.ndarray, cost: np.ndarray, matrix: np.ndarray, low: np.ndarray, high: np.ndarray, square: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
    """Solution and row prices of min cost x + x' square x / 2, low <= matrix x <= high."""
    import highspy  # lazy: keeps highspy unloaded until solve so TZ-HiGHS can be activated

    n, h, lp = len(cost), highspy.Highs(), highspy.HighsLp()
    h.setOptionValue("output_flag", False)
    lp.num_col_, lp.num_row_ = n, len(low)
    lp.col_cost_, lp.col_lower_, lp.col_upper_, lp.row_lower_, lp.row_upper_ = cost, lower, upper, low, high
    at = matrix.T != 0
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_, lp.a_matrix_.index_, lp.a_matrix_.value_ = np.r_[0, np.cumsum(at.sum(axis=1))], np.nonzero(at)[1], matrix.T[at]
    h.passModel(lp)
    if square is not None:
        q = highspy.HighsHessian()
        q.dim_, q.format_ = n, highspy.HessianFormat.kTriangular
        q.start_, q.index_ = np.r_[0, np.cumsum(np.arange(n, 0, -1))], np.concatenate([np.arange(i, n) for i in range(n)])
        q.value_ = np.concatenate([square[i:, i] for i in range(n)])
        h.passHessian(q)
        # The active-set method of HiGHS stalls on dense problems like this one; its interior-point method does not.
        h.setOptionValue("solver", "hipo")
        h.setOptionValue("hipo_system", "augmented")  # its other form gives up on small problems
        # A solution in a corner can stop it at the tightest tolerance. The gap of _solve checks what comes out, whatever the tolerance.
        tolerances = [("ipm_optimality_tolerance", x) for x in (1e-11, 1e-9, 1e-7)]
    else:
        h.setOptionValue("primal_feasibility_tolerance", 1e-10)
        tolerances = [("dual_feasibility_tolerance", x) for x in (1e-10, 1e-7)]
    for name, tolerance in tolerances:
        h.setOptionValue(name, tolerance)
        h.run()
        if h.getModelStatus() == highspy.HighsModelStatus.kOptimal:
            break
        h.clearSolver()
    else:
        raise RuntimeError(f"The mix could not be solved: {h.modelStatusToString(h.getModelStatus())}.")
    s = h.getSolution()
    return np.array(s.col_value), np.array(s.row_dual)


def _solve(case: Case, gain: np.ndarray, weight: float) -> tuple[np.ndarray, float]:
    """The choice with the least ``weight`` F - ``gain`` P, and its gap as a share of the size of that objective."""
    n, scopes = len(case.mw), case.rest.shape[1]
    if not (unit := float(case.total.max(initial=0.0))) > 0:  # MW: numbers near 1 for the solver
        return np.zeros(n), 0.0
    price = weight * case.residual_weight * (1.0 if case.shape == PEAK else case.hours)  # of a MW in an hour (peak: of the greatest one)
    counts = np.repeat((price > 0)[:, None], scopes, axis=1)

    def worth(y: np.ndarray) -> np.ndarray:
        return gain + (case.series.T @ y)[case.column, case.scope]

    def aim(x: np.ndarray) -> float:
        return weight * case.measure(x) - float(gain @ x)

    def slopes(r: np.ndarray) -> np.ndarray:
        if case.shape == SQUARES:
            return 2 * price[:, None] * r
        if case.shape == ABOVE:
            return price[:, None] * (r > 0)
        y, w = np.zeros_like(r), case.residual_weight[:, None] * r
        top = w.argmax(axis=0)
        y[top, np.arange(scopes)] = price[top] * (w.max(axis=0) > 0)
        return y

    # A cheap start: a few steps towards the best fill for the prices of the moment.
    x = fill(worth(slopes(case.rest)), case)
    for k in range(15):
        x = x + (fill(worth(slopes(case.residual(x))), case) - x) * 2 / (k + 3)
    y = slopes(case.residual(x))
    cells = case.group * scopes + case.scope  # whole places again: each scope keeps what the steps gave it
    x = fill(worth(y), replace(case, group=cells, total=np.bincount(cells, x, len(case.total) * scopes)))
    best, value, bound = x, aim(x), -math.inf
    size = max(abs(value), weight * case.measure(np.zeros(n)), float(np.abs(gain) @ x), 1e-300)
    chosen, hour = np.zeros(n, bool), np.zeros((len(case.hours), scopes), bool)
    grew = True
    while grew and value - bound > EXACT * size:
        v = worth(y)
        aimed = fill(v, case)
        off = np.abs(aimed - x)
        grew = False
        if case.shape == SQUARES:  # every round is at least as good as the one before, so what rests at a bound can leave
            chosen &= (x > 0) & (x < case.mw)
        for c in np.unique(cells):
            own = cells == c
            most = v[own].max()
            margin, here = v[(case.group == c // scopes) & (aimed > 0)].min(initial=most), v[own & (x > 0)].min(initial=most)
            lost = off * np.abs(v - margin)
            wrong = np.flatnonzero(own & ~chosen & (lost > 0))
            chosen[wrong[np.argsort(-lost[wrong])][:_PLACES]] = True
            grew |= len(wrong) > 0
            near = np.flatnonzero(own & ~chosen)
            chosen[near[np.argsort(np.abs(v[near] - here))][:_PLACES // 2]] = True
        r = case.residual(x)
        if case.shape != SQUARES:
            before = hour.sum()
            for b in range(scopes):
                if case.shape == ABOVE:
                    new = np.flatnonzero(counts[:, b] & ~hour[:, b] & ((slopes(r)[:, b] > 0) != (y[:, b] > 0)))
                    if not hour[:, b].any():
                        new = np.flatnonzero(counts[:, b])
                        new = new[np.argsort(np.abs(r[new, b]))][:_HOURS]
                else:
                    new = np.flatnonzero(counts[:, b] & ~hour[:, b])
                    new = new[np.argsort(-(price[new] * r[new, b]))][:_HOURS // 5]
                    held = (price * r[:, b])[hour[:, b]].max(initial=0.0)
                    new = new if not hour[:, b].any() else new[price[new] * r[new, b] > held]
                hour[new, b] = True
            grew |= hour.sum() > before
        s = np.flatnonzero(chosen)
        fixed = np.where(chosen, 0.0, x)
        left = np.array([t - fixed[case.group == g].sum() for g, t in enumerate(case.total)]) / unit
        around = case.residual(fixed)
        a = case.series[:, case.column[s]]
        rows = np.zeros((len(case.total), len(s)))
        rows[case.group[s], np.arange(len(s))] = 1.0
        top = np.minimum(case.mw, case.total[case.group])[s] / unit
        left = np.clip(left, 0.0, rows @ top)  # rounding must not ask for more than there is
        if case.shape == SQUARES:
            here = case.scope[s]
            q = 2 * (a * price[:, None]).T @ a * (here[:, None] == here)
            c = -gain[s] - 2 * np.einsum("ti,ti->i", a, price[:, None] * around[:, here])
            scale = 1.0 / max(float(np.abs(q).max()) * unit**2, float(np.abs(c).max()) * unit, 1e-300)
            got, _ = _highs(np.zeros(len(s)), top, c * unit * scale, rows, left, left, q * unit**2 * scale if q.any() else None)
        else:
            import highspy  # lazy: keeps highspy unloaded until solve so TZ-HiGHS can be activated

            t, b = np.nonzero(hour)
            binds = a[t] * (case.scope[s][None, :] == b[:, None])
            base = price[:, None] * (y > 0) * ~hour if case.shape == ABOVE else np.zeros_like(y)
            c = -(gain + (case.series.T @ base)[case.column, case.scope])[s]
            extra = np.eye(len(t)) if case.shape == ABOVE else (b[:, None] == np.arange(scopes)).astype(float) / case.residual_weight[t][:, None]
            cost = price[t] if case.shape == ABOVE else np.full(scopes, weight)
            scale = 1.0 / max(float(cost.max(initial=0.0)), 1e-300)
            m = np.block([[rows, np.zeros((len(rows), len(cost)))], [binds, extra]])
            inf = np.full(len(t), highspy.kHighsInf)
            got, dual = _highs(np.zeros(len(s) + len(cost)), np.r_[top, np.full(len(cost), highspy.kHighsInf)], np.r_[c, cost] * scale, m, np.r_[left, around[t, b] / unit], np.r_[left, inf], None)
            y = base
            y[t, b] = np.clip(dual[len(rows):] / scale, 0.0, price[t] if case.shape == ABOVE else None)
            if case.shape == PEAK:  # the prices of a scope add up to at most the weight
                spent = (y / np.where(price > 0, case.residual_weight, 1.0)[:, None]).sum(axis=0)
                y /= np.maximum(spent / weight, 1.0)
        x = fixed.copy()
        x[s] = np.clip(got[:len(s)] * unit, 0.0, case.mw[s])
        x = _exact(x, case)
        if (now := aim(x)) < value:
            best, value = x, now
        r = case.residual(x)
        if case.shape == SQUARES:
            y = slopes(r)
            bound = max(bound, now - float(worth(y) @ (fill(worth(y), case) - x)))
        else:
            v = worth(y)
            bound = max(bound, float((y * case.rest).sum()) - float(v @ fill(v, case)))
    return best, max(value - bound, 0.0) / size


def _exact(x: np.ndarray, case: Case) -> np.ndarray:
    """The choice without the crumbs of the solver: what is a hair from nothing or all is that, and the totals hold."""
    hair = 1e-9 * np.maximum(case.mw, case.total.max())
    x = np.where(x < hair, 0.0, np.where(case.mw - x < hair, case.mw, x))
    for g, total in enumerate(case.total):
        own = np.flatnonzero(case.group == g)
        short = total - x[own].sum()
        for i in own[np.argsort(-np.minimum(x[own], case.mw[own] - x[own]), kind="stable")]:
            if short == 0:
                break
            step = min(max(short, -x[i]), case.mw[i] - x[i])
            x[i] += step
            short -= step
    return x


def _merged(case: Case) -> tuple[Case, np.ndarray]:
    """Places that are the same to the objective as one, and which one each belongs to."""
    keys, of = np.unique(np.c_[case.group, case.scope, case.column], axis=0, return_inverse=True)
    of = of.ravel()
    return Case(np.bincount(of, case.mw), keys[:, 0], case.total, case.series, keys[:, 2], keys[:, 1], case.rest, case.hours, case.generation_weight, case.residual_weight, case.shape), of


def best(case: Case, generation: float, residual: float) -> Best:
    """The best mix, see the module text.

    Args:
        case: The places, in the order in which equal ones are taken. Each total must fit in its places.
        generation: Weight of the generation term, 0 = off.
        residual: Weight of the residual-load term, 0 = off.

    Returns:
        The MW of each place. ``values`` has G and F of ``mix``, and of ``generation`` and ``residual`` alone where ``case.shape`` is stated.
    """
    if not case.shape:
        chosen = fill(case.value(), case)
        return Best(chosen, {"mix": {"generation": float(case.value() @ chosen)}, "generation": {"generation": float(case.value() @ chosen)}})
    one, of = _merged(case)
    value = one.value()

    def said(x: np.ndarray) -> dict[str, float]:
        return {"generation": float(value @ x), "residual": one.measure(x)}

    most = _most(one, value)
    f, g = one.measure(np.zeros(len(one.mw))), float(np.abs(value) @ most)
    if f > 0:
        least, gap = _solve(one, value * (TIE / g if g > 0 else 0.0), 1.0 / f)
    else:
        least, gap = most, 0.0
    ends = {"generation": said(most), "residual": said(least)}
    up = ends["generation"]["generation"] - ends["residual"]["generation"]
    down = ends["generation"]["residual"] - ends["residual"]["residual"]
    out = Best(most, ends)
    if up <= ZERO * max(abs(ends["generation"]["generation"]), 1e-300) or down <= ZERO * max(f, 1e-300):
        chosen, out.gap, out.same = least if up <= ZERO * max(abs(ends["generation"]["generation"]), 1e-300) else most, gap, True
    elif residual <= 0:
        chosen = most
    elif generation <= 0:
        chosen, out.gap = least, gap
    else:
        chosen, out.gap = _solve(one, value * (generation / up), residual / down)
    out.values["mix"] = said(chosen)
    before = np.zeros(len(of))
    for k in range(len(chosen)):
        own = np.flatnonzero(of == k)
        before[own] = np.cumsum(case.mw[own]) - case.mw[own]
    out.mw = np.clip(chosen[of] - before, 0.0, case.mw)
    return out


def _most(case: Case, value: np.ndarray) -> np.ndarray:
    """The most generation, and among equal ways to get it the one with the best residual load."""
    chosen, free = fill(value, case), np.zeros(len(value), bool)
    for g in range(len(case.total)):
        own = np.flatnonzero((case.group == g) & (chosen > 0))
        if len(own):
            margin = value[own].min()
            free |= (case.group == g) & (np.abs(value - margin) <= 1e-9 * max(abs(margin), 1e-300))
    tied = np.array([(free & (case.group == g)).sum() > 1 for g in range(len(case.total))])
    free &= tied[case.group] if len(value) else free
    if not free.any() or case.measure(np.zeros(len(value))) <= 0:
        return chosen
    rest = case.residual(np.where(free, 0.0, chosen))
    total = np.bincount(case.group[free], chosen[free], len(case.total))
    part = Case(case.mw[free], case.group[free], total, case.series, case.column[free], case.scope[free], rest, case.hours, case.generation_weight, case.residual_weight, case.shape)
    if (size := part.measure(np.zeros(int(free.sum())))) > 0 and total.max() > 0:
        chosen[free] = _solve(part, np.zeros(int(free.sum())), 1.0 / size)[0]
    return chosen
