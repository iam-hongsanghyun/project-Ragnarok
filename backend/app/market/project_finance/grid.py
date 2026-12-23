r"""Who pays for the grid: the loans, grants and yearly cost of lines that stand, are planned or are widened.

Algorithm:
    An investment of :math:`K` is paid in equal parts at the end of its :math:`n` years of building. A share :math:`s_i` comes from source :math:`i`; with interest while it is
    built it is worth, on the first day of operation,

    $$ V_i = \frac{s_i K}{n} \sum_{j=0}^{n-1} (1+r_i)^j $$
    ASCII: V[i] = s[i]*K/n * sum_{j=0..n-1} (1+r[i])^j

    A loan is paid back in equal yearly amounts over its term :math:`T_i`. What has to come in each year of the life :math:`L` so that the loans are served and the owner's
    money earns its rate :math:`\rho`:

    $$ A = \frac{V_{own} + \sum_i V_i\,c(r_i, T_i)\,a(\rho, T_i)}{a(\rho, L)}, \qquad a(\rho, T) = \sum_{t=1}^{T} (1+\rho)^{-t}, \quad c(r, T) = 1 / a(r, T) $$
    ASCII: A = (V_own + sum_i V[i]*c(r[i],T[i])*a(rho,T[i])) / a(rho,L);  a(rho,T) = sum_{t=1..T} (1+rho)^-t;  c = 1/a

    :math:`K`: capex x MW, or the stated value of what stands (currency), :math:`s`: share (-), :math:`r, \rho`: rates (1/yr), :math:`n, T, L`: years, :math:`A`: currency/yr. Where nothing
    is the owner's own money :math:`\rho` is the mean rate of the loans by share. A grant costs the owner nothing. Costs are taken as stated, without inflation, as the ledger does.

The public part (blocks ``grid_grant`` and ``grid_loan`` of a policy set) comes first, by the year in which the line is begun; the owner's own sources share the rest. The cost
of a connection is the project's and is never here.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from ..exchange import OUTSIDE, ExchangeError, Row, Tables, is_blank
from ..exchange.lookups import types
from ..exchange.policy_instruments import acting, blocks, cell
from ..exchange.policy_reach import Reach, Subject, name_of
from .inputs import LINES, POLICIES, Cells, rows_of

SHEET, STANDING, LIMITS, PLAN = "RAGNAROK_SimGridFinance", "RAGNAROK_SimGridAssets", "RAGNAROK_SimDebtLimits", "RAGNAROK_SimLinePlan"
STATE = "state_grid"
_NEAR = 1e-9


def used(tables: Tables) -> bool:
    """Whether the project says who finances the grid. Without it nothing here is done."""
    return bool(tables.get(SHEET))


def annuity(rate: float, years: int) -> float:
    """Worth of 1 at the end of each year (years)."""
    return float(sum((1 + rate) ** -t for t in range(1, years + 1)))


@dataclass(frozen=True)
class Source:
    """Where a share of an investment comes from. ``kind``: ``loan``, ``own`` or ``grant``; ``years``: the term of a loan."""

    name: str
    kind: str
    share: float
    rate: float = 0.0
    years: int = 0
    provider: str = ""

    def worth(self, cost: float, building: int) -> float:
        """What it stands at on the first day of operation, with the interest while it was built (currency)."""
        if building == 0:
            return self.share * cost
        return self.share * cost / building * sum((1 + self.rate) ** j for j in range(building))


def recovery(cost: float, building: int, life: int, sources: Iterable[Source]) -> float:
    """What has to come in each year of the life for the money in it (currency/yr)."""
    paid = [s for s in sources if s.kind != "grant" and s.share > 0]
    if not paid:
        return 0.0
    own = [s for s in paid if s.kind == "own"] or paid
    rho = sum(s.share * s.rate for s in own) / sum(s.share for s in own)
    worth = sum(s.worth(cost, building) * (1.0 if s.kind == "own" else annuity(rho, s.years) / annuity(s.rate, s.years)) for s in paid)
    return worth / annuity(rho, life)


def own_sources(tables: Tables, line: str, year: int) -> list[Source]:
    """The sources of the owner for a line: its own rows, else those for ``all``; of several ``from_year`` the last that has come. Their shares add up to 1."""
    rows = rows_of(tables, SHEET)
    mine = [c for c in rows if c.text("line") == line] or [c for c in rows if c.text("line") == "all"]
    come = [c for c in mine if c.optional("from_year", -1) <= year]
    if not come:
        raise ExchangeError(f"{SHEET}: no row for {line} or all that holds in {year}, so who finances it is not known")
    last = max(c.optional("from_year", -1) for c in come)
    out = []
    for c in (c for c in come if c.optional("from_year", -1) == last):
        kind = c.text("kind", ("loan", "own"))
        loan = kind == "loan"
        out.append(Source(c.text("source"), kind, c.number_in("share", 0, 1), c.number_in("rate", 0, why="1/yr"), c.whole("years", 1, "the term of the loan") if loan else 0,
                          c.text("provider", why="who lends it: an actor, or outside") if loan else ""))
    if abs(sum(s.share for s in out) - 1) > 1e-6:
        raise ExchangeError(f"{SHEET}: the shares for {come[0].text('line')} add up to {sum(s.share for s in out):g}, not 1")
    return out


def _subject(tables: Tables, line: str, actor: str) -> Subject:
    """A line as what a row of a policy can be for. It is in a region with either end."""
    row = next((r for s in ("lines", "links") for r in tables.get(s) or [] if name_of(r.get("name")) == line), {})
    return Subject(line, "", actor, name_of(types(tables).get(actor)), name_of(row.get("carrier")), name_of(row.get("bus0")), name_of(row.get("bus1")))


def line_subjects(tables: Tables) -> list[Subject]:
    """The lines a policy can help to pay for: those of ``RAGNAROK_SimLines`` with their owners."""
    return [_subject(tables, name_of(r.get("line")), name_of(r.get("actor"))) for r in tables.get(LINES) or [] if name_of(r.get("line"))]


def public_sources(tables: Tables, policy: str, line: str, actor: str, year: int) -> list[Source]:
    """The public part of a line that is begun in ``year``, by the policy set; none without rows of it."""
    reach, subject, out = Reach(tables), _subject(tables, line, actor), []
    of_grant = {"grid_grant_share": acting(tables, policy, "grid_grant_share"), "grid_grant_payer": acting(tables, policy, "grid_grant_payer")}
    of_loan = {"grid_loan_share": acting(tables, policy, "grid_loan_share"), "grid_loan_rate": acting(tables, policy, "grid_loan_rate"),
               "grid_loan_tenor": acting(tables, policy, "grid_loan_tenor"), "grid_loan_lender": acting(tables, policy, "grid_loan_lender")}
    for block, kind, parts in (("grid_grant", "grant", of_grant), ("grid_loan", "loan", of_loan)):
        held = {n: f for n, rows in parts.items() if rows and (f := reach.winner(rows, subject, year))}
        if not held:
            continue
        first = next(iter(held.values()))
        if lost := [n for n in blocks()[block] if n not in held]:
            raise ExchangeError(f"{POLICIES}, row {first.number} ({first.row['instrument']}): no row of {', '.join(lost)} goes with it for {line} in {year}")
        said = {}
        for n, f in held.items():
            try:
                said[n.removeprefix(f"{block}_")] = cell(n, f.row.get("value"), str(f.row.get("unit")))
            except ValueError as exc:
                raise ExchangeError(f"{POLICIES}, row {f.number}: {exc}") from exc
        who = name_of(said["payer" if kind == "grant" else "lender"])
        if who not in (*types(tables), OUTSIDE):
            raise ExchangeError(f"{POLICIES}: {who} finances {line} ({block}) and is not in RAGNAROK_SimActors, nor outside")
        out.append(Source(f"public {kind}", kind, float(said["share"]), float(said.get("rate", 0)), int(said.get("tenor", 0)), who))
    if sum(s.share for s in out) > 1 + 1e-9:
        raise ExchangeError(f"{POLICIES}: the public shares for {line} in {year} add up to {sum(s.share for s in out):g}, more than 1")
    return out


def sources_of(tables: Tables, policy: str, line: str, actor: str, year: int) -> list[Source]:
    """Every source of a line that is begun in ``year``: the public ones, and the owner's own for the rest."""
    public = public_sources(tables, policy, line, actor, year)
    rest = 1 - sum(s.share for s in public)
    return public + ([replace(s, share=s.share * rest) for s in own_sources(tables, line, year)] if rest > _NEAR else [])


