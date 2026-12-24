"""Applies the decisions to build, to retire and to expand a line, and keeps the state of plants, lines and loans."""

from __future__ import annotations

from collections.abc import Callable, Collection

import numpy as np

from backend.app.discounting import discount_factors, level_repayment

from backend.app.exchange import ExchangeError, Row, Tables, is_blank
from backend.market.companies.project_finance.debt import HELD, debt_limit, over, position, total
from backend.market.companies.project_finance.grid import Grid
from backend.market.companies.project_finance.inputs import LINES, PROJECTS, Cells, actors_of, find, in_years, rows_of
from backend.market.companies.project_finance.project import Finance
from backend.app.expansion import total_limits  # the module, not its names: it may be half loaded here

ASSETS, LOANS, PAYMENTS, DECISIONS = "state_assets", "state_loans", "state_loan_payments", "decisions"
#: How ``note`` of a plant begins whose decision ended because no total leaves room for it.
NEVER = "never began"


def name_projects(tables: Tables, assets: list[Row]) -> None:
    """A blank project means the one of the same name."""
    names = {str(p.row["project"]) for p in rows_of(tables, PROJECTS)}
    for a in assets:
        if is_blank(a.get("project")) and str(a["asset"]) in names:
            a["project"] = a["asset"]


def advance(assets: list[Row], year: int) -> None:
    """What falls due on the first day of ``year``: plants come online and plants retire."""
    for c in (Cells(ASSETS, i, a) for i, a in enumerate(assets, start=1) if not is_expansion(a)):
        status = c.text("status", ("waiting", "building", "running", "mothballed", "retired"))
        if status == "building" and c.whole("online_year", why="it is being built") <= year:
            c.row["status"] = "running"
        if status != "retired" and c.has("retire_year") and c.whole("retire_year") <= year:
            c.row["status"] = "retired"


def line_of(tables: Tables, name: str, asked_by: str) -> tuple[str, float]:
    """The sheet of a line or link and the MW stated there."""
    found = [(sheet, c) for sheet in ("lines", "links") for c in rows_of(tables, sheet) if str(c.row.get("name")) == name]
    if not found:
        raise ExchangeError(f"{asked_by}: {name} is in neither lines nor links")
    if len(found) > 1:
        raise ExchangeError(f"{asked_by}: {name} is in {' and '.join(s for s, _ in found)}, so it is not known which one is meant")
    sheet, c = found[0]
    return sheet, c.number_in("s_nom" if sheet == "lines" else "p_nom", 0)


def is_expansion(asset: Row) -> bool:
    """Whether a row of ``state_assets`` is MW being added to a line, not a line or a plant of its own."""
    return asset["component"] in ("lines", "links") and asset["status"] == "building" and not is_blank(asset.get("project"))


def finish_lines(tables: Tables, assets: list[Row], year: int) -> None:
    """Expansions that come online by ``year`` become MW of their line, and their own row goes."""
    for c in (Cells(ASSETS, i, a) for i, a in enumerate(list(assets), start=1)):
        if not is_expansion(c.row) or c.whole("online_year", why="it is being built") > year:
            continue
        line = str(c.row["project"])
        own = next((a for a in assets if str(a["asset"]) == line and a["component"] == c.row["component"]), None)
        if own is None:
            own = {"asset": line, "component": c.row["component"], "actor": c.row["actor"], "status": "running", "mw": line_of(tables, line, f"{ASSETS}, row {c.number}")[1]}
            assets.append(own)
        own["mw"] = float(own["mw"]) + c.number_in("mw", 0)
        assets.remove(c.row)


def expand(tables: Tables, step: Row, assets: list[Row], year: int, grid: Grid | None = None) -> None:
    """Begin the decided expansions. The MW come online ``lead_years`` later. One that is there already is not taken twice.

    ``grid``: who finances the grid, where the project says so. An expansion that does not fit under the debt limit of its owner is then not begun.
    """
    for c in _own_decisions(tables, step, "expand_line"):
        name, mw = str(c.row["subject"]), c.number_in("quantity")
        spec = find(tables, LINES, "line", name, f"{DECISIONS}, row {c.number}")
        if str(c.row["actor"]) != spec.text("actor"):
            raise c.stop(f"{c.row['actor']} may not expand {name}; {spec.row['actor']} may")
        if _year_of_decision(c, year) != year:
            raise c.stop(f"time is {c.row['time']}, but the step decides for {year}")
        mine = [a for a in assets if is_expansion(a) and str(a["project"]) == name]
        same = next((a for a in mine if a.get("decided_year") == year), None)
        if same is not None:
            if abs(float(same["mw"]) - mw) > 1e-9 * mw:
                raise c.stop(f"{same['mw']:g} MW of {name} were already decided in {year}, now {mw:g} MW")
            continue
        sheet, stated = line_of(tables, name, f"{LINES}, row {spec.number}")
        now = next((float(a["mw"]) for a in assets if str(a["asset"]) == name and a["component"] == sheet), stated)
        added, most = now - stated + sum(float(a["mw"]) for a in mine), spec.number_in("max_mw", 0)
        if added + mw > most * (1 + 1e-9):
            raise c.stop(f"{name} would have {added + mw:g} MW more than its sheet says, and max_mw is {most:g}")
        _widen(assets, spec, sheet, mw, year, grid)


