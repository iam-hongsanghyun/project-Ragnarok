r"""Cutting what a bus gets into plants.

Algorithm:
    The parts of one bus and carrier (and class, where asked) stand in a row: highest mean availability first, then the shorter distance, then the earlier row of the
    file. The row is cut every :math:`S` MW, so plant :math:`k` holds of part :math:`j`

    $$ m_{k,j} = \left| [c_{j-1}, c_j] \cap [(k-1) S, k S] \right|, \qquad c_j = \sum_{j' \le j} P_{j'}, \qquad
       x_k = \frac{\sum_j m_{k,j}\, x_j}{\sum_j m_{k,j}} $$
    ASCII: m[k,j] = length of [c[j-1], c[j]] within [(k-1) S, k S];  c[j] = P[1] + ... + P[j];  x[k] = sum of m[k,j] x[j] / sum of m[k,j]

    :math:`P_j`: capacity of a part (MW); :math:`S`: greatest size of a plant (MW), none = one plant for all; :math:`x`: availability in each snapshot (0-1), distance (km),
    cost (currency/MW). The last plant is what remains: 950 MW with :math:`S` = 100 MW are nine plants of 100 MW and one of 50 MW.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

#: Share of the size below which a remainder is rounding, not a plant.
_NOTHING = 1e-9


@dataclass(frozen=True)
class Slice:
    """A part as the cut sees it."""

    key: int
    bus: str
    carrier: str
    klass: str
    mw: float
    availability: float
    km: float
    cost: float | None
    row: int


@dataclass
class Piece:
    """One plant: its capacity and the MW it holds of each part."""

    bus: str
    carrier: str
    klass: str
    number: int
    mw: float = 0.0
    holds: list[tuple[Slice, float]] = field(default_factory=list)

    def mean(self, of: str) -> float | None:
        """Mean of a field over the parts, by MW; ``None`` where a part has none."""
        values = [(getattr(s, of), mw) for s, mw in self.holds]
        if any(x is None for x, _ in values):
            return None
        return sum(x * mw for x, mw in values) / self.mw

    def facts(self) -> dict[str, Any]:
        return {"bus": self.bus, "carrier": self.carrier, "class": self.klass, "number": self.number, "mw": self.mw, "availability": self.mean("availability"),
                "distanceKm": self.mean("km"), "cost": self.mean("cost"), "places": len({s.key for s, _ in self.holds})}


def cut(slices: Sequence[Slice], size: dict[str, float], by_class: bool = False) -> list[Piece]:
    """The plants, see the module text; ``size`` is the greatest MW by carrier, and a carrier without one gets one plant."""
    groups: dict[tuple[str, str, str], list[Slice]] = defaultdict(list)
    for s in slices:
        if s.mw > 0:
            groups[s.bus, s.carrier, s.klass if by_class else ""].append(s)
    out: list[Piece] = []
    for (bus, carrier, klass), row in groups.items():
        row.sort(key=lambda s: (-s.availability, s.km, s.row, s.key))
        most = size.get(carrier) or float("inf")
        nothing = _NOTHING * min(most, sum(s.mw for s in row))
        number, piece = 1, Piece(bus, carrier, klass, 1)
        for s in row:
            rest = s.mw
            while rest > nothing:
                if most - piece.mw <= nothing:
                    out.append(piece)
                    number += 1
                    piece = Piece(bus, carrier, klass, number)
                take = min(rest, most - piece.mw)
                piece.holds.append((s, take))
                piece.mw += take
                rest -= take
        if piece.holds:
            out.append(piece)
    return out
