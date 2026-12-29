r"""What plants pay for carbon, day by day, and what the end of a year changes (:mod:`backend.app.exchange.carbon` says what a tonne costs whom).

Algorithm:
    With the emissions :math:`E`, the output :math:`Q` and the free allowances :math:`N(Q, E)` of the year so far, a day pays for the change of what is short:

    $$ B_d = \begin{cases} E_d - N_d & \text{no benchmark or yearly amount} \\ E_d - N_d & E_d \ge N_d \\ \min(E_d, 0) & \text{else} \end{cases}, \qquad \Delta C_d = (a + u)\,(B_d - B_{d-1}) $$
    ASCII: B[d] = E[d] - N[d] (or min(E[d], 0) when allotted free allowances exceed E[d]);  payment of the day = (a + u)*(B[d] - B[d-1]);  a goes to carbon_receiver, u to carbon_floor_receiver

    At the end of the year the yearly amount :math:`A` counts, for the simulated part of the year, and unused allotted allowances are sold where someone buys them:

    $$ A' = A\,\frac{H}{8760\text{ or }8784}, \qquad R = (a + u)\,(B_{last} - B), \qquad Y = \sigma\,a_s\,(N + A' - \max(E, 0))^+ $$
    ASCII: A' = A*H/hours of the year;  paid back = (a + u)*(B_last - B);  sale = sigma*as*max(N+A'-max(E,0), 0) (when allotted)

    :math:`E, N, A, B` in t, :math:`a, u` in currency/t, :math:`H`: simulated hours of the plant with the days a day stands for (h), :math:`\sigma`: 1 with a buyer, else 0, :math:`a_s`: what the buyer pays (currency/t), :math:`a` unless ``carbon_surplus_price`` states it.
"""

from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.policy.carbon.carbon import Terms
from backend.market.policy.support.policy_reach import Subject

from .book import Book
from .contracts import Covered

is_blank = use("exchange.is_blank")
Carbon = use("carbon.Carbon")
fuel_terms = use("carbon.fuel_terms")
subject_of = use("carbon.subject_of")
hours_in_year = use("exchange.hours_in_year")
name_of = use("exchange.name_of")
number = use("exchange.number")
step_year = use("exchange.step_year")

#: Reasons of the ledger. A plant pays ``carbon`` for allowances and ``carbon_floor``, the charge on top up to the floor. What it paid and had free after all comes back
#: under the same reason from the same receiver, with a quantity below 0, so what a receiver got less what it paid under a reason is its income. ``carbon_surplus``: allowances the plant sold.
BOUGHT, TOP_UP, SOLD = REASONS = ("carbon", "carbon_floor", "carbon_surplus")
_SUMS = ("emissions_t", "free_t", "bought_t", "hours")


