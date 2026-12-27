"""``GET /api/market/runs/{run}/statement``: what every actor and parent company received, paid and has, by year."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry.table import use

from .statement import statements

END = use("market_clock.END")
RunError = use("market_clock.RunError")
RunStore = use("market_clock.RunStore")

#: Said where a statement is not whole because of the stages of the run.
NO_DAYS = ("ST did not run, so no day was dispatched and no company has an income. Only the yearly payments of LT are here (fixed cost, building, loans); "
           "interest of the account debt and closing balances are not worked out")
NOTHING_PAID = "Neither LT nor ST ran, so nothing was paid"

router = APIRouter(prefix="/api/market", tags=["market"])


@router.get("/runs/{run}/statement")
def read_statement(run: str, year: int | None = None, actor: str | None = None) -> dict[str, Any]:
    """The statements of a year (blank: the last one that has payments), of one actor or parent company or of all.

    Without ST a run has no income: the statements then hold the yearly payments of LT only, no closing balance, and ``note`` says so.
    ``retired``: the plants that closed in the year, with the rule and the fixed cost per year that ends.
    """
    try:
        store = RunStore(run)
        stages = store.stages()
        days, about = "ST" in stages, {"stages": list(stages), "note": None if "ST" in stages else NO_DAYS if "LT" in stages else NOTHING_PAID}
        years = sorted({s["year"] for s in store.steps() if s["stage"] == END or (days and s["stage"] == "ST")}) if {"LT", "ST"} & set(stages) else []
        if not years:
            return {"run": run, "years": [], "year": None, "closed": False, "actors": [], "parents": [], "retired": [], **about}
        year = years[-1] if year is None else year
        if year not in years:
            raise HTTPException(404, f"{run} has no payments in {year}; it has {', '.join(map(str, years))}")
        opening, closing = store.state(f"open:{year:04d}") or {}, store.state(f"close:{year:04d}")
        last = closing or (store.state() or {}).get("tables", {})
        found = statements(store.sheets()["RAGNAROK_SimActors"], store.payments(year), opening.get("state_accounts"), last.get("state_accounts") if days else None)
        retired = store.page("retirements", 0, -1, {"time": year})["rows"]  # -1: all of them
    except RunError as exc:
        raise HTTPException(404, str(exc)) from exc
    if actor is not None:
        members = {m for s in found["parents"] if s["actor"] == actor for m in s["members"]} | {actor}
        retired = [r for r in retired if r["actor"] in members]
        found = {k: [s for s in rows if s["actor"] == actor] for k, rows in found.items()}
        if not any(found.values()):
            raise HTTPException(404, f"no actor {actor!r}")
    return {"run": run, "years": years, "year": year, "closed": closing is not None, **found, "retired": retired, **about}
