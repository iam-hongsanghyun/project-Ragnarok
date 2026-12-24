"""Gives the room by part (``backend/app/expansion_view``) what the market simulation limits."""
from __future__ import annotations

from backend.app.hook_registry.table import use

from . import projects, view

MarketRoom = use("expansion_app.MarketRoom")
register_market = use("expansion_app.register_market")
settings = use("market_clock.settings")

register_market(MarketRoom(first_year=lambda state: settings.stored(state).get("fromYear"), projects=projects.by_part, carriers=projects.parts_of_carriers, limits=view.limits))
