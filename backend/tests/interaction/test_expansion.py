"""Capacity expansion together with what is before and after it: the sheet, the room, the limits, the solve, the stored result and the next stage.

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


# ── the sheet -> the annuity -> the size -> the stored result ────────────────

def free_run(app: App) -> dict[str, Any]:
    """Nothing limits the wind. The run states another discount rate than the row: only that of the row may count."""
    return app.once("free", lambda: app.solve(app.wind("free"), {"discountRate": 0.11}))


def test_the_run_builds_what_pays_for_itself(app: App) -> None:
    built = sized(free_run(app))
    close((built["p_nom_opt_mw"], built["delta_mw"]), (FREE, FREE), rtol=0, atol=0.051)  # stored with one decimal
    close(built["capital_cost"], CAPITAL, rtol=0, atol=0.006)  # stored with two


def test_the_cost_of_what_is_built_is_stated_once(app: App) -> None:
    """Fuel + capital + fixed cost, each once, and per year = per run / (8 / 8760)."""
    run = free_run(app)
    built, found = sized(run), costs(run)
    close((found["Fuel cost"], found["Capital cost"], found["Fixed O&M"]), (running_cost(FREE), FREE * CAPITAL, FREE * FOM), rtol=0, atol=0.51)  # whole numbers
    close(running_cost(FREE), base.TOTAL - 10 * 160 - 20 * 80, rtol=1e-12)  # the table above
    close(sum(found.values()), base.TOTAL - 3200 + FREE * (CAPITAL + FOM), rtol=0, atol=1.6)
    close(built["capex_annual"], FREE * OVERNIGHT * annuity(RATE, LIFE), rtol=1e-6)
    close(built["overnight_total"], FREE * OVERNIGHT, rtol=1e-9)
    close(built["capex_installed"] + built["capex_expanded"], built["capex_horizon"], rtol=0, atol=1.1)


def test_what_is_built_gives_power_and_earns_its_cost_from_the_prices(app: App) -> None:
    """Generation = load, and a size that nothing limits earns exactly its fixed cost: sum of 2 h * 0.8 * (price - 5) = 60.03."""
    run = free_run(app)
    energy = {r["label"]: r["value"] for r in run["carrierMix"]}
    close(energy["wind"], 30 * base.HOURS, rtol=0, atol=0.06)
    close(sum(energy.values()), sum(base.LOAD) * base.WEIGHT, rtol=0, atol=0.2)
    price = [r["value"] for r in run["systemPriceSeries"]]
    close(sum(base.WEIGHT * SHARE * (p - RUNNING) for p in price), CAPITAL + FOM, rtol=0, atol=0.05)  # prices are stored with two decimals


# ── the room -> the solve at the limit -> the next stage ─────────────────────

def invest(app: App) -> dict[str, Any]:
    """12 MW stand and 20 may; the rate comes from the tool that fills it in; the run is one that hands its capacities on."""
    def make() -> dict[str, Any]:
        session = app.wind("invest", p_nom=12, p_nom_max=20, discount_rate=None)
        for _ in range(2):
            app.tool(session, "fill_discount_rate", discount_rate=RATE)
        assert app.rows(session, "generators")[-1]["discount_rate"] == RATE
        [asset] = app.room(session)["candidates"]
        return app.solve(session, chainStage={"kind": "invest"}) | {"room": asset}
    return app.once("invest", make)


def test_the_room_is_what_the_run_then_builds(app: App) -> None:
    run = invest(app)
    room, built = run["room"], sized(run)
    assert (room["part"], room["size"], room["most"], room["room"]) == ("renewables", 12, 20, 20 - 12)
    close((built["p_nom_opt_mw"], built["delta_mw"]), (room["most"], room["room"]), rtol=0, atol=1e-6)
    close(built["capital_cost"], CAPITAL, rtol=0, atol=0.006)
    close((built["capex_installed"], built["capex_expanded"], built["fom_total"]), (12 * CAPITAL, 8 * CAPITAL, 20 * FOM), rtol=0, atol=0.51)


def test_the_capacities_handed_on_are_fixed_once(app: App) -> None:
    """The sheet has 20 MW after the first time and after the second, there is no room any more, and the next run burns what 20 MW leave."""
    run = invest(app)
    session = base.copy(app.part, run["session"], "fixed")
    [handed] = run["chainCapacities"]["rows"]
    close((handed["before"], handed["value"]), (12, 20), rtol=0, atol=1e-6)
    close(run["chainCapacities"]["investment"], 20 * (CAPITAL + FOM), rtol=0, atol=1.1)
    for _ in range(2):
        app.part.api("POST", "/api/chain/capacities/apply", {"sessionId": session, "run": run["run"], "apply": True})
        row = app.rows(session, "generators")[-1]
        close(row["p_nom"], 20, rtol=0, atol=1e-6)
        assert row["p_nom_extendable"] in (False, 0)
    assert app.room(session)["candidates"] == []
    fixed = app.solve(session)
    assert fixed["expansionResults"] == []
    close(costs(fixed)["Fuel cost"], running_cost(20), rtol=0, atol=0.51)


def test_the_bounds_of_a_unit_at_their_edges(app: App) -> None:
    """A limit of 0 builds nothing, one equal to what stands builds nothing more, and a least size above what pays is built exactly. 1e12 stands for no limit, as blank.

    The two with a limit cost 29.86 in the run, less than the 48 that a MW saves, so only the limit stops them; the third costs 60.03."""
    cheap = {"overnight_cost": CHEAP}
    session = app.wind("bounds", WIND | cheap | {"name": "full", "p_nom": 12, "p_nom_max": 12}, WIND | {"name": "least", "p_nom_min": 40, "p_nom_max": 1e12}, p_nom_max=0, **cheap)
    room = {r["name"]: (r["least"], r["most"], r["room"]) for r in app.room(session, "renewables")["candidates"]}
    assert room == {"wind": (0, 0, 0), "full": (0, 12, 0), "least": (40, None, None)}
    run = app.solve(session)
    close([sized(run, n)["p_nom_opt_mw"] for n in room], (0, 12, 40), rtol=0, atol=1e-6)
    close(costs(run)["Fuel cost"], running_cost(52), rtol=0, atol=0.51)
    close(costs(run)["Capital cost"], 40 * CAPITAL + 12 * CHEAP * annuity(RATE, LIFE) * base.YEARS, rtol=0, atol=1.6)


# ── fixed plus variable MW, counted once ─────────────────────────────────────

@pytest.mark.parametrize("way", ["row of PyPSA", "line of text"])
def test_a_limit_on_a_carrier_counts_fixed_and_new_mw_once(app: App, way: str) -> None:
    """25 MW of wind with 5 that are fixed: the other unit, of which 12 stand, is 20. As a line with the 40 MW of oil beside it the limit is 65."""
    old = {k: v for k, v in WIND.items() if k in ("bus", "carrier", "owner", "marginal_cost", "p_max_pu")} | {"name": "old", "p_nom": 5}
    session, scenario = app.wind("cap", old, p_nom=12), {}
    if way == "line of text":
        for _ in range(2):
            app.tool(session, "set_custom_dsl", text="cap(wind) + cap(oil) <= 65")
    else:
        scenario = {"constraints": [{"enabled": True, "metric": "carrier_max_cap", "carrier": "wind", "value": 25, "label": "most wind"}]}
    run = app.solve(session, scenario)
    close(sized(run)["p_nom_opt_mw"], 25 - 5, rtol=0, atol=1e-6)
    close(costs(run)["Fuel cost"], running_cost(25), rtol=0, atol=0.51)


def test_a_capacity_market_counts_fixed_and_new_mw_once(app: App) -> None:
    """186 MW asked, 90 + 48 + 28 = 166 stand, so 20 credited MW of wind at 0.5 are 40 MW. The last one saves 48 of its 60.03: the price of a credited MW is the rest / 0.5."""
    credit = {"coal": 0.9, "gas": 0.8, "oil": 0.7, "wind": 0.5}
    run = app.solve(app.wind("market"), capacityMarketConfig={"enabled": True, "mode": "clearing", "requirement": "mw", "requirementMw": 186,
                                                              "credits": [{"carrier": c, "credit": v} for c, v in credit.items()]})
    found = run["capacityMarket"]
    close((sized(run)["p_nom_opt_mw"], found["creditedMw"]), ((186 - 166) / 0.5, 186), rtol=0, atol=1e-6)
    close(found["price"], (CAPITAL + FOM - 48) / 0.5 / base.YEARS, rtol=1e-6)
    close(sum(r["incomeRun"] for r in found["rows"]), 186 * found["price"] * base.YEARS, rtol=1e-9)
    close(found["paidRun"], sum(r["incomeRun"] for r in found["rows"]), rtol=1e-9)


# ── growth per period ────────────────────────────────────────────────────────

PERIODS = {2030: 2.0, 2040: 5.0}  # weight in the objective


def two_periods(app: App) -> dict[str, Any]:
    """Wind of each period under 20 MW and half of the period before; solar of which 12 MW stand since 2020 under 8; tidal under 0. All that is allowed pays."""
    def make() -> dict[str, Any]:
        cheap = WIND | {"overnight_cost": CHEAP}
        session = app.wind("periods", cheap | {"name": "wind 2040", "build_year": 2040}, cheap | {"name": "tidal", "carrier": "tidal", "build_year": 2030},
                           cheap | {"name": "solar", "carrier": "solar", "p_nom": 12, "build_year": 2020, "lifetime": 40}, build_year=2030, overnight_cost=CHEAP)
        for sheet in ("snapshots", "loads-p_set"):
            app.part.api("PATCH", f"/api/session/sheet/{sheet}", {"sessionId": session, "ops": [
                *({"op": "set", "row": i, "column": "period", "value": 2030} for i in range(4)), *({"op": "addRow", "values": r | {"period": 2040}} for r in base.SHEETS[sheet])]})
        for _ in range(2):
            app.tool(session, "set_carrier_growth_limit", carrier="wind", max_growth=20, max_relative_growth=0.5)
        app.tool(session, "set_carrier_growth_limit", carrier="solar", max_growth=8)
        app.tool(session, "set_carrier_growth_limit", carrier="tidal", max_growth=0)
        return app.solve(session, pathwayConfig={"enabled": True, "snapshotMappingMode": "explicit_period_column",
                                                 "periods": [{"period": p, "objectiveWeight": w, "yearsWeight": w + 1} for p, w in PERIODS.items()]})
    return app.once("periods", make)


def test_growth_limits_reach_the_list_and_the_run(app: App) -> None:
    run = two_periods(app)
    growth = {r["carrier"]: (r["maxGrowth"], r["maxRelativeGrowth"], r["parts"]) for r in app.room(run["session"])["growth"]}
    assert growth["wind"] == (20, 0.5, ["renewables"]) and growth["solar"] == (8, None, ["renewables"]) and growth["tidal"] == (0, None, ["generation"])
    assert growth["coal"][:2] == (None, None)
    close([sized(run, n)["p_nom_opt_mw"] for n in ("wind", "wind 2040", "tidal")], (20, 20 + 0.5 * 20, 0), rtol=0, atol=1e-6)


def test_a_growth_limit_taken_off_is_gone_and_one_without_its_basis_is_named(app: App) -> None:
    session = base.copy(app.part, two_periods(app)["session"], "cleared")
    for _ in range(2):
        app.tool(session, "set_carrier_growth_limit", carrier="wind", clear=True)
    room = app.room(session)
    assert [(r["maxGrowth"], r["maxRelativeGrowth"]) for r in room["growth"] if r["carrier"] == "wind"] == [(None, None)]
    assert not any("max_relative_growth" in n for n in room["notes"])
    app.tool(session, "set_carrier_growth_limit", carrier="wind", max_relative_growth=0.5)
    assert any("max_relative_growth only where max_growth" in n for n in app.room(session)["notes"])


def test_the_capital_cost_of_the_periods_adds_up(app: App) -> None:
    """A unit pays in every period in which it stands: wind of 2030 in both, wind of 2040 in the second."""
    run, mine = two_periods(app), CHEAP * annuity(RATE, LIFE) * base.YEARS
    close(sized(run)["capex_weighted"], 20 * mine * (2 + 5), rtol=0, atol=0.51)
    close(sized(run, "wind 2040")["capex_weighted"], 30 * mine * 5, rtol=0, atol=0.51)
    assert sized(run, "wind 2040")["capex_by_period"]["2030"] == 0
    close(costs(run)["Capital cost"], sum(r["capex_weighted"] for r in run["expansionResults"]), rtol=0, atol=2.1)


@pytest.mark.xfail(strict=True, reason="results/expansion.py leaves fom_total out of a run with periods, so the cost of the run lacks what the solver paid")
def test_the_fixed_cost_of_the_periods_is_stated(app: App) -> None:
    """4 per MW in the run, in each period in which the unit stands, by the weight of the period."""
    run = two_periods(app)
    paid = sum(FOM * r["p_nom_opt_mw"] * PERIODS[p] for r in run["expansionResults"] for p in r["active_periods"])
    assert paid > 1000
    close(costs(run).get("Fixed O&M", 0), paid, rtol=0, atol=0.51)


@pytest.mark.xfail(strict=True, reason="PyPSA counts the whole size of a unit in the first period, so max_growth cuts what already stands")
def test_a_growth_limit_is_about_new_mw(app: App) -> None:
    """12 MW stand since 2020 and 8 may be new: 20."""
    close(sized(two_periods(app), "solar")["p_nom_opt_mw"], 12 + 8, rtol=0, atol=1e-6)


# ── limits on new capacity: the market simulation ────────────────────────────

def project(name: str, carrier: str, most: float) -> dict[str, Any]:
    return {"project": name, "actor": "East", "carrier": carrier, "bus": "grid", "max_mw": most, "capex": CHEAP, "connection_cost": 0, "fixed_cost": FIXED, "variable_cost": RUNNING,
            "availability": SHARE, "lead_years": 1, "life_years": LIFE, "finance": "plain", "co2": 0.3}


def market(app: App) -> str:
    """Projects of four carriers. Gas: at most 75 MW, of which 60 stand, and 8 a year. Coal: what stands. Oil: 0. Wind: no limit but its own 11 MW."""
    def make() -> str:
        session = base.copy(app.part, app.base, "projects")
        app.add(session, "RAGNAROK_SimActors", *({"actor": a, "type": t} for a, t in (("North", "generator"), ("South", "generator"), ("East", "entrant"))))
        app.add(session, "RAGNAROK_SimProjects", project("gas new", "gas", 50), project("coal new", "coal", 50), project("oil new", "oil", 50), project("wind new", "wind", 11))
        app.add(session, "RAGNAROK_SimFinance", {"finance": "plain", "base_rate": RATE, "spread": 0, "max_debt_share": 0, "dscr": 1.3, "tenor_years": 10, "equity_return": RATE,
                                                 "tax_rate": 0, "terms": "real"})
        app.add(session, "RAGNAROK_SimOutlooks", {"applies_to": "all", "price": "last_year", "sells": "available", "curtailment": "ignored", "building": "ignored"})
        app.add(session, "RAGNAROK_SimMarket", *({"name": k, "value": v} for k, v in (("price_rule", "uniform"), ("constrained_on", "cost"), ("constrained_off", "none"))))
        app.add(session, "RAGNAROK_SimBaseline", *({"name": k, "value": v} for k, v in (
            ("time", "all"), ("series_year", 2030), ("demand", "uses"), ("retirement", "none"), ("project_cost", "policy"), ("discount_rate", RATE), ("last_year", 2033))))
        app.part.api("POST", "/api/market/settings", {"sessionId": session, "settings": {
            "fromYear": 2030, "toYear": 2031, "seriesYear": 2030, "stages": {"LT": "optimise", "PASA": "off", "MT": "off", "ST": "off"}}})
        for limit in ({"applies_to": "gas", "mw": 75}, {"applies_to": "gas", "mw": 8, "kind": "building"}, {"applies_to": "coal", "mw": 100}, {"applies_to": "oil", "mw": 0}):
            planned = app.part.api("POST", "/api/market/capacity-limits/plan", {"sessionId": session, "choice": limit})["changes"]
            assert app.tool(session, "set_capacity_limit", **limit)["changes"] == planned
            assert app.tool(session, "set_capacity_limit", **limit)["status"] == "unchanged"
        return session
    return str(app.once("projects", make))


def market_run(app: App) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(decisions, assets at the end)`` of two years in which LT is solved."""
    def make() -> Any:
        run = app.part.api("POST", "/api/market/runs", {"sessionId": market(app)})["run"]
        app.part.counts["market runs"] += 1
        found = app.part.api("GET", f"/api/market/runs/{run}")
        assert found["status"] == "done", found["error"]
        return (app.part.api("GET", f"/api/market/runs/{run}/table", params={"table": "decisions"})["rows"],
                app.part.api("GET", f"/api/market/runs/{run}/state", params={"year": 2031})["tables"]["state_assets"])
    return app.once("market run", make)


