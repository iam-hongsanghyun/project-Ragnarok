"""Values the parts read from the tables, each with the table, row and column to name when it is missing."""

from __future__ import annotations

import calendar
import math
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from backend.app.hook_registry.table import use

from . import ExchangeError, Row, Tables, is_blank
from .market_names import entry

FOM_COLUMN = use("retirement_app.FOM_COLUMN")
cost_column = use("retirement_app.cost_column")
ELECTRIC_CARRIERS = use("utils.ELECTRIC_CARRIERS")

#: Component sheets whose rows always produce or store power. A link does when the dispatch gives it an output, as a plant that burns a fuel.
PLANT_SHEETS = ("generators", "storage_units", "stores")
#: Component sheets an asset can come from.
ASSET_SHEETS = (*PLANT_SHEETS, "links", "lines", "transformers")


def name_of(value: Any) -> str:
    """A cell as a name; nothing where it is blank. A whole number has no decimals, so 1 and 1.0 are the same region."""
    if is_blank(value):
        return ""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value).strip()


def names_in(value: Any) -> tuple[str, ...]:
    """The names in a cell (commas between them) or a list, each once."""
    cells = value if isinstance(value, (list, tuple)) else name_of(value).split(",")
    return tuple(dict.fromkeys(n for c in cells if (n := name_of(c))))


@dataclass(frozen=True)
class Cells:
    """One row with its place, so that a missing or wrong cell can be named."""

    table: str
    number: int
    row: Row

    def stop(self, why: str) -> ExchangeError:
        return ExchangeError(f"{self.table}, row {self.number}: {why}")

    def has(self, column: str) -> bool:
        return not is_blank(self.row.get(column))

    def text(self, column: str, allowed: Collection[str] = (), why: str = "") -> str:
        if not self.has(column):
            raise self.stop(f"{column} is blank{why and f' ({why})'}")
        value = str(self.row[column]).strip()
        if allowed and value not in allowed:
            raise self.stop(f"{column} is {value!r}; it can be {', '.join(allowed)}")
        return value

    def number_in(self, column: str, low: float | None = None, high: float | None = None, why: str = "") -> float:
        if not self.has(column):
            raise self.stop(f"{column} is blank{why and f' ({why})'}")
        try:
            value = float(self.row[column])
        except (TypeError, ValueError):
            raise self.stop(f"{column} is {self.row[column]!r}, not a number") from None
        if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high):
            raise self.stop(f"{column} is {value:g}; it must be {'a finite number' if low is None else f'at least {low:g}'}{f' and at most {high:g}' if high is not None else ''}")
        return value

    def optional(self, column: str, blank: float, low: float | None = None, high: float | None = None) -> float:
        return self.number_in(column, low, high) if self.has(column) else blank

    def whole(self, column: str, low: int = 0, why: str = "") -> int:
        value = self.number_in(column, low, why=why)
        if value != int(value):
            raise self.stop(f"{column} is {value:g}; it must be a whole number of years")
        return int(value)


def rows_of(tables: Tables, name: str) -> list[Cells]:
    """The rows of a table, each with its place. A table that is not there has none."""
    return [Cells(name, i, r) for i, r in enumerate(tables.get(name) or [], start=1)]


def blank_error(table: str, row: int, column: str, why: str = "") -> ExchangeError:
    """The error for a value that is needed and not there. ``row`` counts from 1."""
    return ExchangeError(f"{table}, row {row}: {column} is blank" + (f" ({why})" if why else ""))


def number(table: str, index: int, row: Row, column: str, *, blank: float | None = None, why: str = "") -> float:
    """The number in a cell. ``blank``: what a blank cell means where the table says so; without it a blank cell stops."""
    value = row.get(column)
    if is_blank(value):
        if blank is None:
            raise blank_error(table, index, column, why)
        return blank
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise ExchangeError(f"{table}, row {index}: {column} is not a number ({value!r})") from None
    if not math.isfinite(out):
        raise ExchangeError(f"{table}, row {index}: {column} is not a finite number")
    return out


def when(label: Any, table: str = "snapshots", index: int = 0) -> datetime:
    """A time label as a time."""
    try:
        return datetime.fromisoformat(str(label))
    except ValueError:
        raise ExchangeError(f"{table}, row {index}: {label!r} is not a time such as 2030-01-01 00:00") from None


def step_year(step: Row) -> int:
    """The year a step belongs to."""
    return when(step["start"], "step", 1).year


def days_in(step: Row) -> list[str]:
    """The days (YYYY-MM-DD) from the first to the last one of a step."""
    first, last = (date.fromisoformat(str(step[k])[:10]) for k in ("start", "end"))
    return [(first + timedelta(days=k)).isoformat() for k in range((last - first).days + 1)]


