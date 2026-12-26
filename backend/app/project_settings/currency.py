"""The project's currency: the one place that reads it.

A project has exactly one currency. It is stated in Settings, as ``currencyCode`` and ``currencySymbol`` of the Settings
object (``project_ragnarok_settings``, :mod:`.app_state`), and every amount of the project is in it. Nothing converts, and
nothing takes a currency of its own: a route asks :func:`of_project` or :func:`of_request`; a run is given the symbol of its
project when it is submitted (:func:`into_options`), and everything that reads the run or its options asks :func:`backend.app.utils.currency.of_run`.

A run stays stored with the symbol it was solved with. It is a record: when the project's currency is changed afterwards,
the numbers of the run are still the ones it was solved with.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from ..utils.currency import Currency
from .app_state import SETTINGS_KEY

DEFAULT = use("utils.DEFAULT")
OPTION_KEY = use("utils.OPTION_KEY")
symbols = use("utils.symbols")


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
    model_store = use("session.model_store")

    return of_state(model_store.get_app_state(session_id))


def of_request() -> Currency:
    """The currency of the project the running request names (``X-Ragnarok-Session``), for a route that takes no session."""
    actor_context = use("events.actor_context")

    return of_project(actor_context.current().session_id or "default")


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