def loan_rows(name: str, source: Source, cost: float, begun: int, online: int) -> list[Row]:
    """Every payment of a loan. While the line is built the interest is lent too, as for a project."""
    rows, balance, building = [], 0.0, online - begun
    for j in range(building):
        interest = balance * source.rate
        drawn = source.share * cost / building + interest
        balance += drawn
        rows.append({"loan": name, "year": begun + j, "drawn": drawn, "interest": interest, "repaid": 0.0, "balance": balance})
    if not building:
        balance = source.share * cost
    pay = balance / annuity(source.rate, source.years)
    for t in range(source.years):
        interest = balance * source.rate
        balance = balance - (pay - interest) if t < source.years - 1 else 0.0
        rows.append({"loan": name, "year": online + t, "drawn": 0.0, "interest": interest, "repaid": pay - interest, "balance": balance})
    return rows


class Grid:
    """The investments of the grid with their loans: ``state_grid`` and the rows it adds to the loans."""

    def __init__(self, tables: Tables, policy: str, loans: list[Row], payments: list[Row]) -> None:
        self._tables, self._policy, self._loans, self._payments = tables, policy, loans, payments
        self.rows = [dict(r) for r in tables.get(STATE) or []]
        self._own_cash = {str(r["actor"]): float(r["value"]) for r in tables.get("state_accounts") or [] if r["account"] == "cash" and not is_blank(r.get("value"))}
        self._debts = {str(r["actor"]): float(r["value"]) for r in tables.get("state_accounts") or [] if r["account"] == "debt" and not is_blank(r.get("value"))}

    def _has(self, investment: str) -> bool:
        return any(r["investment"] == investment and r["status"] != "held" for r in self.rows)

    def _add(self, investment: str, line: str, actor: str, mw: float | None, cost: float, begun: int, online: int, life: int, fixed: float, sources: list[Source], status: str) -> None:
        for s in sources:
            if s.kind == "loan" and s.years > life:
                raise ExchangeError(f"{line}: the loan {s.name} runs for {s.years} years, longer than the life of {life}")
        grants = [s for s in sources if s.kind == "grant" and s.share > 0]
        self.rows.append({
            "investment": investment, "line": line, "actor": actor, "status": status, "mw": mw, "begun": begun, "online": online, "life_years": life, "cost": cost,
            "grant": sum(s.share for s in grants) * cost, "granter": grants[0].provider if grants else None,
            "recovery": recovery(cost, online - begun, life, sources), "fixed_cost": fixed, "note": None})
        for s in sources:
            if s.kind == "loan" and s.share > 0 and cost > 0:
                name = f"{investment} {s.name}"
                rows = loan_rows(name, s, cost, begun, online)
                self._payments.extend(rows)
                self._loans.append({"loan": name, "borrower": actor, "lender": s.provider, "asset": investment, "balance": 0.0, "rate": s.rate, "end_year": online + s.years - 1})

    def stand(self, year: int) -> None:
        """What stands already (``RAGNAROK_SimGridAssets``), once: its value is recovered over the years it has left."""
        for c in rows_of(self._tables, STANDING):
            name, since = c.text("asset"), c.whole("value_year")
            if self._has(name):
                continue
            if since > year:
                raise c.stop(f"value_year is {since}, after {year}; state the value at the beginning of the run")
            actor, sheet_row = c.text("actor"), next((r for s in ("lines", "links") for r in self._tables.get(s) or [] if name_of(r.get("name")) == name), None)
            if c.has("fixed_cost"):
                fixed = c.number_in("fixed_cost", 0)
            elif sheet_row is None:
                raise c.stop(f"fixed_cost is blank (currency/yr), and {name} is in neither lines nor links, where fom_cost would say it")
            else:
                size = sheet_row.get("s_nom" if name in {name_of(r.get("name")) for r in self._tables.get("lines") or []} else "p_nom")
                fixed = 0.0 if is_blank(sheet_row.get("fom_cost")) else float(sheet_row["fom_cost"]) * float(size or 0)
            self._add(name, name, actor, None, c.number_in("value", 0), since, since, c.whole("life_years", 1), fixed, own_sources(self._tables, name, since), "standing")

    def committed(self, actor: str, year: int) -> float:
        """Debt of an actor on the first day of ``year`` with all that is still to be drawn on loans it has (currency)."""
        out = self._debts.get(actor, 0.0)
        for x in self._loans:
            if str(x["borrower"]) != actor:
                continue
            mine = [r for r in self._payments if r["loan"] == x["loan"]]
            before = [r for r in mine if int(r["year"]) < year]
            out += float(max(before, key=lambda r: int(r["year"]))["balance"]) if before else 0.0 if mine else float(x.get("balance") or 0)
            out += sum(float(r["drawn"]) for r in mine if int(r["year"]) >= year)
            if not before and mine and not any(float(r["drawn"]) for r in mine):  # what stood when the run began
                out += float(mine[0]["balance"]) + float(mine[0]["repaid"])
        return out

    def _limit(self, actor: str, year: int) -> float | None:
        come = [(c.optional("from_year", -1), c.number_in("debt_limit", 0)) for c in rows_of(self._tables, LIMITS) if c.text("actor") == actor and c.optional("from_year", -1) <= year]
        return max(come)[1] if come else None

    def begin(self, spec: Cells, investment: str, mw: float, year: int) -> bool:
        """Finance MW of a line that would be begun now. ``False``: its debt does not fit under the limit of its owner, so it is not begun."""
        if self._has(investment):
            return True
        line, actor, lead = spec.text("line"), spec.text("actor"), spec.whole("lead_years", 1)
        cost, sources = spec.number_in("capex", 0) * mw, sources_of(self._tables, self._policy, line, actor, year)
        limit = self._limit(actor, year)
        own = sum(s.share for s in sources if s.kind == "own") * cost
        self.rows = [r for r in self.rows if not (r["investment"] == investment and r["status"] == "held")]
        if limit is not None:
            lent = sum(float(r["drawn"]) for s in sources if s.kind == "loan" for r in loan_rows("", s, cost, year, year + lead))
            short = max(own - self._own_cash[actor], 0.0) if actor in self._own_cash else 0.0
            debt = self.committed(actor, year) + lent + short
            if debt > limit * (1 + _NEAR):
                self.rows.append({
                    "investment": investment, "line": line, "actor": actor, "status": "held", "mw": mw, "begun": year, "online": None, "life_years": None, "cost": cost, "grant": None,
                    "granter": None, "recovery": None, "fixed_cost": None,
                    "note": f"{mw:g} MW of {line} are not begun in {year}: {actor} would owe {debt:g}, more than its debt limit of {limit:g}"})
                return False
        if actor in self._own_cash:
            self._own_cash[actor] = max(self._own_cash[actor] - own, 0.0)
        self._add(investment, line, actor, mw, cost, year, year + lead, spec.whole("life_years", 1), spec.number_in("fixed_cost", 0) * mw, sources, "added")
        return True


