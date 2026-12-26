"""The one reader of the project's currency (``backend/app/project_settings/currency.py``)."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from backend.app.project_settings import currency
from backend.app.project_settings.app_state import SETTINGS_KEY
from backend.app.utils.currency import DEFAULT, Currency, symbols
from backend.paths import REPO_ROOT

SCREEN = REPO_ROOT / "frontend" / "Ragnarok_default" / "src" / "app" / "config"


@pytest.mark.parametrize(("code", "symbol", "want"), [
    (None, None, ("USD", "$")),      # states none
    ("KRW", None, ("KRW", "₩")),
    (None, "€", ("EUR", "€")),
    ("EUR", "$", ("EUR", "€")),      # the code decides
    ("KRW", "W", ("KRW", "W")),      # a symbol of the user's own stays
])
def test_a_project_has_one_currency(code: str | None, symbol: str | None, want: tuple[str, str]) -> None:
    found = currency.of_state({SETTINGS_KEY: json.dumps({"currencyCode": code, "currencySymbol": symbol})})
    assert (found.code, found.symbol) == want


def test_the_server_and_the_screen_know_the_same_currencies() -> None:
    rows = json.loads((SCREEN / "currencies.json").read_text(encoding="utf-8"))
    assert symbols() == {r["code"]: r["symbol"] for r in rows}
    defaults = json.loads((SCREEN / "app_config.json").read_text(encoding="utf-8"))["settings"]["defaults"]
    assert (DEFAULT.code, DEFAULT.symbol) == (defaults["currencyCode"], defaults["currencySymbol"])


def test_a_run_takes_the_project_and_refuses_another() -> None:
    euro = Currency("EUR", "€")
    assert currency.into_options({"forceLp": True}, euro) == {"forceLp": True, "currencySymbol": "€"}
    with pytest.raises(HTTPException) as stop:
        currency.into_options({"currencySymbol": "$"}, euro)
    assert stop.value.status_code == 400


def test_code_and_symbol_are_stored_together() -> None:
    stored = {"currencyCode": "USD", "currencySymbol": "$"}
    assert currency.set_in(stored, {"currencyCode": "EUR"}) == {"currencyCode": "EUR", "currencySymbol": "€"}
    assert currency.set_in(stored, {"currencySymbol": "€"}) == {"currencyCode": "EUR", "currencySymbol": "€"}
    assert currency.set_in(stored, {"currencySymbol": "US$"}) == {"currencyCode": "USD", "currencySymbol": "US$"}
    with pytest.raises(HTTPException):
        currency.set_in(stored, {"currencySymbol": "¥"})  # of more than one currency
