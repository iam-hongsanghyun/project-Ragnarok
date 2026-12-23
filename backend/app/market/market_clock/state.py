"""What a run carries from one step to the next, and what it begins with.

A project sheet ``RAGNAROK_Sim_<table>`` states an opening table, such as ``RAGNAROK_Sim_state_accounts``. Without one a state begins empty,
except ``state_assets``, which is made from the component sheets.
"""

from __future__ import annotations

import copy
from typing import Any

from ..exchange import ExchangeError, Row, Tables, check, definitions, is_blank
from ..exchange.lookups import ASSET_SHEETS, PLANT_SHEETS, blank_error, number
from .seen import empty_past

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
    return str(row.get("active", "")).strip().lower() in ("false", "0", "0.0")


def assets_of(sheets: Tables) -> list[Row]:
    """``state_assets`` at the start: every plant of the model, running, with its ``owner``, and the lines and links that have an owner."""
    out: list[Row] = []
    for sheet in ASSET_SHEETS:
        for i, r in enumerate(sheets.get(sheet, []), start=1):
            if is_blank(r.get("name")) or _is_off(r):
                continue
            if is_blank(r.get("owner")):
                if sheet in PLANT_SHEETS:
                    raise blank_error(sheet, i, "owner", f"the actor that owns {r['name']}")
                continue
            if sheet == "stores":
                raise ExchangeError(f"stores, row {i}: a store has no MW of its own; state {r['name']} in {OPENING}state_assets")
            out.append({"asset": str(r["name"]), "component": sheet, "actor": r["owner"], "status": "running",
                        "mw": number(sheet, i, r, _CAPACITY[sheet], blank=0.0)})
    check("state_assets", out)
    return out


def opening(sheets: Tables) -> dict[str, Any]:
    """The state before the first step."""
    tables = {name: opening_rows(sheets, name) for name in state_tables()}
    if not tables["state_assets"]:
        tables["state_assets"] = assets_of(sheets)
    return {
        "next": 0, "tables": tables, "books": {b: copy.deepcopy(sheets.get(b, [])) for b in BOOKS},
        "monthly": {}, "standing": [], "past": empty_past(), "notes": [],
    }


def merge_memory(kept: list[Row], changed: list[Row]) -> list[Row]:
    """The memory of the actors with the changed rows in it."""
    def key(r: Row) -> tuple[Any, ...]:
        return (r["actor"], r["decision"], r["name"], None if is_blank(r.get("item")) else r["item"])

    rows = {key(r): r for r in kept} | {key(r): r for r in changed}
    return list(rows.values())
