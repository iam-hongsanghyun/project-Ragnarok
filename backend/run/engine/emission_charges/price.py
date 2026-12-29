"""The carbon-price input: a scalar, or a year -> price schedule, and the per-snapshot series it implies.

Algorithm:
    The price in force at snapshot :math:`t` of calendar (or pathway-period) year :math:`y(t)` is, with every entry starting in January,

    $$ \\pi_t = \\begin{cases} \\pi^{sched}_{k(t)}, & k(t) = \\max\\{k : y_k \\le y(t)\\} \\\\
                   \\pi^{sched}_{1}, & y(t) < y_1 \\;(\\text{the first entry is the explicit fallback}) \\\\
                   \\pi^{scalar}, & \\text{no schedule} \\end{cases} $$

    ASCII: price[t] = schedule price of the latest year <= year(t); the first entry before it;
    the scalar when there is no schedule. A schedule supersedes the scalar.

    :math:`\\pi` in currency/tCO2, :math:`y` in years. In a pathway run :math:`y(t)` is the
    snapshot's investment-period label; otherwise the calendar year of the timestamp.

    An entry may state a month :math:`m_k` (1 to 12, blank = 1) from which it holds: a fiscal year, a price by quarter or by month. Years are
    then compared with the month in them,

    $$ y_k + \\frac{m_k - 1}{12} \\le y(t) + \\frac{m(t) - 1}{12} $$

    ASCII: 12*year_k + month_k <= 12*year(t) + month(t), with month(t) of the timestamp.
"""
from __future__ import annotations

import contextlib
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any

import pandas as pd

from backend.app.hook_registry.table import use

number = use("utils.number")

#: ``network.meta`` key under which a built network carries the price it was built for.
PLAN_KEY = "ragnarok_carbon_price"


@dataclass(frozen=True)
class CarbonPriceScheduleEntry:
    """One schedule row: the price that applies from ``month`` of ``year`` on."""

    year: int
    price: float
    month: int = 1

    @property
    def start(self) -> int:
        """The month it starts in, counted from year 0."""
        return self.year * 12 + self.month - 1

    @property
    def label(self) -> str:
        return str(self.year) if self.month == 1 else f"{self.year}-{self.month:02d}"


@dataclass(frozen=True)
class CarbonPriceConfig:
    """Scalar price and optional schedule. ``enabled=False`` keeps the inputs but sends PyPSA nothing."""

    scalar: float
    schedule: tuple[CarbonPriceScheduleEntry, ...]
    enabled: bool = True

    @property
    def is_scheduled(self) -> bool:
        return len(self.schedule) > 0

    @property
    def is_active(self) -> bool:
        """True when some snapshot can carry a price other than 0."""
        if not self.enabled:
            return False
        if self.is_scheduled:
            return any(entry.price != 0 for entry in self.schedule)
        return self.scalar != 0

    def to_meta(self) -> dict[str, Any]:
        """JSON-safe form stored in ``network.meta`` (and rebuilt by :func:`from_meta`)."""
        return {
            "scalar": self.scalar,
            "schedule": [{"year": e.year, "price": e.price, **({"month": e.month} if e.month != 1 else {})} for e in self.schedule],
            "enabled": self.enabled,
        }


def _whole(value: Any) -> int | None:
    out = number(value, None)
    return None if out is None or isinstance(value, bool) or out != int(out) else int(out)


def schedule_problems(raw_schedule: Any) -> list[str]:
    """Rows of a schedule that cannot be used as they stand, each with its reason. A row without any value is no row."""
    problems: list[str] = []
    seen: dict[tuple[int, int], int] = {}
    for i, raw in enumerate(raw_schedule or [], start=1):
        if not isinstance(raw, dict):
            problems.append(f"row {i}: it is not a row with a year and a price.")
            continue
        if all(raw.get(k) in (None, "") for k in ("year", "price", "month")):
            continue
        year, month = _whole(raw.get("year")), 1 if raw.get("month") in (None, "") else _whole(raw.get("month"))
        if year is None or year <= 0:
            problems.append(f"row {i}: year {raw.get('year')!r} is not a year.")
        if month is None or not 1 <= month <= 12:
            problems.append(f"row {i}: month {raw.get('month')!r} is not a month from 1 to 12.")
        if number(raw.get("price"), None) is None or isinstance(raw.get("price"), bool):
            problems.append(f"row {i}: price {raw.get('price')!r} is not a number (0 is one).")
        if year is not None and month is not None:
            if (year, month) in seen:
                problems.append(f"rows {seen[year, month]} and {i} both start in {year}{'' if month == 1 else f'-{month:02d}'}.")
            seen[year, month] = i
    return problems


