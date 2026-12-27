r"""Stochastic dual dynamic programming on a linear problem that is cut into stages in time.

The problem comes as one LP over the whole run for each outcome of the inflow (:class:`Lp`), all with the same matrix and costs. Nothing here
knows PyPSA: :mod:`.sddp_model` reads the LPs from solved MT runs and turns the answer into plans.

Algorithm:
    Stages :math:`k = 1 \dots K`, outcome :math:`j` of the inflow with :math:`P^k_{ij}` = chance of :math:`j` in stage :math:`k+1` after :math:`i` in stage
    :math:`k`. The outcome of a stage is known when the stage is decided, and nothing after it:

    $$ Q_k(\hat y, j) = \min_{x,\,y,\,\theta}\ c_k^\top x + M^\top|y^{in} - \hat y| + \theta_{k,j}, \qquad
       A_k x + B_k y^{in} \lesseqgtr b_{k,j},\quad l_{k,j} \le x \le u_{k,j},\quad y = E_k x + F_k y^{in} $$
    $$ \mathcal Q_{k,i}(y) = \sum_j P^k_{ij}\,Q_{k+1}(y, j) \ \ge\ \theta_{k,i} \ \ge\ \alpha_c + g_c^\top y \quad \forall c \in \mathcal C_{k,i}, \qquad
       \mathcal Q_{K,i} = 0 $$
    ASCII: Q[k](y0, j) = min c x + M |yin - y0| + theta  s.t. A x + B yin <=> b[k,j], l <= x <= u, y = E x + F yin, theta >= alpha + g y for each cut

    A cut from the trial state :math:`\hat y`, with :math:`\lambda_j` the dual of :math:`y^{in} = \hat y`:

    $$ g = \sum_j P^k_{ij}\,\lambda_j, \qquad \alpha = \sum_j P^k_{ij}\,\big(Q_{k+1}(\hat y, j) - \lambda_j^\top \hat y\big) $$
    ASCII: g = sum_j P[i,j]*lambda[j]; alpha = sum_j P[i,j]*(Q[k+1](y0,j) - lambda[j]*y0)

    Each iteration samples ``samples`` paths of outcomes, solves the stages forward along them, and then adds one cut per visited state and group of
    outcomes, from the last stage to the first. Lower bound of the expected cost: :math:`\underline z = \sum_j p_j Q_1(j)`. The cost of a simulated path,
    :math:`\sum_k c_k^\top x_k`, is a sample of the cost of the policy; :math:`n` of them give the mean :math:`\bar z` and its interval
    :math:`\bar z \pm z_{\gamma}\,s/\sqrt n`.

    The iterations stop when the bound has risen by at most ``tolerance`` over the last ``stable`` of them, and a simulation then does not put the cost
    above it by more than that: :math:`(\bar z - z_\gamma s/\sqrt n - \underline z)/|\underline z| \le` ``tolerance``. Else they go on, up to ``iterations``.

What becomes a state:
    A row of the LP that has variables in several stages is kept in the last of them. What the stages before contribute to it, :math:`y_i = \sum a_{i,v} x_v`,
    is the state it hands on. The energy balance of a storage gives its level, a yearly limit the amount used so far, a river with a travel time
    the water under way. Rows with the same earlier part share a state. Nothing is approximated by this, so the bound is that of the whole problem.

Why cuts are valid:
    Every stage is an LP, so :math:`Q_k` is convex in :math:`\hat y`, and a dual solution gives a line below it. Whole-number variables, SOS sets and squares are
    refused (:func:`Lp.__post_init__`). The price :math:`M` for leaving a state keeps every stage solvable; with it :math:`Q_k` is still convex and never above the cost
    without it, and equal to it where no state is worth more than :math:`M`. :attr:`Simulated.missed` says whether a simulated path had to pay it.

:math:`x`: decisions of a stage, :math:`c`: costs (currency), :math:`y`: states (level in MWh or thousand m3, amount of a limit), :math:`\theta`: cost of what comes
later (currency), :math:`g`: change of that cost with a state (currency per unit; minus the value of water), :math:`M`: currency per unit.

Pereira and Pinto (1991), Multi-stage stochastic optimization applied to energy planning. Mathematical Programming 52, 359-375.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np
import scipy.sparse as sp

_INF = float("inf")


class SddpError(ValueError):
    """The problem cannot be cut into stages, or a stage has no solution."""


@dataclass
class Lp:
    """``min c x`` with rows ``A x (sense) b`` and ``lb <= x <= ub``. ``linear``: false when it has whole-number variables, SOS sets or squares."""

    A: sp.csr_array
    sense: np.ndarray  # '<', '>', '='
    b: np.ndarray
    c: np.ndarray
    lb: np.ndarray
    ub: np.ndarray
    linear: bool = True

    def __post_init__(self) -> None:
        if not self.linear:
            raise SddpError("the problem is not linear (whole numbers, SOS sets or squared costs), so the future value of water has no valid cuts.")
        self.A = sp.csr_array(self.A)
        self.sense = np.array([str(s)[0] for s in self.sense])


@dataclass(frozen=True)
class Options:
    """The user's settings (see the module docstring). ``penalty``: the price of leaving a state, in multiples of the highest cost."""

    samples: int = 4
    iterations: int = 100
    stable: int = 5
    tolerance: float = 0.01
    simulations: int = 200
    confidence: float = 0.95
    seed: int = 42
    penalty: float = 10.0


