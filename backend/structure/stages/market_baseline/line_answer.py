r"""The lines of a year in which the actors decide: once every company has decided, the owners of the lines answer (``line_rule`` of ``RAGNAROK_SimMarket``).

``plan`` begins the MW of the stated plan (``RAGNAROK_SimLinePlan``) in time for their year. ``optimise`` solves the problem of :mod:`.solve` with the lines as the only
decisions: plants, what is being built and what companies decided this year are given, and so is demand.

Algorithm:
    $$ \min_{e \ge 0}\ \sum_\ell A_\ell\, e_\ell + \sum_t w_t \Big(\sum_g c_{g,t}\, q_{g,t} + V u_t\Big) \quad \text{s.t. dispatch},\quad e_\ell \ge \Pi_\ell,\quad e_\ell \le \bar E_\ell $$
    ASCII: min sum A*e + sum_t w[t]*(sum c*q + V*u)  s.t. dispatch of the year in which e comes online, e >= plan, e <= most MW left

    and for each owner :math:`a` with a debt limit, where the first answer does not fit,

    $$ \sum_{\ell \in a} \lambda_\ell K_\ell\, e_\ell \le \bar D_a - D_a, \qquad \sum_{\ell \in a} (\lambda_\ell + \omega_\ell) K_\ell\, e_\ell \le \bar D_a - D_a + M_a $$
    ASCII: sum lent*K*e <= limit - owed;  sum (lent + own)*K*e <= limit - owed + cash left

    :math:`e`: MW begun this year, :math:`A`: yearly cost of a line (currency/MW/yr), :math:`\Pi`: MW of the stated plan not yet begun, :math:`\bar E`: MW left of ``max_mw``, :math:`w, c, q, V, u`: as in
    :mod:`.solve`, :math:`K`: capex (currency/MW), :math:`\lambda`: debt per currency invested with the interest of building, :math:`\omega`: share the owner pays itself, :math:`\bar D`: debt limit,
    :math:`D`: what it owes with all that is under way, :math:`M`: cash left over for more (currency, :mod:`backend.market.companies.project_finance.debt`).

With the limit in the problem the solver itself keeps the MW that save most for the money, and only then does the plan of that owner get what is left, by its stated year. Lines with
different lead times are solved one after the other, the shortest first, as in the yearly baseline: a line that comes sooner has the first claim on the money.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from backend.app.exchange import ExchangeError, Row, Tables, is_blank
from backend.app.exchange.lookups import market_value
from backend.app.exchange.market_names import choices
from backend.market.companies.project_finance import grid as finance
from backend.app.market.project_finance.assets import is_expansion, line_of
from backend.market.companies.project_finance.debt import debt_limit, total
from backend.market.companies.project_finance.inputs import LINES, Cells, rows_of
from .costs import lines
from .inputs import PERIODS, PLAN, SETTINGS, settings_of
from .solve import Choice, Task, solve

RULE = "line_rule"
PLANNED, OPTIMISED, NONE = "plan", "optimise", "none"
_SMALL = 1e-6  # MW


def rule(tables: Tables, date: str) -> tuple[str, bool]:
    """How lines are decided on a day, and whether the user chose it. Not chosen: the plan where one is stated, otherwise no line."""
    said = market_value(tables, "line_rule", {"start": date}, choices("line_rule"), needed=False)
    if said is not None:
        return str(said), True
    return (PLANNED if tables.get(PLAN) else NONE), False


@dataclass
class _Line:
    """A line that may be begun this year."""

    spec: Cells
    actor: str
    lead: int
    added: float  # MW on top of its sheet, with what is being built
    due: list[tuple[int, float]] = field(default_factory=list)  # (stated year, MW) of the plan that nobody has begun and that must begin now

    @property
    def missing(self) -> float:
        return sum(mw for _, mw in self.due)


def _open_lines(tables: Tables, year: int, decided: set[str]) -> dict[str, _Line]:
    """Every line nobody decided on this year, with what its plan still asks for."""
    out: dict[str, _Line] = {}
    assets = tables.get("state_assets") or []
    plan: dict[str, list[Cells]] = {}
    for c in rows_of(tables, PLAN):
        plan.setdefault(c.text("line"), []).append(c)
    for name, spec in lines(tables).items():
        sheet, stated = line_of(tables, name, f"{LINES}, row {spec.number}")
        now = next((float(a["mw"]) for a in assets if str(a["asset"]) == name and a["component"] == sheet), stated)
        added = now - stated + sum(float(a["mw"]) for a in assets if is_expansion(a) and str(a["project"]) == name)
        x = _Line(spec, spec.text("actor"), spec.whole("lead_years", 1), added)
        covered = added
        for c in sorted((c for c in plan.pop(name, []) if c.whole("year") <= year + x.lead), key=lambda c: c.whole("year")):
            mw = c.number_in("mw", 0)
            left, covered = max(mw - max(covered, 0.0), 0.0), covered - mw
            if left > _SMALL:
                x.due.append((c.whole("year"), left))
        if added + x.missing > spec.number_in("max_mw", 0) * (1 + 1e-9):
            raise spec.stop(f"the stated plan of {name} asks for {added + x.missing:g} MW by {year + x.lead}, more than max_mw {spec.row['max_mw']}")
        if name not in decided:
            out[name] = x
    if plan:
        c = next(iter(plan.values()))[0]
        raise c.stop(f"{c.row['line']} is not in {LINES}")
    return out


@dataclass
class _Money:
    """What the debt limit of one owner leaves for the lines it begins this year."""

    actor: str
    base: float
    left: float | None
    limit: float
    cost: dict[str, tuple[float, float]]  # line -> currency of debt and of own money per MW

    def caps(self) -> list[tuple[dict[str, float], float]]:
        out = [({n: lent for n, (lent, _) in self.cost.items()}, max(self.limit - self.base, 0.0))]
        if self.left is not None:
            out.append(({n: lent + own for n, (lent, own) in self.cost.items()}, max(self.limit - self.base + self.left, 0.0)))
        return out

    def debt(self, mw: dict[str, float]) -> float:
        lent, own = (sum(mw.get(n, 0.0) * c[k] for n, c in self.cost.items()) for k in (0, 1))
        return total(self.base + lent, None if self.left is None else self.left - own)

    def fits(self, mw: dict[str, float]) -> bool:
        return not any(mw.get(n, 0) > 0 for n in self.cost) or self.debt(mw) <= self.limit * (1 + 1e-9)


def _money(tables: Tables, policy: str, open_: dict[str, _Line], year: int) -> list[_Money]:
    """The owners with a debt limit. Without the finance of the grid what a line borrows is not known, and nothing is held back."""
    if not finance.used(tables):
        return []
    state = finance.Grid(tables, policy, tables.get("state_loans") or [], tables.get("state_loan_payments") or [], tables.get("state_assets") or [])
    out = []
    for actor in dict.fromkeys(x.actor for x in open_.values()):
        limit = debt_limit(tables, actor, year)
        if limit is None:
            continue
        cost = {}
        for name, x in open_.items():
            if x.actor == actor:
                capex = x.spec.number_in("capex", 0)
                lent, own = finance.asks(finance.sources_of(tables, policy, name, actor, year), x.lead)
                cost[name] = (lent * capex, own * capex)
        out.append(_Money(actor, *state.owes(actor, year), limit, cost))
    return out


def _least_cost(tables: Tables, open_: dict[str, _Line], year: int, policy: str, caps: list[tuple[dict[str, float], float]], free: frozenset[str]) -> dict[str, float]:
    """MW of each line to begin this year. ``free``: lines whose plan is no longer the least, because their owner cannot pay for all of it."""
    settings = settings_of(tables)
    last = settings.whole("last_year", 1) if settings.has("last_year") else None
    fixed: Choice = {("expand_line", name, year): 0.0 for name in lines(tables) if name not in open_}
    for lead in sorted({x.lead for x in open_.values()}):
        if last is not None and year + lead > last:
            break
        found = solve(Task(tables, year, [year + lead], policy, fixed=dict(fixed), only_lines=True, free=free, caps=caps)).choice
        fixed |= {("expand_line", n, year): found.get(("expand_line", n, year), 0.0) for n, x in open_.items() if x.lead == lead}
    return {n: mw for (_, n, _), mw in fixed.items() if mw > _SMALL}


def _optimise(tables: Tables, open_: dict[str, _Line], year: int, policy: str) -> tuple[dict[str, float], list[str]]:
    """The answer of least cost, cut to what each owner can finance."""
    wanted = _least_cost(tables, open_, year, policy, [], frozenset())
    money = _money(tables, policy, open_, year)
    short = [m for m in money if not m.fits(wanted)]
    if not short:
        return wanted, []
    poor = frozenset(n for m in short for n in m.cost)
    given = _least_cost(tables, open_, year, policy, [c for m in money for c in m.caps()], poor)
    for m in money:
        mine = {n: mw for n, mw in given.items() if n in m.cost}
        if mine and not m.fits(mine):  # the solver's tolerance
            part = min(most / used for coef, most in m.caps() if (used := sum(coef[n] * mw for n, mw in mine.items())) > 0)
            given |= {n: mw * min(part, 1.0) * (1 - 1e-9) for n, mw in mine.items()}
    for name in sorted((n for n, x in open_.items() if n in poor and x.due), key=lambda n: open_[n].due[0][0]):
        more = open_[name].missing - given.get(name, 0.0)
        owner = next(m for m in short if name in m.cost)
        if more > _SMALL and owner.fits(given | {name: given.get(name, 0.0) + more}):
            given[name] = given.get(name, 0.0) + more
    notes = []
    for m in short:
        for n in m.cost:
            if (wait := wanted.get(n, 0.0) - given.get(n, 0.0)) > _SMALL:
                notes.append(f"{wait:g} MW of {n} are not begun in {year}: with all of its lines {m.actor} would owe {m.debt(wanted):g}, more than its debt limit of {m.limit:g}; "
                             "the MW that save most for the money go first, then those of the plan")
    return {n: mw for n, mw in given.items() if mw > _SMALL}, notes


def _again(tables: Tables, open_: dict[str, _Line]) -> dict[str, float]:
    """What the debt limit held back of a plan that is solved once: the last answer for the line still waits."""
    last: dict[str, Row] = {}
    for r in tables.get(finance.STATE) or []:
        if r["status"] != "standing" and (str(r["line"]) not in last or int(r["begun"]) >= int(last[str(r["line"])]["begun"])):
            last[str(r["line"])] = r
    return {n: float(r["mw"]) for n, r in last.items() if r["status"] == "held" and n in open_}


def answer(tables: Tables, step: Row, decided: Iterable[Row], solved: str | None = None, stated_only: bool = False) -> tuple[list[Row], list[str]]:
    """What the owners of the lines begin this year, and remarks.

    Args:
        tables: The sheets of the project with the books and states as they are after the decisions of the year.
        step: The row of ``step``.
        decided: The decisions of the year. A line that somebody widens in them is not decided twice.
        solved: ``None`` where actors decide. In an optimised LT the lines are its own decisions and :data:`RULE` is not read; ``once`` says that it decided for all years
            in the first, and then only what a debt limit held back is asked for again.
        stated_only: It is a year without LT: the stated plan has its years, and nothing new is worked out.

    Returns:
        Rows of ``decisions`` (``expand_line``) and the remarks.

    Raises:
        ExchangeError: a value is missing or does not fit, or the year cannot be solved.
    """
    year, policy = int(str(step["start"])[:4]), "" if is_blank(step.get("policy")) else str(step["policy"])
    if not tables.get(LINES) or solved not in (None, "once"):
        return [], []
    how = NONE if solved else rule(tables, str(step["start"]))[0]
    if (how == NONE and not solved) or (how == OPTIMISED and stated_only):
        return [], []
    open_ = _open_lines(tables, year, {str(d["subject"]) for d in decided if d["kind"] == "expand_line" and float(d["quantity"] or 0) > 0})
    notes: list[str] = []
    if solved:
        mw, why = _again(tables, open_), "held back by the debt limit of its owner before, and asked for again"
    elif how == PLANNED:
        first = sorted((n for n, x in open_.items() if x.due), key=lambda n: open_[n].due[0][0])  # the finance part begins them in this order while the debt limit allows
        mw, why = {n: open_[n].missing for n in first}, "the stated plan"
    else:
        (mw, notes), why = _optimise(tables, open_, year, policy), "least yearly cost of wider lines and dispatch, with the stated plan as the least"
    out = []
    for name, q in mw.items():
        x = open_[name]
        online = year + x.lead
        late = [(y, m) for y, m in x.due if y < online]
        if late and not solved:
            notes.append(f"{sum(m for _, m in late):g} MW of {name} are stated for {late[0][0]} and can come online in {online} at the earliest")
        out.append({"step": step["step"], "actor": x.actor, "kind": "expand_line", "subject": name, "quantity": q, "unit": "MW", "time": str(year), "reason": f"{why}: online in {online}"})
    return out, notes


def lacking(tables: Tables, solved: str | None, dates: Iterable[str]) -> tuple[list[str], list[str]]:
    """What the choice misses, and which one holds. ``solved``: as in :func:`answer`."""
    rows = [r for r in tables.get("RAGNAROK_SimMarket") or [] if r.get("name") == RULE]
    if not tables.get(LINES):
        return ([f"{LINES} has no rows, and {', '.join(s for s, there in ((f'{RULE} of RAGNAROK_SimMarket', rows), (PLAN, tables.get(PLAN))) if there)} is about lines"]
                if rows or tables.get(PLAN) else []), []
    if solved:
        return [], [f"{RULE} of RAGNAROK_SimMarket is not read: the optimised LT decides the lines, with the stated plan as the least"] if rows else []
    problems: list[str] = []
    notes: list[str] = []
    words = dict.fromkeys(rule(tables, d) for d in dates)
    if (PLANNED, False) in words:
        notes.append(f"lines: {RULE} of RAGNAROK_SimMarket is not stated, so the lines of {PLAN} are begun in time for their year (plan)")
    if (NONE, False) in words:
        notes.append(f"lines: {RULE} of RAGNAROK_SimMarket is not stated and {PLAN} has no rows, so no line is widened unless an actor decides it")
    if any(word != NONE for word, _ in words) and not finance.used(tables):
        notes.append(f"lines: {finance.SHEET} has no rows, so a wider line borrows nothing, no payment for building it is in the ledger, and it is weighed at rate of {LINES}")
    if (PLANNED, True) in words and not tables.get(PLAN):
        problems.append(f"{RULE} of RAGNAROK_SimMarket is plan, and {PLAN} has no rows")
    if (OPTIMISED, True) in words:
        settings = settings_of(tables)
        for name in ("time", "demand"):
            try:
                settings.word(name, f"{RULE} is optimise")
            except ExchangeError as exc:
                problems.append(str(exc))
        if settings.has("time") and settings.rows["time"].row.get("value") == "periods" and not tables.get(PERIODS):
            problems.append(f"{PERIODS} has no rows, and time of {SETTINGS} is periods")
    return problems, notes
