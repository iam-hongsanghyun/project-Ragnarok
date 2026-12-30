"""The smallest market run of the function checks: the model of :mod:`._market_checks` with a producer, a user and an operator of the market.

``Gen`` owns the generator, ``Works`` uses the load, ``Pool`` buys and sells in the market. One day stands for one day of 2030. A run goes the way a user's does:
``POST /api/market/runs`` checks the project and refuses it with what is missing; ``POST /api/market/check`` is its dry run. The steps then run in this process.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.app.exchange import Row, Tables, definitions
from backend.market.structure.stages.market_clock import jobs, routes
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.tests._market_checks import HOURS, LOAD, load_of, model, stamps_of
from backend.tests._market_dispatch_case import WORDS

DAY = float(LOAD.sum())  # MWh of the snapshots, which stand for the day
USED = float(LOAD.mean()) * 8760  # MWh a year of the load
YEAR = 2030
OFF = {"LT": "off", "PASA": "off", "MT": "off", "ST": "off"}
SETTINGS: dict[str, Any] = {"stages": OFF | {"ST": "simulate"}, "fromYear": YEAR, "toYear": YEAR, "days": "all", "seed": 1, "actors": "table"}
RULES = {**WORDS, "constrained_on": "cost", "constrained_off": "none", "buyer": "Pool"}
FINANCE: Row = {"finance": "own", "base_rate": 0.03, "max_debt_share": 0, "tenor_years": 10, "equity_return": 0.1, "tax_rate": 0, "terms": "real"}
PROJECT: Row = {"project": "new", "actor": "Gen", "carrier": "sun", "bus": "b", "max_mw": 10, "capex": 1_000_000, "fixed_cost": 20_000, "variable_cost": 2, "availability": 0.5,
                "lead_years": 0, "life_years": 20, "finance": "own"}
OUTLOOK: Row = {"applies_to": "all", "price": "stated", "sells": "available", "curtailment": "ignored", "building": "ignored"}


def words(**more: Any) -> list[Row]:
    """The market rules; one that is ``None`` is left out."""
    return [{"name": k, "value": v} for k, v in (RULES | more).items() if v is not None]


def project(hours: int = HOURS, **sheets: Any) -> Tables:
    """The sheets of the smallest project of a market run. ``sheets`` are added, or stand in the place of its own."""
    own: Tables = {
        "loads": [], "loads-p_set": [],
        "RAGNAROK_SimActors": [{"actor": "Gen", "type": "generator"}, {"actor": "Works", "type": "company"}, {"actor": "Pool", "type": "operator"}],
        "RAGNAROK_SimMarket": words(),
        "RAGNAROK_SimSites": [{"site": "works", "actor": "Works", "bus": "b"}],
        "RAGNAROK_SimDemands": [{"demand": "use", "site": "works", "use": "work", "annual_mwh": float(np.mean(load_of(hours))) * 8760, "shape": "w"}],
        "RAGNAROK_SimShapes": [{"snapshot": s, "w": mw} for s, mw in zip(stamps_of(hours), load_of(hours).tolist(), strict=True)],
    }
    return model({"owner": "Gen"}, hours, **{**own, **sheets})


def invests(finance: Row | None = None, plant: Row | None = None, price: float = 60.0, **sheets: Any) -> Tables:
    """The project of :func:`project` with one plant that may be built, and the price that is expected for it."""
    return {"RAGNAROK_SimFinance": [FINANCE | (finance or {})], "RAGNAROK_SimProjects": [PROJECT | (plant or {})], "RAGNAROK_SimOutlooks": [OUTLOOK],
            "RAGNAROK_SimOutlookValues": [{"applies_to": "all", "year": YEAR, "price": price}]} | sheets


LT = {"stages": OFF | {"LT": "simulate", "ST": "simulate"}}


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What the routes read of a project, and no process that would work on a run."""
    held: dict[str, Any] = {}
    monkeypatch.setattr(routes, "_sheets", lambda _: copy.deepcopy(held["sheets"]))
    monkeypatch.setattr(routes, "_state", lambda _: {})
    monkeypatch.setattr(jobs, "start", lambda *_, **__: pytest.fail("a run was started although an input is missing"))
    return held


