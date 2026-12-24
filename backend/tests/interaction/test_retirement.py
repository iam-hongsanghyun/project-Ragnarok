"""Retirement and the fixed cost together: ``fom_cost``, ``build_year`` and ``lifetime`` go from the sheets to the parts, the run, the chain, the market and the results.

One test for each row of ``handovers/retirement.tsv``. Every case is the base model of :mod:`backend.tests._base_model` with a fixed cost on its units, or goes on from a session or a run made here. The fixed cost is
stated per MW and YEAR and chosen so that the run of 8 hours (8 / 8760 of a year) charges a whole number per MW: coal 7, gas 3, oil 11 and ``spare`` 17.

By hand, for the run: the units keep 700 + 180 + 440 = 1320. With ``spare`` (30 MW at 60 per MWh) the system has 230 MW for a peak of 170. When units may close, the
cheapest 170 MW stay: coal 100, gas 60 and 10 of oil, for 700 + 180 + 110 = 990. The dispatch and its cost, 12800, are those of the base.
"""
from __future__ import annotations

import queue
import sys
from collections.abc import Iterator
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from backend.tests import _base_model as base
from backend.tests import _function_check as check

EXACT: dict[str, float] = {"rtol": 1e-9, "atol": 1e-6}
#: The results round money of a run and of a year to whole numbers.
WHOLE: dict[str, float] = {"rtol": 0.0, "atol": 0.51}
PER_YEAR = 1 / base.YEARS  # 1095
RUN_COST = {"coal": 7.0, "gas": 3.0, "oil": 11.0, "spare": 17.0}  # currency per MW in the run
FOM = {name: cost * PER_YEAR for name, cost in RUN_COST.items()}  # currency per MW and year
KEPT = {"coal": 100.0, "gas": 60.0, "oil": 10.0, "spare": 0.0}  # MW
SPARE = {"bus": "grid", "carrier": "oil", "p_nom": 30, "marginal_cost": 60, "fom_cost": FOM["spare"], "owner": "South"}
RATE = 0.08
#: 2030 counts twice and 2035 three times; each stands for five years.
PERIODS = {"enabled": True, "snapshotMappingMode": "repeat_all_snapshots",
           "periods": [{"period": 2030, "objectiveWeight": 2, "yearsWeight": 5}, {"period": 2035, "objectiveWeight": 3, "yearsWeight": 5}]}
