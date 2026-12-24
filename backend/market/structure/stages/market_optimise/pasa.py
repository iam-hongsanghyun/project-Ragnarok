r"""PASA optimised: the maintenance of the whole system placed by the chain, for the fleet of the year whoever built it, and what is short after it.

The placement is that of :mod:`backend.app.outages.maintenance` (equations there and in :mod:`backend.app.outages.pasa`). What it places becomes ``outage``
decisions, so MT and the days of ST obey it whether they are optimised or simulated. The shortage is measured by :mod:`backend.market.structure.stages.market_pasa`, as after a simulated PASA.

Nothing is built or kept to end a shortage: the companies decide LT, or an optimised LT has decided already. The shortage is reported.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.market.structure.stages import market_pasa
from backend.app.exchange import Row, Tables
from backend.market.structure.stages.market_dispatch import settings as day_rules
from backend.market.structure.stages.market_dispatch.window import Window, of_step
from backend.market.structure.stages.chain import settings as chain_settings

from . import notes
from .sheets import COMPONENTS, chain_values, solved

ExchangeError = use("exchange.ExchangeError")
check = use("exchange.check")
is_blank = use("exchange.is_blank")
maintenance = use("outages_app.maintenance")
schedule = use("outages_app.maintenance_schedule")

_DAY = pd.Timedelta(days=1)


def pasa(tables: Tables, step: Row, settings: Mapping[str, Any] | None = None) -> Tables:
    """Place the maintenance that nobody has dated, and measure the shortage with it.

    Args:
        tables: the project's sheets of the step, ``state_assets`` after the decisions of LT, and ``decisions`` with the outages decided before.
        step: any stretch of time. A need (``maintenance_events`` of ``maintenance_duration``) is that of a calendar year, so every year of the step is placed for itself.
        settings: settings of the chain by name (``placeMethod``, ``placeSeconds``, ...) over those of the project.

    Returns:
        ``decisions``: the new outages, one row per outage and month, ``time`` = first day/last day. Outages decided before are not repeated.
        ``pasa``: the rows of :func:`backend.market.structure.stages.market_pasa.run` with old and new outages. ``state_memory``: notes.

    Raises:
        ExchangeError: a value is missing or wrong, or an outage has no place; the text names the units and the limits.
    """
    window = of_step(tables, step, 0.0)
    values = chain_settings.to_settings(chain_values(tables, settings))
    placed: list[Row] = []
    texts: list[str] = []
    for year in dict.fromkeys(window.day.year):
        days = [t for t, at in zip(window.day_labels, window.day, strict=True) if at.year == year]
        part = {**step, "start": days[0], "end": days[-1]}
        rows, said = _place(tables, part, of_step(tables, part, 0.0), values, int(year))
        placed += rows
        texts += said
    check("decisions", placed)
    short = market_pasa.run({**tables, "decisions": [*(tables.get("decisions") or []), *placed]}, step)
    if any(r["value"] > 0 for r in short):
        texts.append("Load cannot be served in every hour with these outages. Optimised PASA places maintenance only: it builds nothing and postpones no closure.")
    return {"decisions": placed, "pasa": short, "state_memory": notes.rows("PASA", step, texts)}


def _place(tables: Tables, step: Row, window: Window, settings: Any, year: int) -> tuple[list[Row], list[str]]:
    decided = [d for d in tables.get("decisions") or [] if d["kind"] != "outage" or str(d["time"])[:4] == str(year)]  # the need of another year is another need
    model, state = solved({**tables, "decisions": decided}, step, window)
    for sheet in (s for s in COMPONENTS if model.get(s)):  # storage and series of plants that do not run stay behind in no sheet
        names = {str(r["name"]) for r in model[sheet]}
        for series in [k for k in model if k.startswith(f"{sheet}-") and not k.endswith("-pw")]:
            model[series] = [{k: v for k, v in r.items() if k in names or k == "snapshot"} for r in model[series]]
    options: dict[str, Any] = {}
    if reserve := day_rules.read(tables.get("RAGNAROK_SimMarket") or [], window.day[0], priced=False).reserve:
        options["reserveConfig"] = reserve
    before = {_key(o.row()) for o in schedule.read(model)}
    try:
        plan = maintenance.make(model, settings, keep_placed=True, options=options)
    except HTTPException as exc:
        raise ExchangeError(f"PASA, maintenance of {year}: {exc.detail}") from exc
    held = {(str(r["component"]), str(r["asset"])): r for r in state}
    out: list[Row] = []
    for row in (r for r in plan["rows"] if _key(r) not in before):
        where = (str(row["component"]), str(row["name"]))
        if is_blank(row["start"]):
            reason = next((u["reason"] for u in plan["units"] if (u["component"], u["name"]) == where), "")
            raise ExchangeError(f"{where[0]} ({where[1]}): maintainable is on, but there is nothing to place ({reason}), and the days would not know it. "
                                f"Set maintainable to false in {where[0]}")
        if where not in held:
            raise ExchangeError(f"state_assets: no row for {where[1]} ({where[0]}), which needs maintenance")
        out += _decisions(row, held[where], step, plan["method"])
    said = [str(x) for x in plan["notes"]]
    built = [str(r["asset"]) for r in state if r["status"] == "running" and not is_blank(r.get("project")) and (str(r["component"]), str(r["asset"])) not in
             {(s, str(x.get("name"))) for s in schedule.COMPONENTS for x in tables.get(s) or []}]
    if built:
        said.append(f"{', '.join(built)}: built from a project, for which no maintenance need can be stated. It has no outage unless its owner decides one.")
    return out, said


def _key(row: Row) -> tuple[Any, ...]:
    return tuple(row.get(k) for k in ("component", "name", "start", "end", "source"))


def _decisions(row: Row, asset: Row, step: Row, method: str) -> list[Row]:
    """An outage as decisions of the owner, cut at the ends of the months, by which the clock finds them."""
    first, last = pd.Timestamp(row["start"]), pd.Timestamp(row["end"])
    out = []
    while first <= last:
        end = min(last, first + pd.offsets.MonthEnd(0))
        out.append({
            "step": step["step"], "actor": asset["actor"], "kind": "outage", "subject": asset["asset"], "time": f"{first:%Y-%m-%d}/{end:%Y-%m-%d}",
            "quantity": float(asset["mw"]) * float(row["share_out"]), "unit": "MW", "reason": f"maintenance placed for the whole system ({method})",
        })
        first = end + _DAY
    return out
