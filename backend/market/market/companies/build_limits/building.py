r"""Projects that may be built: MW left, room in a year, and the queue of what waits.

Algorithm:
    $$ L_p = \bar P_p - \sum_{i \in p:\ \text{not retired}} P_i, \qquad \text{room}_{p,y} = \min\big(L_p,\ R(p,\, y + \tau_p)\big) $$
    ASCII: left[p] = max_mw[p] - sum of P[i] of p that is not retired;  room[p,y] = min(left[p], R(p, y + lead[p]))

    :math:`\bar P_p`: ``max_mw`` (MW), :math:`P_i`: capacity built from the project, waiting or being built (MW), :math:`\tau_p`: ``lead_years`` (years), :math:`R`: what the totals leave
    (:mod:`.total_limits`, MW). A plant that retired frees its place.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use
from backend.market.market.companies.build_limits import (
    total_limits,  # the module, not its names: it may be half loaded here
)
from backend.market.market.companies.project_finance.inputs import PROJECTS, in_years

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
rows_of = use("exchange.rows_of")
begins_in_year = use("expansion_app.begins_in_year")

#: How ``note`` of a plant begins whose decision ended because no total leaves room for it.
NEVER = "never began"


# ── which project a row of ``state_assets`` is built from ────────────────────
# The callers read it in three ways. The rows are the same wherever ``project`` is filled in, as ``name_projects`` does at the start of a year.

def by_cell(asset: Row) -> tuple[Any, ...]:
    """The column ``project`` alone."""
    return (asset.get("project"),)


def by_cell_else_name(asset: Row) -> tuple[Any, ...]:
    """The column ``project``; the name of the asset where it is blank."""
    return (str(asset["asset"] if is_blank(asset.get("project")) else asset["project"]),)


def by_cell_or_name(asset: Row) -> tuple[Any, ...]:
    """Both: an asset with the name of a project counts for it, also when ``project`` names another."""
    return asset.get("project"), asset["asset"]


def mw_used(project: Any, assets: Iterable[Row], of: Callable[[Row], tuple[Any, ...]] = by_cell) -> float:
    """MW of a project that stand, are being built or wait. ``of``: how a row names its project."""
    return sum(float(a["mw"]) for a in assets if project in of(a) and a["status"] != "retired")


def mw_left(project: Cells, assets: Iterable[Row], of: Callable[[Row], tuple[Any, ...]] = by_cell) -> float:
    """MW of a project that can still be built; below 0 where more stands than ``max_mw``."""
    return project.number_in("max_mw", 0) - mw_used(str(project.row["project"]), assets, of)


def room(project: Cells, year: int, left: float, totals: total_limits.Totals, held: list[total_limits.Held]) -> float:
    """MW of a project that may be decided in ``year``: what is ``left`` of it (:func:`mw_left`), and what the totals leave from the year it comes online."""
    return min(left, totals.room(totals.of_project(project), year + project.whole("lead_years"), held)) if totals else left


# ── the limits on one year, and the queue ────────────────────────────────────

def counts(limit: Cells, project: Cells) -> bool:
    """Whether a yearly limit counts a project."""
    column = "carrier" if limit.text("kind", total_limits.YEARLY) == "building" else "bus"
    return str(limit.row["applies_to"]) in ("all", str(project.row[column]))


def unsaid_queues(tables: Tables) -> list[str]:
    """A remark for each yearly limit with a blank ``queue`` that its projects can fill: only then somebody has to wait, and who goes next is asked."""
    said = []
    for c in rows_of(tables, total_limits.LIMITS):
        if total_limits.name_of(c.row.get("kind")) not in total_limits.YEARLY or c.has("queue") or is_blank(c.row.get("mw")) or is_blank(c.row.get("applies_to")):
            continue
        mine = [p for p in rows_of(tables, PROJECTS) if not is_blank(p.row.get("max_mw")) and counts(c, p)]
        if len(mine) > 1 and sum(float(p.row["max_mw"]) for p in mine) > float(c.row["mw"]):
            said.append(f"{total_limits.LIMITS}, row {c.number}: queue is blank: {total_limits.IN_ORDER} (one behind waits too) or {total_limits.NEXT_THAT_FITS}. "
                        f"{', '.join(str(p.row['project']) for p in mine)} can fill its {float(c.row['mw']):g} MW, and the run stops in a year in which one waits and one behind it would fit")
    return said


def used_in(limit: Cells, assets: Iterable[Row], projects: dict[str, Cells], year: int) -> float:
    """MW a yearly limit counts in ``year``: what began to be built in it."""
    used = 0.0
    for a in assets:
        if is_blank(a.get("project")) or is_blank(a.get("online_year")) or a["status"] == "waiting":
            continue
        project = projects.get(str(a["project"]))
        if project and int(a["online_year"]) - project.whole("lead_years") == year and counts(limit, project):
            used += float(a["mw"])
    return used


def waiting_in_order(assets: list[Row], year: int) -> list[Row]:
    """The plants that wait, first decided first; decided in the same year, in the order of the decisions."""
    return sorted((a for a in assets if a["status"] == "waiting"), key=lambda a: int(a["decided_year"]) if not is_blank(a.get("decided_year")) else year)


def start_building(tables: Tables, assets: list[Row], year: int, held: Collection[int] = ()) -> list[Row]:
    """Begin the plants whose turn it is, first decided first, within the yearly limits and those on the total. Returns those that begin now.

    One that no total leaves room for waits while a known retirement or the end of the limit will make room, and holds up nobody behind it. Where nothing will,
    the decision ends: its row becomes ``retired`` without an ``online_year``, with the reason in ``note``. It is never cut to fit.
    A yearly limit with ``queue`` = ``next_that_fits`` lets one behind begin where the first does not fit.
    ``held``: the ``id`` of rows that a debt limit holds back. They keep their place in the totals, and the next in a yearly queue may go.
    """
    limits = [c for c in total_limits.yearly_rows(tables) if in_years(c, year)]
    for c in limits:
        c.text("kind", total_limits.YEARLY)
        c.number_in("mw", 0)
    projects = {str(c.row["project"]): c for c in rows_of(tables, PROJECTS)}

    def project_of(a: Row) -> Cells:
        if str(a.get("project")) not in projects:
            raise ExchangeError(f"state_assets: {a['asset']} is {a['status']}, but its project {a.get('project')!r} is not in {PROJECTS}")
        return projects[str(a["project"])]

    used = [used_in(x, assets, projects, year) for x in limits]  # what already began this year, when the step is asked twice
    closed: set[int] = set()
    unsaid: dict[int, str] = {}  # full limits that do not say who goes next, with the first that waits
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
            if not begins_in_year(mw, used[k], most):
                full.append(k)
                if mw > most > 0:
                    raise limits[k].stop(f"mw is {most:g}, less than {a['asset']} with {mw:g} MW, which could never begin")
        if full or closed & set(mine):
            # nobody behind it in the same queue goes first, unless the limit lets the next that fits begin
            closed |= {k for k in full if limits[k].has("queue") and limits[k].text("queue") == total_limits.IN_ORDER}
            unsaid |= {k: str(a["asset"]) for k in full if not limits[k].has("queue") and k not in unsaid}
            continue
        if (k := next((k for k in mine if k in unsaid), None)) is not None:
            raise limits[k].stop(f"queue is blank, and {a['asset']} would fit in {year} while {unsaid[k]} waits before it: {total_limits.IN_ORDER} (it waits too) or {total_limits.NEXT_THAT_FITS}")
        for k in mine:
            used[k] += mw
        lead = project.whole("lead_years")
        a["online_year"] = year + lead
        a["status"] = "building" if lead else "running"
        begun.append(a)
    return begun