@dataclass
class State:
    """One state at a border. ``column``: the variable it is the value of, or -1 for a sum. ``row``: the row it stands for."""

    row: int
    norm: float  # the row's own earlier part = norm * state
    column: int = -1


@dataclass
class Cut:
    """``cost of the later stages >= alpha + slope @ state``, found at ``at``."""

    alpha: float
    slope: np.ndarray
    at: np.ndarray


@dataclass
class Simulated:
    """Paths solved with the final cuts. ``share``: chance of each path (equal when they are drawn). ``exact``: every possible path was solved."""

    paths: np.ndarray  # (paths, stages): outcome
    share: np.ndarray
    cost: np.ndarray
    states: list[np.ndarray]  # per border: (paths, states)
    values: np.ndarray  # (paths, watched columns)
    duals: np.ndarray  # (paths, watched rows)
    missed: float  # mean amount by which states were left, paid at the penalty
    exact: bool

    @property
    def mean(self) -> float:
        return float(self.share @ self.cost)

    def half_width(self, confidence: float) -> float:
        """Half the confidence interval of the mean; 0 when every path was solved."""
        n = len(self.cost)
        if self.exact or n < 2:
            return 0.0 if self.exact else _INF
        return NormalDist().inv_cdf(0.5 + confidence / 2) * float(self.cost.std(ddof=1)) / math.sqrt(n)


@dataclass
class Result:
    """``bounds``: the lower bound after each iteration. ``status``: ``converged`` or ``iterations``."""

    bounds: list[float]
    forward: list[float]  # mean cost of the sampled paths of each iteration
    checks: list[dict[str, float]]  # every simulation made to decide whether to stop
    status: str
    simulated: Simulated
    solves: int


class _Stage:
    """The LP of one stage in HiGHS, kept between solves: only bounds, the incoming state and the cuts change."""

    def __init__(self, columns: int, states_in: int, states_out: int, pools: int) -> None:
        self.nx, self.nin, self.nout, self.pools = columns, states_in, states_out, pools
        self.y_in = columns
        self.y_out = columns + states_in
        self.leave = self.y_out + states_out  # up, then down
        self.theta = self.leave + 2 * states_in
        self.n = self.theta + pools
        self.rows = 0  # rows of the problem itself; then the incoming state, the outgoing state, the cuts
        self.outcome = self.pool = -1