class Allowances:
    """The carbon payments of a step. Where a policy has only a carbon price it does nothing and returns no state: carbon is then in the fuel cost."""

    def __init__(self, tables: Tables, step: Row, covered: Covered | None = None) -> None:
        self.year, self._tables = step_year(step), tables
        self._carbon = Carbon(tables, step.get("policy"))
        self._covered = covered or (Covered(tables, step) if self._carbon else None)
        self._states = {str(r["asset"]): r for r in tables.get("state_assets") or []}
        self._rows = {str(r["asset"]): dict(r) for r in tables.get("state_carbon") or [] if int(r["year"]) == self.year}
        self._book = Book(str(step["start"])[:10] if step.get("stage") == "ST" else f"{self.year:04d}")
        self._terms: dict[str, Terms | None] = {}

    def __bool__(self) -> bool:
        return bool(self._carbon)

    def of(self, plant: str) -> Terms | None:
        """What holds for a plant this year; ``None``: its carbon is in its fuel cost, or it has none."""
        if not self._carbon or self._covered is None:
            return None
        if plant not in self._terms:
            sheet = str(self._states[plant]["component"])
            found = None
            if sheet == "generators":
                subject, year = self._covered.target(plant, "carbon_price")
                found = self._carbon.terms(subject, year) if self._carbon.on(subject) else None
            elif sheet == "links":
                found = fuel_terms(self._carbon, self._fuel(plant), self.year, plant)
            self._terms[plant] = found
        return self._terms[plant]

    def _fuel(self, link: str) -> list[Subject]:
        """The supplies of the fuel a link burns, as rows of a policy can name them."""
        bus = next((name_of(r.get("bus0")) for r in self._tables.get("links") or [] if name_of(r.get("name")) == link), "")
        return [subject_of(self._tables, name_of(r.get("name")), r.get("carrier"), r.get("bus"), self._states.get(name_of(r.get("name"))))
                for r in self._tables.get("generators") or [] if bus and name_of(r.get("bus")) == bus]

    @staticmethod
    def _shortfall(terms: Terms, emissions: float, free: float) -> float:
        """Signed net allowances owed: goes below 0 with its sign for negative emissions; unused allotted allowances do not turn into refunds."""
        if not terms.allotted:
            return emissions - free
        return emissions - free if emissions >= free else min(emissions, 0.0)

    def add(self, plant: str, actor: str, output: float, emissions: float, hours: float) -> None:
        """Put the output (MWh) and emissions (t) of a day into the year of a plant and pay for what is short. ``hours``: that the day stands for."""
        terms = self.of(plant)
        if terms is None:
            return
        row = self._rows.setdefault(plant, {"asset": plant, "actor": actor, "year": self.year} | dict.fromkeys(_SUMS, 0.0))
        free = terms.free_per_mwh * output if terms.allotted else (1 - terms.share) * emissions
        row |= {"actor": actor, "emissions_t": row["emissions_t"] + emissions, "free_t": row["free_t"] + free, "hours": row["hours"] + hours}
        self._settle(row, terms, self._shortfall(terms, row["emissions_t"], row["free_t"]))

    def _settle(self, row: Row, terms: Terms, short: float) -> None:
        change, row["bought_t"] = short - row["bought_t"], short
        for receiver, price, reason in ((terms.receiver, terms.price, BOUGHT), (terms.floor_receiver, terms.top_up, TOP_UP)):
            self._book.pay(row["actor"], receiver, reason, row["asset"], change * price, change, "t")  # a change below 0 is paid the other way

    def close(self) -> None:
        """The end of the year: yearly amounts count, what was bought for them is paid back, and what is left is sold or lapses."""
        for name, row in self._rows.items():
            terms = self.of(name)
            if terms is None:
                continue
            held = self._states.get(name, {})
            mw = 0.0 if is_blank(held.get("mw")) else number("state_assets", 0, held, "mw")
            free = row["free_t"] + terms.yearly(mw) * row["hours"] / hours_in_year(self.year)
            self._settle(row, terms, self._shortfall(terms, row["emissions_t"], free))
            if terms.allotted and terms.buyer is not None and (left := free - max(row["emissions_t"], 0.0)) > 0:
                self._book.pay(terms.buyer, row["actor"], SOLD, name, left * terms.left_price, left, "t")
        self._rows = {}

    @property
    def ledger(self) -> list[Row]:
        return self._book.rows()

    def state(self) -> Tables:
        """The year so far, for the next step; nothing where no policy needs it."""
        return {"state_carbon": list(self._rows.values())} if self._carbon or self._tables.get("state_carbon") else {}


def carbon_income(ledger: list[Row]) -> dict[tuple[str, int], dict[str, float]]:
    """What carbon brought by receiver and year, from the rows of the ledger: ``(receiver, year) -> {"received", "returned", "bought", "net"}`` (currency).

    ``received``: allowances and the charge on top; ``returned``: paid back to plants; ``bought``: surplus it took over; net = received - returned - bought.
    """
    out: dict[tuple[str, int], dict[str, float]] = {}
    for r in ledger:
        if r["reason"] not in REASONS:
            continue
        what = "bought" if r["reason"] == SOLD else "returned" if r["quantity"] < 0 else "received"
        row = out.setdefault((r["receiver" if what == "received" else "payer"], int(str(r["time"])[:4])), {"received": 0.0, "returned": 0.0, "bought": 0.0, "net": 0.0})
        row[what] += r["amount"]
        row["net"] += r["amount"] if what == "received" else -r["amount"]
    return out
