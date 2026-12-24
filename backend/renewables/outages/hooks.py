"""Outages and maintenance of wind and solar generators."""
from __future__ import annotations

from backend.app.hook_registry.table import use

parts = use("outages_app.parts")
is_variable_renewable = use("utils.is_variable_renewable")

parts.register(parts.Part(
    key="renewables",
    sheets=("generators",),
    owns=lambda _assets, _sheet, row: is_variable_renewable(str(row.get("carrier") or "")),
    fails=lambda _assets, _sheet, _row: parts.NEVER,
    settings=parts.PLACING,
    note="Wind and solar have no random outages: a lower availability belongs in p_max_pu. They can have maintenance. Zeros in p_max_pu are weather and "
         "count as an outage only with maintenance_source = series.",
))