def parse_carbon_price_config(scalar: float, raw_schedule: Any, *, enabled: bool = True) -> CarbonPriceConfig:
    """Build a config from the per-request ``carbonPrice`` scalar plus the optional ``carbonPriceSchedule``.

    A new run refuses the rows of :func:`schedule_problems` before it gets here. A stored run is read as it was solved: a row
    without a year is left out, a price that is no number counts as 0, and the last row of a month wins.
    """
    entries: dict[tuple[int, int], float] = {}
    for raw in raw_schedule or []:
        try:
            year_val = int(number(raw.get("year"), float("nan")))
        except (TypeError, ValueError, AttributeError):
            continue
        if year_val <= 0:
            continue
        month = _whole(raw.get("month")) or 1
        entries[year_val, month if 1 <= month <= 12 else 1] = float(number(raw.get("price"), 0.0))
    return CarbonPriceConfig(
        scalar=float(scalar or 0.0),
        schedule=tuple(CarbonPriceScheduleEntry(year=y, price=p, month=m) for (y, m), p in sorted(entries.items())),
        enabled=enabled,
    )


def config_from_run(scenario: dict[str, Any] | None, options: dict[str, Any] | None) -> CarbonPriceConfig:
    """The module's configuration of a run: ``scenario.carbonPrice``, ``options.carbonPriceSchedule``,
    ``options.carbonPricing.enabled``."""
    block = (options or {}).get("carbonPricing")
    enabled = not (isinstance(block, dict) and block.get("enabled") is False)
    return parse_carbon_price_config(
        number((scenario or {}).get("carbonPrice"), 0.0),
        (options or {}).get("carbonPriceSchedule"),
        enabled=enabled,
    )


def from_meta(raw: Any) -> CarbonPriceConfig | None:
    """Inverse of :meth:`CarbonPriceConfig.to_meta`; ``None`` for anything else."""
    if not isinstance(raw, dict):
        return None
    return parse_carbon_price_config(
        number(raw.get("scalar"), 0.0), raw.get("schedule"), enabled=raw.get("enabled") is not False
    )


def snapshot_years(snapshots: pd.Index) -> pd.Index:
    """Year of each snapshot: the ``period`` level in a pathway run, else the calendar year."""
    if isinstance(snapshots, pd.MultiIndex) and "period" in (snapshots.names or []):
        return pd.Index(snapshots.get_level_values("period"))
    ts = snapshots.get_level_values(-1) if isinstance(snapshots, pd.MultiIndex) else snapshots
    try:
        return pd.to_datetime(ts).year
    except Exception:  # noqa: BLE001 - labels that are not dates: no year, the fallback entry applies
        return pd.Index([0] * len(snapshots))


def _starts(config: CarbonPriceConfig, snapshots: pd.Index) -> list[int]:
    """Month of each snapshot counted from year 0, comparable with :attr:`CarbonPriceScheduleEntry.start`. A snapshot without a date is in
    January of its year; where no entry states a month, only the year counts."""
    years = [int(y) if pd.notna(y) else 0 for y in snapshot_years(snapshots)]
    months = [1] * len(years)
    if any(e.month != 1 for e in config.schedule):
        ts = snapshots.get_level_values(-1) if isinstance(snapshots, pd.MultiIndex) else snapshots
        with contextlib.suppress(Exception):  # labels that are not dates
            months = list(pd.to_datetime(ts).month)
    return [y * 12 + int(m) - 1 for y, m in zip(years, months, strict=True)]


def price_series(config: CarbonPriceConfig, snapshots: pd.Index) -> pd.Series:
    """Per-snapshot carbon price (currency/tCO2), indexed by ``snapshots``."""
    if not config.enabled:
        return pd.Series(0.0, index=snapshots, dtype=float)
    if not config.is_scheduled:
        return pd.Series(config.scalar, index=snapshots, dtype=float)
    starts = [entry.start for entry in config.schedule]
    values = [config.schedule[max(0, bisect_right(starts, at) - 1)].price for at in _starts(config, snapshots)]
    return pd.Series(values, index=snapshots, dtype=float)


def early_snapshots(config: CarbonPriceConfig, snapshots: pd.Index) -> int:
    """Snapshots before the first schedule entry (priced at it)."""
    if not (config.enabled and config.is_scheduled):
        return 0
    first = config.schedule[0].start
    return int(sum(1 for at in _starts(config, snapshots) if at < first))
