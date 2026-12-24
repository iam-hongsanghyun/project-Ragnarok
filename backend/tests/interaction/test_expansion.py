"""Capacity expansion together with what is before and after it: the sheet, the room, the limits, the solve, the stored result and the next stage.

The hand-overs are listed in ``handovers/expansion.tsv``; ``test_expansion_NN`` is the row of that number.

Every case is the base model (:mod:`backend.tests._base_model`) plus wind that may be built. By hand, for ``x`` MW of wind power at every snapshot (0.8 of what
is built, 5 per MWh, 2 h a snapshot), one more MW of power saves in the run

======== ================= ===============================
x         saving per MW     what it replaces at 0, 2, 4, 6
======== ================= ===============================
0-10      2*(5+15+45+15)    coal, gas, oil, gas
10-30     2*(5+15+15+5)     coal, gas, gas, coal
30-70     2*(5+5+15+5)      coal, coal, gas, coal
======== ================= ===============================

which is 128, 64 and 48 per MW built (times 0.8). The rule of the app for the cost of a MW in a run is that of PyPSA, with ``fom_cost`` stated per year:

    cost = (overnight_cost * r / (1 - (1 + r)^-L) + fom_cost) * hours of the run / 8760

Wind of 650000 at 7 % over 20 years with 4380 a year costs 60.03 in the run, between 64 and 48: the run builds until x = 30, which is 37.5 MW.

A run goes the whole way: the stored session, the payload of the queue, the function of its worker (called here, not in a process of its own) and the stored run.
"""
from __future__ import annotations

import json
import queue
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from backend.tests import _base_model as base
from backend.tests import _function_check as check

RATE, LIFE, SHARE, RUNNING = 0.07, 20, 0.8, 5.0
OVERNIGHT, FIXED = 650_000.0, 4380.0  # currency/MW, currency/MW/year


def annuity(rate: float, years: int) -> float:
    return rate / (1 - (1 + rate) ** -years)


CAPITAL = OVERNIGHT * annuity(RATE, LIFE) * base.YEARS  # 56.03 per MW in the run
FOM = FIXED * base.YEARS  # 4 per MW in the run
FREE = 30 / SHARE  # MW that pay for themselves
WIND = {"name": "wind", "bus": "grid", "carrier": "wind", "owner": "East", "p_nom": 0, "p_nom_extendable": True, "marginal_cost": RUNNING, "p_max_pu": SHARE,
        "overnight_cost": OVERNIGHT, "discount_rate": RATE, "lifetime": LIFE, "fom_cost": FIXED}
CHEAP = 300_000.0  # overnight cost with which every MW that a limit allows is worth building

close = np.testing.assert_allclose


def running_cost(mw: float) -> float:
    """What the units burn in the run beside ``mw`` MW of wind."""
    return base.dispatch(base.units(wind=(SHARE * mw, RUNNING)))[1]


