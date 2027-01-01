"""The days a price outlook dispatches: ``RAGNAROK_SimOutlookDays``, stated by the user. Nothing is chosen for them."""

from __future__ import annotations

import calendar
from collections.abc import Collection

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from ..market_clock.calendar import days_of
from ..market_clock.settings import SettingsError, clean

ExchangeError = use("exchange.ExchangeError")
check = use("exchange.check")
is_blank = use("exchange.is_blank")
name_projects = use("project_finance.name_projects")
SHEET = use("project_finance.OUTLOOK_DAYS")
start_years = use("project_finance.start_years")

#: Date, first and last snapshot, and the days it stands for.
OutlookDay = tuple[str, str, str, float]


def _missing(year: int) -> str:
    return (f"{SHEET}: no rows, so it is not known which days give the price that decisions in {year} expect. State periods (from, to as MM-DD and weight: "
            "the days that each of their days stands for), or one row with from and to blank and weight 1 for every day that has snapshots")


def chosen_days(tables: Tables, year: int) -> list[OutlookDay]:
    """The stated days, found in the snapshots of ``year``.

    Raises:
        ExchangeError: no days are stated, two periods share days, or a day has no snapshots.
    """
    rows = tables.get(SHEET) or []
    if not rows:
        raise ExchangeError(_missing(year))
    check(SHEET, rows)
    whole = [i for i, r in enumerate(rows, start=1) if is_blank(r.get("from")) and is_blank(r.get("to"))]
    if whole and len(rows) > 1:
        raise ExchangeError(f"{SHEET}, row {whole[0]}: from and to are blank, which means every day, so there can be no other row")
    periods = [{"from": "01-01", "to": "12-31", "weight": r["weight"]} if whole else {k: r.get(k) for k in ("from", "to", "weight")} for r in rows]
    try:
        periods = clean({"periods": periods})["periods"]
    except SettingsError as exc:
        text = str(exc)
        raise ExchangeError(SHEET + (text.removeprefix("periods") if text.startswith("periods") else f": {text}")) from None
    if whole:
        return [(d, first, last, periods[0]["weight"]) for d, first, last, _ in days_of(tables, year, {"days": "all"})]
    try:
        return days_of(tables, year, {"days": "periods", "periods": periods})
    except ExchangeError as exc:
        raise ExchangeError(f"{SHEET}: {exc}") from None


def in_year(days: list[OutlookDay], year: int) -> list[OutlookDay]:
    """The same days in another year; 29 February only where there is one."""
    here = [d for d in days if calendar.isleap(year) or d[0][5:] != "02-29"]
    if not here:
        raise ExchangeError(f"{SHEET}: only 29 February is stated, which {year} does not have")
    return [(f"{year:04d}{d[4:]}", f"{year:04d}{first[4:]}", f"{year:04d}{last[4:]}", w) for d, first, last, w in here]


def lacking(tables: Tables, year: int, known: Collection[int] | None = None) -> list[str]:
    """What an outlook for decisions in ``year`` misses, for the check before a run. Empty when no project needs a price.

    ``tables`` holds ``state_assets`` as it is when the year begins, and the snapshots of ``year``. ``known``: as in :func:`~.project_finance.outlook.start_years`.
    """
    assets = [dict(r) for r in tables.get("state_assets") or []]
    name_projects(tables, assets)
    try:
        if start_years(tables, year, assets, known):
            chosen_days(tables, year)
    except ExchangeError as exc:
        return [str(exc)]
    return []
