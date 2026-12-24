"""What stands in each year without a new decision: today's plants and lines, what is being built, and what waits for its turn."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.app.exchange import ExchangeError, Row, Tables, check, is_blank
from backend.app.retirement.age import closed_in
from backend.app.market.project_finance.assets import ASSETS, finish_lines, is_expansion, start_building
from backend.market.companies.project_finance.debt import is_held
from backend.market.companies.project_finance.inputs import PROJECTS, Cells, in_years, rows_of
from backend.app.expansion.total_limits import YEARLY, yearly_rows

#: Component sheets whose rows are plants, with the column of their size.
PLANTS = {"generators": "p_nom", "storage_units": "p_nom", "links": "p_nom"}


def _off(row: Row) -> bool:
    return str(row.get("active", "")).strip().lower() in ("false", "0", "0.0")


def opening(tables: Tables) -> list[Row]:
    """``state_assets`` as it is given, or stated for the start (``RAGNAROK_Sim_state_assets``), or every plant of the model with an owner."""
    for name in (ASSETS, f"RAGNAROK_Sim_{ASSETS}"):
        if tables.get(name):
            rows = [{k: v for k, v in r.items() if not is_blank(v)} for r in tables[name]]
            check(ASSETS, rows)
            return rows
    out: list[Row] = []
    for sheet, size in PLANTS.items():
        for c in rows_of(tables, sheet):
            if not c.has("name") or _off(c.row) or (sheet == "links" and not c.has("owner")):
                continue
            out.append({"asset": str(c.row["name"]), "component": sheet, "actor": c.text("owner", why="the actor that owns the plant"), "status": "running",
                        "mw": c.optional(size, 0.0, 0)})
    return out


@dataclass(frozen=True)
class Fleet:
    """The assets by year, and what the yearly limits leave for new projects."""

    rows: list[Row]
    #: (row of the limit, year) -> MW that may still begin; a year with a queue has 0.
    room: dict[tuple[int, int], float]
    limits: list[Cells] = field(default_factory=list)

    def mw(self, name: str, component: str, year: int, stated: float | None = None) -> float:
        """MW of a plant or line in ``year``; ``stated``: of one that has no row."""
        own = next((a for a in self.rows if str(a["asset"]) == name and a["component"] == component and not is_expansion(a)), None)
        base = stated if own is None else float(own["mw"]) if in_service(own, year) else 0.0
        more = sum(float(a["mw"]) for a in self.rows if is_expansion(a) and str(a["project"]) == name and a["component"] == component and int(a["online_year"]) <= year)
        return (base or 0.0) + more

    def built(self, project: str) -> float:
        """MW of a project that stand, are being built or wait."""
        return sum(float(a["mw"]) for a in self.rows if a.get("project") == project and a["status"] != "retired" and not is_expansion(a))


def in_service(asset: Row, year: int) -> bool:
    """Whether a plant runs in ``year``."""
    if closed_in(asset.get("retire_year"), year):
        return False
    if asset["status"] in ("waiting", "building"):
        return not is_blank(asset.get("online_year")) and int(asset["online_year"]) <= year
    return asset["status"] == "running"


def counts(limit: Cells, project: Cells) -> bool:
    """Whether a yearly limit counts a project."""
    column = "carrier" if limit.text("kind", YEARLY) == "building" else "bus"
    return str(limit.row["applies_to"]) in ("all", str(project.row[column]))


def fleet(tables: Tables, year: int, last: int) -> Fleet:
    """Let the queue of waiting plants run from ``year`` to ``last`` as the finance part will, and see what room it leaves."""
    rows = [dict(a) for a in opening(tables)]
    projects = {str(p.row["project"]): p for p in rows_of(tables, PROJECTS)}
    for a in rows:
        if is_blank(a.get("project")) and str(a["asset"]) in projects:
            a["project"] = a["asset"]
        if a["status"] in ("waiting", "building") and not is_expansion(a) and str(a.get("project")) not in projects:
            raise ExchangeError(f"{ASSETS}: {a['asset']} is {a['status']}, but its project {a.get('project')!r} is not in {PROJECTS}")
    finish_lines(tables, rows, year)
    limits = yearly_rows(tables)
    room: dict[tuple[int, int], float] = {}
    for y in range(year, last + 1):
        # What the finance part held back this year for the debt limit of its owner (``note``) does not begin in it.
        start_building(tables, [a for a in rows if y > year or not is_held(a)], y)
        for k in (k for k, x in enumerate(limits) if in_years(x, y)):
            own = [(a, projects[str(a["project"])]) for a in rows if str(a.get("project")) in projects and not is_expansion(a) and counts(limits[k], projects[str(a["project"])])]
            if any(a["status"] == "waiting" for a, _ in own):
                room[k, y] = 0.0  # whoever is behind in the queue waits too
                continue
            begun = sum(float(a["mw"]) for a, p in own if not is_blank(a.get("online_year")) and int(a["online_year"]) - p.whole("lead_years") == y)
            room[k, y] = max(limits[k].number_in("mw", 0) - begun, 0.0)
    return Fleet(rows, room, limits)
