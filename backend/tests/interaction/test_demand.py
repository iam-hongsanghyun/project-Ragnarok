"""Demand together with the rest: what a demand function writes, does the reader get it, and does it count once.

``handovers/demand.tsv`` has one row for each writer and reader; ``test_demand_NN`` checks what its row says, in the order arrives, adds up, same by every
door, edges. ``handovers/demand-repeat.tsv`` has one row for each writing action; ``test_repeat_<action>`` holds what a second call does.

Every case is the base model (:mod:`backend.tests._base_model`) plus one change of its demand. The hand value is the merit order (:func:`base.dispatch`) with
the changed load, or the base cost plus ``MWh * (price difference)``. Several rows read the same solve.
"""
from __future__ import annotations

import csv
import json
import queue
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.tests import _base_model as base
from backend.tests import _function_check as check
from backend.tests._function_check import Part

#: Constants that hold a folder below the data folder, worked out when the app was imported.
FOLDERS = {"SESSION_DIR": "session", "RUNS_DIR": "runs", "_QUEUE_DIR": "queue", "_EXPORTS_DIR": "exports"}


@pytest.fixture(scope="module")
def part(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Part]:
    """The app with a data folder of this file and the base model put in once.

    ``Part`` is made for a process of its own; what it changes for the whole process (sockets, files) stays out here.
    """
    folder = tmp_path_factory.mktemp("demand")
    with pytest.MonkeyPatch.context() as patch:
        for name, value in check.own(folder).items():
            if name.startswith("RAGNAROK_"):
                patch.setenv(name, value)
        patch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
        patch.setattr(check.Guard, "install", lambda *_: None)
        patch.setattr(check, "keep_apart", lambda *_: None)
        from backend.app.main import app

        app.middleware_stack = None  # an app that has answered before takes no middleware
        found = Part("demand", folder)
        for name, module in list(sys.modules.items()):
            if name.startswith("backend."):
                for constant, below in FOLDERS.items():
                    if isinstance(getattr(module, constant, None), Path):
                        patch.setattr(module, constant, folder / "data" / below)
        base.load_once(found)
        yield found
        app.user_middleware.pop(0)
        app.middleware_stack = None
        print("\ndemand:", dict(found.counts))


def tool(part: Part, session: str, tool_name: str, /, **arguments: Any) -> Any:
    """The answer of an MCP tool that goes ahead. ``Part.tool`` cannot pass an argument called ``name``."""
    from backend.mcp.server import mcp

    known = mcp._tool_manager.get_tool(tool_name).parameters["properties"]
    return part.call_tool(session, tool_name, arguments | ({"confirm": True} if "confirm" in known else {}))[0]


def solve(part: Part, session: str, **options: Any) -> str:
    """The name of the stored run. The queue takes the job as from an agent; its worker then works here, not in a process of its own."""
    from backend.run.queue.worker import _solve_worker

    job = tool(part, session, "submit_solve", options=options, staged=True)["jobId"]
    out: queue.Queue[tuple[str, Any]] = queue.Queue()
    _solve_worker(str(part.folder / "data" / "queue" / job / "payload.json"), out, 1)
    part.counts["solves"] += 1
    state, answer = out.get_nowait()
    if state != "ok":
        raise RuntimeError(answer)
    return answer


def rows(part: Part, session: str, sheet: str) -> list[dict[str, Any]]:
    return tool(part, session, "get_sheet_page", name=sheet, limit=100)["rows"]


def loads(part: Part, session: str, column: str = "town") -> list[float]:
    return [row[column] for row in rows(part, session, "loads-p_set")]


def result(part: Part, run: str) -> dict[str, Any]:
    return part.api("GET", f"/api/runs/{run}")["result"]


def series(part: Part, run: str, sheet: str, column: str) -> list[float]:
    """One column of the run's output, MW or currency per MWh."""
    return [row.get(column, 0.0) for row in result(part, run)["outputs"]["series"][sheet]]


def mwh(values: list[float]) -> float:
    return base.WEIGHT * sum(values)


def generators(part: Part, run: str) -> dict[str, dict[str, float]]:
    return tool(part, "base", "get_run_totals", run_name=run)["items"]


def kpis(part: Part, run: str) -> dict[str, Any]:
    return tool(part, "base", "get_kpis", run_name=run)["kpis"]


def cost_shown(part: Part, run: str) -> float:
    """The total of the KPI page: a text in whole currency units."""
    return float(kpis(part, run)["totalCost"].strip("$").replace(",", ""))


def added(*by: float) -> tuple[float, ...]:
    """The load of the base with MW added at each snapshot."""
    return tuple(mw + more for mw, more in zip(base.LOAD, by, strict=True))


def near(value: Any, rtol: float = 1e-6, atol: float = 1e-6) -> Any:
    return pytest.approx(value, rel=rtol, abs=atol)


SHOWN = 1.0  # currency: the cost parts of the KPI page are rounded to whole units


def finds(part: Part, session: str) -> list[dict[str, Any]]:
    return tool(part, session, "check_model")["findings"]


def solved(part: Part, label: str, *writes: tuple[str, dict[str, Any]], **options: Any) -> tuple[str, str]:
    """``(session, run)`` of the base after the writing tools."""
    session = base.copy(part, "base", label)
    for name, arguments in writes:
        tool(part, session, name, **arguments)
    return session, solve(part, session, runLabel=label, **options)


