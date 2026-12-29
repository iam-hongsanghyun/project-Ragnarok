r"""What a new project and a wider line cost in a year. All in money of the projects' own costs (``money_year``, or real).

Algorithm:
    $$ A_{p,v} = \frac{(p^*_{p,v} - v_p\,x_0)\,E_p}{x_0}, \qquad K_{p,v} = A_{p,v} - F_p, \qquad A_\ell = \frac{I_\ell\,r_\ell}{1 - (1+r_\ell)^{-N_\ell}} + F_\ell $$
    ASCII: A[p,v] = (needed price - variable cost*x0) * E / x0;  K = A - F;  A[line] = I * r / (1 - (1+r)^-N) + F

    p*: needed price of a decision in year v from the finance part (currency/MWh of the start-up day), v_p: variable cost (currency/MWh), E: MWh that one MW can give a year,
    x0: money of the start-up day per money of money_year (-), A: yearly cost, K: the part that is there whether the plant runs on or not, F: fixed cost
    (all currency/MW/yr), I: investment (currency/MW), r: rate (1/yr), N: years.

A capacity contract is a payment between actors, so its income is not taken off the cost. With ``project_cost`` = ``no_policy`` nor is anything a policy pays.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from backend.app.exchange import Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use

from .assets import PLANTS

capital_recovery_factor = use("discounting.capital_recovery_factor")
rows_of = use("exchange.rows_of")
rule = use("retirement_app.rule")
cost_column = use("retirement_app.cost_column")
NoAnswer = use("project_finance.NoAnswer")
yearly_cost = use("project_finance.cashflow_yearly_cost")
finances_grid = use("project_finance.used")
yearly_cost_of_line = use("project_finance.grid_yearly_cost")
HOURS = use("project_finance.HOURS")
LINES = use("project_finance.LINES")
PROJECTS = use("project_finance.PROJECTS")
Case = use("project_finance.Case")
actors_of = use("project_finance.actors_of")
finance_row = use("project_finance.finance_row")
policy_rows = use("project_finance.policy_rows")
setup = use("project_finance.setup")
History = use("project_finance.History")
solve_needed = use("project_finance.solve_needed")
LoanTermsError = use("project_finance.LoanTermsError")

_log = logging.getLogger("pypsa.solver")


@dataclass(frozen=True)
class Cost:
    """Yearly cost of one MW decided in one year, for its cheapest builder."""

    actor: str
    capital: float  # currency/MW/yr for ``life`` years
    fixed: float  # currency/MW/yr as long as it stands
    life: int

    def in_year(self, age: int) -> float:
        """Cost in the ``age``-th year of operation, counted from 0."""
        return self.fixed + (self.capital if age < self.life else 0.0)


def project_cost(tables: Tables, project: Cells, year: int, policy: str, mw: float | None = None, said: list[str] | None = None) -> Cost | None:
    """The cost for a decision of ``year``; ``None`` when the project can give no energy, with the reason in ``said``."""
    energy = HOURS * History(tables).yearly_availability(project)
    best: Cost | None = None
    for actor, kind in actors_of(tables, project):
        case = Case(tables, project, actor, kind, year, policy, mw=mw)
        found = setup(case, policy_rows(case), energy)
        try:
            terms, price, _ = solve_needed(replace(found, terms=replace(found.terms, capacity_income=())))
            whole = yearly_cost(terms, price) / float(terms.index(0))
        except NoAnswer as why:
            _log.warning("market baseline: %s cannot be built: %s", project.row["project"], why)
            if said is not None:
                said.append(f"{project.row['project']} is left out from {year} on, because no yearly cost of it is known: {why}")
            return None
        except LoanTermsError as why:
            raise finance_row(case).stop(f"{case.name}: {why}") from why
        if best is None or whole < best.capital + best.fixed - 1e-9 * abs(whole):
            best = Cost(actor, whole - terms.fixed_cost, terms.fixed_cost, terms.life)
    return best


def project_costs(tables: Tables, years: list[int], policy: str, size: dict[str, float], said: list[str] | None = None) -> dict[tuple[str, int], Cost]:
    """``(project, year of decision) -> cost`` for the projects with MW left. Years with the same terms are worked out once."""
    out: dict[tuple[str, int], Cost] = {}
    for p in rows_of(tables, PROJECTS):
        name = str(p.row["project"])
        if size.get(name, 0) <= 0:
            continue
        for year in years:
            found = project_cost(tables, p, year, policy, size[name], said)
            if found is None:
                break
            out[name, year] = found
    return out


def line_cost(spec: Cells, tables: Tables, policy: str, year: int) -> float:
    """Currency/MW/yr of a wider line that is begun in ``year``: as it is financed where the project says who pays for the grid, as in the ledger, and at ``rate`` where not."""
    if finances_grid(tables):
        return yearly_cost_of_line(tables, policy, spec, year)
    factor = capital_recovery_factor(spec.number_in("rate", 0), spec.whole("life_years", 1))
    return spec.number_in("capex", 0) * factor + spec.number_in("fixed_cost", 0)


def lines(tables: Tables) -> dict[str, Cells]:
    return {str(c.row["line"]): c for c in rows_of(tables, LINES)}


def avoidable(tables: Tables, component: str, name: str, needed: bool = True) -> float | None:
    """Currency/MW/yr that ends when a plant closes, as every part of the program reads it (:mod:`backend.app.retirement.fixed_cost`).

    ``None``: ``can_retire`` is off or the plant is not in the sheets. A blank cost stops when it is ``needed``, and is ``None`` otherwise.
    """
    for c in rows_of(tables, component) if component in PLANTS else []:
        if str(c.row.get("name")) == name:
            if rule.allowed(c.row) is False:
                return None
            if (column := cost_column(c.row)) is not None:
                return c.number_in(column, 0)
            if needed:
                raise c.stop(f"fom_cost is blank ({name} may retire; write 0 if closing it saves nothing, or can_retire = false)")
            return None
    return None


def fixed_cost(tables: Tables, component: str, name: str) -> float | None:
    """The same cost of a plant that stands, whether it may retire or not; ``None`` when it is blank."""
    row = next((c for c in rows_of(tables, component) if str(c.row.get("name")) == name), None)
    return None if row is None or (column := cost_column(row.row)) is None else row.number_in(column, 0)