def test_the_room_of_a_project_is_the_limit_less_what_stands(app: App) -> None:
    """The two readers of the limits agree, and 0 is a limit, not a blank."""
    session = market(app)
    room = app.room(session)
    assert room["year"] == 2030
    assert {r["project"]: (r["left"], r["room"]) for r in room["projects"]} == {"gas new": (50, 75 - 60), "coal new": (50, 0), "oil new": (50, 0), "wind new": (11, 11)}
    totals = [r for r in room["limits"] if r["kind"] == "total"]
    assert {r["applies_to"]: (r["standing"], r["left"]) for r in totals} == {"gas": (60, 15), "coal": (100, 0), "oil": (40, 0)}
    assert sum("oil" in n and "more than its 0 MW" in n for n in room["notes"]) == 1
    listed = app.part.api("POST", "/api/market/capacity-limits", {"sessionId": session})
    assert app.part.tool(session, "get_capacity_limits") == listed
    assert listed["rows"] == [{k: v for k, v in r.items() if k != "parts"} for r in room["limits"]]


def test_the_market_run_builds_up_to_each_limit(app: App) -> None:
    """Gas: 8 in the first year, then the 7 that the total leaves. A MW costs 32,698 a year and saves at least 0.8 * 80 * 8760 / 8 = 70,080, so all that is allowed is built."""
    decisions, _ = market_run(app)
    built = {(r["subject"], r["time"]): r["quantity"] for r in decisions if r["kind"] == "build"}
    assert set(built) == {("gas new", "2030"), ("gas new", "2031"), ("wind new", "2030")}
    close([built["gas new", "2030"], built["gas new", "2031"], built["wind new", "2030"]], (8, 15 - 8, 11), rtol=0, atol=1e-5)


