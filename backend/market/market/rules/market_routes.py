"""``GET /api/market/rules``: the rules of the market, with their choices and what the project states. Nothing is written."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from . import market_view

model_store = use("session.model_store")

router = APIRouter(prefix="/api/market/rules", tags=["market"])


def project_sheets(session: str) -> Tables:
    """The project's sheets without its series, none of which a rule is stated in; empty where there is no project yet."""
    return model_store.load_full_model(session, static_only=True) or {}


@router.get("")
def get_market(session_id: str = "default") -> dict[str, Any]:
    """Every name the market's rules may have, with its choices, and what the project states."""
    return market_view.market(project_sheets(session_id))
