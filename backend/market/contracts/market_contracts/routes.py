"""``/api/market/contracts``: contracts, offers, obligations and certificates, an edit of their sheets, and who would sign a ppa with whom. Nothing is written."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.session import model_store
from backend.app.exchange import Tables
from backend.structure.stages.market_clock import settings as run_settings
from backend.structure.stages.market_clock.state import opening
from . import edit, view
from .matching import match, ranges
from .ranges import Pair

router = APIRouter(prefix="/api/market/contracts", tags=["market"])

_SHEETS = "Rows used in place of the project's sheets of the same name, as the screen has them now."
_PROFILES = "generators-p_max_pu"
_ALL_ROWS = 10_000_000


class ContractsRequest(BaseModel):
    sessionId: str = "default"
    year: int | None = Field(None, description="Year the obligations are checked for; blank = the first year of the run settings.")
    sheets: Tables = Field({}, description=_SHEETS)


class PlanRequest(BaseModel):
    sessionId: str = "default"
    kind: Literal["state", "remove", "sign"] = Field(..., description="state: cells of a row, new or there already. remove: a row. sign: contracts that were found, added to the contracts.")
    choice: dict[str, Any] = Field(..., description="state: sheet, values, row (blank = the row with the same key, or a new one). remove: sheet, row. sign: contracts.")
    sheets: Tables = Field({}, description=_SHEETS)


class PartnersRequest(BaseModel):
    sessionId: str = "default"
    year: int | None = Field(None, description="Year of the decision; blank = the first year of the run settings.")
    policy: str | None = Field(None, description="Policy set the sellers decide under; blank = none, null = that of the run settings.")
    offers: list[str] = Field([], description="Names in RAGNAROK_SimPpaOffers; blank = all.")
    sheets: Tables = Field({}, description=_SHEETS)


def _tables(session: str, given: Tables) -> Tables:
    """The project's sheets without its series, with the given ones in their place."""
    return {**(model_store.load_full_model(session, static_only=True) or {}), **given}


def _year(session: str, year: int | None) -> int | None:
    return year if year is not None else run_settings.stored(model_store.get_app_state(session)).get("fromYear")


@router.post("")
def get_contracts(body: ContractsRequest) -> dict[str, Any]:
    """The five sheets with the meaning of their columns, their rows with what is wrong in each, and the rules of the market they need."""
    try:
        return view.contracts(_tables(body.sessionId, body.sheets), _year(body.sessionId, body.year))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/plan")
def plan(body: PlanRequest) -> dict[str, Any]:
    """An edit as the operations on the sheet (``ops`` for ``PATCH /api/session/sheet/{name}``), with each row before and after. Nothing is changed."""
    try:
        return edit.KIND[body.kind](_tables(body.sessionId, body.sheets), body.choice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _said(pair: Pair) -> dict[str, Any]:
    return asdict(pair) | {"fits": pair.fits, "gain": pair.gain}


@router.post("/partners")
def partners(body: PartnersRequest) -> dict[str, Any]:
    """The price range of every pair in a year, and the contracts that would be signed. ``why_none``: why nothing is signed although pairs are judged."""
    try:
        tables, year = _tables(body.sessionId, body.sheets), _year(body.sessionId, body.year)
        if year is None:
            raise HTTPException(422, "year is blank, and the run settings have no fromYear")
        if not tables.get("RAGNAROK_SimPpaOffers"):
            raise HTTPException(422, "RAGNAROK_SimPpaOffers has no rows: state who may sign a PPA with whom first")
        if _PROFILES not in tables:
            page = model_store.get_sheet_page(body.sessionId, _PROFILES, 0, _ALL_ROWS) or {}
            tables[_PROFILES] = [dict(r) for r in page.get("rows") or []]
        policy = body.policy if body.policy is not None else str(run_settings.stored(model_store.get_app_state(body.sessionId)).get("policy") or "")
        # Prices and dispatch of a project are those of a run, so without one a price outlook has to be stated.
        tables |= {k: v for k, v in opening(tables)["tables"].items() if k not in tables or k == "state_assets"}
        said: dict[str, Any] = {"year": year, "policy": policy}
        if not any(r.get("name") == "ppa_price_rule" for r in tables.get(view.MARKET) or []):
            pairs = ranges(tables, year, policy, only=body.offers)
            return said | {"pairs": [_said(p) for p in pairs], "signed": [], "missing": [p.why for p in pairs if p.missing],
                           "why_none": f"{view.MARKET}: no row named ppa_price_rule, so no price is chosen"}
        found = match(tables, year, policy, only=body.offers)
        return said | {"pairs": [_said(p) for p in found.pairs], "missing": found.missing, "why_none": None,
                       "signed": [{"contract": s.contract, "lowest": s.pair.lowest and s.pair.lowest.price, "highest": s.pair.highest and s.pair.highest.price, "mwh": s.pair.mwh, "gain": s.pair.gain}
                                  for s in found.signed]}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