class App:
    """The app with a data folder of its own, and the runs of this file."""

    def __init__(self, part: check.Part, worker: Any) -> None:
        self.part, self.worker, self.base = part, worker, base.load_once(part)
        self.runs: dict[str, Any] = {}

    def add(self, session: str, sheet: str, *rows: dict[str, Any]) -> None:
        self.part.api("PATCH", f"/api/session/sheet/{sheet}", {"sessionId": session, "ops": [{"op": "addRow", "values": r} for r in rows]})

    def rows(self, session: str, sheet: str) -> list[dict[str, Any]]:
        return self.part.api("GET", f"/api/session/sheet/{sheet}", params={"session_id": session})["rows"]

    def tool(self, session: str, name: str, **arguments: Any) -> Any:
        return self.part.tool_with(session, name, **arguments)

    def wind(self, label: str, *more: dict[str, Any], **changed: Any) -> str:
        """The base with wind that may be built, and other units ``more``."""
        session = base.copy(self.part, self.base, label)
        self.add(session, "carriers", *({"name": c} for c in dict.fromkeys(["wind", *(str(r["carrier"]) for r in more)]) if c not in base.SIZE))
        self.add(session, "generators", WIND | changed, *more)
        return session

    def room(self, session: str, part: str | None = None, year: int | None = None) -> dict[str, Any]:
        """The room, which the route and the tool must state alike."""
        by_route = self.part.api("POST", "/api/expansion/room", {"sessionId": session, "part": part, "year": year})
        assert self.part.tool(session, "list_expansion_room", part=part, year=year) == by_route
        return by_route

    def solve(self, session: str, scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
        """The stored result of a run of the session."""
        job = self.part.api("POST", "/api/queue", {"sessionId": session, "scenario": scenario or {}, "options": options}, params={"staged": True})["id"]
        folder = self.part.folder / "data" / "queue" / job
        self.worker._solve_worker(str(folder / "payload.json"), queue.Queue())
        self.part.counts["runs"] += 1
        said = json.loads((folder / "outcome.json").read_text(encoding="utf-8"))
        assert said["status"] == "done", said["error"]
        return self.part.api("GET", f"/api/runs/{said['runName']}")["result"] | {"run": said["runName"], "session": session}

    def once(self, name: str, make: Callable[[], Any]) -> Any:
        """A state or a run that several cases read."""
        if name not in self.runs:
            self.runs[name] = make()
        return self.runs[name]


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:
    """The one upload. The stops of the function check stay off, because they hold for the whole process: other test files may share it."""
    from backend.app.main import app as served

    folder: Path = tmp_path_factory.mktemp("expansion")
    with pytest.MonkeyPatch.context() as patch:
        for name, value in check.own(folder).items():
            patch.setenv(name, value)
        from backend.run.queue import worker
        from backend.structure.stages.market_clock import jobs
        from backend.structure.stages.market_clock import worker as market_worker

        for module in [m for n, m in sys.modules.items() if n.startswith("backend.")]:
            for constant, below in (("SESSION_DIR", "session"), ("RUNS_DIR", "runs"), ("_QUEUE_DIR", "queue")):
                if isinstance(getattr(module, constant, None), Path):
                    patch.setattr(module, constant, folder / "data" / below)
        patch.setattr(check.Guard, "install", lambda *_: None)
        patch.setattr(check, "keep_apart", lambda _: None)
        patch.setattr(worker, "log_to_terminal", lambda: None)
        patch.setattr(jobs, "_launch", lambda store: market_worker.work(store.run))
        patch.setattr(served, "user_middleware", list(served.user_middleware))
        patch.setattr(served, "middleware_stack", None)
        made = App(check.Part("expansion", folder), worker)
        yield made
        print("\n" + ", ".join(f"{n} {what}" for what, n in sorted(made.part.counts.items()) if n))


def sized(result: dict[str, Any], name: str = "wind") -> dict[str, Any]:
    return next(r for r in result["expansionResults"] if r["name"] == name)


def costs(result: dict[str, Any]) -> dict[str, float]:
    return {r["label"].split(" (")[0]: r["value"] for r in result["costBreakdown"]}


# ── states and runs that several cases read ──────────────────────────────────

def free_run(app: App) -> dict[str, Any]:
    """Nothing limits the wind. The run states another discount rate than the row: only that of the row may count."""
    return app.once("free", lambda: app.solve(app.wind("free"), {"discountRate": 0.11}))


def bounds(app: App) -> dict[str, Any]:
    """Each bound of a unit at its edge. Beside at least 40 MW a further MW saves 48 in the run: the two units with a limit cost 29.86, so only the limit stops them; the others 60.03."""
    def make() -> dict[str, Any]:
        cheap = {"overnight_cost": CHEAP}
        return app.solve(app.wind("bounds", WIND | cheap | {"name": "full", "p_nom": 12, "p_nom_max": 12}, WIND | {"name": "least", "p_nom_min": 40, "p_nom_max": 1e12},
                                  WIND | {"name": "dropped", "carrier": "tidal", "p_nom": 12}, p_nom_max=0, **cheap))
    return app.once("bounds", make)


def invest(app: App) -> dict[str, Any]:
    """12 MW stand and 20 may; the rate comes from the tool that fills it in; the run is one that hands its capacities on."""
    def make() -> dict[str, Any]:
        session = app.wind("invest", p_nom=12, p_nom_max=20, discount_rate=None)
        app.tool(session, "fill_discount_rate", discount_rate=RATE)
        return app.solve(session, chainStage={"kind": "invest"})
    return app.once("invest", make)


CABLE = {"name": "cable", "bus0": "coast", "bus1": "grid", "carrier": "AC", "x": 0.2, "r": 0.01, "s_nom": 10, "s_nom_max": 25, "s_nom_extendable": True, "overnight_cost": CHEAP,
         "discount_rate": RATE, "lifetime": LIFE}


def coast(app: App) -> dict[str, Any]:
    """60 MW of wind at a second bus behind a line of 10 MVA that may grow to 25, and a tank of 10 MWh that must grow to 70 and stays empty."""
    def make() -> dict[str, Any]:
        session = app.wind("coast", bus="coast", p_nom=60, p_nom_extendable=False)
        app.add(session, "buses", {"name": "coast", "carrier": "AC", "v_nom": 380, "x": 128, "y": 38})
        app.add(session, "lines", CABLE)
        app.add(session, "stores", {"name": "tank", "bus": "grid", "carrier": "AC", "owner": "East", "e_nom": 10, "e_nom_min": 70, "e_nom_extendable": True, "e_max_pu": 0, "capital_cost": 3})
        return app.solve(session, iterativeExpansion={"enabled": True})
    return app.once("coast", make)


PERIODS = {2030: 2.0, 2040: 5.0}  # weight in the objective
SOLAR_LIFE = 40


def two_periods(app: App) -> dict[str, Any]:
    """Wind of each period under 20 MW and half of the period before; solar of which 12 MW stand since 2020 under 8; tidal under 0; offshore without a growth limit, one
    place of 25 MW with a copy for each period. All that is allowed pays: 29.86 per MW against 32 and more."""
    def make() -> dict[str, Any]:
        cheap = WIND | {"overnight_cost": CHEAP}
        place = [cheap | {"name": f"offshore {y}", "carrier": "offshore", "build_year": y, "p_nom_max": 25} for y in PERIODS]
        session = app.wind("periods", cheap | {"name": "wind 2040", "build_year": 2040}, cheap | {"name": "tidal", "carrier": "tidal", "build_year": 2030},
                           cheap | {"name": "solar", "carrier": "solar", "p_nom": 12, "build_year": 2020, "lifetime": SOLAR_LIFE}, *place, build_year=2030, overnight_cost=CHEAP)
        app.add(session, "RAGNAROK_SitingPotential", *({"application": "shore", "piece": "north", "sheet": "generators", "name": r["name"]} for r in place))
        for sheet in ("snapshots", "loads-p_set"):
            app.part.api("PATCH", f"/api/session/sheet/{sheet}", {"sessionId": session, "ops": [
                *({"op": "set", "row": i, "column": "period", "value": 2030} for i in range(4)), *({"op": "addRow", "values": r | {"period": 2040}} for r in base.SHEETS[sheet])]})
        app.tool(session, "set_carrier_growth_limit", carrier="wind", max_growth=20, max_relative_growth=0.5)
        app.tool(session, "set_carrier_growth_limit", carrier="solar", max_growth=8)
        app.tool(session, "set_carrier_growth_limit", carrier="tidal", max_growth=0)
        return app.solve(session, pathwayConfig={"enabled": True, "snapshotMappingMode": "explicit_period_column",
                                                 "periods": [{"period": p, "objectiveWeight": w, "yearsWeight": w + 1} for p, w in PERIODS.items()]})
    return app.once("periods", make)


def project(name: str, carrier: str, most: float) -> dict[str, Any]:
    return {"project": name, "actor": "East", "carrier": carrier, "bus": "grid", "max_mw": most, "capex": CHEAP, "connection_cost": 0, "fixed_cost": FIXED,
            "variable_cost": 3 if carrier == "wind" else RUNNING, "availability": SHARE, "lead_years": 1, "life_years": LIFE, "finance": "plain", "co2": 0.3}


def market(app: App) -> str:
    """Projects of four carriers. Gas: at most 75 MW, of which 60 stand, and 8 a year. Coal: what stands. Oil: 0. Wind: no limit but its own 11 MW, and first in the order of
    cost. At the bus 14 MW may begin in a year."""
    def make() -> str:
        session = base.copy(app.part, app.base, "projects")
        app.add(session, "RAGNAROK_SimActors", *({"actor": a, "type": t} for a, t in (("North", "generator"), ("South", "generator"), ("East", "entrant"))))
        app.add(session, "RAGNAROK_SimProjects", project("gas new", "gas", 50), project("coal new", "coal", 50), project("oil new", "oil", 50), project("wind new", "wind", 11))
        app.add(session, "RAGNAROK_SimFinance", {"finance": "plain", "base_rate": RATE, "spread": 0, "max_debt_share": 0, "dscr": 1.3, "tenor_years": 10, "equity_return": RATE,
                                                 "tax_rate": 0, "terms": "real"})
        app.add(session, "RAGNAROK_SimOutlooks", {"applies_to": "all", "price": "last_year", "sells": "available", "curtailment": "ignored", "building": "ignored"})
        app.add(session, "RAGNAROK_SimMarket", *({"name": k, "value": v} for k, v in (("price_rule", "uniform"), ("constrained_on", "cost"), ("constrained_off", "none"))))
        app.add(session, "RAGNAROK_SimBaseline", *({"name": k, "value": v} for k, v in (
            ("time", "all"), ("series_year", 2030), ("demand", "uses"), ("retirement", "none"), ("project_cost", "policy"), ("discount_rate", RATE), ("last_year", 2034))))
        app.part.api("POST", "/api/market/settings", {"sessionId": session, "settings": {
            "fromYear": 2030, "toYear": 2032, "seriesYear": 2030, "stages": {"LT": "optimise", "PASA": "off", "MT": "off", "ST": "off"}}})
        for limit in ({"applies_to": "gas", "mw": 75}, {"applies_to": "gas", "mw": 8, "kind": "building"}, {"applies_to": "coal", "mw": 100}, {"applies_to": "oil", "mw": 0},
                      {"applies_to": "grid", "mw": 14, "kind": "connection"}):
            app.tool(session, "set_capacity_limit", **limit)
        return session
    return str(app.once("projects", make))


def market_run(app: App) -> tuple[dict[tuple[str, int], float], list[dict[str, Any]]]:
    """``({(project, year): MW that begin}, assets at the end)`` of three years in which LT is solved.

    A MW costs 300000 * annuity + 4380 = 32,698 a year and saves at least 0.8 * 80 * 8760 / 8 = 70,080, so all that is allowed is built, wind first."""
    def make() -> Any:
        run = app.part.api("POST", "/api/market/runs", {"sessionId": market(app)})["run"]
        app.part.counts["market runs"] += 1
        found = app.part.api("GET", f"/api/market/runs/{run}")
        assert found["status"] == "done", found["error"]
        rows = app.part.api("GET", f"/api/market/runs/{run}/table", params={"table": "decisions"})["rows"]
        return ({(r["subject"], int(r["time"])): r["quantity"] for r in rows if r["kind"] == "build"},
                app.part.api("GET", f"/api/market/runs/{run}/state", params={"year": 2032})["tables"]["state_assets"])
    return app.once("market run", make)


def of_all_parts(app: App) -> str:
    """Wind, a gas unit and a battery that may grow, with a limit and a growth limit on each carrier, and one limit for all."""
    def make() -> str:
        session = app.wind("parts", WIND | {"name": "gas new", "carrier": "gas", "p_nom_max": 70}, p_nom=12, p_nom_max=20)
        app.add(session, "carriers", {"name": "battery"})
        app.add(session, "storage_units", {"name": "cells", "bus": "grid", "carrier": "battery", "owner": "East", "p_nom": 6, "p_nom_max": 15, "p_nom_extendable": True, "max_hours": 3})
        for carrier, most, growth in (("wind", 32, 13), ("gas", 75, 17), ("battery", 11, 19), ("all", 500, None)):
            app.tool(session, "set_capacity_limit", applies_to=carrier, mw=most)
            if growth:
                app.tool(session, "set_carrier_growth_limit", carrier=carrier, max_growth=growth)
        return session
    return str(app.once("parts", make))


def analysis(app: App, run: dict[str, Any], topic: str) -> dict[str, Any]:
    """A topic of the analysis of a run, which the route and the tool must state alike."""
    by_route = app.part.api("GET", f"/api/runs/{run['run']}/analysis/{topic}")
    assert app.part.tool(run["session"], "get_run_analysis", run_name=run["run"], topic=topic) == by_route
    return by_route


# ── the sheet -> the size -> the stored result ───────────────────────────────

def test_expansion_01(app: App) -> None:
    """Cost columns -> size: what pays for itself, with the rate of the row. Per year = per run / (8 / 8760); what stood + what is new = the whole."""
    built = sized(free_run(app))
    close((built["p_nom_opt_mw"], built["delta_mw"]), (FREE, FREE), rtol=0, atol=0.051)  # stored with one decimal
    close(built["capital_cost"], CAPITAL, rtol=0, atol=0.006)  # stored with two
    close((built["capex_annual"], built["overnight_total"]), (FREE * OVERNIGHT * annuity(RATE, LIFE), FREE * OVERNIGHT), rtol=1e-6)
    close(built["capex_installed"] + built["capex_expanded"], FREE * CAPITAL, rtol=0, atol=1.1)


def test_expansion_02(app: App) -> None:
    """Size -> dispatch and prices: 30 MW for 8 h, generation = load, and a size that nothing limits earns its fixed cost: sum of 2 h * 0.8 * (price - 5) = 60.03."""
    run = free_run(app)
    energy = {r["label"]: r["value"] for r in run["carrierMix"]}
    close(energy["wind"], 30 * base.HOURS, rtol=0, atol=0.06)
    close(sum(energy.values()), sum(base.LOAD) * base.WEIGHT, rtol=0, atol=0.2)
    price = [r["value"] for r in run["systemPriceSeries"]]
    close(sum(base.WEIGHT * SHARE * (p - RUNNING) for p in price), CAPITAL + FOM, rtol=0, atol=0.05)  # prices are stored with two decimals


def test_expansion_03(app: App) -> None:
    """Capital and fixed cost -> cost of the run, each once: 12800 - 10 * 160 - 20 * 80 of fuel, 37.5 * 56.03 and 37.5 * 4."""
    found = costs(free_run(app))
    close((found["Fuel cost"], found["Capital cost"], found["Fixed O&M"]), (base.TOTAL - 3200, FREE * CAPITAL, FREE * FOM), rtol=0, atol=0.51)  # whole numbers
    close(running_cost(FREE), base.TOTAL - 3200, rtol=1e-12)
    close(sum(found.values()), base.TOTAL - 3200 + FREE * (CAPITAL + FOM), rtol=0, atol=1.6)


def test_expansion_04(app: App) -> None:
    """Size -> the report."""
    run = free_run(app)
    report = app.part.api("GET", f"/api/reports/{run['run']}/investor")
    [row] = next(b for s in report["sections"] for b in s["blocks"] if b.get("title") == "Capacity changes chosen by the optimisation")["rows"]
    close((row["p_nom_mw"], row["p_nom_opt_mw"], row["delta_mw"]), (0, FREE, FREE), rtol=0, atol=0.051)
    close(row["capex_annual"], FREE * OVERNIGHT * annuity(RATE, LIFE), rtol=1e-6)
    by_tool = app.part.tool(run["session"], "get_report", run_name=run["run"], perspective="investor")
    assert [s["blocks"] for s in by_tool["sections"]] == [s["blocks"] for s in report["sections"]]


def test_expansion_05(app: App) -> None:
    """Size -> the comparison of two runs: 200 MW stood in both; the second has a unit held at 0, one at the 12 that stood, and one dropped from 12 to 0."""
    names, topics = [free_run(app)["run"], bounds(app)["run"]], ["installed-capacity", "capacity"]
    items = app.part.api("GET", "/api/results/compare", params={"runs": ",".join(names), "topics": ",".join(topics)})["items"]
    mixes = [{r["label"]: r["value"] for r in i["capacityMix"]} for i in items]
    close([m["wind"] for m in mixes], (FREE, 12 + 40), rtol=0, atol=1e-5)
    close([i["generatorCapacityMw"] for i in items], (200 + FREE, 200 + 52), rtol=0, atol=1e-5)
    close([sum(m.values()) for m in mixes], [i["generatorCapacityMw"] for i in items], rtol=1e-12)
    assert app.part.tool(app.base, "compare_runs", run_names=names, topics=topics)["items"] == items
    close(mixes[1].get("tidal", 0), 0, atol=1e-5)
    assert {r["name"]: r["optimisedMw"] for r in items[1]["expansion"]} == {"wind": 0, "full": 12, "least": 40, "dropped": 0}


@pytest.mark.xfail(strict=True, reason="analysis.py:300 adds the MWh of stores and the MVA of lines to the MW of plants, and the card says MW")
def test_expansion_06(app: App) -> None:
    """Size -> MW of new build. The run with the coast has no new plant: 15 MVA of a line and 60 MWh of a tank are no MW of a plant."""
    found = analysis(app, free_run(app), "totals")["expansion"]
    close((found["totalNewBuildMw"], found["newBuildCount"]), (FREE, 1), rtol=0, atol=0.051)
    close(found["totalCapexAnnual"], FREE * OVERNIGHT * annuity(RATE, LIFE), rtol=1e-6)
    assert analysis(app, coast(app), "totals")["expansion"]["totalNewBuildMw"] in (0, 15)


@pytest.mark.xfail(strict=True, reason="analysis.py:153 takes the size before the run where the run chose 0")
def test_expansion_07(app: App) -> None:
    """Size -> the table of carriers. A unit of 12 MW that the run dropped has 0, as in the comparison."""
    for run, wind, most in ((free_run(app), FREE, 200 + FREE), (bounds(app), 52, 200 + 52)):
        found = analysis(app, run, "carrier-performance")
        rows = {r["carrier"]: r["nameplateMw"] for r in found["rows"]}
        close(rows["wind"], wind, rtol=0, atol=1e-5)
        close(sum(rows.values()), found["totals"]["nameplateMw"], rtol=1e-12)
        close(rows.get("tidal", 0), 0, atol=1e-5)
        close(found["totals"]["nameplateMw"], most, rtol=0, atol=1e-5)


def test_expansion_08(app: App) -> None:
    """Size -> the companies: East has 37.5 MW and pays their annuity and fixed cost of a year."""
    run = free_run(app)
    size = {r["company"]: r["capacityMW"] for r in run["companies"]["companies"]}
    close((size["East"], size["North"], size["South"]), (FREE, 100, 60 + 40), rtol=0, atol=0.051)
    statement = {r["company"]: r for r in run["companyStatement"]["companies"]}
    close(statement["East"]["capexAnnual"], FREE * (OVERNIGHT * annuity(RATE, LIFE) + FIXED), rtol=1e-6)
    close(sum(r["capexAnnual"] for r in statement.values()), run["companyStatement"]["totals"]["capexAnnual"], rtol=1e-9)


def test_expansion_09(app: App) -> None:
    """Size -> the economics of the units: margin = fixed cost, so nothing is left."""
    units = {r["name"]: r for r in free_run(app)["generatorEconomics"]["generators"]}
    close((units["wind"]["capacityMw"], units["wind"]["fixedCostHorizon"]), (FREE, FREE * (CAPITAL + FOM)), rtol=0, atol=0.51)
    close(units["wind"]["grossMargin"], FREE * (CAPITAL + FOM), rtol=0, atol=1.1)
    close(units["wind"]["fixedCostAnnual"], FREE * (OVERNIGHT * annuity(RATE, LIFE) + FIXED), rtol=1e-6)
    close(sum(r["capacityMw"] for r in units.values()), 200 + FREE, rtol=0, atol=0.051)


# ── the bounds of a unit, and the next stage ─────────────────────────────────

def test_expansion_10(app: App) -> None:
    """Bounds -> room -> size: a limit of 0 builds nothing, one equal to what stands nothing more, a least size above what pays is built exactly; blank and 1e12 are no limit."""
    [asset] = app.room(invest(app)["session"], year=2030)["candidates"]
    assert (asset["size"], asset["most"], asset["room"]) == (12, 20, 20 - 12)
    built = sized(invest(app))
    close((built["p_nom_opt_mw"], built["delta_mw"]), (20, 20 - 12), rtol=0, atol=1e-6)
    close((built["capex_installed"], built["capex_expanded"], built["fom_total"]), (12 * CAPITAL, 8 * CAPITAL, 20 * FOM), rtol=0, atol=0.51)
    run = bounds(app)
    room = {r["name"]: (r["least"], r["most"], r["room"]) for r in app.room(run["session"])["candidates"]}
    assert room == {"wind": (0, 0, 0), "full": (0, 12, 0), "least": (40, None, None), "dropped": (0, None, None)}
    close([sized(run, n)["p_nom_opt_mw"] for n in room], (0, 12, 40, 0), rtol=0, atol=1e-6)
    close(costs(run)["Fuel cost"], running_cost(52), rtol=0, atol=0.51)


def test_expansion_11(app: App) -> None:
    """The rate that the tool fills in -> the row -> the cost of the run."""
    run = invest(app)
    assert app.rows(run["session"], "generators")[-1]["discount_rate"] == RATE
    close(sized(run)["capital_cost"], CAPITAL, rtol=0, atol=0.006)
    close(costs(run)["Capital cost"], 20 * CAPITAL, rtol=0, atol=0.51)


def test_expansion_12(app: App) -> None:
    """Chosen sizes -> the sheet of the next stage: 20 MW that stand, no room, and fuel for what 20 MW leave."""
    run = invest(app)
    session = base.copy(app.part, run["session"], "fixed")
    [handed] = run["chainCapacities"]["rows"]
    close((handed["before"], handed["value"]), (12, 20), rtol=0, atol=1e-6)
    close(run["chainCapacities"]["investment"], 20 * (CAPITAL + FOM), rtol=0, atol=1.1)
    app.part.api("POST", "/api/chain/capacities/apply", {"sessionId": session, "run": run["run"], "apply": True})
    row = app.rows(session, "generators")[-1]
    close(row["p_nom"], 20, rtol=0, atol=1e-6)
    assert app.room(session)["candidates"] == []
    fixed = app.solve(session)
    assert fixed["expansionResults"] == []
    close(costs(fixed)["Fuel cost"], running_cost(20), rtol=0, atol=0.51)
    close(sum(r["value"] for r in fixed["carrierMix"]), sum(base.LOAD) * base.WEIGHT, rtol=0, atol=0.2)


# ── fixed plus variable MW, counted once ─────────────────────────────────────

def capped(app: App, session: str, scenario: dict[str, Any] | None = None) -> None:
    run = app.solve(session, scenario)
    close(sized(run)["p_nom_opt_mw"], 25 - 5, rtol=0, atol=1e-6)
    close(costs(run)["Fuel cost"], running_cost(25), rtol=0, atol=0.51)


OLD = {"name": "old", "bus": "grid", "carrier": "wind", "owner": "East", "marginal_cost": RUNNING, "p_max_pu": SHARE, "p_nom": 5}


def test_expansion_13(app: App) -> None:
    """25 MW of wind with 5 that are fixed: the other unit, of which 12 stand, is 20."""
    capped(app, app.wind("native", OLD, p_nom=12), {"constraints": [{"enabled": True, "metric": "carrier_max_cap", "carrier": "wind", "value": 25, "label": "most wind"}]})


def test_expansion_14(app: App) -> None:
    """The same as a line of text, with the 40 MW of oil beside it: 65."""
    session = app.wind("text", OLD, p_nom=12)
    app.tool(session, "set_custom_dsl", text="cap(wind) + cap(oil) <= 65")
    capped(app, session)


def test_expansion_15(app: App) -> None:
    """186 MW asked, 90 + 48 + 28 = 166 stand, so 20 credited MW of wind at 0.5 are 40 MW. The last one saves 48 of its 60.03: the price of a credited MW is the rest / 0.5."""
    credit = {"coal": 0.9, "gas": 0.8, "oil": 0.7, "wind": 0.5}
    run = app.solve(app.wind("market"), capacityMarketConfig={"enabled": True, "mode": "clearing", "requirement": "mw", "requirementMw": 186,
                                                              "credits": [{"carrier": c, "credit": v} for c, v in credit.items()]})
    found = run["capacityMarket"]
    close((sized(run)["p_nom_opt_mw"], found["creditedMw"]), ((186 - 166) / 0.5, 186), rtol=0, atol=1e-6)
    close(found["price"], (CAPITAL + FOM - 48) / 0.5 / base.YEARS, rtol=1e-6)
    close(sum(r["incomeRun"] for r in found["rows"]), 186 * found["price"] * base.YEARS, rtol=1e-9)
    close(found["paidRun"], sum(r["incomeRun"] for r in found["rows"]), rtol=1e-9)


# ── two investment periods ───────────────────────────────────────────────────

def test_expansion_16(app: App) -> None:
    """Growth limits -> the list. 0 is a limit, blank and taken off are none, and a ratio without its basis is named."""
    before = app.room(two_periods(app)["session"])
    growth = {r["carrier"]: (r["maxGrowth"], r["maxRelativeGrowth"], r["parts"]) for r in before["growth"]}
    assert growth["wind"] == (20, 0.5, ["renewables"]) and growth["solar"] == (8, None, ["renewables"]) and growth["tidal"] == (0, None, ["generation"])
    assert growth["coal"][:2] == (None, None) and not any("max_relative_growth" in n for n in before["notes"])
    session = base.copy(app.part, two_periods(app)["session"], "cleared")
    app.tool(session, "set_carrier_growth_limit", carrier="wind", clear=True)
    assert [(r["maxGrowth"], r["maxRelativeGrowth"]) for r in app.room(session)["growth"] if r["carrier"] == "wind"] == [(None, None)]
    app.tool(session, "set_carrier_growth_limit", carrier="wind", max_relative_growth=0.5)
    assert any("max_relative_growth only where max_growth" in n for n in app.room(session)["notes"])


def test_expansion_17(app: App) -> None:
    """Growth limits -> new units: 20, then 20 + 0.5 * 20; 0 builds nothing; without a limit all 25 MW at once."""
    close([sized(two_periods(app), n)["p_nom_opt_mw"] for n in ("wind", "wind 2040", "tidal", "offshore 2030")], (20, 30, 0, 25), rtol=0, atol=1e-6)


@pytest.mark.xfail(strict=True, reason="PyPSA counts the whole size of a unit in the first period, so max_growth cuts what already stands")
def test_expansion_18(app: App) -> None:
    """Growth limit -> a unit of which 12 MW stand since 2020: 8 may be new, so 20."""
    close(sized(two_periods(app), "solar")["p_nom_opt_mw"], 12 + 8, rtol=0, atol=1e-6)


def test_expansion_19(app: App) -> None:
    """Capital cost by period -> cost of the run: a unit pays in every period in which it stands, by the weight of the period."""
    run, mine = two_periods(app), CHEAP * annuity(RATE, LIFE) * base.YEARS
    close([sized(run, n)["capex_weighted"] for n in ("wind", "wind 2040", "offshore 2030")], (20 * mine * 7, 30 * mine * 5, 25 * mine * 7), rtol=0, atol=0.51)
    assert sized(run, "wind 2040")["capex_by_period"]["2030"] == 0
    close(costs(run)["Capital cost"], sum(r["capex_weighted"] for r in run["expansionResults"]), rtol=0, atol=3.1)


@pytest.mark.xfail(strict=True, reason="results/expansion.py:155 leaves fom_total out of a run with periods, so the cost of the run lacks what the solver paid")
def test_expansion_20(app: App) -> None:
    """Fixed cost by period -> cost of the run: 4 per MW in each period in which the unit stands, by the weight of the period."""
    run = two_periods(app)
    paid = sum(FOM * r["p_nom_opt_mw"] * PERIODS[p] for r in run["expansionResults"] for p in r["active_periods"])
    close(costs(run).get("Fixed O&M", 0), paid, rtol=0, atol=0.51)


@pytest.mark.xfail(strict=True, reason="summaries.py:132 states the capital cost of the 8 h of the run as capexAnnual")
def test_expansion_21(app: App) -> None:
    """Capital cost by period -> the summary of a period, per year: 300000 * annuity of each MW that stands."""
    run = two_periods(app)
    stands = {2030: ("wind", "offshore 2030"), 2040: ("wind", "wind 2040", "offshore 2030")}
    by_hand = [CHEAP * (annuity(RATE, LIFE) * sum(sized(run, n)["p_nom_opt_mw"] for n in names) + annuity(RATE, SOLAR_LIFE) * sized(run, "solar")["p_nom_opt_mw"]) for names in stands.values()]
    close([s["capexAnnual"] for s in run["pathway"]["summaries"]], by_hand, rtol=1e-3)


def test_expansion_22(app: App) -> None:
    """A place with a copy for each period -> 25 MW in all, built at once because it then serves both."""
    close([sized(two_periods(app), f"offshore {y}")["p_nom_opt_mw"] for y in PERIODS], (25, 0), rtol=0, atol=1e-6)


# ── limits on new capacity: the market simulation ────────────────────────────

def test_expansion_23(app: App) -> None:
    """Limits -> room of the projects: 75 - 60, 100 - 100, and 0 is a limit, not a blank. Without the limit the project has its own 50 MW."""
    session = market(app)
    room = app.room(session)
    assert {r["project"]: (r["left"], r["room"]) for r in room["projects"]} == {"gas new": (50, 75 - 60), "coal new": (50, 0), "oil new": (50, 0), "wind new": (11, 11)}
    totals = {r["applies_to"]: (r["standing"], r["left"]) for r in room["limits"] if r["kind"] == "total"}
    assert totals == {"gas": (60, 15), "coal": (100, 0), "oil": (40, 0)} and sum(stands for stands, _ in totals.values()) == sum(base.SIZE.values())
    listed = app.part.api("POST", "/api/market/capacity-limits", {"sessionId": session})
    assert app.part.tool(session, "get_capacity_limits") == listed
    assert listed["rows"] == [{k: v for k, v in r.items() if k != "parts"} for r in room["limits"]]
    session = base.copy(app.part, session, "removed")
    app.tool(session, "set_capacity_limit", applies_to="gas", mw=None)
    assert {r["project"]: r["room"] for r in app.room(session)["projects"]} == {"gas new": 50, "coal new": 0, "oil new": 0, "wind new": 11}


def test_expansion_24(app: App) -> None:
    """Total -> LT: 15 MW of gas in all, the last 4 in 2032; coal at its limit and oil over it build nothing; wind, without a limit, all of its 11."""
    built, _ = market_run(app)
    close(built["gas new", 2032], 15 - 3 - 8, rtol=0, atol=1e-5)
    close(sum(mw for (name, _), mw in built.items() if name == "gas new"), 75 - 60, rtol=0, atol=1e-5)
    assert {name for name, _ in built} == {"gas new", "wind new"}
    close(sum(mw for (name, _), mw in built.items() if name == "wind new"), 11, rtol=0, atol=1e-5)


def test_expansion_25(app: App) -> None:
    """MW of a carrier that may begin in a year -> LT: 8 in 2031, of the 12 that the total then leaves."""
    close(market_run(app)[0]["gas new", 2031], 8, rtol=0, atol=1e-5)


def test_expansion_26(app: App) -> None:
    """MW that may begin at a bus in a year -> LT: 14 in 2030, 11 of wind, which costs least, and 3 of gas."""
    built, _ = market_run(app)
    close([built["wind new", 2030], built["gas new", 2030]], (11, 14 - 11), rtol=0, atol=1e-5)
    close(sum(mw for (_, year), mw in built.items() if year == 2030), 14, rtol=0, atol=1e-5)


def test_expansion_27(app: App) -> None:
    """Assets at the end of a run -> room of the next: 15 MW of gas count once, whether they stand or are being built."""
    _, assets = market_run(app)
    session = base.copy(app.part, market(app), "after")
    app.add(session, "RAGNAROK_Sim_state_assets", *({k: v for k, v in a.items() if v is not None} for a in assets))
    room = app.room(session, year=2033)
    got = {r["project"]: (r["used"], r["left"], r["room"]) for r in room["projects"]}
    close([got["gas new"], got["wind new"]], [(15, 50 - 15, 0), (11, 0, 0)], rtol=0, atol=1e-5)
    [gas] = [r for r in room["limits"] if r["kind"] == "total" and r["applies_to"] == "gas"]
    close((gas["standing"] + gas["building"] + gas["waiting"], gas["left"]), (60 + 15, 0), rtol=0, atol=1e-5)


# ── the parts, the project file, the network and the tools ───────────────────

def test_expansion_28(app: App) -> None:
    """Parts -> whose row it is: each has its own carriers, together they are all, and a limit for all is shown for every part with plants."""
    session, year = of_all_parts(app), 2030
    whole, parts = app.room(session, year=year), {p: app.room(session, p, year) for p in ("generation", "renewables", "storage", "network")}
    assert {p: [(r["name"], r["room"]) for r in found["candidates"]] for p, found in parts.items()} == {
        "generation": [("gas new", 70)], "renewables": [("wind", 20 - 12)], "storage": [("cells", 15 - 6)], "network": []}
    assert sorted(r["name"] for r in whole["candidates"]) == sorted(r["name"] for found in parts.values() for r in found["candidates"])
    own = {"generation": ("gas", 60, 15, 17), "renewables": ("wind", 12, 20, 13), "storage": ("battery", 6, 5, 19)}  # carrier, MW that stand, MW left, growth
    for part, (carrier, stands, left, growth) in own.items():
        assert {r["applies_to"]: (r["standing"], r["left"]) for r in parts[part]["limits"]} == {carrier: (stands, left), "all": (200 + 12 + 6, 500 - 218)}, part
        assert {r["carrier"]: r["maxGrowth"] for r in parts[part]["growth"] if r["maxGrowth"] is not None} == {carrier: growth}, part
    assert parts["network"]["limits"] == []


def test_expansion_29(app: App) -> None:
    """Project file -> the room, as in the session it was saved from."""
    session, target = of_all_parts(app), app.part.new_session("file")
    content = app.part.api("GET", "/api/project-file", params={"session_id": session})
    app.part.api("POST", "/api/project-file", params={"session_id": target}, files={"file": ("project.db", content)})
    found = app.room(target, year=2030)
    assert [r["room"] for r in found["candidates"]] == [20 - 12, 70, 15 - 6]
    assert found == app.room(session, year=2030)


def test_expansion_30(app: App) -> None:
    """Bounds of a line -> room -> size: 10 MVA may be 25, which the run builds, and 25 MW of wind come through. At its limit there is no room, and blank is no limit."""
    run = coast(app)
    [cable] = app.room(run["session"], "network")["candidates"]
    assert (cable["size"], cable["most"], cable["room"], cable["unit"]) == (10, 25, 25 - 10, "MVA")
    close((sized(run, "cable")["p_nom_opt_mw"], sized(run, "cable")["delta_mw"]), (25, 15), rtol=0, atol=1e-6)
    close(costs(run)["Fuel cost"], base.dispatch(base.units(wind=(25, RUNNING)))[1], rtol=0, atol=0.51)
    close(costs(run)["Capital cost"], 25 * CHEAP * annuity(RATE, LIFE) * base.YEARS + 70 * 3, rtol=0, atol=1.1)
    session = base.copy(app.part, run["session"], "cable")
    for most, room in ((10, 0), (0, -10), (None, None)):
        app.part.api("PATCH", "/api/session/sheet/lines", {"sessionId": session, "ops": [{"op": "set", "row": 0, "column": "s_nom_max", "value": most}]})
        assert app.room(session, "network")["candidates"][0]["room"] == room


def test_expansion_31(app: App) -> None:
    """MW by which a line may be widened in the market simulation -> what it has left: on top of the 10 that the sheet states."""
    session = base.copy(app.part, market(app), "widened")
    app.add(session, "buses", {"name": "coast", "carrier": "AC", "v_nom": 380, "x": 128, "y": 38})
    app.add(session, "lines", CABLE)
    app.add(session, "RAGNAROK_SimLines", {"line": "cable", "max_mw": 35})
    [line] = app.room(session, "network", 2030)["lines"]
    assert (line["stated"], line["most"], line["added"], line["left"]) == (10, 35, 0, 35)


def test_expansion_32(app: App) -> None:
    """Capacity of a carrier up to a target -> bound of its unit -> room: 90 - 60. At what stands there is no room, and a target below it is the size."""
    session = base.copy(app.part, app.base, "scaled")
    asked = {"sessionId": session, "carrier": "gas", "mode": "cap"}
    unit = {mw: next(g for g in app.part.api("POST", "/api/transform/scale-carrier-capacity", asked | {"targetMw": mw})["model"]["generators"] if g["name"] == "gas") for mw in (90, 60, 0)}
    assert {mw: (g["p_nom"], g["p_nom_max"]) for mw, g in unit.items()} == {90: (60, 90), 60: (60, 60), 0: (0, 0)}
    app.tool(session, "adjust_carrier_capacity", carrier="gas", target_mw=90, mode="cap")
    [gas] = app.room(session)["candidates"]
    assert (gas["size"], gas["most"], gas["room"]) == (60, 90, 90 - 60)