def check(server: dict[str, Any], sheets: Tables, settings: dict[str, Any]) -> list[str]:
    """What the check (the dry run of a market run) finds missing."""
    server["sheets"] = sheets
    return list(routes.check(routes.CheckRequest(settings=settings))["problems"])


def refused(server: dict[str, Any], sheets: Tables, settings: dict[str, Any]) -> list[str]:
    """What a start is refused with."""
    server["sheets"] = sheets
    with pytest.raises(HTTPException) as stopped:
        routes.start_run(routes.StartRequest(settings=settings))
    assert stopped.value.status_code == 422
    return str(stopped.value.detail).split("\n")


@dataclass
class Played:
    """The rows of every step of a run by table, and the state after it."""

    results: Tables
    state: Tables
    notes: list[str]

    def paid(self, reason: str, payer: str | None = None, receiver: str | None = None) -> float:
        """Currency of a reason; between two actors where they are named."""
        return sum(r["amount"] for r in self.results.get("ledger", []) if r["reason"] == reason and payer in (None, r["payer"]) and receiver in (None, r["receiver"]))

    def seen(self, name: str, item: str | None = None) -> float:
        """What the companies are shown under a name (the first that fits)."""
        return float(next(r["value"] for r in self.results["seen"] if r["name"] == name and item in (None, r["item"])))

    def smp(self) -> list[float]:
        return [r["value"] for r in self.results["prices"] if r["name"] == "smp"]


def play(sheets: Tables, settings: dict[str, Any] | None = None) -> Played:
    """All steps of a run with the parts of the program, one after the other."""
    stated = SETTINGS | (settings or {})
    simulation = Simulation(sheets, stated, resolve(sheets, stated["actors"]), "checks")
    out = Played({}, {}, [])
    while not simulation.finished:
        done = simulation.advance()
        out.notes += done.notes
        for name, rows in done.results.items():
            out.results.setdefault(name, []).extend(rows)
    out.state = simulation.state["tables"]
    return out


@dataclass(frozen=True)
class MarketFunction:
    """One function of a market run.

    Attributes:
        name: as the test shows it.
        sheets: rows that put it in use, with their required values only.
        settings: run settings besides :data:`SETTINGS`.
        own: the sheets whose required cells are taken away one by one (check 2) and whose optional cells are added empty (check 3); blank = all of ``sheets``.
        missing: cells that this use of the sheet needs and the sheet in general does not: ``(sheet, row, column)``.
        hours: snapshots of the project; more than one only where a stage needs them.
    """

    name: str
    sheets: Tables = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    own: tuple[str, ...] = ()
    missing: tuple[tuple[str, int, str], ...] = ()
    hours: int = HOURS

    def cells(self) -> list[tuple[str, int, str]]:
        """Every cell whose loss must stop the run."""
        known = definitions()
        always = [(s, 0, c["name"]) for s in self.own or self.sheets if s in known for c in known[s]["columns"] if c["need"] == "yes" and c["name"] in self.sheets[s][0]]
        return list(dict.fromkeys([*always, *self.missing]))

    def without(self, sheet: str = "", row: int = 0, column: str = "") -> Tables:
        given = copy.deepcopy(self.sheets)
        if sheet:
            del given[sheet][row][column]
        return project(self.hours, **given)

    def with_blanks(self) -> Tables:
        given, known = copy.deepcopy(self.sheets), definitions()
        for sheet in self.own or self.sheets:
            for c in known[sheet]["columns"] if sheet in known else []:
                if c["need"] != "yes" and not c["name"].startswith("<"):
                    for r in given[sheet]:
                        r.setdefault(c["name"], None)
        return project(self.hours, **given)

    def settled(self) -> dict[str, Any]:
        return SETTINGS | self.settings


def needing(functions: list[MarketFunction]) -> list[Any]:
    """The functions that need a value, one test each."""
    return [pytest.param(f, id=f.name) for f in functions if f.cells()]


def check_stops(server: dict[str, Any], function: MarketFunction) -> None:
    """Check 2: without each required cell in turn the check and the start say the same, and it names the sheet and the column to fill in."""
    for sheet, row, column in function.cells():
        given, settings = function.without(sheet, row, column), function.settled()
        said = check(server, given, settings)
        assert refused(server, given, settings) == said
        assert [s for s in said if sheet in s and column in s], (sheet, column, said)
