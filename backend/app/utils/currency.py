"""Currencies, and the one a run was solved with: what the engine, the module hooks and the readers of a stored run need.

The project's own currency is read in :mod:`backend.app.project_settings.currency`, which gives a run its symbol when it is
submitted. This module imports no part and no setting, so the engine may read it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from backend.app.hook_registry.table import use

BACKEND_DIR = use("paths.BACKEND_DIR")

#: Run option that carries the symbol.
OPTION_KEY = "currencySymbol"


@dataclass(frozen=True)
class Currency:
    code: str  # ISO 4217
    symbol: str  # shown with amounts


@lru_cache(maxsize=1)
def symbols() -> dict[str, str]:
    """``{code: symbol}`` of the currencies Settings offers; the same list as the screen's ``app/config/currencies.json``."""
    rows = json.loads((BACKEND_DIR / "data" / "config" / "currencies.json").read_text(encoding="utf-8"))
    return {r["code"]: r["symbol"] for r in rows}


#: The default of the setting (``run_settings`` ``currencyCode``, ``currencySymbol``): what a project that states no currency is in.
#: The only place of the server that names one; the screen's default (``app_config.json``) is held equal by a test.
DEFAULT = Currency("USD", symbols()["USD"])


def of_run(options: dict[str, Any] | None) -> str:
    """The symbol a run was solved with, from its options."""
    return str((options or {}).get(OPTION_KEY) or DEFAULT.symbol)