def _widen(assets: list[Row], spec: Cells, sheet: str, mw: float, year: int, grid: Grid | None) -> None:
    """Put MW of a line into building, unless its owner cannot borrow for them."""
    name = str(spec.row["line"])
    if grid is None or grid.begin(spec, f"{name} {year}", mw, year):
        assets.append({"asset": f"{name} {year}", "component": sheet, "actor": spec.row["actor"], "status": "building", "mw": mw, "decided_year": year,
                       "online_year": year + spec.whole("lead_years", 1), "project": name})


def _own_decisions(tables: Tables, step: Row, kind: str) -> list[Cells]:
    """The decisions of this step and kind; one of 0 is no decision."""
    out = []
    for c in rows_of(tables, DECISIONS):
        if str(c.row["step"]) == str(step["step"]) and c.row["kind"] == kind:
            if c.text("unit") != "MW":
                raise c.stop(f"unit of {kind} is {c.row['unit']!r}; it must be MW")
            if c.number_in("quantity", 0) > 0:
                out.append(c)
    return out


def _year_of_decision(c: Cells, year: int) -> int:
    text = str(c.row["time"])[:4] if c.has("time") else str(year)
    if not text.isdigit():
        raise c.stop(f"time is {c.row['time']!r}; it must be a year")
    return int(text)


def build(tables: Tables, step: Row, assets: list[Row], year: int) -> None:
    """Put each new build decision into the queue. A decision that is already there is not taken twice."""
    before: dict[tuple[str, str], Cells] = {}
    for c in _own_decisions(tables, step, "build"):
        name, actor = str(c.row["subject"]), str(c.row["actor"])
        project = find(tables, PROJECTS, "project", name, f"{DECISIONS}, row {c.number}")
        if actor not in [a[0] for a in actors_of(tables, project)]:
            raise c.stop(f"{actor} may not build {name}")
        if c.has("place") and str(c.row["place"]) != str(project.row["bus"]):
            raise c.stop(f"place is {c.row['place']}, but {name} is at {project.row['bus']}")
        if _year_of_decision(c, year) != year:
            raise c.stop(f"time is {c.row['time']}, but the step decides for {year}")
        if (name, actor) in before:
            raise c.stop(f"{actor} already decides on {name} in row {before[name, actor].number}")
        before[name, actor] = c
        mw = c.number_in("quantity")
        mine = [a for a in assets if a.get("project") == name]
        same = next((a for a in mine if a["actor"] == actor and a.get("decided_year") == year), None)
        if same is not None:
            if abs(float(same["mw"]) - mw) > 1e-9 * mw:
                raise c.stop(f"{actor} already decided {same['mw']:g} MW of {name} in {year}, now {mw:g} MW")
            continue
        most, there = project.number_in("max_mw", 0), sum(float(a["mw"]) for a in mine if a["status"] != "retired")
        if there + mw > most * (1 + 1e-9):
            raise c.stop(f"{name} would have {there + mw:g} MW, more than max_mw {most:g}")
        names = {str(a["asset"]) for a in assets} | {str(g["name"]) for g in tables.get("generators") or []}
        asset = next(n for n in (name, f"{name} {year}", f"{name} {year} {actor}") if n not in names)
        assets.append({"asset": asset, "component": "generators", "actor": actor, "status": "waiting", "mw": mw, "decided_year": year, "project": name})


def retire(tables: Tables, step: Row, assets: list[Row], year: int) -> None:
    """Retire whole plants now, or in the year the decision names."""
    for c in _own_decisions(tables, step, "retire"):
        asset = next((a for a in assets if str(a["asset"]) == str(c.row["subject"])), None)
        if asset is None:
            raise c.stop(f"{ASSETS} has no asset {c.row['subject']!r}")
        if str(asset["actor"]) != str(c.row["actor"]):
            raise c.stop(f"{c.row['actor']} does not own {asset['asset']}; {asset['actor']} does")
        when = _year_of_decision(c, year)
        if asset["status"] == "retired" and asset.get("retire_year") == when:
            continue
        if asset["status"] not in ("running", "mothballed"):
            raise c.stop(f"{asset['asset']} is {asset['status']}; only a plant that has come online can be retired")
        if when < year:
            raise c.stop(f"time is {when}, before the year of the step {year}")
        if abs(c.number_in("quantity") - float(asset["mw"])) > 1e-9 * float(asset["mw"]):
            raise c.stop(f"quantity is {c.row['quantity']} MW, but {asset['asset']} has {asset['mw']} MW. A plant retires as a whole")
        asset["retire_year"] = when
        if when == year:
            asset["status"] = "retired"


