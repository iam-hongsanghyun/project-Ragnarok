"""What a run carries from one step to the next, and what it begins with.

A project sheet ``RAGNAROK_Sim_<table>`` states an opening table, such as ``RAGNAROK_Sim_state_accounts``. Without one a state begins empty,
except ``state_assets``, which is made from the component sheets.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .seen import empty_past

electric_names = use("utils.electric_names")
ExchangeError = use("exchange.ExchangeError")
check = use("exchange.check")
definitions = use("exchange.definitions")
is_blank = use("exchange.is_blank")
ASSET_SHEETS = use("exchange.ASSET_SHEETS")
PLANT_SHEETS = use("exchange.PLANT_SHEETS")
blank_error = use("exchange.blank_error")
number = use("exchange.number")
end_year = use("retirement_app.end_year")
AGE = use("retirement_app.AGE")
STATED = use("retirement_app.STATED")
_as_bool = use("network_engine._as_bool")
RULE_COLUMN = use("retirement_app.RULE_COLUMN")

OPENING = "RAGNAROK_Sim_"
#: Sheets that decisions change: a run has its own copy.
BOOKS = ("RAGNAROK_SimDemands", "RAGNAROK_SimSites", "RAGNAROK_SimContracts")
_CAPACITY = {"generators": "p_nom", "storage_units": "p_nom", "links": "p_nom", "lines": "s_nom", "transformers": "s_nom"}


def state_tables() -> list[str]:
    """Names of the tables that are kept between steps."""
    return [name for name, table in definitions().items() if table["part"] == "state"]


def opening_rows(sheets: Tables, name: str) -> list[Row]:
    """The user's opening rows of a table, checked. Rows and cells with nothing in them are left out."""
    rows = [{k: v for k, v in r.items() if not is_blank(v)} for r in sheets.get(OPENING + name, [])]
    rows = [r for r in rows if r]
    try:
        check(name, rows)
    except ExchangeError as exc:
        raise ExchangeError(f"{OPENING}{exc}") from None
    return rows


def _is_off(row: Row) -> bool:
    return not _as_bool(row.get("active"), True)


def _electric(sheets: Tables) -> set[str]:
    carrier = {str(b.get("name")): "" if is_blank(b.get("carrier")) else str(b["carrier"]).strip().lower() for b in sheets.get("buses", [])}
    return electric_names(carrier)


def plant_links(sheets: Tables) -> set[str]:
    """Links that are plants: from a fuel bus to an electric one. The others are the grid, or the way in and out of a store."""
    electric, stored = _electric(sheets), {str(s.get("bus")) for s in sheets.get("stores", [])}
    return {str(r.get("name")) for r in sheets.get("links", []) if str(r.get("bus1")) in electric and str(r.get("bus0")) not in electric | stored}


def _end(row: Row) -> Row:
    """The year in which a plant closes: ``retire_year`` of its row, else by its age. One without a ``build_year`` has no known age."""
    if not is_blank(row.get("retire_year")):
        try:
            return {"retire_year": int(float(row["retire_year"])), RULE_COLUMN: STATED}
        except (TypeError, ValueError):
            raise ExchangeError(f"{row.get('name')}: retire_year is {row['retire_year']!r}, not a year") from None
    end = None if is_blank(row.get("build_year")) else end_year(row)
    return {} if end is None else {"retire_year": math.ceil(end), RULE_COLUMN: AGE}


def assets_of(sheets: Tables) -> list[Row]:
    """``state_assets`` at the start: every plant of the model, running, with its ``owner``, and the lines and links that have an owner.

    A link from a fuel to an electric bus is a plant and needs one. A supply of fuel sells no electricity: it needs none, and with one it is still no
    plant its owner makes offers for. A row with ``build_year`` and ``lifetime`` closes at the end of its life (:mod:`backend.app.retirement.age`), one with
    ``retire_year`` on the first day of that year whatever its age.
    """
    out: list[Row] = []
    electric, burners = _electric(sheets), plant_links(sheets)
    for sheet in ASSET_SHEETS:
        for i, r in enumerate(sheets.get(sheet, []), start=1):
            if is_blank(r.get("name")) or _is_off(r):
                continue
            if sheet == "generators" and str(r.get("bus")) not in electric:
                continue
            if is_blank(r.get("owner")):
                burns = sheet == "links" and str(r["name"]) in burners
                sells = sheet in PLANT_SHEETS and (sheet == "stores" or str(r.get("bus")) in electric)
                if burns or sells:
                    raise blank_error(sheet, i, "owner", f"the actor that owns {r['name']}")
                continue
            if sheet == "stores":
                raise ExchangeError(f"stores, row {i}: a store has no MW of its own; state {r['name']} in {OPENING}state_assets")
            out.append({"asset": str(r["name"]), "component": sheet, "actor": r["owner"], "status": "running",
                        "mw": number(sheet, i, r, _CAPACITY[sheet], blank=0.0), **_end(r)})
    check("state_assets", out)
    return out


def opening(sheets: Tables) -> dict[str, Any]:
    """The state before the first step."""
    tables = {name: opening_rows(sheets, name) for name in state_tables()}
    if not tables["state_assets"]:
        tables["state_assets"] = assets_of(sheets)
    return {
        "next": 0, "tables": tables, "books": {b: copy.deepcopy(sheets.get(b, [])) for b in BOOKS},
        "monthly": {}, "standing": [], "short": [], "past": empty_past(), "notes": [],
    }


def merge_memory(kept: list[Row], changed: list[Row]) -> list[Row]:
    """The memory of the actors with the changed rows in it."""
    def key(r: Row) -> tuple[Any, ...]:
        return (r["actor"], r["decision"], r["name"], None if is_blank(r.get("item")) else r["item"])

    rows = {key(r): r for r in kept} | {key(r): r for r in changed}
    return list(rows.values())
