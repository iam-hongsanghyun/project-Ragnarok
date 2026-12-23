"""``GET /api/market/runs/{run}/statement``: what every actor and parent company received, paid and has, by year."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ..market_clock.store import RunError, RunStore
from .statement import statements

router = APIRouter(prefix="/api/market", tags=["market"])


@router.get("/runs/{run}/statement")
def read_statement(run: str, year: int | None = None, actor: str | None = None) -> dict[str, Any]:
    """The statements of a year (blank: the last one that has payments), of one actor or parent company or of all."""
    try:
        store = RunStore(run)
        years = sorted({s["year"] for s in store.steps() if s["stage"] == "ST"})
        if not years:
            return {"run": run, "years": [], "year": None, "closed": False, "actors": [], "parents": []}
        year = years[-1] if year is None else year
        if year not in years:
            raise HTTPException(404, f"{run} has no payments in {year}; it has {', '.join(map(str, years))}")
        opening, closing = store.state(f"open:{year:04d}") or {}, store.state(f"close:{year:04d}")
        last = closing or (store.state() or {}).get("tables", {})
        found = statements(store.sheets()["RAGNAROK_SimActors"], store.payments(year), opening.get("state_accounts"), last.get("state_accounts"))
    except RunError as exc:
        raise HTTPException(404, str(exc)) from exc
    if actor is not None:
        found = {k: [s for s in rows if s["actor"] == actor] for k, rows in found.items()}
        if not any(found.values()):
            raise HTTPException(404, f"no actor {actor!r}")
    return {"run": run, "years": years, "year": year, "closed": closing is not None, **found}