def waiting_in_order(assets: list[Row], year: int) -> list[Row]:
    """The plants that wait, first decided first; decided in the same year, in the order of the decisions."""
    return sorted((a for a in assets if a["status"] == "waiting"), key=lambda a: int(a["decided_year"]) if not is_blank(a.get("decided_year")) else year)


def start_building(tables: Tables, assets: list[Row], year: int, held: Collection[int] = ()) -> list[Row]:
    """Begin the plants whose turn it is, first decided first, within the yearly limits and those on the total. Returns those that begin now.

    One that no total leaves room for waits while a known retirement or the end of the limit will make room, and holds up nobody behind it. Where nothing will,
    the decision ends: its row becomes ``retired`` without an ``online_year``, with the reason in ``note``. It is never cut to fit.
    ``held``: the ``id`` of rows that a debt limit holds back. They keep their place in the totals, and the next in a yearly queue may go.
    """
    limits = [c for c in total_limits.yearly_rows(tables) if in_years(c, year)]
    for c in limits:
        c.text("kind", total_limits.YEARLY)
        c.number_in("mw", 0)
    projects = {str(c.row["project"]): c for c in rows_of(tables, PROJECTS)}

    def project_of(a: Row) -> Cells:
        if str(a.get("project")) not in projects:
            raise ExchangeError(f"{ASSETS}: {a['asset']} is {a['status']}, but its project {a.get('project')!r} is not in {PROJECTS}")
        return projects[str(a["project"])]

    def counts(limit: Cells, project: Cells) -> bool:
        column = "carrier" if limit.row["kind"] == "building" else "bus"
        return str(limit.row["applies_to"]) in ("all", str(project.row[column]))

    used = [0.0] * len(limits)
    for a in assets:  # what already began this year, when the step is asked twice
        if not is_blank(a.get("project")) and not is_blank(a.get("online_year")) and a["status"] != "waiting":
            project = projects.get(str(a["project"]))
            if project and int(a["online_year"]) - project.whole("lead_years") == year:
                used = [u + (float(a["mw"]) if counts(x, project) else 0) for u, x in zip(used, limits)]
    closed: set[int] = set()
    begun = []
    waiting = waiting_in_order(assets, year)
    totals = total_limits.Totals(tables)
    turns = totals.queue(assets, waiting, year)[1] if totals else [(year, "")] * len(waiting)
    for a, (turn, why) in zip(waiting, turns):
        project, mw = project_of(a), float(a["mw"])
        if turn is None:
            a |= {"status": "retired", "retire_year": year, "note": f"{NEVER}: {why}"}
            continue
        if turn > year:
            if not str(a.get("note") or "").startswith(f"waits until {turn}:"):  # asked twice, it says the same
                a["note"] = f"waits until {turn}: {why}"
            continue
        if id(a) in held:
            continue
        a.pop("note", None)
        mine = [k for k, x in enumerate(limits) if counts(x, project)]
        full = []
        for k in mine:
            most = float(limits[k].row["mw"])
            if used[k] + mw > most * (1 + 1e-9):
                full.append(k)
                if mw > most > 0:
                    raise limits[k].stop(f"mw is {most:g}, less than {a['asset']} with {mw:g} MW, which could never begin")
        if full or closed & set(mine):
            closed |= set(full)  # nobody behind it in the same queue goes first
            continue
        for k in mine:
            used[k] += mw
        lead = project.whole("lead_years")
        a["online_year"] = year + lead
        a["status"] = "building" if lead else "running"
        begun.append(a)
    return begun


