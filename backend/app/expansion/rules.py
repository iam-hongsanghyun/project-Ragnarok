r"""The three rules that limit what is built. They count different things, so they stay three.

Algorithm:
    **Begun in one year** (a flow; ``building`` and ``connection`` rows of ``RAGNAROK_SimBuildLimits``). What is over waits for a later year:

    $$ \sum_{i:\ begin_i = y} P_i + P \le \bar B_y\,(1 + \varepsilon) $$
    ASCII: sum of P[i] that begin in y + P <= B[y] * (1 + eps)

    **Standing in every later year** (a stock; ``total`` rows). See :mod:`backend.market.market.companies.build_limits.total_limits` for :math:`R`:

    $$ P \le R(Y) + \varepsilon\,\bar C, \qquad R(Y) = \min_{y \ge Y} \Big( \bar C - \sum_{i:\ on_i \le y < off_i} P_i \Big) $$
    ASCII: P <= R(Y) + eps * C;  R(Y) = min over y >= Y of (C - sum of P[i] with on[i] <= y < off[i])

    **Growth per investment period** (``max_growth``, ``max_relative_growth`` of ``carriers``). A solve holds what it may size to it (:mod:`.growth`):

    $$ N_{c,p} \le \bar G_c + \max(r_c, 0)\,N_{c,p-1}, \qquad N_{c,0} \le \bar G_c $$
    ASCII: N[c,p] <= G[c] + max(r[c], 0) * N[c,p-1];  N[c,0] <= G[c]

    :math:`P`: capacity that asks to be built (MW); :math:`P_i`: capacity of asset i (MW); :math:`begin_i`, :math:`on_i`, :math:`off_i`: the year it begins to be built, comes online and
    retires; :math:`\bar B_y`: limit on one year (MW); :math:`\bar C`: limit on the total (MW); :math:`Y`: the year the new capacity comes online; :math:`N_{c,p}`: new capacity
    of carrier c in its first period p (MW), without what stood before the first period of the run; :math:`\bar G_c`: ``max_growth`` (MW per period); :math:`r_c`: ``max_relative_growth`` (MW per MW of the period before);
    :math:`\varepsilon`: 1e-9, for the rounding of a sum.
"""
from __future__ import annotations

import math

NEAR = 1e-9


def begins_in_year(mw: float, begun: float, most: float) -> bool:
    """Whether ``mw`` may begin in a year in which ``begun`` MW have begun, with a limit of ``most``."""
    return begun + mw <= most * (1 + NEAR)


def stands_in_later_years(mw: float, left: float, most: float) -> bool:
    """Whether ``mw`` fit where ``left`` MW are left in the tightest later year of a total of ``most``."""
    return not mw > left + NEAR * most


def growth_in_period(max_growth: float | None, max_relative_growth: float | None, before: float = 0.0) -> float:
    """MW of a carrier that may be new in an investment period after ``before`` MW were new in the one before. Infinite without ``max_growth``: a solve then reads no ratio either."""
    if max_growth is None or math.isinf(max_growth):
        return math.inf
    return max_growth + max(max_relative_growth or 0.0, 0.0) * before
