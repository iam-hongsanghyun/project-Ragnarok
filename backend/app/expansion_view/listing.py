"""What each part can still expand, from the sheets alone: nothing is built or solved, and nothing is changed."""
from __future__ import annotations

import math
from collections.abc import Collection
from typing import Any

from backend.app.exchange import ExchangeError, Row, Tables, is_blank
from backend.app.expansion import view
from backend.app.expansion.building import mw_left, mw_used, room
from backend.app.expansion.lines import line_added, line_of
from backend.app.expansion.parts import Part, get, part_of, parts
from backend.app.expansion.total_limits import Totals
from backend.app.retirement.fixed_cost import number
from backend.app.retirement.rule import flag
from backend.app.utils.electric import electric_names
from backend.market.companies.project_finance.assets import name_projects
from backend.market.companies.project_finance.inputs import LINES, PROJECTS, rows_of
from backend.policy.support.policy_reach import name_of
from backend.run.engine.network.placeholders import is_placeholder
from backend.structure.stages.market_clock.state import opening

UNITS = {"p_nom": "MW", "s_nom": "MVA", "e_nom": "MWh"}
GROWTH_NOTE = "PyPSA reads max_relative_growth only where max_growth is stated too, and both only in a run with several investment periods."


def _grid(sheets: Tables) -> set[str]:
    return electric_names({name_of(b.get("name")): name_of(b.get("carrier")).lower() for b in sheets.get("buses") or []})


def _most(row: Row, column: str) -> float | None:
    """The upper bound of a size; ``None`` = no limit (blank, infinite, or a number that stands for it)."""
    most = number(row.get(column))
    return None if most is None or math.isinf(most) or is_placeholder(column, most) else most


def candidates(sheets: Tables, wanted: Collection[Part], grid: Collection[str]) -> list[dict[str, Any]]:
    """The assets whose size a run chooses (``*_nom_extendable``), with the bounds and the room between the size now and the upper one."""
    out = []
    for component in dict.fromkeys(c for p in wanted for c in p.components):
        for row in sheets.get(component) or []:
            if not name_of(row.get("name")) or flag(row.get("active")) is False:
                continue
            part = next((p for p in wanted if component in p.components and p.owns(component, row, grid)), None)
            if part is None or not flag(row.get(f"{part.components[component]}_extendable")):
                continue
            size = part.components[component]
            now, most = number(row.get(size)) or 0.0, _most(row, f"{size}_max")
            out.append({"part": part.id, "component": component, "name": name_of(row["name"]), "carrier": name_of(row.get("carrier")),
                        "bus": name_of(row.get("bus1") if "bus1" in row and component != "generators" else row.get("bus")), "column": size, "unit": UNITS[size], "size": now,
                        "least": number(row.get(f"{size}_min")) or 0.0, "most": most, "room": None if most is None else most - now,
                        "electricPerUnit": part.electric(component, row, grid)})
    return out


def _projects(sheets: Tables, year: int | None, grid: Collection[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """``(projects, lines that may be widened, notes)`` of the market simulation at the start of a run."""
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


def _parts_by_carrier(sheets: Tables, grid: Collection[str]) -> dict[str, set[str]]:
    """Carrier -> the parts that have an asset or a project of it."""
    out: dict[str, set[str]] = {}
    for component in dict.fromkeys(c for p in parts() for c in p.components):
        for row in sheets.get(component) or []:
            if name_of(row.get("name")):
                out.setdefault(name_of(row.get("carrier")), set()).add(part_of(component, row, grid).id)
    for row in sheets.get(PROJECTS) or []:
        out.setdefault(name_of(row.get("carrier")), set()).add(part_of("generators", row, grid).id)
    return out


def room_by_part(sheets: Tables, part_id: str | None = None, year: int | None = None) -> dict[str, Any]:
    """What each part can still expand.

    Args:
        sheets: the project's sheets; the series are not read.
        part_id: one part; ``None`` = every part.
        year: the year whose room is shown for the projects and the totals; ``None``: the room of a project is what is left of it.

    Returns:
        ``parts`` (what each owns), ``candidates`` (assets whose size a run chooses), ``projects`` and ``lines`` of the market simulation with what is left of them,
        ``limits`` (rows of ``RAGNAROK_SimBuildLimits``) and ``growth`` (rows of ``carriers``), each with the ``parts`` it concerns; ``limitCarriers``: the carriers a new limit can
        name. A row whose carrier no asset has is shown for every part, and a limit whose carrier no plant has for every part with plants, so that none is out of sight.

    Raises:
        ValueError: an unknown part.
    """
    wanted = [get(part_id)] if part_id else parts()
    grid, ids, every = _grid(sheets), {p.id for p in wanted}, [p.id for p in parts()]
    owners = _parts_by_carrier(sheets, grid)
    projects, widened, notes = _projects(sheets, year, grid)
    stated = view.limits(sheets, year)

    def concerned(carrier: str) -> list[str]:
        return [p for p in every if p in owners.get(carrier, every)]

    plants = [p for p in every if p != "network"]

    def of_plants(carrier: str) -> list[str]:
        """The limits are about plants: one whose carrier no plant has (a line, a cable, a wrong name) is shown for each of them."""
        return [p for p in concerned(carrier) if p in plants] or plants

    def of_limit(row: dict[str, Any]) -> list[str]:
        whole = row["kind"] == "connection" or name_of(row["applies_to"]) == "all"
        return plants if whole else of_plants(name_of(row["applies_to"]))  # a bus or every carrier: whatever is a plant

    limits = [{**r, "parts": of_limit(r)} for r in stated["rows"]]
    growth = [{"row": i, "carrier": name_of(r.get("name")), "maxGrowth": _most(r, "max_growth"),
               "maxRelativeGrowth": None if is_blank(r.get("max_relative_growth")) else number(r.get("max_relative_growth")), "parts": concerned(name_of(r.get("name")))}
              for i, r in enumerate(sheets.get("carriers") or []) if name_of(r.get("name"))]
    return {
        "year": year, "parts": [{"id": p.id, "label": p.label, "components": dict(p.components), "carriers": p.carriers} for p in wanted],
        "candidates": candidates(sheets, wanted, grid), "projects": [r for r in projects if r["part"] in ids], "lines": [r for r in widened if r["part"] in ids],
        "limits": [r for r in limits if ids & set(r["parts"])], "limitCarriers": [c for c in stated["carriers"] if ids & set(of_plants(c))],
        "growth": [r for r in growth if ids & set(r["parts"])],
        "notes": [*notes, *stated["notes"], *([GROWTH_NOTE] if any(r["maxRelativeGrowth"] and r["maxGrowth"] is None for r in growth) else [])],
    }