def test_the_assets_at_the_end_of_a_run_leave_no_room_in_the_next(app: App) -> None:
    """The assets of the run as the opening of another: 15 MW of gas count once, whether they stand or are being built."""
    _, assets = market_run(app)
    session = base.copy(app.part, market(app), "after")
    app.add(session, "RAGNAROK_Sim_state_assets", *({k: v for k, v in a.items() if v is not None} for a in assets))
    room = app.room(session, year=2032)
    got = {r["project"]: (r["used"], r["left"], r["room"]) for r in room["projects"]}
    close([got["gas new"], got["wind new"]], [(15, 35, 0), (11, 0, 0)], rtol=0, atol=1e-5)
    [gas] = [r for r in room["limits"] if r["kind"] == "total" and r["applies_to"] == "gas"]
    close((gas["standing"] + gas["building"] + gas["waiting"], gas["left"]), (60 + 15, 0), rtol=0, atol=1e-5)


def test_a_limit_taken_off_leaves_the_size_of_the_project(app: App) -> None:
    session = base.copy(app.part, market(app), "removed")
    app.tool(session, "set_capacity_limit", applies_to="gas", mw=None)
    room = app.room(session)
    assert {r["project"]: r["room"] for r in room["projects"]} == {"gas new": 50, "coal new": 0, "oil new": 0, "wind new": 11}
    assert [(r["kind"], r["applies_to"]) for r in room["limits"]] == [("building", "gas"), ("total", "coal"), ("total", "oil")]