def due_of_plan(tables: Tables, line: str, by: int) -> float:
    """MW of the stated plan of a line that are to run by a year."""
    return sum(c.number_in("mw", 0) for c in rows_of(tables, PLAN) if str(c.row["line"]) == line and c.whole("year") <= by)


def lacking(tables: Tables, policy: str, years: Iterable[int]) -> list[str]:
    """What the finance of the grid misses, for every line that stands or could be begun."""
    out: list[str] = []

    def ask(work: object) -> None:
        try:
            work()  # type: ignore[operator]
        except ExchangeError as exc:
            if str(exc) not in out:
                out.append(str(exc))

    if not used(tables):
        if names := [s for s in (STANDING, LIMITS) if tables.get(s)]:
            out.append(f"{', '.join(names)}: read only with {SHEET}, which has no rows")
        return out
    years = list(years)
    ask(lambda: Grid(tables, policy, [], []).stand(years[0]))
    for c in rows_of(tables, LINES):
        for y in years:
            ask(lambda c=c, y=y: Grid({**tables, LIMITS: []}, policy, [], []).begin(c, "check", 1.0, y))
    for c in rows_of(tables, PLAN):
        if str(c.row["line"]) not in {str(x.row["line"]) for x in rows_of(tables, LINES)}:
            out.append(f"{PLAN}, row {c.number}: {c.row['line']} is not in {LINES}")
    return out