class Sddp:
    """The stages of a problem, and the cuts found so far.

    Args:
        lps: one LP per outcome; only ``b``, ``lb`` and ``ub`` may differ.
        stage: stage of each column, from 0; -1 for one that belongs to no time, which is decided in the first stage.
        first: chance of each outcome in the first stage.
        steps: for each border, the matrix of chances from the outcome before it to the one after it.
        loose: rows that are left out when they reach over a border (true per row).
        options: the settings.
    """

    def __init__(
        self, lps: list[Lp], stage: np.ndarray, first: np.ndarray, steps: list[np.ndarray], *, loose: np.ndarray | None = None, options: Options | None = None,
    ) -> None:
        self.options = options or Options()
        self.lps, base = lps, lps[0]
        for other in lps[1:]:
            same = other.A.shape == base.A.shape and (other.A != base.A).nnz == 0 and np.array_equal(other.c, base.c) and np.array_equal(other.sense, base.sense)
            if not same:
                raise SddpError("the scenarios differ in more than the amount of water, so they are not outcomes of one problem.")
        self.stage_of = np.maximum(np.asarray(stage, dtype=int), 0)
        self.stages = int(self.stage_of.max()) + 1 if len(self.stage_of) else 0
        if len(steps) != self.stages - 1:
            raise SddpError(f"{self.stages} stages need {self.stages - 1} matrices of chances, got {len(steps)}.")
        self.first, self.steps = np.asarray(first, dtype=float), [np.asarray(p, dtype=float) for p in steps]
        #: Outcomes with the same chances afterwards share their cuts: ``pool_of[border][outcome]``.
        self.pool_of: list[np.ndarray] = []
        self.pool_chance: list[np.ndarray] = []  # per border: (pools, outcomes)
        for p in self.steps:
            unique, inverse = np.unique(p, axis=0, return_inverse=True)
            self.pool_of.append(np.asarray(inverse).ravel())
            self.pool_chance.append(unique)
        self.solves = 0
        self._divide(loose)
        self.cuts: list[list[list[Cut]]] = [[[] for _ in range(len(self.pool_chance[k]))] for k in range(self.stages - 1)]
        self._build()

    # ── dividing the problem ─────────────────────────────────────────────────

    def _divide(self, loose: np.ndarray | None) -> None:
        """Bounds from rows with one variable, the stage of every other row, and the states of every border."""
        A = self.lps[0].A
        A.eliminate_zeros()
        A.sort_indices()
        count = np.diff(A.indptr)
        rows = np.repeat(np.arange(A.shape[0]), count)
        at = self.stage_of[A.indices]
        first, last = np.full(A.shape[0], self.stages), np.full(A.shape[0], -1)
        np.minimum.at(first, rows, at)
        np.maximum.at(last, rows, at)
        crossing = first < last
        self.left_out = np.flatnonzero(crossing & loose) if loose is not None else np.array([], dtype=int)
        kept = count > 1
        kept[self.left_out] = False
        self.lower, self.upper = [], []  # bounds of the columns by outcome
        self.low, self.high = [], []  # bounds of the rows by outcome
        single = np.flatnonzero(count == 1)
        column, factor = A.indices[A.indptr[single]], A.data[A.indptr[single]]
        for lp in self.lps:
            lb, ub = lp.lb.astype(float).copy(), lp.ub.astype(float).copy()
            value, sense = lp.b[single] / factor, lp.sense[single]
            up = (sense == "=") | ((sense == "<") == (factor > 0))
            down = (sense == "=") | ((sense == ">") == (factor > 0))
            np.minimum.at(ub, column[up], value[up])
            np.maximum.at(lb, column[down], value[down])
            crossed = lb > ub
            if (lb[crossed] - ub[crossed] > 1e-6 * np.maximum(1.0, np.abs(ub[crossed]))).any():
                raise SddpError("a variable has a lower limit above its upper limit.")
            lb[crossed] = ub[crossed]
            self.lower.append(lb)
            self.upper.append(ub)
            self.low.append(np.where(lp.sense == "<", -_INF, lp.b))
            self.high.append(np.where(lp.sense == ">", _INF, lp.b))
        self.row_first, self.row_last, self.kept = first, last, kept
        # Which state each crossing row uses at each border, and with which factor.
        self.states: list[list[State]] = []
        self.uses: list[dict[int, tuple[int, float]]] = []
        active = np.flatnonzero(crossing & kept)
        for k in range(self.stages - 1):
            found: dict[tuple[bytes, bytes], tuple[int, float]] = {}
            states: list[State] = []
            uses: dict[int, tuple[int, float]] = {}
            for i in active[(first[active] <= k) & (last[active] > k)]:
                here = slice(A.indptr[i], A.indptr[i + 1])
                before = self.stage_of[A.indices[here]] <= k
                columns, factors = A.indices[here][before], A.data[here][before]
                key = (columns.tobytes(), np.round(factors / factors[0], 12).tobytes())
                if key not in found:
                    alone = len(columns) == 1
                    states.append(State(int(i), float(factors[0]) if alone else 1.0, int(columns[0]) if alone else -1))
                    found[key] = (len(states) - 1, float(factors[0]))
                index, lead = found[key]
                uses[int(i)] = (index, states[index].norm * float(factors[0]) / lead)
            self.states.append(states)
            self.uses.append(uses)

    def _build(self) -> None:
        """The LP of every stage, and the lowest cost each border can have."""
        import highspy

        lp, A = self.lps[0], self.lps[0].A
        highest = float(np.abs(lp.c).max()) if len(lp.c) else 0.0
        self.leaving = [
            np.array([self.options.penalty * max(highest, 1.0) * abs(s.norm) / float(np.abs(A.data[A.indptr[s.row]:A.indptr[s.row + 1]]).min()) for s in states])
            for states in self.states
        ]
        self.columns = [np.flatnonzero(self.stage_of == k) for k in range(self.stages)]
        self.rows = [np.flatnonzero((self.row_last == k) & self.kept) for k in range(self.stages)]
        self.models: list[tuple[highspy.Highs, _Stage]] = []
        by_column = A.tocsc()
        for k in range(self.stages):
            before, after = (self.states[k - 1] if k else []), (self.states[k] if k < self.stages - 1 else [])
            s = _Stage(len(self.columns[k]), len(before), len(after), len(self.pool_chance[k]) if k < self.stages - 1 else 0)
            s.rows = len(self.rows[k])
            own = by_column[:, self.columns[k]].tocsr()
            uses = self.uses[k - 1] if k else {}
            total = s.rows + s.nin + s.nout
            link = sp.lil_array((s.rows, s.nin))
            for r, i in enumerate(self.rows[k]):
                if int(i) in uses:
                    index, factor = uses[int(i)]
                    link[r, index] = factor
            hand = sp.lil_array((s.nout, s.nin))  # state out * norm - own part - part of the state in = 0
            for r, state in enumerate(after):
                if state.row in uses:
                    index, factor = uses[state.row]
                    hand[r, index] = -factor
            eye, out = sp.eye_array(s.nin), sp.diags_array([state.norm for state in after]) if after else sp.csr_array((0, 0))
            matrix = sp.csr_array(sp.block_array([
                [own[self.rows[k]], link, None, None, None, sp.csr_array((s.rows, s.pools))],
                [None, eye, None, eye, -eye, None],
                [-own[[state.row for state in after]] if after else sp.csr_array((0, s.nx)), hand, out, None, None, None],
            ]))
            assert matrix.shape == (total, s.n)
            model = highspy.HighsLp()
            model.num_col_, model.num_row_ = s.n, total
            costs = np.zeros(s.n)
            costs[:s.nx] = lp.c[self.columns[k]]
            costs[s.leave:s.leave + 2 * s.nin] = np.tile(self.leaving[k - 1], 2) if k else []
            low, high = np.full(s.n, -_INF), np.full(s.n, _INF)
            low[:s.nx], high[:s.nx] = self.lower[0][self.columns[k]], self.upper[0][self.columns[k]]
            for index, state in enumerate(before):  # a level is never outside its limits
                if state.column >= 0:
                    low[s.y_in + index] = min(bound[state.column] for bound in self.lower)
                    high[s.y_in + index] = max(bound[state.column] for bound in self.upper)
            low[s.leave:s.theta] = 0.0
            low[s.theta:] = 0.0
            row_low, row_high = np.zeros(total), np.zeros(total)
            row_low[:s.rows], row_high[:s.rows] = self.low[0][self.rows[k]], self.high[0][self.rows[k]]
            model.col_cost_, model.col_lower_, model.col_upper_ = costs, low, high
            model.row_lower_, model.row_upper_ = row_low, row_high
            model.a_matrix_.format_ = highspy.MatrixFormat.kRowwise
            model.a_matrix_.start_, model.a_matrix_.index_, model.a_matrix_.value_ = matrix.indptr, matrix.indices, matrix.data
            h = highspy.Highs()
            h.setOptionValue("output_flag", False)
            # No "threads": HiGHS refuses a number that differs from that of an earlier solve in this thread (the auction leaves one), and the simplex runs in one anyway.
            h.passModel(model)
            self.models.append((h, s))
        # What differs between the outcomes, and which of them are the same problem.
        self.moving_columns = [self._moving(self.columns[k], self.lower, self.upper) for k in range(self.stages)]
        self.moving_rows = [self._moving(self.rows[k], self.low, self.high) for k in range(self.stages)]
        self.like: list[np.ndarray] = []  # per stage: the first outcome with the same problem and the same future
        for k in range(self.stages):
            seen: dict[tuple[bytes, ...], int] = {}
            like = []
            for j in range(len(self.lps)):
                c, r = self.columns[k][self.moving_columns[k]], self.rows[k][self.moving_rows[k]]
                pool = self.pool_of[k][j] if k < self.stages - 1 else 0
                like.append(seen.setdefault((self.lower[j][c].tobytes(), self.upper[j][c].tobytes(), self.low[j][r].tobytes(), self.high[j][r].tobytes(), bytes([0]) + int(pool).to_bytes(4, "little")), j))
            self.like.append(np.array(like))
        self._floor()

    @staticmethod
    def _moving(which: np.ndarray, low: list[np.ndarray], high: list[np.ndarray]) -> np.ndarray:
        """Positions in ``which`` whose limits are not the same in every outcome."""
        moves = np.zeros(len(which), dtype=bool)
        for side in (low, high):
            for other in side[1:]:
                moves |= other[which] != side[0][which]
        return np.flatnonzero(moves)

    def _floor(self) -> None:
        """A lower limit of the later cost at each border: the cheapest every later stage can be, from any state."""
        for k in range(self.stages - 1, 0, -1):
            h, s = self.models[k]
            leave, anywhere = np.arange(s.leave, s.theta), np.zeros(s.nin)
            own = np.zeros(len(self.lps))  # with the floor of what comes after it, which is already set
            if s.nin:
                h.changeColsCost(len(leave), leave, np.zeros(len(leave)))
            for j in np.unique(self.like[k]):
                own[j] = self._solve(k, int(j), anywhere)[0]
            if s.nin:
                h.changeColsCost(len(leave), leave, np.tile(self.leaving[k - 1], 2))
            h.clearSolver()
            low = self.pool_chance[k - 1] @ own[self.like[k]]
            before, t = self.models[k - 1]
            for q, value in enumerate(low - 1e-6 * np.maximum(1.0, np.abs(low))):
                before.changeColBounds(t.theta + q, float(value), _INF)

    # ── one stage ────────────────────────────────────────────────────────────

    def _solve(self, k: int, j: int, state: np.ndarray) -> tuple[float, np.ndarray, np.ndarray, np.ndarray]:
        """Stage ``k`` with outcome ``j`` from ``state``: ``(cost with what comes later, duals of the state, variables, duals of the rows)``."""
        import highspy

        h, s = self.models[k]
        if s.outcome != j:
            c, r = self.moving_columns[k], self.moving_rows[k]
            if len(c):
                h.changeColsBounds(len(c), c, self.lower[j][self.columns[k][c]], self.upper[j][self.columns[k][c]])
            for at in r:
                row = self.rows[k][at]
                h.changeRowBounds(int(at), float(self.low[j][row]), float(self.high[j][row]))
            s.outcome = j
        if s.pools:
            pool = int(self.pool_of[k][j])
            if s.pool != pool:
                chosen = np.zeros(s.pools)
                chosen[pool] = 1.0
                h.changeColsCost(s.pools, np.arange(s.theta, s.theta + s.pools), chosen)
                s.pool = pool
        for index, value in enumerate(state):
            h.changeRowBounds(s.rows + index, float(value), float(value))
        ran = h.run()
        self.solves += 1
        if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:  # once more, without what is left of the solve before
            h.clearSolver()
            ran = h.run()
            if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
                raise SddpError(f"stage {k + 1} of {self.stages} has no solution with outcome {j + 1}: "
                                f"model status {h.modelStatusToString(h.getModelStatus())}, run() returned {ran.name}.")
        found = h.getSolution()
        dual = np.asarray(found.row_dual)
        return h.getInfo().objective_function_value, dual[s.rows:s.rows + s.nin], np.asarray(found.col_value), dual[:s.rows]

    def _add(self, k: int, pool: int, cut: Cut) -> None:
        """One more line below the later cost at border ``k``."""
        h, s = self.models[k]
        used = np.flatnonzero(cut.slope)
        h.addRow(cut.alpha, _INF, len(used) + 1, np.append(s.y_out + used, s.theta + pool), np.append(-cut.slope[used], 1.0))
        self.cuts[k][pool].append(cut)

    # ── the passes ───────────────────────────────────────────────────────────

    def draw(self, rng: np.random.Generator, count: int) -> np.ndarray:
        """``count`` paths of outcomes: (paths, stages)."""
        out = np.zeros((count, self.stages), dtype=int)
        chance = rng.random((count, self.stages))
        for path in range(count):
            row = self.first
            for k in range(self.stages):
                j = min(int(np.searchsorted(np.cumsum(row) / row.sum(), chance[path, k], side="right")), len(row) - 1)
                out[path, k] = j
                row = self.steps[k][j] if k < self.stages - 1 else row
        return out

    def every_path(self, most: int) -> tuple[np.ndarray, np.ndarray] | None:
        """All paths that can happen and their chances, or ``None`` when there are more than ``most``. Outcomes that make no difference are one."""
        paths: dict[tuple[int, ...], float] = {}
        for j, chance in enumerate(self.first):
            if chance > 0:
                paths[(int(self.like[0][j]),)] = paths.get((int(self.like[0][j]),), 0.0) + float(chance)
        for k in range(self.stages - 1):
            longer: dict[tuple[int, ...], float] = {}
            for path, chance in paths.items():
                for j, step in enumerate(self.steps[k][path[-1]]):
                    if step > 0:
                        key = (*path, int(self.like[k + 1][j]))
                        longer[key] = longer.get(key, 0.0) + chance * float(step)
            if len(longer) > most:
                return None
            paths = longer
        return np.array(list(paths)), np.array(list(paths.values()))

    def forward(self, paths: np.ndarray, columns: np.ndarray | None = None, rows: np.ndarray | None = None) -> tuple[np.ndarray, list[np.ndarray], np.ndarray, np.ndarray, np.ndarray]:
        """Solve the stages along ``paths``: ``(cost, states per border, values of columns, duals of rows, amount by which states were left)``."""
        columns, rows = np.array([], dtype=int) if columns is None else columns, np.array([], dtype=int) if rows is None else rows
        cost, missed = np.zeros(len(paths)), np.zeros(len(paths))
        states = [np.zeros((len(paths), len(s))) for s in self.states]
        values, duals = np.zeros((len(paths), len(columns))), np.zeros((len(paths), len(rows)))
        # Position of what is watched in each stage.
        seen_columns = [(np.flatnonzero(np.isin(columns, c)), c) for c in self.columns]
        seen_rows = [(np.flatnonzero(np.isin(rows, r)), r) for r in self.rows]
        order = np.lexsort(paths.T[::-1])  # paths with the same start follow each other
        for k in range(self.stages):
            s = self.models[k][1]
            last: tuple[int, np.ndarray, tuple[float, np.ndarray, np.ndarray, np.ndarray]] | None = None
            for p in sorted(order, key=lambda p: int(self.like[k][paths[p, k]])):
                j = int(self.like[k][paths[p, k]])
                state = states[k - 1][p] if k else np.array([])
                if last is None or last[0] != j or not np.array_equal(last[1], state):
                    last = (j, state, self._solve(k, j, state))
                _, _, x, dual = last[2]
                own = x[:s.nx]
                cost[p] += float(self.lps[0].c[self.columns[k]] @ own)
                missed[p] += float(x[s.leave:s.theta].sum())
                if k:
                    cost[p] += float(np.tile(self.leaving[k - 1], 2) @ x[s.leave:s.theta])
                if k < self.stages - 1:
                    states[k][p] = x[s.y_out:s.leave]
                at, here = seen_columns[k]
                values[p, at] = own[np.searchsorted(here, columns[at])]
                at, here = seen_rows[k]
                duals[p, at] = dual[np.searchsorted(here, rows[at])]
        return cost, states, values, duals, missed

    def backward(self, trials: list[np.ndarray]) -> None:
        """Add a cut at every distinct state of ``trials`` (per border: (points, states)), from the last border to the first."""
        for k in range(self.stages - 2, -1, -1):
            chances = self.pool_chance[k]
            needed = np.flatnonzero(chances.sum(axis=0) > 0)
            for state in np.unique(trials[k], axis=0):
                cost, slope = np.zeros(len(self.lps)), np.zeros((len(self.lps), len(self.states[k])))
                for j in sorted({int(self.like[k + 1][j]) for j in needed}):
                    cost[j], slope[j] = self._solve(k + 1, j, state)[:2]
                cost, slope = cost[self.like[k + 1]], slope[self.like[k + 1]]
                for q, chance in enumerate(chances):
                    g = chance @ slope
                    self._add(k, q, Cut(float(chance @ cost - g @ state), g, state.copy()))

    def bound(self) -> float:
        """The lower bound of the expected cost with the cuts found so far."""
        nothing = np.array([])
        cost = {int(j): self._solve(0, int(j), nothing)[0] for j in np.unique(self.like[0][self.first > 0])}
        return float(sum(p * cost[int(self.like[0][j])] for j, p in enumerate(self.first) if p > 0))

    def decisions(self) -> list[np.ndarray]:
        """The variables of the first stage for each outcome, in the order of ``columns[0]``."""
        return [self._solve(0, int(self.like[0][j]), np.array([]))[2][:len(self.columns[0])].copy() for j in range(len(self.lps))]

    def later_cost(self, border: int, outcome: int, state: np.ndarray) -> float:
        """What the cuts say the stages after ``border`` cost from ``state``, after ``outcome`` in the stage before it."""
        cuts = self.cuts[border][int(self.pool_of[border][outcome])]
        return max((c.alpha + float(c.slope @ state) for c in cuts), default=-_INF)

    def states_of(self, x: np.ndarray) -> list[np.ndarray]:
        """The states at every border in a solution ``x`` of the whole problem."""
        A = self.lps[0].A
        out = []
        for k, states in enumerate(self.states):
            row = np.zeros(len(states))
            for index, state in enumerate(states):
                here = slice(A.indptr[state.row], A.indptr[state.row + 1])
                before = self.stage_of[A.indices[here]] <= k
                row[index] = float(A.data[here][before] @ x[A.indices[here][before]]) / state.norm
            out.append(row)
        return out

    def simulate(self, count: int, seed: int, columns: np.ndarray | None = None, rows: np.ndarray | None = None) -> Simulated:
        """The policy on ``count`` drawn paths, or on every path when there are not more than that."""
        every = self.every_path(count)
        if every is None:
            paths, share = self.draw(np.random.default_rng(seed), count), np.full(count, 1.0 / count)
        else:
            paths, share = every
        cost, states, values, duals, missed = self.forward(paths, columns, rows)
        return Simulated(paths, share, cost, states, values, duals, float(share @ missed), every is not None)

    def solve(
        self, *, start: list[np.ndarray] | None = None, columns: np.ndarray | None = None, rows: np.ndarray | None = None,
        progress: Callable[[int, float], None] | None = None,
    ) -> Result:
        """Iterate until the stopping rule of the module docstring holds.

        Args:
            start: solutions of the whole problem; the states in them are the first trial states.
            columns: variables whose values the final simulation keeps.
            rows: rows whose duals it keeps.
            progress: called with ``(iteration, lower bound)`` after each one.
        """
        o = self.options
        rng = np.random.default_rng(o.seed)
        bounds: list[float] = []
        forward: list[float] = []
        checks: list[dict[str, float]] = []
        if start and self.stages > 1:
            found = [self.states_of(x) for x in start]
            self.backward([np.array([f[k] for f in found]) for k in range(self.stages - 1)])
        status, wait = "iterations", 0
        simulated: Simulated | None = None
        for i in range(1, o.iterations + 1):
            simulated = None
            paths = self.draw(rng, o.samples)
            cost, states, _, _, _ = self.forward(paths)
            forward.append(float(cost.mean()))
            if self.stages > 1:
                self.backward(states)
            bounds.append(self.bound())
            if progress is not None:
                progress(i, bounds[-1])
            wait += 1
            if self.stages > 1:
                if i < o.stable + 1 or wait < o.stable:
                    continue
                size = max(abs(bounds[-1]), 1e-9)
                if (bounds[-1] - bounds[-1 - o.stable]) / size > o.tolerance:
                    continue
            simulated = self.simulate(o.simulations, o.seed + 1, columns, rows)
            half = simulated.half_width(o.confidence)
            checks.append({"iteration": i, "bound": bounds[-1], "mean": simulated.mean, "halfWidth": half})
            if simulated.mean - half - bounds[-1] <= o.tolerance * max(abs(bounds[-1]), 1e-9):
                status = "converged"
                break
            wait = 0
        if simulated is None:
            simulated = self.simulate(o.simulations, o.seed + 1, columns, rows)
        return Result(bounds, forward, checks, status, simulated, self.solves)


