"""Outages and maintenance of storage: storage units, stores, and the links that charge and discharge a store."""
from __future__ import annotations

from backend.app.hook_registry.table import use

parts = use("outages_app.parts")

parts.register(parts.Part(
    key="storage",
    sheets=("storage_units", "stores", "links"),
    owns=lambda assets, sheet, row: sheet != "links" or assets.of_store(row),
    settings=(*parts.SAMPLING, *parts.PLACING),
    note="Storage units and stores have no outage rate and no maintenance. The links that charge and discharge a store fail only when they state a rate, "
         "and can have maintenance; LOLE in PASA does not count their outages.",
))