def begin_within_limits(tables: Tables, assets: list[Row], year: int, loans: list[Row], payments: list[Row], grid: list[Row],
                        terms: Callable[[Row], Finance | None]) -> list[Row]:
    """Begin the plants whose turn it is and take their loans. One with which its owner would owe more than its debt limit waits, and the next in the queue may go.

    Args:
        tables: The exchanged tables.
        assets: ``state_assets``, changed in place. A plant that is held back stays ``waiting`` with the reason in ``note``.
        year: The year of the step.
        loans: ``state_loans``, to which the new ones are added.
        payments: ``state_loan_payments``, likewise.
        grid: The rows of ``state_grid``.
        terms: What a plant that begins costs and borrows; ``None``: nothing is lent.

    Returns:
        The plants that begin.
    """
    held: dict[int, str] = {}
    while True:
        begun = start_building(tables, assets, year, held)
        lent, plan = list(loans), list(payments)
        for k, a in enumerate(begun):
            if (found := terms(a)) is not None:
                new_loans(a, found, lent, plan)
            if debt_limit(tables, str(a["actor"]), year) is None:
                continue
            later = {id(x) for x in begun[k + 1:]}
            now = [x for x in assets if id(x) not in later]
            if why := over(tables, str(a["actor"]), total(*position(tables, str(a["actor"]), now, grid, lent, plan, year)), year):
                held[id(a)] = f"{HELD}{a['mw']:g} MW of {a['asset']} are not begun in {year}: {why}"
                break
        else:
            loans[:], payments[:] = lent, plan
            for a in assets:
                if id(a) not in held and str(a.get("note") or "").startswith(HELD):
                    del a["note"]
                elif id(a) in held:
                    a["note"] = held[id(a)]
            return begun
        for a in begun:
            a["status"] = "waiting"
            del a["online_year"]


def new_loans(asset: Row, finance: Finance, loans: list[Row], payments: list[Row]) -> None:
    """The loans of a plant that begins now, sized at the expected price, with every payment to the end."""
    if any(x.get("asset") == asset["asset"] for x in loans):
        return
    flow, s, mw, start = finance.at_expected, finance.setup, float(asset["mw"]), finance.case.start
    assert flow is not None and finance.at_expected_terms is not None
    for part in finance.at_expected_terms.loans:
        if flow.drawn <= 0 or part.share <= 0:
            continue
        name = str(asset["asset"]) if part.name == "market" else f"{asset['asset']} {part.name}"
        moves: list[tuple[int, float, float, float]] = []  # year, drawn, interest, repaid per MW
        lent = flow.drawn * part.share / float(flow.spend.sum()) * flow.spend
        before = 0.0
        for time, cash in zip(flow.spend_times, lent):
            if time == 0:
                moves.append((start, float(cash), 0.0, 0.0))
                break
            # Lent in the middle of the year; the interest of the year is added to the loan on its last day.
            interest = before * part.rate + float(cash) * (float(discount_factors(part.rate, -0.5)) - 1)
            moves.append((start + int(np.floor(time)), float(cash) + interest, interest, 0.0))
            before += float(cash) + interest
        own = flow.balances[part.name]
        for t in range(part.tenor):
            interest = part.rate * float(own[t])
            moves.append((start + t, 0.0, interest, float(flow.services[part.name][t]) - interest))
        rows: dict[int, Row] = {}
        balance = 0.0
        for when, drawn, interest, repaid in moves:
            balance += mw * (drawn - repaid)
            r = rows.setdefault(when, {"loan": name, "year": when, "drawn": 0.0, "interest": 0.0, "repaid": 0.0})
            r["drawn"] += mw * drawn
            r["interest"] += mw * interest
            r["repaid"] += mw * repaid
            r["balance"] = balance
        payments += rows.values()
        loans.append({"loan": name, "borrower": asset["actor"], "lender": s.lender if part.name == "market" else s.policy_lender, "asset": asset["asset"],
                      "balance": 0.0, "rate": part.rate, "end_year": start + part.tenor - 1})


def carry_loans(loans: list[Row], payments: list[Row], year: int) -> None:
    """Payments of loans that came without any, and the balance of every loan on the first day of ``year``."""
    known: dict[str, list[Row]] = {}
    for r in payments:
        known.setdefault(str(r["loan"]), []).append(r)
    for c in (Cells(LOANS, i, x) for i, x in enumerate(loans, start=1)):
        name, rate, end = str(c.row["loan"]), c.number_in("rate"), c.whole("end_year")
        if name not in known:
            left, n = c.number_in("balance", 0), end - year + 1
            if n < 1:
                if left > 0:
                    raise c.stop(f"end_year is {end}, before {year}, but the balance is {left:g}")
                continue
            rows = [{"loan": name, "year": year + t, "drawn": 0.0, "interest": interest, "repaid": repaid, "balance": after}
                    for t, (interest, repaid, after) in enumerate(level_repayment(left, rate, n))]
            payments += rows
            known[name] = rows
        now = next((r for r in known[name] if int(r["year"]) == year), None)
        if now is not None:
            # Money lent on the first day counts; in a year of building (nothing repaid) it is lent during the year.
            same_day = float(now["drawn"]) if float(now["repaid"]) else 0.0
            c.row["balance"] = float(now["balance"]) + float(now["repaid"]) - float(now["drawn"]) + same_day
        else:
            earlier = [r for r in known[name] if int(r["year"]) < year]
            c.row["balance"] = float(max(earlier, key=lambda r: int(r["year"]))["balance"]) if earlier else 0.0