def bug(reason: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


# ── forecast ─────────────────────────────────────────────────────────────────

GROWTH = 5.0  # % per year
FACTOR = 1.05**2  # two years, compound
LINEAR = 1 + 2 * 0.05
TWO_YEARS = {"from_year": 2030, "to_year": 2032, "growth_pct": GROWTH}
ONE_YEAR = {"from_year": 2030, "to_year": 2031}


@pytest.fixture(scope="module")
def grown(part: Part) -> tuple[str, str]:
    return solved(part, "grown", ("forecast_demand", TWO_YEARS))


def test_demand_01(part: Part, grown: tuple[str, str]) -> None:
    session, run = grown
    by_hand, cost = base.dispatch(base.units(), tuple(mw * FACTOR for mw in base.LOAD))
    assert loads(part, session) == near([mw * FACTOR for mw in base.LOAD])
    for name, mw in by_hand.items():
        assert series(part, run, "generators-p", name) == near(mw)
    # adds up
    assert mwh(series(part, run, "loads-p", "town")) == near(1000 * FACTOR)
    assert kpis(part, run)["dispatchMwh"] == near(1000 * FACTOR)
    assert sum(unit["operatingCost"] for unit in generators(part, run).values()) == near(cost)
    assert cost_shown(part, run) == near(cost, atol=SHOWN)
    # doors
    route, by_tool = base.copy(part, "base", "linear"), base.copy(part, "base", "linear")
    body = {"sessionId": route, "fromYear": 2030, "toYear": 2032, "growthPct": GROWTH, "method": "linear"}
    assert part.api("POST", "/api/session/snapshots/forecast", body)["growthFactor"] == near(LINEAR)
    tool(part, by_tool, "forecast_demand", **TWO_YEARS, method="linear")
    assert loads(part, route) == near([mw * LINEAR for mw in base.LOAD])
    assert rows(part, by_tool, "loads-p_set") == rows(part, route, "loads-p_set")
    # edges: blank growth, and all of it gone
    zero = base.copy(part, "base", "zero")
    assert tool(part, zero, "forecast_demand", **ONE_YEAR)["grown"] == []
    assert loads(part, zero) == list(base.LOAD)
    tool(part, zero, "forecast_demand", from_year=2031, to_year=2032, growth_pct=-100)
    assert loads(part, zero) == [0.0] * 4


def test_demand_02(part: Part, grown: tuple[str, str]) -> None:
    session, run = grown
    snapshots = rows(part, session, "snapshots")
    assert [row["objective"] for row in snapshots] == [base.WEIGHT] * 4
    assert [row["snapshot"] for row in snapshots] == [row["snapshot"] for row in rows(part, session, "loads-p_set")]
    assert [str(row["snapshot"])[:16].replace("T", " ") for row in result(part, run)["outputs"]["series"]["generators-p"]] == [t.replace("2030", "2032")[:16] for t in base.TIMES]
    assert kpis(part, run)["snapshotWeightHours"] == base.WEIGHT
    # edge: no year between
    same = base.copy(part, "base", "same")
    tool(part, same, "forecast_demand", from_year=2030, to_year=2030, growth_pct=GROWTH)
    assert [row["snapshot"][:4] for row in rows(part, same, "snapshots")] == ["2030"] * 4
    assert loads(part, same) == list(base.LOAD)


def test_demand_03(part: Part) -> None:
    grow_to_capacity = 100 * (200 / 170 - 1)  # edge: at the third snapshot the load is all 200 MW there are
    window = {"windowStart": base.TIMES[2], "windowEnd": base.TIMES[3]}
    session, run = solved(part, "window", ("set_run_settings", {"values": window}), ("forecast_demand", {**ONE_YEAR, "growth_pct": grow_to_capacity}))
    shown = {row["setting"]: row["value"] for row in tool(part, session, "get_run_settings")["settings"]}
    assert shown["windowStart"][:16].replace("T", " ") == "2031-06-01 04:00"
    by_hand, cost = base.dispatch(base.units(), (200.0, 110 * 200 / 170))  # the last two snapshots only
    assert series(part, run, "generators-p", "oil") == near(by_hand["oil"])
    assert sum(unit["operatingCost"] for unit in generators(part, run).values()) == near(cost)


@bug("results/analytics/kpis/kpis.py:107 reads the peak back from a text rounded to whole MW: 187 for 187.425")
def test_demand_04(part: Part, grown: tuple[str, str]) -> None:
    assert kpis(part, grown[1])["loadFactor"] == near(1000 / 8 / 170)  # the mean and the peak both grow by FACTOR


@bug("demand/forecast/routes.py:152 scales series sheets only: a load with one p_set in the loads sheet keeps it, and the answer does not say so")
def test_demand_05(part: Part) -> None:
    session = base.copy(part, "base", "static")
    tool(part, session, "add_load", name="port", bus="grid", p_set=12)
    tool(part, session, "forecast_demand", **TWO_YEARS)
    assert rows(part, session, "loads")[1]["p_set"] == near(12 * FACTOR)


@bug("demand/forecast/routes.py moves the dates of the series, the snapshots and the run window, not start and end of RAGNAROK_FlexDemand: every run is then refused")
def test_demand_06(part: Part) -> None:
    session = base.copy(part, "base", "deadline")
    tool(part, session, "set_flex_demand", **JOB)
    tool(part, session, "forecast_demand", **ONE_YEAR, growth_pct=1)
    assert rows(part, session, "RAGNAROK_FlexDemand")[0]["end"][:16] == "2031-06-01 02:00"


@bug("demand/flexible/rows.py writes the peak of the day it was applied into drlink_*.p_nom (187 MW) and a forecast does not change it: a load of 195.5 MW is then infeasible")
def test_demand_07(part: Part, shifted: tuple[str, str]) -> None:
    session = base.copy(part, shifted[0], "late")
    tool(part, session, "forecast_demand", **ONE_YEAR, growth_pct=15)
    assert rows(part, session, "links")[0]["p_nom"] >= max(loads(part, session)) - 1e-6


def test_demand_08(part: Part) -> None:
    session = base.copy(part, "base", "fleet")
    most = 10 * 0.8 * 0.4 * 24  # kWh a vehicle can charge in a day
    tool(part, session, "apply_ev_fleets", config={"fleets": [FLEET | {"dailyKWh": most}]})
    tool(part, session, "forecast_demand", **ONE_YEAR, growth_pct=GROWTH)
    inflow = rows(part, session, "storage_units-inflow")
    assert [row["snapshot"] for row in inflow] == [row["snapshot"] for row in rows(part, session, "snapshots")]
    assert mwh([row["ev_cars"] for row in inflow]) == near(-2000 * most / 1000 * 8 / 24)  # the driving is not the load: it does not grow
    with pytest.raises(Exception, match="more than the chargers can put back"):  # edge: exactly the most is accepted, more is not
        tool(part, session, "apply_ev_fleets", config={"fleets": [FLEET | {"dailyKWh": most + 1}]})


SHED_COST = 300.0  # currency per MWh


def test_demand_09(part: Part) -> None:
    short = ("forecast_demand", {**ONE_YEAR, "growth_pct": 25})  # 170 * 1.25 = 212.5 MW, 12.5 more than there is
    session, run = solved(part, "shed", short, enableLoadShedding=True, loadSheddingCost=SHED_COST)
    by_hand, cost = base.dispatch(base.units(shed=(212.5, SHED_COST)), tuple(1.25 * mw for mw in base.LOAD))
    assert mwh(by_hand["shed"]) == near(25)
    assert cost_shown(part, run) == near(cost, atol=SHOWN)
    assert kpis(part, run)["dispatchMwh"] + 25 == near(1250)
    # doors: the cost parts and the text name the same energy
    parts = {row["label"]: row["value"] for row in result(part, run)["costBreakdown"]}
    assert parts["Load shedding"] == near(25 * SHED_COST)
    assert "Load shedding totalled 25.00 MWh in the run." in result(part, run)["narrative"]
    with pytest.raises(RuntimeError, match="load is 212 MW but only 200 MW"):  # edge: without shedding there is no solution, and it says why
        solve(part, session, runLabel="short")


# ── drivers and EVs written into the load ────────────────────────────────────

MACRO = 1.02 * (1 + 0.5 * 0.03)  # population 2 %, GDP 3 % at an elasticity of 0.5, one year
DRIVERS = {**ONE_YEAR, "pop_growth_pct": 2, "gdp_growth_pct": 3, "gdp_elasticity": 0.5, "heat_added_gwh": 54.75, "ev_added_gwh": 109.5}
HEAT, DRIVEN = 54750 * base.YEARS, 109500 * base.YEARS  # 50 and 100 MWh in the 8 hours


@pytest.fixture(scope="module")
def driven(part: Part) -> tuple[str, str]:
    return solved(part, "drivers", ("driver_forecast", DRIVERS))


def test_demand_10(part: Part, driven: tuple[str, str]) -> None:
    session, run = driven
    # weights of the hours 0, 2, 4, 6: heat 0.4 at night and 1 from six, cars 1 at night and 0.15 from six; each stands for two hours
    more = [HEAT * h / (2 * 2.2) + DRIVEN * c / (2 * 3.15) for h, c in zip((0.4, 0.4, 0.4, 1.0), (1.0, 1.0, 1.0, 0.15), strict=True)]
    by_hand = [mw * MACRO + x for mw, x in zip(base.LOAD, more, strict=True)]
    assert loads(part, session) == near(by_hand, atol=1e-5)
    for name, mw in base.dispatch(base.units(), tuple(by_hand))[0].items():
        assert series(part, run, "generators-p", name) == near(mw, atol=1e-5)
    assert mwh(loads(part, session)) == near(1000 * MACRO + 50 + 100, atol=1e-4)
    # doors
    route = base.copy(part, "base", "drivers")
    body = {"fromYear": 2030, "toYear": 2031, "popGrowthPct": 2, "gdpGrowthPct": 3, "gdpElasticity": 0.5, "heatAddedGWh": 54.75, "evAddedGWh": 109.5}
    part.api("POST", "/api/session/snapshots/driver-forecast", {"sessionId": route, **body})
    assert rows(part, route, "loads-p_set") == rows(part, session, "loads-p_set")
    # edge: drivers of 0
    zero = base.copy(part, "base", "zero")
    tool(part, zero, "driver_forecast", **ONE_YEAR)
    assert loads(part, zero) == near(list(base.LOAD))


@bug("demand/forecast/routes.py:98 writes the snapshots sheet anew with the dates only: 2 h become 1 h and the run has half the energy")
def test_demand_11(part: Part, driven: tuple[str, str]) -> None:
    assert kpis(part, driven[1])["snapshotWeightHours"] == base.WEIGHT


@bug("demand/forecast/routes.py:152: 8 MW of hydrogen grow when they are a shape in loads-p_set and stay 8 MW when they are one p_set in loads")
def test_demand_12(part: Part, chain: str, shaped: str) -> None:
    flat, series_of = base.copy(part, chain, "flat"), base.copy(part, shaped, "shaped")
    for session in (flat, series_of):
        tool(part, session, "forecast_demand", **TWO_YEARS)
    assert rows(part, flat, "loads")[1]["p_set"] == near(sum(loads(part, series_of, H2)) / 4, atol=1e-5)


@bug("demand/forecast/drivers.py:115 shares heat and cars over every column of loads-p_set: 9 of the 150 MWh are put on the hydrogen bus")
def test_demand_13(part: Part, shaped: str) -> None:
    session = base.copy(part, shaped, "drivers")
    tool(part, session, "driver_forecast", **DRIVERS)
    assert mwh(loads(part, session)) == near(1000 * MACRO + 50 + 100, atol=1e-4)
    assert mwh(loads(part, session, H2)) == near(64 * MACRO, atol=1e-4)


CARS = {"fleet_size": 30000, "kwh_per_vehicle_day": 10, "home_charging_share": 0.8}  # 300 MWh a day, 100 MWh in the 8 hours
HOME = [80 * w / (2 * 3.1) for w in (1.0, 1.0, 1.0, 0.1)]  # MW: at home from 22 to 6 o'clock, a tenth at other hours
WORK = [20 / 8] * 4  # MW: no working hour among the four, so the same in all


@bug("demand/ev/ev_movement.py:79 shares the cars over every column of loads-p_set: 6 of the 100 MWh are put on the hydrogen bus")
def test_demand_14(part: Part, shaped: str) -> None:
    session = base.copy(part, shaped, "cars")
    tool(part, session, "ev_reshape_demand", **CARS)
    assert mwh(loads(part, session)) == near(1000 + 100, atol=1e-4)
    assert mwh(loads(part, session, H2)) == near(64, atol=1e-4)


def test_demand_15(part: Part) -> None:
    session, run = solved(part, "cars", ("ev_reshape_demand", CARS))
    by_hand = added(*(h + w for h, w in zip(HOME, WORK, strict=True)))
    assert loads(part, session) == near(by_hand, atol=1e-5)
    assert cost_shown(part, run) == near(base.dispatch(base.units(), by_hand)[1], atol=SHOWN)
    assert kpis(part, run)["dispatchMwh"] == near(1000 + 100, atol=1e-4)
    # doors
    route = base.copy(part, "base", "cars")
    part.api("POST", "/api/session/snapshots/ev-demand", {"sessionId": route, "fleetSize": 30000, "kwhPerVehicleDay": 10, "homeChargingShare": 0.8})
    assert rows(part, route, "loads-p_set") == rows(part, session, "loads-p_set")
    # edge: no cars
    tool(part, route, "ev_reshape_demand", fleet_size=0)
    assert rows(part, route, "loads-p_set") == rows(part, session, "loads-p_set")


# ── demand response ──────────────────────────────────────────────────────────

RESPONSE = {"enabled": True, "shiftFraction": 0.1, "maxShiftHours": 0.5}  # 17 MW for half an hour
MOVED = 0.1 * 170 * 0.5  # 8.5 MWh, below the 20 MWh of oil and the 20 MWh of coal that is free in the first snapshot
STATIC = ("buses", "links", "stores", "loads", "generators", "carriers")


@pytest.fixture(scope="module")
def shifted(part: Part) -> tuple[str, str]:
    # the rows and the setting of the run together are still one response
    return solved(part, "shift", ("apply_demand_response", {"config": RESPONSE}), demandResponseConfig=RESPONSE)


def test_demand_16(part: Part, shifted: tuple[str, str]) -> None:
    session, run = shifted
    assert rows(part, session, "stores")[0]["e_nom"] == near(MOVED)
    assert series(part, run, "generators-p", "coal")[0] == near(90 + MOVED / 2)
    assert series(part, run, "generators-p", "oil")[2] == near(10 - MOVED / 2)
    assert cost_shown(part, run) == near(base.TOTAL - MOVED * (50 - 10), atol=SHOWN)
    assert result(part, run)["demandResponse"]["totalShiftedMWh"] == near(MOVED)
    # adds up: what is moved is still served
    assert mwh(series(part, run, "loads-p", "town")) == near(1000)
    assert kpis(part, run)["dispatchMwh"] == near(1000)
    # doors
    route = base.copy(part, "base", "shift")
    preview = tool(part, route, "get_demand_response", config=RESPONSE)
    assert part.api("POST", "/api/demand-response/apply", {"sessionId": route, "config": RESPONSE})["rows"] == preview["rows"]
    assert {sheet: rows(part, route, sheet) for sheet in STATIC} == {sheet: rows(part, session, sheet) for sheet in STATIC}
    # edge: a share of 0 takes everything out again
    tool(part, route, "apply_demand_response", config={"enabled": True, "shiftFraction": 0})
    for sheet in STATIC:
        assert (rows(part, route, sheet) or None) == base.SHEETS.get(sheet), sheet


def test_demand_17(part: Part) -> None:
    config = {"enabled": True, "shiftFraction": 0.2, "maxShiftHours": 20 / 34}  # edge: exactly the 20 MWh of oil
    session, run = solved(part, "exact", demandResponseConfig=config)
    assert series(part, run, "generators-p", "oil") == near([0.0] * 4)
    assert cost_shown(part, run) == near(base.TOTAL - 20 * (50 - 10), atol=SHOWN)
    assert kpis(part, run)["dispatchMwh"] == near(1000)
    assert rows(part, session, "buses") == base.SHEETS["buses"]  # the run wrote nothing into the project


def test_demand_18(part: Part) -> None:
    config = {"elasticEnabled": True, "elasticFraction": 0.2, "wtpMax": 64}
    session, run = solved(part, "elastic", ("apply_demand_response", {"config": config}))
    block = 0.2 * 170 / 4  # four equal blocks at the middle of their quarter of 64
    prices = {f"load_shedding_elastic_town_{k}": 64 * (1 - (k + 0.5) / 4) for k in range(4)}
    by_hand, cost = base.dispatch(base.units(**{name: (block, price) for name, price in prices.items()}))
    for name, mw in by_hand.items():
        assert series(part, run, "generators-p", name) == near(mw)
    assert cost_shown(part, run) == near(cost, atol=SHOWN)
    less = sum(mwh(by_hand[name]) for name in prices)
    assert result(part, run)["priceElastic"]["totalReducedMWh"] == near(less, atol=0.05)
    assert kpis(part, run)["dispatchMwh"] == near(1000 - less)
    # edge: a share of 0
    tool(part, session, "apply_demand_response", config=config | {"elasticFraction": 0})
    assert rows(part, session, "generators") == base.SHEETS["generators"]


# ── flexible demand of the common format ─────────────────────────────────────

JOB = {"name": "job", "kind": "serve", "bus": "grid", "p_max_mw": 4, "energy_mwh": 16, "end": base.TIMES[1]}  # edge: 4 MW through both snapshots, no less
LIFT = {"name": "lift", "kind": "reduce", "load": "town", "p_max_mw": 3, "cost": 30}
MOVE = {"name": "move", "kind": "shift", "load": "town", "p_max_mw": 187, "energy_mwh": MOVED, "cost": 5}


def test_demand_19(part: Part) -> None:
    _, run = solved(part, "job", ("set_flex_demand", JOB), ("set_flex_demand", LIFT))
    # the job: 8 MWh in the first snapshot at 10 and 8 in the second at 20; the lift: 3 MW at 30 where the price is 50
    assert cost_shown(part, run) == near(base.TOTAL + 8 * 10 + 8 * 20 - 6 * (50 - 30), atol=SHOWN)
    assert kpis(part, run)["dispatchMwh"] == near(1000 + 16 - 6)
    found = result(part, run)["flexDemand"]
    assert {r["name"]: r["energyMWh"] for r in found["resources"]} == {"job": near(16), "lift": near(6)}
    assert tool(part, "base", "get_study_result", run_name=run, study="flex-demand")["result"]["flexDemand"] == found


@pytest.fixture(scope="module")
def moving(part: Part) -> tuple[str, str]:
    return solved(part, "move", ("set_flex_demand", MOVE))


@pytest.fixture(scope="module")
def still(part: Part, moving: tuple[str, str]) -> str:
    return solve(part, moving[0], runLabel="still", flexDemandFixed=True)


def test_demand_20(part: Part, moving: tuple[str, str]) -> None:
    _, run = moving
    parts = {row["label"]: row["value"] for row in result(part, run)["costBreakdown"]}
    assert parts["Moving demand in time"] == near(MOVED * 5, atol=SHOWN)
    assert result(part, run)["flexDemand"]["resources"][0]["cost"] == near(MOVED * 5)
    assert parts["Fuel cost"] == near(base.TOTAL - MOVED * (50 - 10), atol=SHOWN)
    assert cost_shown(part, run) == near(base.TOTAL - MOVED * (50 - 10 - 5), atol=SHOWN)


def test_demand_21(part: Part, shifted: tuple[str, str]) -> None:
    session = base.copy(part, shifted[0], "both")
    tool(part, session, "set_flex_demand", **MOVE)
    with pytest.raises(Exception, match="already moves in time by the demand response settings"):
        tool(part, session, "preview_flex_demand")


def test_demand_22(part: Part) -> None:
    session = base.copy(part, "base", "check")
    tool(part, session, "set_flex_demand", **LIFT)
    assert finds(part, session) == []  # edge: with its load there is nothing to say
    tool(part, session, "remove_component", component="loads", names=["town"])
    assert [f["message"] for f in finds(part, session) if f["code"] == "flex_demand_unusable"] == ["Flexible demand 'lift': the load 'town' is not in the model. The run stops here."]


def test_demand_23(part: Part) -> None:
    # edge: 200 MW of units less 170 MW of load leave 30 MW; with the 12 MW of the lift that is exactly the 42 MW asked for
    lift = LIFT | {"p_max_mw": 12, "cost": 60}  # dearer than oil: never used for energy
    reserve = {"enabled": True, "requirementType": "fixed", "requirementMw": 42, "includeFlexDemand": True}
    _, run = solved(part, "reserve", ("set_flex_demand", lift), reserveConfig=reserve)
    held = {row["name"]: row["meanReserveMw"] for row in result(part, run)["reserve"]["byGenerator"]}
    assert held["lift"] >= 12 / 4 - 1e-6  # the mean of four snapshots, of which the third needs all of it
    assert sum(held.values()) == near(42)
    assert cost_shown(part, run) == near(base.TOTAL, atol=SHOWN)


def test_demand_24(part: Part) -> None:
    # edge: 32 MWh are 4 MW in every snapshot, so each window of two snapshots has to do half and to know it
    work = {k: v for k, v in JOB.items() if k != "end"} | {"energy_mwh": 32}
    _, run = solved(part, "windows", ("set_flex_demand", work), rollingConfig={"enabled": True, "horizonHours": 4, "overlapHours": 0})
    assert result(part, run)["flexDemand"]["resources"][0]["energyMWh"] == near(32)
    assert kpis(part, run)["dispatchMwh"] == near(1000 + 32)
    assert cost_shown(part, run) == near(base.TOTAL + 8 * (10 + 20 + 50 + 20), atol=SHOWN)


def test_demand_25(part: Part, shifted: tuple[str, str]) -> None:
    auction = {"enabled": True, "engine": "auction"}
    with pytest.raises(RuntimeError, match=r"Demand that can be moved in time \(town\) is not in the auction"):
        solve(part, shifted[0], marketSimConfig=auction)
    run = solve(part, shifted[0], runLabel="auction", marketSimConfig=auction, flexDemandFixed=True)  # what the message advises
    summary = result(part, run)["marketSimulation"]["summary"]
    assert summary["totalLoadMWh"] == near(1000)
    assert summary["avgPrice"] == near(sum(base.PRICE) / 4)


def test_demand_26(part: Part, moving: tuple[str, str]) -> None:
    with pytest.raises(RuntimeError, match="RAGNAROK_FlexDemand holds flexible demand, which a rule-based market simulation run cannot honour"):
        solve(part, moving[0], marketSimConfig={"enabled": True})


def test_demand_27(part: Part, still: str) -> None:
    for name, mw in base.dispatch(base.units())[0].items():
        assert series(part, still, "generators-p", name) == near(mw)
    assert cost_shown(part, still) == near(base.TOTAL, atol=SHOWN)
    assert kpis(part, still)["dispatchMwh"] == near(1000)


def test_demand_28(part: Part, still: str) -> None:
    found = tool(part, "base", "value_flexible_demand", run_name=still)
    paid = base.WEIGHT * sum(mw * price for mw, price in zip(base.LOAD, base.PRICE, strict=True))
    assert len(found["cases"]) == 2  # one price for all places and the price of the bus: the same with one bus
    for case in found["cases"]:
        assert case["without"]["totalCost"] == near(paid)
        assert case["value"] == near(MOVED * (50 - 10 - 5), atol=1e-3)
        assert case["with"]["totalCost"] + case["value"] == near(paid, atol=1e-3)
    assert part.api("POST", "/api/procurement/flexibility", {"run": still, "includeSeries": False})["cases"] == found["cases"]


@bug("demand/flexible/flexibility.py:235 adds up the cost parts, which run/engine/results/__init__.py:1138 has rounded to whole units: 298 for 297.5")
def test_demand_29(part: Part, still: str, moving: tuple[str, str]) -> None:
    found = tool(part, "base", "value_flexible_demand", run_name=still, compare_run=moving[1])
    assert found["system"]["value"] == near(MOVED * (50 - 10 - 5), atol=1e-3)


# ── EV fleets as storage ─────────────────────────────────────────────────────

# 20 MW of chargers of which 0.4 are plugged in: at most 8 MW; 72 MWh of driving a day, the same in every hour: 24 MWh in the 8 hours
FLEET = {"name": "cars", "bus": "grid", "vehicles": 2000, "batteryKWh": 50, "chargerKW": 10, "dailyKWh": 36, "chargeEfficiency": 0.8, "availability": [0.4] * 24, "driving": [1] * 24}
CHARGED = 72 / 24 * 8 / 0.8  # 30 MWh from the grid


@pytest.fixture(scope="module")
def fleet(part: Part) -> tuple[str, str]:
    return solved(part, "fleet", ("apply_ev_fleets", {"config": {"fleets": [FLEET]}}))


def test_demand_30(part: Part, fleet: tuple[str, str]) -> None:
    session, run = fleet
    assert series(part, run, "storage_units-p_store", "ev_cars")[0] == near(8)  # its limit; coal still has 2 MW free, so the price stays 10
    assert series(part, run, "storage_units-p_store", "ev_cars")[2] == near(0)
    paid = 16 * 10 + (CHARGED - 16) * 20
    assert cost_shown(part, run) == near(base.TOTAL + paid, atol=SHOWN)
    found = result(part, run)["evFleets"]["fleets"][0]
    assert (found["chargedMWh"], found["drivingMWh"], found["chargingCost"]) == (near(CHARGED), near(24), near(paid))
    assert kpis(part, run)["dispatchMwh"] == near(1000 + CHARGED)
    # doors
    route = base.copy(part, "base", "fleet")
    preview = tool(part, route, "get_ev_fleets", config={"fleets": [FLEET]})
    assert part.api("POST", "/api/ev-fleet/apply", {"sessionId": route, "config": {"fleets": [FLEET]}})["rows"] == preview["rows"]
    for sheet in ("storage_units", "storage_units-inflow", "storage_units-p_min_pu", "storage_units-p_max_pu"):
        assert rows(part, route, sheet) == rows(part, session, sheet), sheet
    # edge: no fleet
    tool(part, route, "apply_ev_fleets", config={"fleets": []})
    assert rows(part, route, "storage_units") == []


def test_demand_31(part: Part, fleet: tuple[str, str]) -> None:
    summary = {row["label"]: row["value"] for row in result(part, fleet[1])["summary"]}
    assert summary["Storage capacity"] == "20 MW"  # 2000 chargers of 10 kW, as installed: also for cars that never give back


def test_demand_32(part: Part, fleet: tuple[str, str]) -> None:
    session = base.copy(part, fleet[0], "entered")
    assert tool(part, session, "get_ev_fleets")["config"] == {"fleets": [FLEET]}
    tool(part, session, "apply_ev_fleets", config={"fleets": []})  # edge: no fleet
    assert tool(part, session, "get_ev_fleets")["config"] == {"fleets": []}


# ── P2X ──────────────────────────────────────────────────────────────────────

PARAMETERS = {
    "electrolyser_aec.specific_energy": 66.66, "electrolyser_aec.capex": 1000, "electrolyser_aec.fom": 3, "electrolyser_aec.lifetime": 20,
    "electrolyser_aec.stack_capex": 100, "electrolyser_aec.stack_lifetime_hours": 50000, "electrolyser_aec.water_use": 200,
    "electrolyser_aec.availability": 0.8, "water.supply_cost": 1.5,
}
# 8 MW of hydrogen at an efficiency of 33.33 / 66.66 = 0.5 are 16 MW of electricity: exactly the 0.8 that is available of 20 MW
CHAIN = {"chainId": "gas_works", "discountRate": 0.07, "electrolyser": {"extendable": False, "pNom": 20}, "storage": {"type": "none"},
         "offtake": {"H2": {"mode": "flat", "mw": 8}}, "params": PARAMETERS, "designatedGenerators": ["gas"]}
PLANT = {"plantId": "gas_works", "discountRate": 0.07, "pNom": 20, "extendable": False, "storage": "none", "offtakeMw": 8, "chain": {"params": PARAMETERS}, "designatedGenerators": ["gas"]}
H2 = "gas_works_load_H2"
DRAWN = 8 / 0.5  # MW
WEAR, WATER = 100 * 1000 / 50000, 0.2 * 1.5  # 2 and 0.3 per MWh of electricity
OTHER = DRAWN * 8 * (WEAR + WATER)
KG = 8 * base.HOURS * 1000 / 33.33
FIXED = 20e6 * (0.07 / (1 - 1.07**-20) + 0.03) * base.YEARS
NODAL = DRAWN * base.WEIGHT * (20 + 20 + 50 + 20)  # the first price is 20 now: 90 + 16 MW are more than the coal


@pytest.fixture(scope="module")
def chain(part: Part) -> str:
    session = base.copy(part, "base", "chain")
    tool(part, session, "build_p2x_chain", spec=CHAIN)
    return session


@pytest.fixture(scope="module")
def shaped(part: Part) -> str:
    """The same 8 MW of hydrogen, given as tonnes a year and a shape."""
    session = base.copy(part, "base", "shape")
    offtake = {"H2": {"mode": "profile", "tonnesPerYear": 8 * 8760 / 33.33, "profile": [4, 3, 1, 2]}}
    tool(part, session, "build_p2x_chain", spec=CHAIN | {"offtake": offtake})
    return session


@pytest.fixture(scope="module")
def plant(part: Part) -> tuple[str, str]:
    return solved(part, "plant", ("add_plant", {"type": "p2x", "spec": PLANT}))


def test_demand_33(part: Part, chain: str, plant: tuple[str, str]) -> None:
    _, run = plant
    by_hand, cost = base.dispatch(base.units(), added(*[DRAWN] * 4))
    for name, mw in by_hand.items():
        assert series(part, run, "generators-p", name) == near(mw)
    assert cost_shown(part, run) == near(cost + OTHER, atol=SHOWN)
    # adds up: the electrolyser runs at exactly what is available (edge)
    assert mwh(series(part, run, "links-p0", "gas_works_electrolyser")) == near(0.8 * 20 * 8)
    assert kpis(part, run)["dispatchMwh"] == near(1000 + DRAWN * 8)
    # doors
    session, route = base.copy(part, "base", "preview"), base.copy(part, "base", "route")
    preview = tool(part, session, "preview_p2x_chain", spec=CHAIN)
    assert rows(part, session, "loads") == base.SHEETS["loads"]  # a preview writes nothing
    built = part.api("POST", "/api/p2x/chain", {"sessionId": route, "spec": CHAIN, "apply": True})
    assert (built["summary"], built["rowCounts"]) == (preview["summary"], preview["rowCounts"])
    for sheet in ("links", "loads", "buses", "RAGNAROK_P2X"):
        assert rows(part, route, sheet) == rows(part, chain, sheet), sheet


def test_demand_34(part: Part, plant: tuple[str, str]) -> None:
    summary = {row["label"]: row["value"] for row in result(part, plant[1])["summary"]}
    assert summary["Peak demand"] == "170 MW"  # the 8 MW of hydrogen are no electricity
    by_bus = tool(part, "base", "get_run_totals", run_name=plant[1], group="buses")["items"]
    assert {bus: row["loadMwh"] for bus, row in by_bus.items()} == {"grid": near(1000), "gas_works_bus_h2": near(64)}
    assert by_bus["grid"]["generationMwh"] == near(1000 + 64 / 0.5)


def test_demand_35(part: Part, shaped: str) -> None:
    assert loads(part, shaped, H2) == near([8 * v / 2.5 for v in (4, 3, 1, 2)], atol=1e-5)
    assert mwh(loads(part, shaped, H2)) == near(8 * 8, atol=1e-4)
    # edge: the snapshots are the same, so nothing that was there changes
    assert loads(part, shaped) == list(base.LOAD)
    assert rows(part, shaped, "snapshots") == base.SHEETS["snapshots"]


def test_demand_36(part: Part, plant: tuple[str, str]) -> None:
    found = tool(part, "base", "get_p2x_results", run_name=plant[1])
    assert found["electrolyser"]["h2Tonnes"] == near(KG / 1000)
    assert found["lcoh"]["perKg"] == near((NODAL + FIXED + OTHER) / KG)
    assert sum(found["lcoh"]["costs"].values()) == near(NODAL + FIXED + OTHER)
    assert part.api("GET", f"/api/p2x/results/{plant[1]}")["lcoh"]["perKg"] == found["lcoh"]["perKg"]
    # by contract with gas: what gas gives in the same snapshot (6 of the 16 MW in the first) at its 20, the rest at the price of the snapshot
    contract = (6 + 3 * DRAWN) * base.WEIGHT * 20 + 10 * base.WEIGHT * 20
    assert part.api("GET", f"/api/p2x/results/{plant[1]}", params={"electricity_cost": "ppa"})["lcoh"]["perKg"] == near((contract + FIXED + OTHER) / KG)


def test_demand_37(part: Part, plant: tuple[str, str]) -> None:
    found = tool(part, "base", "get_plant_results", run_name=plant[1])["plants"][0]
    assert found["electricityInMwh"] == near(DRAWN * 8)
    assert found["p2x"]["lcohPerKg"] == near((NODAL + FIXED + OTHER) / KG)
    assert found["p2x"]["lcohPerKg"] == near(tool(part, "base", "get_p2x_results", run_name=plant[1])["lcoh"]["perKg"])


def test_demand_38(part: Part, chain: str, plant: tuple[str, str]) -> None:
    for sheet in ("links", "loads"):
        with_id = rows(part, plant[0], sheet)
        assert [{k: v for k, v in row.items() if k != "plant" and v is not None} for row in with_id] == rows(part, chain, sheet), sheet
    assert [t["id"] for t in tool(part, "base", "list_plant_types", part="demand")["types"]] == ["p2x"]


MATCHING = {"enabled": True, "temporal": "hourly"}


def sent(part: Part, session: str, **options: Any) -> Any:
    """The matching rule of a run as the queue holds it, before any solve."""
    job = tool(part, session, "submit_solve", options=options, staged=True)["jobId"]
    return json.loads((part.folder / "data" / "queue" / job / "payload.json").read_text(encoding="utf-8"))["options"].get("rfnboConfig")


def test_demand_39(part: Part, chain: str) -> None:
    session, route = base.copy(part, chain, "rule"), base.copy(part, chain, "rule")
    assert sent(part, session) is None
    stored = tool(part, session, "set_rfnbo_config", config=MATCHING)["config"]
    assert part.api("PUT", "/api/p2x/rfnbo/config", {"sessionId": route, "config": MATCHING})["config"] == stored
    assert sent(part, session) == sent(part, route) == stored
    assert sent(part, session, rfnboConfig={"enabled": False}) == {"enabled": False}  # edge: what the run says itself comes first


def test_demand_40(part: Part, chain: str) -> None:
    session = base.copy(part, chain, "matched")
    tool(part, session, "set_rfnbo_config", config=MATCHING)
    run = solve(part, session, runLabel="matched")
    # the electrolyser may draw what gas, named in the chain, gives: in the first snapshot gas runs 16 instead of 6 MW, coal 90 instead of 100
    assert series(part, run, "generators-p", "gas") == near([16, 46, 60, 26])
    cost = base.dispatch(base.units(), added(*[DRAWN] * 4))[1] + 10 * base.WEIGHT * (20 - 10)
    assert cost_shown(part, run) == near(cost + OTHER, atol=SHOWN)
    assert kpis(part, run)["dispatchMwh"] == near(1000 + DRAWN * 8)


# ── all of them together, and readers of the load outside the run ────────────

def test_demand_41(part: Part, chain: str) -> None:
    session = base.copy(part, chain, "all")
    tool(part, session, "apply_ev_fleets", config={"fleets": [FLEET]})
    tool(part, session, "apply_demand_response", config=RESPONSE | {"loads": ["town"]})
    again = part.new_session("again")
    file = part.api("GET", "/api/project-file", params={"session_id": session})
    part.api("POST", "/api/project-file", files={"file": ("p.db", file)}, params={"session_id": again})
    for sheet in (*STATIC, "snapshots", "loads-p_set", "storage_units", "storage_units-inflow", "storage_units-p_min_pu", "RAGNAROK_P2X"):
        assert rows(part, again, sheet) == rows(part, session, sheet), sheet
    assert tool(part, again, "get_ev_fleets")["config"] == {"fleets": [FLEET]}
    run = solve(part, again, runLabel="all")
    # with the electrolyser the coal is used up, so cars and moved load both take gas at 20
    cost = base.dispatch(base.units(), added(*[DRAWN] * 4))[1] + CHARGED * 20 - MOVED * (50 - 20) + OTHER
    assert cost_shown(part, run) == near(cost, atol=SHOWN)
    assert sum(unit["operatingCost"] for unit in generators(part, run).values()) == near(cost - OTHER)
    # what is generated is what the town, the electrolyser and the cars take
    town, hydrogen = mwh(series(part, run, "loads-p", "town")), mwh(series(part, run, "links-p0", "gas_works_electrolyser"))
    cars = mwh(series(part, run, "storage_units-p_store", "ev_cars"))
    assert (town, hydrogen, cars) == (near(1000), near(DRAWN * 8), near(CHARGED))
    assert kpis(part, run)["dispatchMwh"] == near(town + hydrogen + cars)
    assert result(part, run)["demandResponse"]["totalShiftedMWh"] == near(MOVED)


@bug("results/history/run_store.py:155 leaves out every load with one p_set as soon as one load has a series: 1000 for 1096 MWh")
def test_demand_42(part: Part) -> None:
    _, run = solved(part, "port", ("add_load", {"name": "port", "bus": "grid", "p_set": 12}))
    listed = {row["name"]: row["totalDemandMwh"] for row in tool(part, "base", "list_runs")["runs"]}
    assert kpis(part, run)["dispatchMwh"] == listed[run]  # 1000 + 12 MW * 8 h


@bug("model/check/checks.py:87 adds up MW and calls it MWh: the hours of a snapshot (2) are left out; as in demand-42, so are loads with one p_set")
def test_demand_43(part: Part, grown: tuple[str, str]) -> None:
    assert tool(part, grown[0], "check_model")["backBrief"]["load"]["energyMWh"] == near(1000 * FACTOR, atol=0.01)


# ── the same action a second time ────────────────────────────────────────────

def calls(part: Part, session: str, route: str) -> int:
    """How often the journal of the project names a route."""
    return sum(entry["origin"]["endpoint"] == f"POST /api/session/snapshots/{route}" for entry in tool(part, session, "get_journal")["entries"])


def test_repeat_forecast_demand(part: Part) -> None:
    session = base.copy(part, "base", "repeat")
    first, second = (tool(part, session, "forecast_demand", **TWO_YEARS) for _ in range(2))
    assert first == second  # it says 2032 both times and nothing of the first call
    assert loads(part, session) == near([mw * FACTOR**2 for mw in base.LOAD])
    assert rows(part, session, "snapshots")[0]["snapshot"][:4] == "2034"
    assert calls(part, session, "forecast") == 2


def test_repeat_driver_forecast(part: Part) -> None:
    session = base.copy(part, "base", "repeat")
    growth = {**ONE_YEAR, "pop_growth_pct": 2}
    first, second = (tool(part, session, "driver_forecast", **growth) for _ in range(2))
    assert first["macroFactor"] == second["macroFactor"] == near(1.02)
    assert loads(part, session) == near([mw * 1.02**2 for mw in base.LOAD], atol=1e-5)
    assert rows(part, session, "snapshots")[0]["snapshot"][:4] == "2032"
    assert calls(part, session, "driver-forecast") == 2


def test_repeat_ev_reshape_demand(part: Part) -> None:
    session = base.copy(part, "base", "repeat")
    first, second = (tool(part, session, "ev_reshape_demand", **CARS) for _ in range(2))
    assert first == second
    assert mwh(loads(part, session)) == near(1000 + 2 * 100, atol=1e-4)
    assert calls(part, session, "ev-demand") == 2


def test_repeat_apply_demand_response(part: Part, shifted: tuple[str, str]) -> None:
    session = base.copy(part, shifted[0], "repeat")
    once = {sheet: rows(part, session, sheet) for sheet in STATIC}
    there = {"buses": ["dr_town"], "links": ["drlink_town"], "stores": ["drstore_town"]}
    assert tool(part, session, "get_demand_response", config=RESPONSE)["existing"] == there
    assert tool(part, session, "apply_demand_response", config=RESPONSE)["removed"] == there
    assert {sheet: rows(part, session, sheet) for sheet in STATIC} == once


def test_repeat_set_flex_demand(part: Part) -> None:
    session = base.copy(part, "base", "repeat")
    first, second = (tool(part, session, "set_flex_demand", **LIFT) for _ in range(2))
    assert first == second
    assert [r["name"] for r in tool(part, session, "list_flex_demand")["resources"]] == ["lift"]


def test_repeat_remove_flex_demand(part: Part) -> None:
    session = base.copy(part, "base", "repeat")
    tool(part, session, "set_flex_demand", **LIFT)
    tool(part, session, "remove_flex_demand", name="lift")
    with pytest.raises(Exception, match="No flexible demand resource is called 'lift'"):
        tool(part, session, "remove_flex_demand", name="lift")
    assert tool(part, session, "list_flex_demand")["resources"] == []


def test_repeat_apply_ev_fleets(part: Part, fleet: tuple[str, str]) -> None:
    session = base.copy(part, fleet[0], "repeat")
    once = rows(part, session, "storage_units")
    assert tool(part, session, "get_ev_fleets", config={"fleets": [FLEET]})["existing"]["storage_units"] == ["ev_cars"]
    assert tool(part, session, "apply_ev_fleets", config={"fleets": [FLEET]})["removed"]["storage_units"] == ["ev_cars"]
    assert rows(part, session, "storage_units") == once
    assert tool(part, session, "get_ev_fleets")["fleets"] == ["cars"]


def test_repeat_build_p2x_chain(part: Part, chain: str) -> None:
    session = base.copy(part, chain, "repeat")
    for name in ("preview_p2x_chain", "build_p2x_chain"):
        with pytest.raises(Exception, match="A P2X chain 'gas_works' already exists"):
            tool(part, session, name, spec=CHAIN)
    assert len(rows(part, session, "RAGNAROK_P2X")) == len(rows(part, session, "links")) == 1


def test_repeat_add_plant(part: Part, plant: tuple[str, str]) -> None:
    session = base.copy(part, plant[0], "repeat")
    with pytest.raises(Exception, match="The name 'gas_works' is already used"):
        tool(part, session, "add_plant", type="p2x", spec=PLANT)
    assert [p["plantId"] for p in tool(part, session, "list_plants")["plants"]] == ["gas_works"]


def test_repeat_set_rfnbo_config(part: Part, chain: str) -> None:
    session = base.copy(part, chain, "repeat")
    first, second = (tool(part, session, "set_rfnbo_config", config=MATCHING) for _ in range(2))
    assert first == second
    assert tool(part, session, "get_rfnbo_config")["config"] == first["config"]


# ── the tables and the tests ─────────────────────────────────────────────────

def test_the_tables_name_the_tests() -> None:
    def column(file: str, name: str) -> list[str]:
        with (Path(__file__).parent / "handovers" / file).open(encoding="utf-8", newline="") as lines:
            return [row[name] for row in csv.DictReader(lines, delimiter="\t")]

    wanted = [f"test_{name.replace('-', '_')}" for name in column("demand.tsv", "id")] + [f"test_repeat_{name}" for name in column("demand-repeat.tsv", "action")]
    assert len(set(wanted)) == len(wanted)
    assert set(wanted) == {name for name in globals() if name.startswith("test_")} - {"test_the_tables_name_the_tests"}