def tree(problem: Sddp, *, border: int | None = None, outcome: int = 0, state: np.ndarray | None = None) -> tuple[float, np.ndarray]:
    r"""The same problem as one LP over the whole tree of outcomes: ``(expected cost, variables of the first node)``. For checking small cases.

    Every node of the tree has the variables of its stage; a row takes the variables of the stages before from the nodes above it:

    $$ \min \sum_\nu \pi_\nu c_{k(\nu)}^\top x_\nu, \qquad \sum_{\mu \in \text{path}(\nu)} A_{i,k(\mu)} x_\mu \lesseqgtr b_{i,j(\nu)} \quad \forall i:\ \text{last stage}(i) = k(\nu) $$
    ASCII: min sum over nodes of chance * c x; each row is written at the nodes of its last stage, with the x of the nodes above

    With ``border``, only the stages after it, from ``state`` and after ``outcome``. It has a node for each history, so it grows as outcomes to the power of stages.
    """
    from scipy.optimize import linprog

    A = problem.lps[0].A.tocsc()
    begin = 0 if border is None else border + 1
    nodes: list[tuple[int, int, float, int]] = []  # stage, outcome, chance, parent
    offsets: list[int] = []
    size = 0
    level = [-1]
    for k in range(begin, problem.stages):
        new = []
        for parent in level:
            if parent >= 0:
                chances, weight = problem.steps[k - 1][nodes[parent][1]], nodes[parent][2]
            else:
                chances, weight = (problem.first if border is None else problem.steps[border][outcome]), 1.0
            for j, p in enumerate(chances):
                if p > 0:
                    new.append(len(nodes))
                    nodes.append((k, j, weight * float(p), parent))
                    offsets.append(size)
                    size += len(problem.columns[k])
        level = new
    cost, low, high = np.zeros(size), np.zeros(size), np.zeros(size)
    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    row_low, row_high = [], []
    count = 0
    for v, (k, j, chance, _parent) in enumerate(nodes):
        here = slice(offsets[v], offsets[v] + len(problem.columns[k]))
        cost[here], low[here], high[here] = chance * problem.lps[0].c[problem.columns[k]], problem.lower[j][problem.columns[k]], problem.upper[j][problem.columns[k]]
        rows = problem.rows[k]
        known = np.zeros(len(rows))
        if border is not None and state is not None:
            for r, i in enumerate(rows):
                if int(i) in problem.uses[border]:
                    index, factor = problem.uses[border][int(i)]
                    known[r] = factor * state[index]
        at = v
        while at >= 0:
            block = A[:, problem.columns[nodes[at][0]]].tocsr()[rows].tocoo()
            parts.append((block.coords[0] + count, block.coords[1] + offsets[at], block.data))
            at = nodes[at][3]
        row_low.append(problem.low[j][rows] - known)
        row_high.append(problem.high[j][rows] - known)
        count += len(rows)
    r, c, d = (np.concatenate(x) for x in zip(*parts, strict=True))
    matrix = sp.csr_array((d, (r, c)), shape=(count, size))
    lower, upper = np.concatenate(row_low), np.concatenate(row_high)
    equal = lower == upper
    top, bottom = ~equal & np.isfinite(upper), ~equal & np.isfinite(lower)
    found = linprog(
        cost, A_ub=sp.vstack([matrix[top], -matrix[bottom]]), b_ub=np.concatenate([upper[top], -lower[bottom]]), A_eq=matrix[equal], b_eq=lower[equal],
        bounds=np.column_stack([low, high]), method="highs",
    )
    if found.status != 0:
        raise SddpError(f"the tree has no solution: {found.message}")
    return float(found.fun), found.x[:len(problem.columns[begin])]


def chain_steps(probability: np.ndarray, borders: int, stay: float, within: np.ndarray | None = None) -> list[np.ndarray]:
    r"""Chances from one stage to the next.

    $$ P_{ij} = \rho\,\delta_{ij} + (1 - \rho)\,p_j $$
    ASCII: P[i,j] = rho*(1 if i == j else 0) + (1 - rho)*p[j]

    :math:`p`: chance of each outcome, :math:`\rho` (``stay``): chance that the outcome of the stage before goes on; 0 = stages do not depend on each
    other. The share of every outcome stays :math:`p` in every stage. ``within``: borders inside a stage of the user (true per border), where the outcome is the same on both sides.
    """
    p = np.asarray(probability, dtype=float)
    step = stay * np.eye(len(p)) + (1.0 - stay) * np.tile(p, (len(p), 1))
    return [np.eye(len(p)) if within is not None and within[k] else step for k in range(borders)]


__all__ = ["Cut", "Lp", "Options", "Result", "Sddp", "SddpError", "Simulated", "State", "chain_steps", "tree"]