def runs_in(step: Row, stage: str) -> bool:
    """Whether a stage runs in the run of a step. A step that does not say has all four."""
    said = step.get("stages")
    return is_blank(said) or stage in [s.strip() for s in str(said).split(",")]


def is_optimised(step: Row, stage: str) -> bool:
    """Whether a stage of the run is solved for the least cost of the system, so nobody decides in it."""
    return stage in [s.strip() for s in str(step.get("optimised") or "").split(",")]


def hours_in_year(year: int) -> int:
    """8760, or 8784 in a leap year."""
    return 8784 if calendar.isleap(year) else 8760


def snapshot_hours(row: Row, index: int) -> float:
    """Hours of energy of a snapshot: column ``generators`` of ``snapshots``; blank = 1, as in PyPSA."""
    return number("snapshots", index, row, "generators", blank=1.0)


def window(tables: Tables, step: Row) -> list[tuple[str, float]]:
    """The snapshots of a step in order, with their hours."""
    first, last = str(step["start"]), str(step["end"])
    out = [(str(r["snapshot"]), snapshot_hours(r, i)) for i, r in enumerate(tables.get("snapshots", []), start=1)
           if first <= str(r.get("snapshot")) <= last]
    if not out:
        raise ExchangeError(f"snapshots: no row between {first} and {last}")
    return out


def market_value(tables: Tables, name: str, step: Row, choices: tuple[str, ...] = (), *, needed: bool = True) -> str | None:
    """The value of a market rule on the first day of the step: the row with the latest ``from_date`` that has come."""
    entry(name)  # a name no user is shown must not be read
    day = str(step["start"])[:10]
    best: tuple[str, int, Any] | None = None
    for i, row in enumerate(tables.get("RAGNAROK_SimMarket", []), start=1):
        if row.get("name") != name:
            continue
        since = "" if is_blank(row.get("from_date")) else str(row["from_date"])[:10]
        if since <= day and (best is None or since > best[0]):
            best = (since, i, row.get("value"))
    if best is None:
        if needed:
            raise ExchangeError(f"RAGNAROK_SimMarket: no row named {name} that holds on {day}")
        return None
    if choices and best[2] not in choices:
        raise ExchangeError(f"RAGNAROK_SimMarket, row {best[1]}: value of {name} is {best[2]!r}, not one of {', '.join(choices)}")
    return str(best[2])


def types(tables: Tables) -> dict[str, str]:
    """Actor -> type."""
    return {r["actor"]: r["type"] for r in tables.get("RAGNAROK_SimActors", [])}


def deciding(sheets: Tables, stage: str, decision: str) -> dict[str, tuple[int, Row]]:
    """Actor -> the row of ``RAGNAROK_SimRules`` it decides by; a row for its name goes before one for its type."""
    rows = {str(r.get("applies_to")): (i, r) for i, r in enumerate(sheets.get("RAGNAROK_SimRules", []), start=1)
            if r.get("stage") == stage and r.get("decision") == decision}
    out = {}
    for a in sheets.get("RAGNAROK_SimActors", []):
        row = rows.get(str(a.get("actor"))) or rows.get(str(a.get("type")))
        if row and (is_blank(row[1].get("active")) or str(row[1]["active"]).strip().lower() in ("true", "yes", "1", "1.0")):
            out[str(a.get("actor"))] = row
    return out


def is_named(value: Any, actor: str, kinds: dict[str, str]) -> bool:
    """Whether a cell that holds an actor or a type (blank = everyone) means ``actor``."""
    return is_blank(value) or value == actor or value == kinds.get(actor)


def project_of(asset: Row, projects: dict[str, Any]) -> str | None:
    """The project an asset was built from: column ``project``, else the project of the same name."""
    name = asset["asset"] if is_blank(asset.get("project")) else asset["project"]
    return name if name in projects else None


@dataclass(frozen=True)
class Plant:
    """What the settlement needs of one asset. ``table`` and ``row`` say where its values stand."""

    name: str
    actor: str
    sheet: str
    table: str
    row: int
    bus: str
    values: Row
    status: str
    mw: float


