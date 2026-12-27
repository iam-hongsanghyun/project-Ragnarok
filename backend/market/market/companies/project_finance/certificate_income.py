r"""What a project expects from the certificates of an obligation (RPS), by the same rules as the ledger issues them.

Algorithm:
    $$ r_y = \frac{\omega\,p^{c}}{E}\Big[(E\,\lambda - Q^{ppa}_y - Q^{cfd}_y)^+\,[\text{no policy pays them}] + Q^{ppa}_y\,[\text{ppa: seller}] + Q^{cfd}_y\,[\text{cfd: seller}]\Big] $$
    ASCII: r = weight*price/E*[max(E*let_out - Q_ppa - Q_cfd, 0)*(no policy pays them) + Q_ppa*(under_ppa is seller) + Q_cfd*(under_long_contract is seller)]

    :math:`E`: energy paid for, :math:`Q`: energy under contracts (MWh/MW/yr), :math:`\lambda`: share let out by the grid (-), :math:`\omega`: weight (certificates/MWh),
    :math:`p^c`: expected price (currency/certificate, :func:`backend.market.policy.support.obligations.expected_price`), :math:`r`: currency/MWh.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use
from backend.market.policy.support.policy_reach import Subject

from .inputs import PROJECTS, Case, Sale, actors_of

ExchangeError = use("exchange.ExchangeError")
rows_of = use("exchange.rows_of")
Grants = use("support.Grants")
expected_price = use("support.expected_price")
obligations = use("support.obligations")
used = use("support.used")


@dataclass(frozen=True)
class Income:
    """Certificate income per MWh of a project (currency/MWh)."""

    free: float = 0.0  # without a contract
    ppa: float = 0.0
    cfd: float = 0.0
    lacking: dict[str, str] = field(default_factory=dict)  # kind of contract -> why who has its certificates is not known
    notes: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.free or self.notes)

    @classmethod
    def of(cls, case: Case, subject: Subject | None = None) -> Income:
        """By the row that holds in the first year of the project. ``subject``: a plant that stands, in place of the project."""
        if not used(case.tables):
            return cls()
        grant = Grants(case.tables).of(subject or case.subject(), case.start)
        if grant is None or not grant.weight:
            return cls()
        if not obligations(case.tables, case.start):
            return cls(notes=(f"No obligation holds in {case.start}, so nobody buys certificates and none are counted.",))
        each = grant.weight * expected_price(case.tables, case.year)
        income, lacking = {}, {}
        for kind in ("ppa", "cfd"):
            try:
                income[kind] = each if grant.under(kind, case.name) == "seller" else 0.0
            except ExchangeError as why:  # said only when there is such a contract
                income[kind], lacking[kind] = 0.0, str(why)
        return cls(each, income["ppa"], income["cfd"], lacking, ("Certificates are counted at the expected price in every year, as if all of them were sold.",))

    def by_year(self, sale: Sale, energy: float, delivered: float, *, paid_by_policy: bool) -> tuple[float, ...]:
        """The income by operating year, per MWh that is paid for."""
        for kind, mwh in (("ppa", sale.ppa), ("cfd", sale.cfd)):
            if any(mwh) and kind in self.lacking:
                raise ExchangeError(self.lacking[kind])
        free = 0.0 if paid_by_policy else self.free
        return tuple((max(energy * delivered - p - c, 0.0) * free + p * self.ppa + c * self.cfd) / energy if energy else 0.0
                     for p, c in zip(sale.ppa, sale.cfd, strict=True))


def without_price(tables: Tables, year: int, projects: Collection[str]) -> list[str]:
    """Why the certificates of ``projects`` cannot be valued by who decides in ``year``, when no price was found before: each reason once."""
    out: list[str] = []
    for p in rows_of(tables, PROJECTS):
        for actor, kind in actors_of(tables, p) if str(p.row["project"]) in projects else ():
            try:
                Income.of(Case(tables, p, actor, kind, year))
            except ExchangeError as why:
                if str(why) not in out:
                    out.append(str(why))
    return out
