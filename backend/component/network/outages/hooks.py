"""Outages of the network: lines, transformers, and links between two electric buses."""
from __future__ import annotations

from backend.app.hook_registry.table import use

parts = use("outages_app.parts")

parts.register(parts.Part(
    key="network",
    sheets=("lines", "transformers", "links"),
    owns=lambda assets, sheet, row: sheet != "links" or assets.between_electric(row),
    settings=(*parts.SAMPLING, *parts.PLACING),
    note="Lines and transformers have no outage rate and no maintenance: they are always there. The N-1 study takes each one out in turn, without a rate. "
         "A link between two electric buses (a DC line) fails only when it states a rate, and can have maintenance.",
))
