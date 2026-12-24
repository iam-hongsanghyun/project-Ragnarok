"""The projects and the lines that may be widened, with what is left of them and the part of the system they belong to. Nothing is changed."""
from __future__ import annotations

from collections.abc import Collection
from typing import Any

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use
from backend.market.market.companies.project_finance.assets import name_projects
from backend.market.market.companies.project_finance.inputs import LINES, PROJECTS

from .building import mw_left, mw_used, room
from .lines import line_added, line_of
from .total_limits import Totals

ExchangeError = use("exchange.ExchangeError")
name_of = use("exchange.name_of")
rows_of = use("exchange.rows_of")
part_of = use("expansion_app.part_of")
opening = use("market_clock.opening")


def by_part(sheets: Tables, year: int | None, grid: Collection[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """``(projects, lines that may be widened, notes)`` at the start of a run, each with its part. ``grid``: the electric buses. ``year``: whose room is shown; ``None``: what is left."""
    if not sheets.get(PROJECTS) and not sheets.get(LINES):
        return [], [], []
    try:
        assets = opening(sheets)["tables"]["state_assets"]
        name_projects(sheets, assets)
        totals = Totals(sheets) if year is not None else None
        held = totals.standing(assets) if totals else []
        projects = []
        for p in rows_of(sheets, PROJECTS):
            left = mw_left(p, assets)
            projects.append({"part": part_of("generators", p.row, grid).id, "project": str(p.row["project"]), "carrier": name_of(p.row.get("carrier")),
                             "bus": name_of(p.row.get("bus")), "most": p.number_in("max_mw", 0), "used": mw_used(str(p.row["project"]), assets), "left": left,
                             "room": max(room(p, year, left, totals, held), 0.0) if totals and year is not None else max(left, 0.0)})
        widened = []
        for c in rows_of(sheets, LINES):
            name = str(c.row["line"])
            sheet, stated = line_of(sheets, name, f"{LINES}, row {c.number}")
            row = next(r for r in sheets[sheet] if str(r.get("name")) == name)
            most, added = c.number_in("max_mw", 0), line_added(name, sheet, stated, assets)
            widened.append({"part": part_of(sheet, row, grid).id, "line": name, "component": sheet, "stated": stated, "most": most, "added": added, "left": most - added})
        return projects, widened, []
    except ExchangeError as exc:
        return [], [], [f"What the projects have left is not known: {exc}"]


def parts_of_carriers(sheets: Tables, grid: Collection[str]) -> list[tuple[str, str]]:
    """``(carrier, part)`` of each project."""
    return [(name_of(row.get("carrier")), part_of("generators", row, grid).id) for row in sheets.get(PROJECTS) or []]
