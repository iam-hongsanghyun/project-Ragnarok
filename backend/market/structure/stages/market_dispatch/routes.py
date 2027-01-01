"""``POST /api/market/dispatch`` - try one day of the market on the model of the session. Nothing is written."""

from __future__ import annotations

from typing import Any

import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .day import Day, solve_day
from .demand import in_mw
from .settings import date_of

model_store = use("session.model_store")
refuse_while_off = use("options.refuse_while_off")
refuse_unknown_tables = use("exchange.refuse_unknown_tables")
refuse_unknown_set = use("support.refuse_unknown_set")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
parse_snapshot_labels = use("utils.parse_snapshot_labels")

router = APIRouter(prefix="/api/market/dispatch", tags=["market"])

#: A project states the opening of a state table in a sheet with this prefix.
_OPENING = "RAGNAROK_Sim_"
_SIZE = {"generators": "p_nom", "storage_units": "p_nom", "stores": "e_nom", "links": "p_nom"}


class DispatchRequest(BaseModel):
    sessionId: str = "default"
    day: str = Field(..., description="Date of the day, as in the snapshots: 2030-01-01.")
    policy: str = Field("", description="Name in RAGNAROK_SimPolicies, for its carbon price; blank = none.")
    compareRules: bool = Field(False, description="Solve once more without the must-run rules, to know what they cost.")
    tables: Tables = Field({}, description="Tables used instead of the sheets of the same name, to try values without saving them: also decisions, state_assets, state_operation.")


def first_assets(tables: Tables) -> list[Row]:
    """``state_assets`` of a trial: every plant of the sheets runs at its size, links that turn a fuel into electricity too. Other links are the grid."""
    from ..market_clock.state import plant_links  # the clock imports the dispatch

    out, burners = [], plant_links(tables)
    for sheet, size in _SIZE.items():
        for r in tables.get(sheet) or []:
            if is_blank(r.get("name")) or (sheet == "links" and str(r["name"]) not in burners) or str(r.get("active", "")).strip().lower() in ("false", "0", "0.0"):
                continue
            out.append({
                "asset": str(r["name"]), "component": sheet, "actor": "-" if is_blank(r.get("owner")) else r["owner"], "status": "running",
                "mw": 0.0 if is_blank(r.get(size)) else r[size],
            })
    return out


def step_of_day(tables: Tables, day: str) -> Row:
    """The row of the table ``step`` for a date of the snapshots."""
    date = date_of(day, "day").normalize()
    labels = [r["snapshot"] for r in tables.get("snapshots") or [] if not is_blank(r.get("snapshot"))]
    if not labels:
        raise ExchangeError("snapshots: the model has none")
    on_day = [labels[i] for i in (parse_snapshot_labels([str(v) for v in labels]).normalize() == date).nonzero()[0]]
    if not on_day:
        raise ExchangeError(f"day: the snapshots have no {date.date()}; they run from {labels[0]} to {labels[-1]}")
    return {"step": 1, "stage": "ST", "start": on_day[0], "end": on_day[-1], "run": "trial", "seed": 0}


def assets_of_day(day: Day) -> list[Row]:
    """The day by asset: energy at the market schedule and in the actual dispatch, what it cost, and the rules that held it."""
    frame = pd.DataFrame(day.tables["dispatch"])
    if frame.empty:
        return []
    w = pd.Series(day.hours, index=day.labels)
    hours = frame["snapshot"].map(w)
    frame["market_mwh"], frame["mwh"] = frame["market_mw"] * hours, frame["mw"] * hours
    frame["energy_cost"] = frame["mw"].clip(lower=0) * hours * frame.get("cost", 0.0)
    out = []
    for asset, rows in frame.groupby("asset", sort=False):
        row: Row = {"asset": asset, **{k: round(float(rows[k].sum()), 6) for k in ("market_mwh", "mwh", "energy_cost")}}
        if "commitment_cost" in rows and rows["commitment_cost"].notna().any():
            row["commitment_cost"] = round(float(rows["commitment_cost"].sum()), 6)
        if "rule" in rows and (rules := list(dict.fromkeys(rows["rule"].dropna()))):
            row["rules"] = rules
        out.append(row)
    return out


@router.post("")
def try_day(req: DispatchRequest) -> dict[str, Any]:
    """Dispatch without and with the grid, prices and shortage of one day, from the model as it is and the given tables."""
    refuse_while_off(req.sessionId, "actor-market-stages")
    model = model_store.load_full_model(req.sessionId) or {}
    if not model and not req.tables:
        raise HTTPException(409, f"No model in session {req.sessionId!r}.")
    tables: Tables = {k: v for k, v in model.items() if isinstance(v, list)}
    for state in ("state_assets", "state_operation"):
        if tables.get(_OPENING + state):
            tables[state] = tables[_OPENING + state]
    try:
        refuse_unknown_tables(req.tables, tables)
        tables |= req.tables
        refuse_unknown_set(tables, req.policy)
        step = {**step_of_day(tables, req.day), **({"policy": req.policy} if req.policy else {})}
        if not tables.get("state_assets"):
            tables["state_assets"] = first_assets(tables)
        tables["decisions"] = [{"step": 1, **in_mw(r)} for r in tables.get("decisions") or []]
        day = solve_day(tables, step, compare_rules=req.compareRules)
    except ValueError as exc:  # a missing or unfitting value: the text names table, row and column
        raise HTTPException(422, str(exc)) from exc
    return {
        "day": req.day, "price_rule": day.price_rule, "assets": assets_of_day(day), "tables": day.tables, "flows": day.flows, "costs": day.costs,
        "rule_cost": day.rule_cost, "market_fits": day.market_fits, "notes": day.notes, "seconds": day.seconds,
    }
