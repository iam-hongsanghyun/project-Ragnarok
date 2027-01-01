"""The results of one run as the comparison reads them, month by month, so that a year of hourly rows never has to be in memory at once."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from typing import Any, Protocol
from urllib.parse import quote

import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..market_clock.calendar import moved
from ..market_clock.resolution import coarser
from ..market_clock.settings import stand_in, step_hours

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
days_in = use("exchange.days_in")

HOURLY = ("dispatch", "prices", "demand", "shortage")
Frames = dict[str, pd.DataFrame]


class Results(Protocol):
    """What the comparison needs of a run. Every hourly frame has a column ``days``: the days its day stands for."""

    name: str
    sheets: Tables
    policy: str
    series_year: int | None

    def years(self) -> list[int]: ...
    def months(self, year: int) -> Iterator[Frames]: ...
    def days(self, year: int) -> dict[str, float]: ...
    def assets(self, year: int) -> list[Row]: ...
    def ledger(self, year: int) -> pd.DataFrame: ...
    def memory(self) -> list[Row]: ...


class InMemory:
    """Results given as tables: ``step`` (with ``weight``), the hourly tables, ``ledger``, and ``state_assets`` at the end of each year."""

    def __init__(self, name: str, sheets: Tables, tables: Tables, assets: dict[int, list[Row]], policy: str = "", series_year: int | None = None) -> None:
        self.name, self.sheets, self.policy, self.series_year = name, sheets, policy, series_year
        self._tables, self._assets = tables, assets

    def years(self) -> list[int]:
        return sorted(self._assets)

    def days(self, year: int) -> dict[str, float]:
        return {d: 1.0 if is_blank(s.get("weight")) else float(s["weight"]) for s in self._tables["step"]
                if s["stage"] == "ST" and str(s["start"])[:4] == f"{year:04d}" for d in days_in(s)}

    def months(self, year: int) -> Iterator[Frames]:
        weight, out = self.days(year), {}
        for name in HOURLY:
            rows = [r for r in self._tables.get(name) or [] if str(r["snapshot"])[:4] == f"{year:04d}"]
            out[name] = pd.DataFrame(rows).assign(days=[weight[str(r["snapshot"])[:10]] for r in rows]) if rows else pd.DataFrame()
        yield out

    def assets(self, year: int) -> list[Row]:
        return self._assets[year]

    def ledger(self, year: int) -> pd.DataFrame:
        rows = [r for r in self._tables.get("ledger") or [] if str(r["time"])[:4] == f"{year:04d}"]
        return pd.DataFrame([{"payer": r["payer"], "receiver": r["receiver"], "daily": len(str(r["time"])) > 4, "amount": r["amount"]} for r in rows],
                            columns=["payer", "receiver", "daily", "amount"])

    def memory(self) -> list[Row]:
        return self._tables.get("state_memory") or []


class Stored:
    """A run that the clock keeps (``market_clock.store``), opened to read only."""

    def __init__(self, run: str) -> None:
        try:
            from ..market_clock.store import RunError, RunStore
        except ModuleNotFoundError as exc:
            raise ExchangeError("the market clock is not connected, so there are no stored runs to compare") from exc
        try:
            store = RunStore(run)
        except RunError as exc:
            raise ExchangeError(str(exc)) from exc
        meta = store.meta()
        self._settings = meta["settings"]
        # The hourly rows are on the time steps of ST, so their hours are too.
        self.name, self.sheets, self._store = str(meta.get("title") or run), coarser(store.sheets(), step_hours(self._settings, "ST")), store
        self.policy = str(meta["settings"].get("policy") or "")
        self.series_year = meta["settings"].get("seriesYear")
        self.stages = store.stages()
        self.way = self._way()
        self._steps: list[dict[str, Any]] = store.steps()

    def _way(self) -> str:
        """Who decided what is built: ``whole`` and ``yearly`` are an optimiser, as the source of decisions or as an optimised LT; anything else is ``actors``."""
        from ..market_clock.settings import LT_PLANS, lt_plan, optimised

        if "LT" in optimised(self._settings):
            return lt_plan(self._settings)
        return self._settings["actors"] if self._settings.get("actors") in LT_PLANS else "actors"

    def years(self) -> list[int]:
        """Years that ended; a run still at work has fewer."""
        return sorted({int(s["year"]) for s in self._steps if s["stage"] == "END"})

    def days(self, year: int) -> dict[str, float]:
        found = {d: float(s["weight"]) for s in self._steps if s["stage"] == "ST" and int(s["year"]) == self._run(year) for d in days_in(s)}
        return {t: w for d, w in found.items() if (t := moved(d, year))}

    def _run(self, year: int) -> int:
        """The year whose days were run for a year: itself, or the one that stands for it."""
        return stand_in(self._settings, year) or year

    def _read(self, query: str, values: tuple[Any, ...]) -> pd.DataFrame:
        with closing(sqlite3.connect(f"file:{quote(self._store.path.as_posix())}?mode=ro", uri=True, timeout=30)) as db:
            return pd.read_sql_query(query, db, params=values)

    def months(self, year: int) -> Iterator[Frames]:
        weight = self.days(year)
        there = set(self._read("SELECT name FROM sqlite_master WHERE type = 'table'", ())["name"])
        for month in dict.fromkeys(f"{self._run(year):04d}{d[4:7]}" for d in weight):
            out = {}
            for name in HOURLY:
                rows = self._read(f'SELECT * FROM "{name}" WHERE "snapshot" >= ? AND "snapshot" < ?', (month, f"{month}~")) if name in there else pd.DataFrame()
                if len(rows) and self._run(year) != year:
                    rows = rows.assign(snapshot=[moved(t, year) for t in rows["snapshot"]]).dropna(subset=["snapshot"])
                out[name] = rows.assign(days=rows["snapshot"].str[:10].map(weight)) if len(rows) else pd.DataFrame()
            yield out

    def assets(self, year: int) -> list[Row]:
        return self._store.state(f"close:{year:04d}")["state_assets"]

    def ledger(self, year: int) -> pd.DataFrame:
        out = self._read('SELECT "payer", "receiver", length("time") > 4 AS "daily", SUM("amount") AS "amount" FROM "ledger" WHERE substr("time", 1, 4) = ? '
                         "GROUP BY 1, 2, 3", (f"{year:04d}",))
        return out.astype({"daily": bool})

    def memory(self) -> list[Row]:
        return self._store.state()["tables"]["state_memory"]

    def table(self, name: str) -> list[Row]:
        """Every row of a yearly result table; a run of an earlier version may not have it."""
        there = self._read("SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (name,))
        found = self._read(f'SELECT * FROM "{name}"', ()) if len(there) else pd.DataFrame()
        return [{str(k): None if is_blank(v) else v for k, v in r.items()} for r in found.to_dict("records")]
