"""Gives the room by part (``backend/app/expansion_view``) what the market simulation limits."""
from __future__ import annotations

from backend.app.expansion.parts import MarketRoom, register_market
from backend.structure.stages.market_clock import settings

from . import projects, view

register_market(MarketRoom(first_year=lambda state: settings.stored(state).get("fromYear"), projects=projects.by_part, carriers=projects.parts_of_carriers, limits=view.limits))