TIMES_COUNTED = {2030: 2.0, 2035: 3.0}
ROLLING = {"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 0, "stepSnapshots": 4}


def yearly(name: str, mw: float | None = None) -> float:
    """Fixed cost of a unit (currency per year)."""
    return FOM[name] * (base.SIZE[name] if mw is None else mw)


def annuity_factor(years: int, rate: float = RATE) -> float:
    """What 1 at the end of each year is worth now."""
    return (1 - (1 + rate) ** -years) / rate


class Lab:
    """The app with the one model, and the runs that the cases share. A run is made when a case first asks for it."""

    def __init__(self, part: check.Part, patch: pytest.MonkeyPatch) -> None:
        self.part, self.patch = part, patch
        self.base = base.load_once(part)

    # edits and calls ----------------------------------------------------------
    def set(self, session: str, name: str, component: str = "Generator", **attributes: Any) -> None:
        self.part.tool_with(session, "set_component", component=component, name=name, attributes=attributes)

    def add(self, session: str, name: str, component: str = "Generator", **attributes: Any) -> None:
        self.part.tool_with(session, "add_component", component=component, name=name, attributes=attributes)

    def settings(self, session: str, **values: Any) -> None:
        self.part.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": values})

    def units(self, session: str, **more: Any) -> dict[str, dict[str, Any]]:
        rows = self.part.api("POST", "/api/retirement/units", {"sessionId": session, **more})["units"]
        assert len({(r["component"], r["name"]) for r in rows}) == len(rows), "a unit stands in the list twice"
        return {r["name"]: r for r in rows}

    def solve(self, session: str, **options: Any) -> dict[str, Any]:
        """A run through the queue's own payload and worker, in this process: ``{name, model, options, result}``."""
        item = self.part.api("POST", "/api/queue", {"sessionId": session, "scenario": {"discountRate": RATE}, "options": options})["id"]
        return self.work(item)

    def work(self, item: str) -> dict[str, Any]:
        from backend.run.queue import files, worker

        said: queue.Queue[Any] = queue.Queue()
        worker._solve_worker(str(files._queue_payload_path(item)), said)  # type: ignore[arg-type]
        signal, name = said.get_nowait()
        assert signal == "ok", name
        self.part.counts["runs"] += 1
        self.part.api("DELETE", f"/api/queue/{item}")
        return {**self.part.api("GET", f"/api/runs/{name}"), "name": name}

    def compare(self, run: dict[str, Any], session: str) -> dict[str, Any]:
        return self.part.api("GET", "/api/chain/runs/compare", params={"run": run["name"], "session_id": session})

    # sessions -----------------------------------------------------------------
    @cached_property
    def fixed(self) -> str:
        """The base with a fixed cost on every unit."""
        session = base.copy(self.part, self.base, "fixed")
        for name in base.SIZE:
            self.set(session, name, fom_cost=FOM[name])
        return session

    @cached_property
    def closing(self) -> str:
        """... with ``spare``, and every unit may close. ``oil`` is named in every way there is: by the setting, its own cell and two rules."""
        session = base.copy(self.part, self.fixed, "closing")
        self.add(session, "spare", **SPARE)
        self.set(session, "oil", can_retire=True)
        self.settings(session, retirementConfig={
            "enabled": True, "units": "all", "rules": [{"component": "generators", "column": "name", "values": ["oil"]}],
            "parts": {"generation": {"rules": [{"component": "generators", "column": "carrier", "values": ["oil"]}]}}})
        return session

    @cached_property
    def aged(self) -> str:
        """The base with ages. Gone from 2035 on: ``oil`` (exactly then) and ``blank``, whose fixed cost is blank (2033). ``gas`` ends one year later. ``past`` would be
        the cheapest unit of all, but its lifetime ended before the first year."""
        session = base.copy(self.part, self.fixed, "aged")
        self.set(session, "oil", build_year=1995, lifetime=40)
        self.set(session, "gas", build_year=1996, lifetime=40)
        self.add(session, "spare", **SPARE)
        self.add(session, "past", bus="grid", carrier="oil", p_nom=25, marginal_cost=5, fom_cost=13 * PER_YEAR, build_year=1980, lifetime=45)
        self.add(session, "blank", bus="grid", carrier="oil", p_nom=15, marginal_cost=70, build_year=1990, lifetime=43)
        self.settings(session, pathwayConfig=PERIODS)
        return session

    @cached_property
    def composite(self) -> str:
        """The closing session with a gas turbine built as a composite plant."""
        session = base.copy(self.part, self.closing, "composite")
        self.part.tool_with(session, "add_plant", type="ocgt", spec={"plantId": "turbine", "bus": "grid", "pNom": 35})
        return session

    @cached_property
    def staged(self) -> str:
        """The base with ``spare``, ``oil`` gone from 2035 on, and ``gas`` as the one asset that LT sizes: 60 MW is the least and the most."""
        session = base.copy(self.part, self.fixed, "staged")
        self.add(session, "spare", **SPARE)
        self.set(session, "oil", build_year=1995, lifetime=40)
        self.set(session, "gas", p_nom_extendable=True, p_nom_min=60, p_nom_max=60)
        self.settings(session, pathwayConfig=PERIODS)
        self.part.api("POST", "/api/chain/settings", {"sessionId": session, "values": {"ltStepHours": 2, "stepHours": 2, "carryStorage": "on"}})  # one period after the other, in this process
        return session

    # runs ---------------------------------------------------------------------
    @cached_property
    def plain(self) -> dict[str, Any]:
        return self.solve(self.fixed)

    @cached_property
    def closed(self) -> dict[str, Any]:
        return self.solve(self.closing)

    @cached_property
    def plant(self) -> dict[str, Any]:
        return self.solve(self.composite)

    @cached_property
    def pathway(self) -> dict[str, Any]:
        return self.solve(self.aged)

    @cached_property
    def chain(self) -> dict[str, Any]:
        self.part.api("POST", "/api/chain/settings", {"sessionId": self.closing, "values": {"ltStepHours": 2, "stepHours": 2}})
        return self.solve(self.closing, chainRun=True, rollingConfig=ROLLING)

    @cached_property
    def chain_of_periods(self) -> dict[str, Any]:
        return self.solve(self.staged, chainRun=True, rollingConfig=ROLLING)

    def market(self, session: str) -> dict[str, list[dict[str, Any]]]:
        """The tables of a market run of 2030 to 2032 in which only LT runs; it is worked on in this process."""
        from backend.structure.stages.market_clock import jobs, worker

        self.patch.setattr(jobs, "_launch", lambda _store: None)
        settings = {"fromYear": 2030, "toYear": 2032, "days": "all", "seriesYear": 2030, "seed": 7, "actors": "table",
                    "stages": {"LT": "simulate", "PASA": "off", "MT": "off", "ST": "off"}}
        run = self.part.api("POST", "/api/market/runs", {"sessionId": session, "settings": settings})["run"]
        assert worker.work(run) == "done", self.part.api("GET", f"/api/market/runs/{run}")["error"]
        self.part.counts["market runs without a dispatch"] += 1
        return {t: self.part.api("GET", f"/api/market/runs/{run}/table", params={"table": t})["rows"] for t in ("ledger", "retirements")}

    def fragment(self, session: str, **sheets: list[dict[str, Any]]) -> None:
        self.part.api("POST", "/api/session/merge-fragment", {"sessionId": session, "fragment": {"sheets": sheets}, "apply": True})

    def traders(self, label: str) -> str:
        """The base with a fixed cost and what a market run asks for."""
        session = base.copy(self.part, self.fixed, label)
        self.set(session, "oil", build_year=1991, lifetime=40)
        self.fragment(
            session,
            RAGNAROK_SimActors=[{"actor": a, "type": t} for a, t in (("North", "generator"), ("South", "generator"), ("Homes", "user"), ("Pool", "pool"))],
            RAGNAROK_SimSites=[{"site": "flat", "actor": "Homes", "bus": "grid"}],
            RAGNAROK_SimDemands=[{"demand": "use", "site": "flat", "use": "homes", "annual_mwh": 876000, "shape": "even"}],
            RAGNAROK_SimShapes=[{"snapshot": t, "even": 1} for t in base.TIMES],
            RAGNAROK_SimMarket=[{"name": k, "value": v} for k, v in (("price_rule", "uniform"), ("offer_rule", "cost"), ("buyer", "Pool"), ("constrained_on", "cost"), ("constrained_off", "none"))],
        )
        return session


@pytest.fixture(scope="module")
def lab(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Lab]:
    """The app on a data folder of its own. What :class:`check.Part` changes in the process is put back, so other tests in it are not touched."""
    folder: Path = tmp_path_factory.mktemp("retirement")
    with pytest.MonkeyPatch.context() as patch:
        for name, value in check.own(folder).items():
            patch.setenv(name, value)
        patch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
        patch.setattr(check.Guard, "install", lambda *_: None)  # it cannot be taken back; the guard of conftest.py holds here
        from backend.app.main import app
        from backend.app.session import session_store
        from backend.results.history import run_store
        from backend.run.queue import files

        patch.setattr(session_store, "SESSION_DIR", folder / "data" / "session")
        patch.setattr(run_store, "RUNS_DIR", folder / "data" / "runs")
        patch.setattr(files, "_QUEUE_DIR", folder / "data" / "queue")
        for name, module in list(sys.modules.items()):
            for constant in ("SECRETS_PATH", "ENV_FILE"):
                if name.split(".")[0] == "backend" and isinstance(value := getattr(module, constant, None), Path):
                    patch.setattr(module, constant, value)  # remembered, for Part sets it
        patch.setattr(app, "middleware_stack", None)  # Part adds one, which an app that has answered already refuses
        patch.setattr(app, "user_middleware", list(app.user_middleware))
        part = check.Part("retirement", folder)
        yield Lab(part, patch)
        print("\ncounts:", dict(part.counts))


def by_name(rows: list[dict[str, Any]], key: str = "name") -> dict[str, dict[str, Any]]:
    out = {r[key]: r for r in rows}
    assert len(out) == len(rows), f"a name stands twice: {[r[key] for r in rows]}"
    return out


def economics(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return by_name(run["result"]["generatorEconomics"]["generators"])


def company(run: dict[str, Any], block: str, name: str) -> dict[str, Any]:
    return by_name(run["result"][block]["companies"], "company")[name]


def cost_table(run: dict[str, Any]) -> float:
    return float(sum(line["value"] for line in run["result"]["costBreakdown"]))


def energy(run: dict[str, Any], period: int | None = None) -> dict[str, float]:
    return {r["name"]: r["value"] for r in run["result"]["generatorEnergy"] if r.get("period") == period}


def mwh(offers: dict[str, tuple[float, float]]) -> dict[str, float]:
    """MWh of each unit in the run by the hand rule, without the units that do not run."""
    return {name: base.WEIGHT * sum(mw) for name, mw in base.dispatch(offers)[0].items() if sum(mw)}


def close(found: Any, expected: Any, **how: float) -> None:
    np.testing.assert_allclose(found, expected, **(how or EXACT))


# ── from the sheets to the parts ─────────────────────────────────────────────

def test_retirement_01(lab: Lab) -> None:
    # A unit stands under one part and the parts add up.
    session = base.copy(lab.part, lab.fixed, "parts")
    lab.add(session, "breeze", bus="grid", carrier="wind", p_nom=22, fom_cost=5 * PER_YEAR)
    lab.add(session, "cells", "StorageUnit", bus="grid", carrier="battery", p_nom=12, fom_cost=2 * PER_YEAR)
    lab.add(session, "loop", "Link", bus0="grid", bus1="grid", carrier="AC", p_nom=9, efficiency=0.9, fom_cost=4 * PER_YEAR)
    everything = lab.part.api("POST", "/api/retirement/units", {"sessionId": session})
    owner = {u["name"]: u["part"] for u in everything["units"]}
    assert owner == {**dict.fromkeys((*base.SIZE, "loop"), "generation"), "breeze": "renewables", "cells": "storage"} and len(everything["units"]) == 6
    each = {p: lab.part.tool(session, "list_retirement_units", part=p) for p in ("generation", "renewables", "storage")}
    assert sorted(u["name"] for one in each.values() for u in one["units"]) == sorted(owner)
    close([p["mw"] for p in everything["parts"]], [sum(base.SIZE.values()) + 9, 22, 12])
    close([one["parts"][0]["mw"] for one in each.values()], [p["mw"] for p in everything["parts"]])


def test_retirement_02(lab: Lab) -> None:
    # The list reads the settings and the edges of the cells.
    session = base.copy(lab.part, lab.fixed, "edges")
    lab.set(session, "coal", fom_cost=0)  # stated: closing it saves nothing, and that is known
    lab.set(session, "gas", fom_cost=None)
    lab.set(session, "oil", p_nom_min=base.SIZE["oil"])  # exactly at its limit
    lab.settings(session, retirementConfig={"enabled": True, "units": "all"})
    rows = lab.units(session)
    assert {n: r["mayRetire"] for n, r in rows.items()} == {"coal": True, "gas": False, "oil": False}
    assert "fom_cost" in rows["gas"]["reason"] and "p_nom_min" in rows["oil"]["reason"]
    assert rows["coal"]["fixedCostPerMwYear"] == 0 and rows["gas"]["fixedCostPerMwYear"] is None
    assert lab.part.tool(session, "list_retirement_units")["units"] == list(rows.values())


def test_retirement_03(lab: Lab) -> None:
    # The older column is not added to the fixed cost.
    session = base.copy(lab.part, lab.fixed, "older")
    lab.set(session, "oil", retirement_fixed_cost=900.0)
    lab.set(session, "gas", fom_cost=0, retirement_fixed_cost=700.0)
    rows = lab.units(session)
    close([rows[n]["fixedCostPerMwYear"] for n in ("oil", "gas")], [FOM["oil"], 700.0])
    assert rows["oil"]["unusedCost"] == 900 and rows["gas"]["unusedCost"] is None


@pytest.mark.parametrize(("year", "gone"), [(2030, {"past"}), (2034, {"past", "blank"}), (2035, {"past", "blank", "oil"}), (2036, {"past", "blank", "oil", "gas"})])
def test_retirement_04(lab: Lab, year: int, gone: set[str]) -> None:
    # A unit is gone from its last year on.
    rows = lab.units(lab.aged, year=year)
    assert {n for n, r in rows.items() if not r["thereInYear"]} == gone
    assert lab.part.tool(lab.aged, "list_retirement_units", year=year)["units"] == list(rows.values())


def test_retirement_05(lab: Lab) -> None:
    # The project file keeps the costs and the settings.
    file = lab.part.api("GET", "/api/project-file", params={"session_id": lab.closing})
    target = lab.part.new_session("back")
    lab.part.api("POST", "/api/project-file", files={"file": ("p.db", file)}, params={"session_id": target})
    assert lab.units(target, year=2035) == lab.units(lab.closing, year=2035)
    assert lab.units(target)["spare"]["mayRetire"]
    close(lab.units(target)["spare"]["fixedCostPerMwYear"], FOM["spare"])


# ── a run in which nothing closes ────────────────────────────────────────────

def test_retirement_06(lab: Lab) -> None:
    # A run charges its share of the yearly cost once.
    found = economics(lab.plain)
    close([found[n]["fixedCostHorizon"] for n in base.SIZE], [RUN_COST[n] * base.SIZE[n] for n in base.SIZE], **WHOLE)
    close([found[n]["fixedCostAnnual"] for n in base.SIZE], [yearly(n) for n in base.SIZE], **WHOLE)
    close([company(lab.plain, "companyStatement", o)["capexAnnual"] for o in ("North", "South")], [yearly("coal"), yearly("gas") + yearly("oil")], rtol=0, atol=0.01)
    assert energy(lab.plain) == pytest.approx(base.ENERGY) and lab.plain["result"]["retirement"] is None


@pytest.mark.xfail(strict=True, reason="the cost table has the fixed cost only of units whose size the run chooses (results/__init__.py: total_fom)")
def test_retirement_07(lab: Lab) -> None:
    # The cost table has the fixed cost of the units that stand.
    close(cost_table(lab.plain), base.TOTAL + sum(RUN_COST[n] * base.SIZE[n] for n in base.SIZE), rtol=0, atol=2)  # 14120


@pytest.mark.xfail(strict=True, reason="company finance turns a fixed cost into an investment where no overnight cost is stated (company/finance.py: _add)")
def test_retirement_08(lab: Lab) -> None:
    # A fixed cost is no investment of a company.
    north = company(lab.plain, "companyFinance", "North")
    earned = base.WEIGHT * sum((price - base.COST["coal"]) * mw for price, mw in zip(base.PRICE, base.dispatch(base.units())[0]["coal"], strict=True))
    close([north["overnightCapex"], north["annualMargin"]], [0.0, earned * PER_YEAR - yearly("coal")], rtol=1e-9, atol=0.01)


@pytest.mark.xfail(strict=True, reason="company finance leaves the fixed cost out where an overnight cost is stated (company/finance.py: _add)")
def test_retirement_09(lab: Lab) -> None:
    # The value of a company pays the fixed cost beside the investment.
    session = base.copy(lab.part, lab.fixed, "overnight")
    lab.set(session, "gas", overnight_cost=109500.0, discount_rate=RATE, lifetime=30)
    south = company(lab.solve(session), "companyFinance", "South")
    earned = base.WEIGHT * (50 - base.COST["gas"]) * base.SIZE["gas"] * PER_YEAR  # only at the peak; oil sets the price there and earns nothing
    hand = -109500.0 * base.SIZE["gas"] + (earned - yearly("gas")) * annuity_factor(30) - yearly("oil") * annuity_factor(25)  # 25 years: the app's life of a unit without one
    close(south["npv"], hand, rtol=1e-6, atol=1)


# ── a run that closes units ──────────────────────────────────────────────────

def _closed_once(block: dict[str, Any], run_years: float = base.YEARS) -> None:
    """What the closing session retires, by hand, in the result block of a run or a chain."""
    rows, ends = by_name(block["rows"]), by_name(block["closings"])
    close([rows[n]["keptMw"] for n in KEPT], list(KEPT.values()))
    assert set(ends) == {"oil", "spare"} and {(e["year"], e["rule"], e["part"]) for e in ends.values()} == {(2030, "economics", "generation")}
    close([ends["oil"]["fixedCostEnds"], ends["spare"]["fixedCostEnds"]], [30 * FOM["oil"], 30 * FOM["spare"]])
    total = block["totals"]
    close(total["keptMw"] + total["retiredMw"], total["beforeMw"])
    close([total["fixedCostKept"], total["fixedCostSaved"]], [sum(FOM[n] * KEPT[n] for n in KEPT), sum(e["fixedCostEnds"] for e in ends.values())])
    close(block["years"], run_years)


def test_retirement_10(lab: Lab) -> None:
    # The run keeps the cheapest and names each closing once.
    _closed_once(lab.closed["result"]["retirement"])  # oil is named four times and closes once
    assert lab.part.tool(lab.closing, "get_study_result", study="retirement", run_name=lab.closed["name"])["result"]["retirement"] == lab.closed["result"]["retirement"]


def test_retirement_11(lab: Lab) -> None:
    # What closed pays nothing and runs no more.
    offers = {n: (KEPT[n], base.COST.get(n, 60.0)) for n in KEPT}
    assert energy(lab.closed) == pytest.approx(mwh(offers))
    assert mwh(offers) == pytest.approx(base.ENERGY)
    close(cost_table(lab.closed), base.TOTAL + sum(RUN_COST[n] * KEPT[n] for n in KEPT), rtol=0, atol=2)  # 13790
    close(company(lab.closed, "companyStatement", "South")["capexAnnual"], FOM["gas"] * 60 + FOM["oil"] * 10, rtol=0, atol=0.01)
    assert by_name(lab.closed["model"]["generators"])["oil"]["p_nom"] == base.SIZE["oil"]  # the project is not changed


def test_retirement_12(lab: Lab) -> None:
    # A composite plant closes with its own fixed cost.
    """35 MW of electricity are 85.4 MW of fuel; the cost stands per MW of fuel, on the link. It keeps for 9.4 per MW and burns for 75: oil keeps the last 10 MW."""
    row = by_name(lab.part.api("GET", "/api/session/sheet/links", params={"session_id": lab.composite})["rows"])["turbine"]
    listed = lab.units(lab.composite)
    assert listed["turbine"]["part"] == "generation" and not listed["turbine_gas_supply"]["mayRetire"]
    close(listed["turbine"]["fixedCostPerMwYear"], row["fom_cost"])
    found = lab.plant["result"]["retirement"]
    ends = by_name(found["closings"])
    assert set(ends) == {"oil", "spare", "turbine"} and ends["turbine"]["component"] == "links"
    close(ends["turbine"]["fixedCostEnds"], row["fom_cost"] * row["p_nom"], rtol=1e-6)
    close(cost_table(lab.plant), cost_table(lab.closed), rtol=0, atol=2)


# ── closing by age, over investment periods ──────────────────────────────────

def test_retirement_13(lab: Lab) -> None:
    # A unit whose lifetime ends is one closing.
    ends = by_name(lab.pathway["result"]["retirement"]["closings"])
    assert {n: (e["year"], e["period"], e["rule"]) for n, e in ends.items()} == {"blank": (2033, 2035, "age"), "oil": (2035, 2035, "age")}  # past closed before, gas a year later
    close([ends["blank"]["fixedCostEnds"], ends["oil"]["fixedCostEnds"]], [0.0, yearly("oil")])


@pytest.mark.parametrize(("year", "there"), [(2030, base.units(spare=(30, 60))), (2035, {n: v for n, v in base.units(spare=(30, 60)).items() if n != "oil"})])
def test_retirement_14(lab: Lab, year: int, there: dict[str, tuple[float, float]]) -> None:
    # A unit past its lifetime does not run.
    seen = next(s for s in lab.pathway["result"]["pathway"]["summaries"] if s["period"] == year)
    hours = seen["modeledHours"] / len(base.TIMES)  # as the run counts them; the next case is about them
    assert {n: v / hours for n, v in energy(lab.pathway, year).items()} == pytest.approx({n: v / base.WEIGHT for n, v in mwh(there).items()})


@pytest.mark.xfail(strict=True, reason="with repeat_all_snapshots the weights of the snapshots sheet are lost and every snapshot counts 1 h (network/snapshots.py: imported_weightings)")
def test_retirement_15(lab: Lab) -> None:
    # A period has the hours of the snapshots.
    close(lab.pathway["result"]["retirement"]["years"], base.YEARS)


@pytest.mark.xfail(strict=True, reason="fixed_cost_table divides fom by the weight of the first period, which n.statistics.fom does not hold (results/stat_metrics.py)")
def test_retirement_16(lab: Lab) -> None:
    # A fixed cost per year does not depend on the weight of a period.
    found = economics(lab.pathway)
    close([found[n]["fixedCostAnnual"] for n in ("coal", "gas")], [yearly("coal"), yearly("gas")], **WHOLE)  # there in both periods


@pytest.mark.xfail(strict=True, reason="the fixed cost of the periods is added up without their weights, beside a margin that has them (results/stat_metrics.py: fixed_cost_table)")
def test_retirement_17(lab: Lab) -> None:
    # The fixed cost of a pathway counts a period as often as its margin.
    years = lab.pathway["result"]["retirement"]["years"]
    close(economics(lab.pathway)["coal"]["fixedCostHorizon"], yearly("coal") * years * sum(TIMES_COUNTED.values()), **WHOLE)


# ── the chain ────────────────────────────────────────────────────────────────

def test_retirement_18(lab: Lab) -> None:
    # The chain closes once and charges once.
    """LT decides; the ST run has the same closings, the sizes that stay and their fixed cost, and the cost of the chain adds it once."""
    result = lab.chain["result"]
    _closed_once(result["retirement"])
    assert result["retirement"]["from"] == "LT"
    close([by_name(lab.chain["model"]["generators"])[n]["p_nom"] for n in KEPT], list(KEPT.values()))
    close([economics(lab.chain)[n]["fixedCostHorizon"] for n in ("coal", "gas", "oil")], [RUN_COST[n] * KEPT[n] for n in ("coal", "gas", "oil")], **WHOLE)
    assert energy(lab.chain) == pytest.approx(base.ENERGY)
    seen = lab.compare(lab.chain, lab.closing)
    kept = sum(RUN_COST[n] * KEPT[n] for n in KEPT)
    close([seen["st"]["cost"], seen["lt"]["investment"], seen["lt"]["chainCost"], seen["lt"]["cost"]], [base.TOTAL, kept, base.TOTAL + kept, base.TOTAL + kept], rtol=0, atol=2)


def test_retirement_19(lab: Lab) -> None:
    # St again closes nothing a second time.
    item = lab.part.api("POST", "/api/chain/runs/st-again", {"sessionId": lab.closing, "run": lab.chain["name"]})
    again = lab.work(item["id"])
    assert again["result"]["retirement"] == lab.chain["result"]["retirement"]
    close([economics(again)[n]["fixedCostHorizon"] for n in ("coal", "gas", "oil")], [700, 180, 110], **WHOLE)


def test_retirement_20(lab: Lab) -> None:
    # The kept capacities go into the sheets.
    session = base.copy(lab.part, lab.closing, "applied")
    lab.part.api("POST", "/api/chain/capacities/apply", {"sessionId": session, "run": lab.chain["name"], "apply": True})
    rows, listed = by_name(lab.part.api("GET", "/api/session/sheet/generators", params={"session_id": session})["rows"]), lab.units(session)
    close([rows[n]["p_nom"] for n in KEPT], list(KEPT.values()))
    close([rows[n]["fom_cost"] for n in KEPT], [FOM[n] for n in KEPT])  # still per year
    close([listed[n]["mw"] for n in KEPT], list(KEPT.values()))
    assert not listed["spare"]["mayRetire"]  # nothing is left to close


def test_retirement_21(lab: Lab) -> None:
    # A chain over periods charges each year and drops what closed.
    """LT sizes gas alone, so its 180 of a year are the investment of the chain. 2035 runs without oil: spare serves its 20 MWh at 60 instead of 50."""
    seen = lab.compare(lab.chain_of_periods, lab.staged)["periods"]
    cost = {2030: base.TOTAL, 2035: base.dispatch({n: v for n, v in base.units(spare=(30, 60)).items() if n != "oil"})[1]}
    kept = RUN_COST["gas"] * base.SIZE["gas"]
    assert [r["period"] for r in seen["rows"]] == list(cost) and cost[2035] == base.TOTAL + 200
    close([r["yearCost"] for r in seen["rows"]], [c + kept for c in cost.values()], rtol=0, atol=2)
    close(seen["ltCost"], sum(TIMES_COUNTED[y] * (c + kept) for y, c in cost.items()), rtol=0, atol=2)
    assert "oil" not in energy(lab.chain_of_periods) and "oil" not in economics(lab.chain_of_periods)


# ── the market simulation: its ledger pays per year ──────────────────────────

def _paid(tables: dict[str, list[dict[str, Any]]], year: int) -> dict[str, float]:
    return {r["subject"]: r["amount"] for r in tables["ledger"] if r["time"] == str(year) and r["reason"] == "fixed_cost"}


def _fleet(retire: dict[str, int]) -> list[dict[str, Any]]:
    """The opening state of the plants, with the year in which each one closes."""
    return [{"asset": n, "component": "generators", "actor": base.OWNER[n], "status": "running", "mw": mw, **({"retire_year": retire[n]} if n in retire else {})} for n, mw in base.SIZE.items()]


def test_retirement_22(lab: Lab) -> None:
    # A closing ends the fixed cost in the ledger and twice is once.
    """``gas`` closes in 2031 by the opening state and by a decision of its company; ``oil`` has 2031 as the end of its lifetime."""
    session = lab.traders("market")
    decided = [{"step": 1, "actor": "South", "kind": "retire", "subject": "gas", "time": 2031, "quantity": 60, "unit": "MW", "reason": "by hand"}]
    lab.fragment(session, RAGNAROK_Sim_state_assets=_fleet({"gas": 2031, "oil": 2031}), RAGNAROK_Sim_decisions=decided)
    tables = lab.market(session)
    assert _paid(tables, 2030) == pytest.approx({n: yearly(n) for n in base.SIZE})
    assert [_paid(tables, year) for year in (2031, 2032)] == [pytest.approx({"coal": yearly("coal")})] * 2
    ends = by_name(tables["retirements"], "asset")
    assert {n: (r["time"], r["rule"]) for n, r in ends.items()} == {"gas": (2031, "economics"), "oil": (2031, "age")}
    close([ends[n]["fixed_cost_ends"] for n in ("gas", "oil")], [yearly("gas"), yearly("oil")])
    told = {r["subject"]: (r["amount"], r["quantity"]) for r in tables["ledger"] if r["reason"].startswith("retirement_")}
    assert told == {n: (0, pytest.approx(yearly(n))) for n in ("gas", "oil")}


@pytest.mark.xfail(strict=True, reason="the opening fleet of a market run is read without build_year and lifetime, so a plant never closes by age (market_clock/state.py: assets_of)")
def test_retirement_23(lab: Lab) -> None:
    # A plant of the sheets closes at the end of its lifetime in the market.
    tables = lab.market(lab.traders("age"))
    assert [(r["asset"], r["time"], r["rule"]) for r in tables["retirements"]] == [("oil", 2031, "age")]
    assert "oil" in _paid(tables, 2030) and "oil" not in _paid(tables, 2031)
