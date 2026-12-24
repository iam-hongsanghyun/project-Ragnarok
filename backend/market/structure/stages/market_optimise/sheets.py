"""The project's sheets for the solved rows of a step, with the fleet, the outages, the load and the storage levels the run has reached.

The sheets are put together by the dispatch of a day (:func:`backend.market.structure.stages.market_dispatch.supply.sheets_of`), so an optimised stage and a simulated day mean
the same plants. This file only takes off what the chain does not want: the rows beside the solved ones and what does not run.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.app.exchange import Row, Tables
from backend.market.structure.stages.market_dispatch.supply import PLANTS, sheets_of
from backend.market.structure.stages.market_dispatch.window import Window
from backend.market.structure.stages.chain import settings as chain_settings

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
_as_bool = use("network_engine._as_bool")

COMPONENTS = (*PLANTS, "links", "lines", "transformers", "processes")

#: The settings of the chain each optimised stage reads. LT reads none: its own are in the sheet ``RAGNAROK_SimBaseline``.
#: ``inflowScenarios`` of MT must be ``off`` (:func:`.mt.chosen`).
CHAIN_SETTINGS: dict[str, tuple[str, ...]] = {
    "LT": (),
    "PASA": ("placeMethod", "placeSeconds", "zeroRunHours", "pasaReserve"),
    "MT": ("stepHours", "commitment", "minStorageHours", "cascadePlans", "inflowScenarios", "method", "band"),
    "ST": ("method", "band", "priceFloor", "priceCapShare"),
}


def levels(tables: Tables) -> dict[str, float]:
    """Stored energy by storage (MWh), as ``state_operation`` has it."""
    return {str(r["asset"]): float(r["mwh"]) for r in tables.get("state_operation") or [] if not is_blank(r.get("mwh"))}


def solved(tables: Tables, step: Row, window: Window, *, idle: bool = False) -> tuple[dict[str, Any], list[Row]]:
    """The sheets on the rows ``window.times`` alone, and the rows of ``state_assets``. What does not run is left out, or kept as inactive with ``idle``."""
    model, state, _ = sheets_of(tables, step, window)
    skip = window.first - window.taken.start
    for sheet in [k for k in model if k == "snapshots" or ("-" in k and not k.startswith("RAGNAROK_") and not k.endswith("-pw"))]:
        model[sheet] = model[sheet][skip : skip + len(window.times)]
    for sheet in (s for s in COMPONENTS if model.get(s)):
        model[sheet] = [{k: v for k, v in r.items() if k != "_unlisted"} for r in model[sheet] if idle or _as_bool(r.get("active"), True)]
    return model, state


def chain_settings_used(stated: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """By stage, the settings of the chain it reads when it is optimised, as the screen and MCP show them. ``stated``: those the project states."""
    return {stage: [chain_settings.row(chain_settings.BY_KEY[key], dict(stated)) for key in keys] for stage, keys in CHAIN_SETTINGS.items()}


def chain_values(tables: Tables, settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """Every setting of the chain: the stated one over that of the project over the starting value."""
    try:
        return chain_settings.for_run(tables, {chain_settings.OPTION_KEY: dict(settings or {})})
    except HTTPException as exc:
        raise ExchangeError(f"Chain settings: {exc.detail}") from exc
