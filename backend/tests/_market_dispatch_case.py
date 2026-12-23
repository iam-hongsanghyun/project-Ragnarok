"""Small models for the tests of a market day, solved by hand in the tests."""

from __future__ import annotations

from typing import Any

import pandas as pd

from backend.app.market.exchange import Row, Tables


def labels(hours: int, start: str = "2030-01-01", step: int = 1) -> list[str]:
    return [t.strftime("%Y-%m-%d %H:%M") for t in pd.date_range(start, periods=hours, freq=f"{step}h")]


def step_of(day: int = 0, start: str = "2030-01-01", hours: int = 24, step: int = 1, **more: Any) -> Row:
    first = pd.Timestamp(start) + pd.Timedelta(days=day)
    last = first + pd.Timedelta(hours=hours - step)
    return {"step": day + 1, "stage": "ST", "start": f"{first:%Y-%m-%d %H:%M}", "end": f"{last:%Y-%m-%d %H:%M}", "run": "test", "seed": 1, **more}


def assets(sheets: dict[str, list[Row]]) -> list[Row]:
    out = []
    for sheet, column in (("generators", "p_nom"), ("storage_units", "p_nom"), ("stores", "e_nom")):
        out += [{"asset": r["name"], "component": sheet, "actor": r.get("owner", "Gen"), "status": "running", "mw": r[column]} for r in sheets.get(sheet, [])]
    return out


def case(load: dict[str, list[float]], generators: list[Row], market: dict[str, Any] | None = None, **sheets: Any) -> Tables:
    """A model with one fixed load per bus. ``load``: bus -> MW by hour."""
    hours = len(next(iter(load.values())))
    times = labels(hours)
    tables: Tables = {
        "snapshots": [{"snapshot": t} for t in times], "buses": [{"name": b, "carrier": "AC"} for b in load],
        "generators": [{"bus": next(iter(load)), "carrier": "gas", **g} for g in generators],
        "loads": [{"name": f"use {b}", "bus": b} for b in load],
        "loads-p_set": [{"snapshot": t, **{f"use {b}": mw[i] for b, mw in load.items()}} for i, t in enumerate(times)],
        "RAGNAROK_SimMarket": [{"name": k, "value": v} for k, v in {"price_rule": "uniform", **(market or {})}.items()],
        **sheets,
    }
    tables["state_assets"] = assets(tables)
    return tables


def by(rows: list[Row], column: str, key: str = "asset") -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for r in rows:
        out.setdefault(str(r[key]), []).append(r.get(column))
    return out


def smp(tables: Tables) -> list[float]:
    return [r["value"] for r in tables["prices"] if r["name"] == "smp"]