class Plants:
    """The assets of ``state_assets``, with the bus and costs from their PyPSA row or, once built, from their project."""

    def __init__(self, tables: Tables) -> None:
        self._tables = tables
        self._state = {r["asset"]: (i, r) for i, r in enumerate(tables.get("state_assets", []), start=1)}
        self._rows = {s: {str(r.get("name")): (i, r) for i, r in enumerate(tables.get(s, []), start=1)} for s in ASSET_SHEETS}
        self._projects = {r["project"]: (i, r) for i, r in enumerate(tables.get("RAGNAROK_SimProjects", []), start=1)}
        self._series: dict[str, dict[str, Row]] = {}

    def names(self) -> list[str]:
        return list(self._state)

    def get(self, name: str, asked_by: str) -> Plant:
        """One asset. ``asked_by`` names the table that mentions it."""
        if name not in self._state:
            raise ExchangeError(f"{asked_by}: {name} is not in state_assets")
        index, state = self._state[name]
        sheet = str(state["component"])
        project = project_of(state, self._projects)
        if name in self._rows.get(sheet, {}):
            table, (row, values) = sheet, self._rows[sheet][name]
        elif state.get("project") in self._rows.get(sheet, {}):  # MW being added to a line
            table, (row, values) = sheet, self._rows[sheet][state["project"]]
        elif project is not None:
            table, (row, values) = "RAGNAROK_SimProjects", self._projects[project]
        else:
            raise ExchangeError(f"state_assets, row {index}: {name} is neither in {sheet} nor a project")
        column = "bus" if "bus" in values or sheet in PLANT_SHEETS else "bus1" if sheet == "links" else "bus0"  # a link sells where it delivers
        bus = values.get(column)
        if is_blank(bus):
            raise blank_error(table, row, column)
        if sheet == "stores":  # it sells where its way out delivers; its own bus is no place of the market
            electric = {str(b.get("name")) for b in self._tables.get("buses", []) if str(b.get("carrier") or "").strip().lower() in ELECTRIC_CARRIERS}
            bus = next((r["bus1"] for r in self._tables.get("links", []) if str(r.get("bus0")) == str(bus) and str(r.get("bus1")) in electric), bus)
        return Plant(name, state["actor"], sheet, table, row, str(bus), values, state["status"],
                     number("state_assets", index, state, "mw"))

    def running_cost(self, plant: Plant, snapshot: str) -> float:
        """Currency/MWh at one snapshot: the project's ``variable_cost``, or PyPSA's ``marginal_cost`` (its series before its cell; blank = 0)."""
        if plant.table == "RAGNAROK_SimProjects":
            return number(plant.table, plant.row, plant.values, "variable_cost")
        sheet = f"{plant.sheet}-marginal_cost"
        if self._tables.get(sheet) and plant.name in self._tables[sheet][0]:
            if sheet not in self._series:
                self._series[sheet] = {str(r["snapshot"]): r for r in self._tables[sheet]}
            row = self._series[sheet].get(snapshot)
            if row is None:
                raise ExchangeError(f"{sheet}: no row for {snapshot}")
            return number(f"{sheet} ({snapshot})", 1, row, plant.name)
        return number(plant.table, plant.row, plant.values, "marginal_cost", blank=0.0)

    def fixed_cost(self, plant: Plant) -> float:
        """Currency/MW/year: the project's ``fixed_cost``, or that of the row as a closing is decided on: ``fom_cost``, else ``retirement_fixed_cost`` (blank = 0)."""
        if plant.table == "RAGNAROK_SimProjects":
            return number(plant.table, plant.row, plant.values, "fixed_cost")
        return number(plant.table, plant.row, plant.values, cost_column(plant.values) or FOM_COLUMN, blank=0.0)

    def project(self, name: str) -> tuple[int, Row] | None:
        """Row number and row of the project an asset was built from."""
        found = project_of(self._state[name][1], self._projects)
        return None if found is None else self._projects[found]


def listed_numbers(value: Any, where: str, low: int, high: int) -> set[int]:
    """``12,1-3`` as numbers; blank = all of them."""
    if is_blank(value):
        return set(range(low, high + 1))
    out: set[int] = set()
    text = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    for part in text.split(","):
        first, dash, last = part.strip().partition("-")
        try:
            a, b = int(first), int(last if dash else first)
        except ValueError:
            raise ExchangeError(f"{where}: {value!r} is not a list like 12,1-3") from None
        if not (low <= a <= high and low <= b <= high):
            raise ExchangeError(f"{where}: {value!r} is not within {low}-{high}")
        out |= set(range(a, b + 1)) if a <= b else {*range(a, high + 1), *range(low, b + 1)}
    return out


def index_rows(rows: list[Row], *keys: str) -> dict[tuple[Any, ...], tuple[int, Row]]:
    """Rows by the values of ``keys``, with their row number."""
    return {tuple(r.get(k) for k in keys): (i, r) for i, r in enumerate(rows, start=1)}