# ── the parts, and the project file ──────────────────────────────────────────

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


def test_each_part_has_its_own_carriers_and_together_they_are_all(app: App) -> None:
    session, year = of_all_parts(app), 2030
    whole, parts = app.room(session, year=year), {p: app.room(session, p, year) for p in ("generation", "renewables", "storage", "network")}
    assert {p: [(r["name"], r["room"]) for r in found["candidates"]] for p, found in parts.items()} == {
        "generation": [("gas new", 70)], "renewables": [("wind", 20 - 12)], "storage": [("cells", 15 - 6)], "network": []}
    assert sorted(r["name"] for r in whole["candidates"]) == sorted(r["name"] for found in parts.values() for r in found["candidates"])
    own = {"generation": ("gas", 60, 15), "renewables": ("wind", 12, 20), "storage": ("battery", 6, 5)}  # carrier, MW that stand, MW left of the limit
    for part, (carrier, stands, left) in own.items():
        assert {r["applies_to"]: (r["standing"], r["left"]) for r in parts[part]["limits"]} == {carrier: (stands, left), "all": (200 + 12 + 6, 500 - 218)}, part
        limited = {r["carrier"]: r["maxGrowth"] for r in parts[part]["growth"] if r["maxGrowth"] is not None}
        assert limited == {carrier: {"wind": 13, "gas": 17, "battery": 19}[carrier]}, part
    assert parts["network"]["limits"] == []


def test_the_project_file_keeps_the_room(app: App) -> None:
    session, target = of_all_parts(app), app.part.new_session("file")
    content = app.part.api("GET", "/api/project-file", params={"session_id": session})
    app.part.api("POST", "/api/project-file", params={"session_id": target}, files={"file": ("project.db", content)})
    assert app.room(target, year=2030) == app.room(session, year=2030)
