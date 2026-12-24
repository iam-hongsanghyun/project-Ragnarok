"""The project's currency: the one place that reads it.

A project has exactly one currency. It is stated in Settings, as ``currencyCode`` and ``currencySymbol`` of the Settings
object (``project_ragnarok_settings``, :mod:`.app_state`), and every amount of the project is in it. Nothing converts, and
nothing takes a currency of its own: a route asks :func:`of_project` or :func:`of_request`; a run is given the symbol of its
project when it is submitted (:func:`into_options`), and everything that reads the run or its options asks :func:`of_run`.

A run stays stored with the symbol it was solved with. It is a record: when the project's currency is changed afterwards,
the numbers of the run are still the ones it was solved with.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from fastapi import HTTPException

from backend.paths import BACKEND_DIR

from .app_state import SETTINGS_KEY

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


def _codes_of(symbol: str) -> list[str]:
    return [code for code, known in symbols().items() if known == symbol]


def pair(code: Any, symbol: Any) -> Currency:
    """One currency from a stated code and symbol, either of which may be blank.

    The code decides: a symbol that is the one of other currencies gives way to the symbol of the code, a symbol of the
    user's own stays.
    """
    code, symbol = str(code or "").strip(), str(symbol or "").strip()
    if not code and not symbol:
        return DEFAULT
    known = _codes_of(symbol)
    if not code:
        return Currency(known[0] if len(known) == 1 else symbol, symbol)
    if not symbol or (known and code not in known):
        symbol = symbols().get(code, code)
    return Currency(code, symbol)


def _stored(state: dict[str, str] | None) -> dict[str, Any]:
    try:
        settings = json.loads((state or {}).get(SETTINGS_KEY) or "{}")
    except (TypeError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def of_state(state: dict[str, str] | None) -> Currency:
    """The currency a project's app state holds."""
    settings = _stored(state)
    return pair(settings.get("currencyCode"), settings.get("currencySymbol"))


def of_project(session_id: str) -> Currency:
    """The currency of the project open in this session."""
    from ..session import model_store

    return of_state(model_store.get_app_state(session_id))


def of_request() -> Currency:
    """The currency of the project the running request names (``X-Ragnarok-Session``), for a route that takes no session."""
    from ..events import actor_context

    return of_project(actor_context.current().session_id or "default")


def of_run(options: dict[str, Any] | None) -> str:
    """The symbol a run was solved with, from its options."""
    return str((options or {}).get(OPTION_KEY) or DEFAULT.symbol)


def into_options(options: dict[str, Any] | None, project: Currency) -> dict[str, Any]:
    """``options`` with the symbol of the project. Raises ``HTTPException(400)`` where they state another one."""
    stated = (options or {}).get(OPTION_KEY)
    if stated is not None and stated != project.symbol:
        raise HTTPException(
            status_code=400,
            detail=f"The currency of this project is {project.symbol} ({project.code}); a run cannot take {stated!r}. "
                   "Leave currencySymbol out, or change the project's currency in Settings.",
        )
    return {**(options or {}), OPTION_KEY: project.symbol}


def set_in(settings: dict[str, Any], values: dict[str, Any]) -> dict[str, str]:
    """``{currencyCode, currencySymbol}`` to store when ``values`` states one or both, over the stored ``settings``."""
    code, symbol = values.get("currencyCode"), values.get("currencySymbol")
    if not code:
        code = settings.get("currencyCode")
        known = _codes_of(str(symbol))
        if known and code not in known:  # another currency is meant, not another way to write this one
            if len(known) > 1:
                raise HTTPException(status_code=400, detail=f"Run setting currencySymbol: {symbol} is the symbol of {', '.join(known)}. State currencyCode.")
            code = known[0]
    found = pair(code, symbol)
    return {"currencyCode": found.code, "currencySymbol": found.symbol}
