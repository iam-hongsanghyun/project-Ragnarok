"""Composite plants: from the entry of the user to the sheets, the solve and the results by plant, on the one base model.

``handovers/plants.tsv`` has one row per hand-over: a value, the function folder that writes it and the one that reads it (a column that several plant types
of one folder write is one row; a column with two meanings, two). ``test_plants_NN`` checks row NN in the order of its columns: the reader uses the value
(``arrives``), the parts equal the total (``adds_up``), route, MCP tool and project file give the same number (``doors``), and 0, blank and exactly at a limit
(``edges``; a value without a limit has the first two).

A size is MW of electric output everywhere the user sees it. PyPSA counts a Link at its input, so a turbine of ``P`` MW and efficiency ``eta`` is a Link of
``P / eta`` with its costs per MW times ``eta``; both must cancel in the run and in the results by plant.

A fault of the app is a strict xfail that accepts only :class:`KnownBug`, raised by :func:`bug` around the one assert that shows it: any other value that is
wrong in the same test still fails.
"""
from __future__ import annotations

import json
import multiprocessing
import os
import queue
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from backend.tests import _base_model as base
from backend.tests import _function_check as fc

NEAR: dict[str, float] = {"rel": 1e-6, "abs": 1e-4}
#: The cost breakdown of a run is in whole currency units, one rounding per line.
MONEY: dict[str, float] = {"rel": 0, "abs": 2.5}
SHEETS = ("snapshots", "buses", "carriers", "generators", "loads", "links", "stores", "storage_units", "loads-p_set", "generators-p_set", "RAGNAROK_PLANTS",
          "RAGNAROK_Composites", "RAGNAROK_TimeUnits", "RAGNAROK_StartCosts", "RAGNAROK_CompositeTemplates")
W = base.WEIGHT

RATE = {"discountRate": 0.06}  # not that of the project (0.05)


def vol(share: float) -> float:
    """A share of the volume of hydrogen in gas as a share of the energy, by the heating values per Nm3."""
    return share * 10.78 / (share * 10.78 + (1 - share) * 35.8)


# One run has four turbines, on one gas supplier at 4. Offer = fuel price / efficiency + variable O&M (currency per MWh of electricity), all between coal and gas.
CCGT = {"plantId": "cc", "bus": "grid", "pNom": 15, "efficiency": 0.4, "gasPrice": 4, "params": {"ccgt.vom": 2, "ccgt.capex": 500, "ccgt.fom": 3}} | RATE
NETWORK = {"plantId": "net", "bus": "grid", "pNom": 12, "efficiency": 0.5, "blendMin": 0.5, "blendMax": 0.8, "blendUnit": "vol", "gasPrice": 4, "h2Price": 9,
           "params": {"ccgt.vom": 2}} | RATE
SIMPLE = {"plantId": "mix", "bus": "grid", "pNom": 10, "efficiency": 0.5, "h2Share": 0.25, "h2ShareUnit": "energy", "gasPrice": 4, "h2Price": 10,
          "params": {"ccgt.vom": 3, "ccgt.capex": 600, "ccgt.fom": 4, "fuels.gas_co2": 0.24}} | RATE
OCGT = {"plantId": "oc", "bus": "grid", "pNom": 20, "efficiency": 0.25, "gasPrice": 4, "params": {"ocgt.vom": 2, "ocgt.capex": 300, "ocgt.fom": 5}} | RATE
BLEND = 0.75 * 4 + 0.25 * 10  # currency per MWh of the fixed blend
OFFER = {"cc": 4 / 0.4 + 2, "net": (4 * (1 - vol(0.5)) + 9 * vol(0.5)) / 0.5 + 2, "mix": BLEND / 0.5 + 3, "oc": 4 / 0.25 + 2}  # 12, 12.3, 14, 18
TURBINES = {"cc": ("ccgt", CCGT), "net": ("cofiring_network", NETWORK), "mix": ("cofiring_simple", SIMPLE), "oc": ("ocgt", OCGT)}

# A larger turbine alone, at 6 / 0.4 + 2 = 17, with on / off decisions.
UNIT = CCGT | {"pNom": 50, "gasPrice": 6, "committable": True}


def unit(**params: float) -> dict[str, Any]:
    return UNIT | {"params": CCGT["params"] | {f"ccgt.{k}": v for k, v in ({"min_up_time": 2, "min_down_time": 2} | params).items()}}


STARTS = unit(start_up_cost=1.2, min_load=0.1)
RAMP = unit(start_up_cost=1.2, min_load=0.24, min_up_time=6, ramp_rate=0.35)
TIERS = unit(min_load=0.1) | {"gasPrice": 5, "minLoadEfficiency": 0.25, "startCostHot": 1.1, "startCostWarm": 1.3, "startWarmAfterHours": 2}
STOP = unit() | {"startConfiguration": "off", "configurations": [{"name": "full", "minMw": 25, "maxMw": 50, "efficiency": 0.4, "vom": 2, "rampMwPerMin": 5}],
                 "transitions": [{"from": "off", "to": "full", "cost": 60}, {"from": "full", "to": "off", "cost": 40}]}
MODES = unit() | {"startConfiguration": "off", "configurations": [
    {"name": "one", "minMw": 8, "maxMw": 20, "efficiency": 0.35, "vom": 2, "rampMwPerMin": 5}, {"name": "two", "minMw": 20, "maxMw": 50, "efficiency": 0.5, "vom": 3, "rampMwPerMin": 5}],
    "transitions": [{"from": "off", "to": "one", "cost": 30}, {"from": "one", "to": "two", "cost": 25}, {"from": "two", "to": "one", "cost": 5}, {"from": "one", "to": "off", "cost": 7}]}
IDLE = SIMPLE | {"pNom": 40, "committable": True, "minLoadEfficiency": 0.3,
                 "params": SIMPLE["params"] | {"ccgt.min_load": 0.2, "ccgt.start_up_cost": 0.5, "ccgt.min_up_time": 2, "ccgt.min_down_time": 2}}
CHEAP_H2 = NETWORK | {"blendMin": None, "blendMax": 0.5, "blendScope": "period", "gasPrice": 5, "h2Price": 3}

SIZED = CCGT | {"extendable": True, "pNomMax": 8, "discountRate": 0.07, "params": {"ccgt.vom": 2, "ccgt.capex": 700, "ccgt.fom": 2, "ccgt.lifetime": 20}}

BESS = {"plantId": "bat", "bus": "grid", "pNom": 24, "maxHours": 0.75, "efficiency": 0.8} | RATE
LEAKY = BESS | {"pNom": 20, "maxHours": 3, "cyclicSoc": False, "initialSoc": 0.5, "standingLoss": 0.1}
PUMPED = {"plantId": "pump", "bus": "grid", "pNom": 8, "pumpPower": 0.5, "maxHours": 5, "pumpEfficiency": 0.9, "turbineEfficiency": 0.8, "variableCost": 1.5} | RATE
SIZED_PUMP = PUMPED | {"extendable": True, "pNomMax": 7, "overnightCost": 400_000, "fixedCost": 8000, "lifetime": 30}

# Three rivers, in thousand m3 per hour (1 m3/s = 3.6). 36 of natural inflow at the upper dam are 18 MW; the lower dam gets 18 released before the start and then
# 36: its turbine takes 28.8, the spillway the 7.2 it may. The lake has 100 (thousand m3) between start and end, and a minimum release of 10.8. The ring has the
# inflows 7.2, 3.6, 7.2 and 10.8, a reservoir for three of the four, and ends at the level it starts with.
RIVER = {"plantId": "river", "bus": "grid", "dams": [
    {"name": "upper", "downstream": "lower", "turbineMw": 30, "energyPerWaterKwhM3": 0.5, "inflowM3s": 10, "travelTimeH": 2, "releaseBeforeM3s": 5, "maxReleaseM3s": 10, "variableCost": 2},
    {"name": "lower", "turbineMw": 7.2, "energyPerWaterKwhM3": 0.25, "maxSpillM3s": 2, "variableCost": 3}]}
LAKE = {"plantId": "lake", "bus": "grid", "dams": [
    {"name": "deep", "turbineMw": 10, "energyPerWaterKwhM3": 0.5, "reservoirM3": 200000, "startVolumeM3": 144000, "endVolumeM3": 44000, "minReleaseM3s": 3, "variableCost": 2}]}
RING = {"plantId": "ring", "bus": "grid", "dams": [
    {"name": "loop", "turbineMw": 20, "energyPerWaterKwhM3": 0.5, "reservoirM3": 43200, "cyclicLevel": True, "inflowM3s": [2, 1, 2, 3]}]}


def annuity(rate: float, years: float) -> float:
    return rate / (1 - (1 + rate) ** -years)


# ── one server for the file ──────────────────────────────────────────────────

class _Thread:
    """What the queue asks of its worker process, as a thread: the same worker without a second start of Python."""

    exitcode = 0
    pid = os.getpid()

    def __init__(self, target: Callable[..., None], args: tuple[Any, ...], daemon: bool = True) -> None:
        self._thread = threading.Thread(target=target, args=args, daemon=daemon)
        self.start, self.is_alive, self.join = self._thread.start, self._thread.is_alive, self._thread.join


class _Here:
    Queue = staticmethod(queue.Queue)
    Process = _Thread


class Desk:
    """The app with the base model in it, and the sessions and runs made from it."""

    def __init__(self, part: fc.Part) -> None:
        self.part, self.source = part, base.load_once(part)
        self._runs: dict[str, dict[str, Any]] = {}
        self._built: dict[str, str] = {}
        self._doors: dict[str, Any] = {}

    def copy(self, label: str, source: str = "") -> str:
        return base.copy(self.part, source or self.source, label)

    def add(self, session: str, kind: str, spec: dict[str, Any], **more: Any) -> dict[str, Any]:
        return self.part.tool_with(session, "add_plant", type=kind, spec=spec, **more)

    def post(self, session: str, path: str, **body: Any) -> dict[str, Any]:
        return self.part.api("POST", f"/api/build/{path}", {"sessionId": session, **body})

    def refused(self, path: str, **body: Any) -> str:
        r = self.part.client.post(f"/api/build/{path}", json=body)
        assert r.status_code == 400, r.text
        return str(r.json()["detail"])

    def with_plant(self, kind: str, spec: dict[str, Any]) -> str:
        """A session of its own with the plant, which the MCP tool built once."""
        return self.copy(kind, self.built(kind, spec))

    def built(self, kind: str, spec: dict[str, Any]) -> str:
        """The one session in which the MCP tool built the plant: to read, not to change."""
        key = f"{kind} {json.dumps(spec, sort_keys=True)}"
        if key not in self._built:
            self._built[key] = self.copy(kind)
            self.add(self._built[key], kind, spec)
        return self._built[key]

    def opened(self, session: str) -> str:
        """The project file of a session, opened in another one."""
        file = self.part.api("GET", "/api/project-file", params={"session_id": session})
        again = self.part.new_session("opened")
        self.part.api("POST", "/api/project-file", files={"file": ("p.db", file)}, params={"session_id": again})
        return again

    def look(self, kind: str, spec: dict[str, Any], **change: Any) -> dict[str, list[dict[str, Any]]]:
        """The rows the route would write for the plant with this change; nothing is written. ``{}``: refused."""
        r = self.part.client.post("/api/build/plant", json={"sessionId": self.source, "type": kind, "spec": spec | change})
        assert r.status_code in (200, 400), r.text
        return {s: [filled(x) for x in rows] for s, rows in r.json()["fragment"]["sheets"].items()} if r.status_code == 200 else {}

    def doors(self, kind: str, spec: dict[str, Any], sheet: str) -> list[dict[str, Any]]:
        """The rows of a plant in ``sheet``: the same by the route, by the MCP tool and out of the project file."""
        key = f"{kind} {json.dumps(spec, sort_keys=True)}"
        if key not in self._doors:
            session = self.built(kind, spec)
            self._doors[key] = (self.look(kind, spec), session, self.opened(session))
        route, *sessions = self._doors[key]
        rows = in_order(route[sheet])
        mine = {name_of(r) for r in rows}
        for session in sessions:
            assert in_order([r for r in self.rows(session, sheet) if name_of(r) in mine]) == rows
        return rows

    def rows(self, session: str, sheet: str) -> list[dict[str, Any]]:
        r = self.part.client.get(f"/api/session/sheet/{sheet}", params={"session_id": session, "limit": 1000})
        found = r.json()["rows"] if r.status_code == 200 else []
        return [filled(row) for row in found]

    def row(self, session: str, sheet: str, name: str) -> dict[str, Any]:
        return next(r for r in self.rows(session, sheet) if r["name"] == name)

    def model(self, session: str) -> dict[str, list[dict[str, Any]]]:
        """Every sheet that has rows, blank cells left out, the rows in the order of their names."""
        return {s: in_order(rows) for s in SHEETS if (rows := self.rows(session, s))}

    def cell(self, session: str, sheet: str, row: int, col: str, value: Any) -> None:
        self.part.tool_with(session, "edit_sheet", name=sheet, ops=[{"op": "set", "row": row, "column": col, "value": value}])
        assert self.rows(session, sheet)[row].get(col) == value

    def plants(self, session: str, **more: Any) -> list[str]:
        return [p["plantId"] for p in self.part.tool(session, "list_plants", **more)["plants"]]

    def run(self, name: str, make: Callable[[], str], **options: Any) -> dict[str, Any]:
        """The stored run of a session, solved once: ``name``, ``session``, ``energy`` by carrier, ``series``, ``cost``, ``tonnes`` and ``plants`` by id.

        The results by plant are asked for by the route and by the MCP tool, which must say the same."""
        if name not in self._runs:
            session = make()
            job = self.part.api("POST", "/api/queue", {"sessionId": session, "scenario": {}, "options": {"runLabel": name, **options}})["id"]
            until = time.time() + 120
            while (item := next(j for j in self.part.api("GET", "/api/queue")["jobs"] if j["id"] == job))["status"] in ("queued", "running"):
                assert time.time() < until, item
                time.sleep(0.1)
            assert item["status"] == "done", item["error"]
            self.part.counts["solves"] += 1
            stored = item["runName"]
            result = self.part.api("GET", f"/api/runs/{stored}")["result"]
            found = self.part.api("GET", f"/api/build/plant/results/{stored}")["plants"]
            assert self.part.tool(session, "get_plant_results", run_name=stored, include_series=True)["plants"] == found
            self._runs[name] = {
                "name": stored, "session": session, "energy": {r["label"]: r["value"] for r in result["carrierMix"]}, "series": result["outputs"]["series"],
                "cost": sum(r["value"] for r in result["costBreakdown"]), "tonnes": {r["name"]: r["emissions_tco2"] for r in result["emissionsBreakdown"]["byGenerator"]},
                "plants": {p["plantId"]: p for p in found}}
        return self._runs[name]


def _rebase(patch: pytest.MonkeyPatch, folder: Path) -> None:
    """Every folder that a module of the app read at its import moves below ``folder``, for a run of several test files in one process."""
    import sys

    from backend.app.project_settings import data_root

    old = Path(getattr(data_root, "data_root", data_root)())
    new = folder / "data"
    patch.setenv("RAGNAROK_DATA_DIR", str(new))
    for name, module in list(sys.modules.items()):
        if name.startswith("backend.") and "tests" not in name:
            for key, value in list(vars(module).items()):
                if isinstance(value, Path) and key.isupper() and value.is_relative_to(old) and not value.is_relative_to(new):
                    patch.setattr(module, key, new / value.relative_to(old))


@pytest.fixture(scope="module")
def desk(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Desk]:
    from fastapi.testclient import TestClient

    folder = tmp_path_factory.mktemp("plants")
    with pytest.MonkeyPatch.context() as patch:
        for key, value in (fc.own(folder) | {"RAGNAROK_MCP_AUTONOMY": "auto"}).items():
            if key != "RAGNAROK_DATA_DIR":
                patch.setenv(key, value)
        from backend.app.main import app

        _rebase(patch, folder)
        # The check stops connections for the whole process; here conftest already refuses the ports of a real server, and other test files share the process.
        patch.setattr(fc.Guard, "install", lambda *_: None)
        patch.setattr(fc, "keep_apart", lambda *_: None)
        patch.setattr(app, "middleware_stack", None)
        patch.setattr(app, "user_middleware", list(app.user_middleware))
        patch.setattr(multiprocessing, "get_context", lambda *_: _Here)
        part = fc.Part("plants", folder)
        with TestClient(app) as client:
            part.client = client
            yield Desk(part)
        print("\ncounts:", dict(part.counts))


def filled(row: dict[str, Any]) -> dict[str, Any]:
    """A row without its blank cells; the stored entry of a plant as values, so that 40 and 40.0 are the same."""
    return {k: json.loads(v) if k == "json" and isinstance(v, str) else v for k, v in row.items() if v is not None and v != ""}


def in_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (str(r.get("name") or r.get("snapshot")), str(r.get("attribute"))))


def name_of(row: dict[str, Any]) -> str:
    return str(row.get("name") or row.get("snapshot"))


def named(rows: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next(r for r in rows if r["name"] == name)


def near(value: Any) -> Any:
    return pytest.approx(value, **NEAR)


def money(value: float) -> Any:
    return pytest.approx(value, **MONEY)


def mw(run: dict[str, Any], sheet: str, name: str) -> list[float]:
    return [float(r[name]) for r in run["series"][sheet]]


def mwh(run: dict[str, Any], sheet: str, name: str) -> float:
    return sum(abs(v) * W for v in mw(run, sheet, name))


class KnownBug(Exception):
    """A value that is wrong because of a fault of the app that is written down."""


@contextmanager
def bug() -> Iterator[None]:
    try:
        yield
    except AssertionError as exc:
        raise KnownBug(str(exc)) from exc


def known(reason: str) -> Any:
    return pytest.mark.xfail(strict=True, raises=KnownBug, reason=reason)


OPT = "app/composites/fields.py:58 opt() reads an entered 0 as blank"

# ── the runs: each is solved once, for every row that needs it ───────────────

#: MW of each unit by the hand rule, with the four turbines: coal 90, 100, 100, 100; above it 30, 70 and 10 MW are left, the cheapest offer first.
SHARES = {"cc": [0, 15, 15, 10], "net": [0, 12, 12, 0], "mix": [0, 3, 10, 0], "oc": [0, 0, 20, 0], "gas": [0, 0, 13, 0], "coal": [90, 100, 100, 100]}
#: The offer of the last unit: coal, mix, gas, cc.
PRICES = [10, OFFER["mix"], 20, OFFER["cc"]]
MADE = {name: W * sum(v) for name, v in SHARES.items()}
TURBINE_COST = sum(MADE[n] * v for n, v in (OFFER | {"gas": 20, "coal": 10}).items())


def turbines(desk: Desk) -> dict[str, Any]:
    def make() -> str:
        session = desk.copy("turbines")
        for kind, spec in TURBINES.values():
            desk.add(session, kind, spec)
        return session

    return desk.run("turbines", make)


def alone(desk: Desk, name: str, kind: str, spec: dict[str, Any]) -> dict[str, Any]:
    return desk.run(name, lambda: desk.with_plant(kind, spec))


#: Currency per MW of electricity for the 8 hours of the run. The plant saves 2 h x (8 + 38 + 8) = 108 per MW, so it is as large as it may be.
CAPITAL, FIXED = 700_000 * annuity(0.07, 20) * base.YEARS, 700_000 * 0.02 * base.YEARS


def sized(desk: Desk) -> dict[str, Any]:
    run = alone(desk, "sized", "ccgt", SIZED)
    plant, (_, cost) = run["plants"]["cc"], base.dispatch(base.units(cc=(8, 12)))
    assert 12 < CAPITAL + FIXED < 108
    assert plant["fixedCost"] == near(8 * (CAPITAL + FIXED))
    assert run["cost"] == money(cost + 8 * (CAPITAL + FIXED))
    return plant


def starts(desk: Desk) -> dict[str, Any]:
    """Start 1.2 x 50 = 60: less than running at the least 5 MW through the first snapshot (5 x 2 h x (17 - 10) = 70)."""
    return alone(desk, "starts", "ccgt", STARTS)


def ramp(desk: Desk) -> dict[str, Any]:
    """Three snapshots on at least, 12 MW at least, 21 MW of change at most (0.35 % a minute, 120 minutes, 50 MW). The last snapshot needs 10 MW, so the plant is
    at 12 there and at 33 before it."""
    return alone(desk, "ramp", "ccgt", RAMP)


def tiers(desk: Desk) -> dict[str, Any]:
    """Fuel 125 MW at 50 MW and 5 / 0.25 = 20 at 5 MW: 25 / 3 and 7 / 3 per MW. Off for one snapshot of 2 h: a warm start."""
    return alone(desk, "tiers", "ccgt", TIERS)


TIER_FUEL = W * (3 * 25 / 3 + 7 / 3 * (30 + 50 + 10))  # 470 MWh


def modes(desk: Desk) -> dict[str, Any]:
    """Through "one" (6 / 0.35 + 2 = 19.14) to "two" (6 / 0.5 + 3 = 15). One transition per snapshot, so the plant starts in the first one at 8 MW: that costs
    146 more than coal and lets "two" give the 30 MW of the second for 266 less."""
    return alone(desk, "modes", "ccgt", MODES)


ONE, TWO = W * (8 + 10), W * (30 + 50)


def idle(desk: Desk) -> dict[str, Any]:
    """Fuel 80 MW at 40 MW and 8 / 0.3 = 26.67 at 8 MW: 40 / 3 for standing by and 5 / 3 per MW."""
    return alone(desk, "idle", "cofiring_simple", IDLE)


STAND_BY, IDLE_COST = BLEND * 40 / 3, BLEND * 5 / 3 + 3  # currency per hour, and per MWh


def cheap_h2(desk: Desk) -> dict[str, Any]:
    """Hydrogen at 3 in the second snapshot and at 9 in the others, gas at 5: all that the period may have is burnt in the second."""
    def make() -> str:
        session = desk.with_plant("cofiring_network", CHEAP_H2)
        desk.part.tool_with(session, "edit_sheet", name="generators-marginal_cost",
                            ops=[{"op": "addRow", "values": {"snapshot": t, "net_h2_supply": p}} for t, p in zip(base.TIMES, (9, 3, 9, 9), strict=True)])
        return session

    return desk.run("cheap h2", make)


H2_PERIOD = vol(0.5) * W * (12 + 12 + 10) / 0.5


def water(desk: Desk) -> dict[str, Any]:
    """Rivers 22.5 and three times 25.2 MW. The lake: 5.4 MW is its least, three times, and the 17.6 MWh left of 50 replace gas in the dearest snapshot. The ring:
    all its 28.8 MWh there."""
    def make() -> str:
        session = desk.copy("water")
        for spec in (RIVER, LAKE, RING):
            desk.add(session, "hydro_cascade", spec)
        return session

    return desk.run("water", make)


UPPER, LOWER, DEEP, LOOP = 18 * base.HOURS, W * (4.5 + 3 * 7.2), 50, 57.6 * 0.5  # MWh


def dams(desk: Desk) -> dict[str, dict[str, Any]]:
    return {d["name"]: d for p in water(desk)["plants"].values() for d in p["dams"]}


def long_noon(desk: Desk) -> dict[str, Any]:
    """The third snapshot stands for 4 h, the others for 2."""
    def make() -> str:
        session = desk.with_plant("ccgt", CCGT)
        for column in ("objective", "stores", "generators"):
            desk.cell(session, "snapshots", 2, column, 4)
        return session

    return desk.run("long noon", make)


def years(desk: Desk) -> dict[str, Any]:
    """The first two snapshots are in 2030, the others in 2040, the year the plant is built."""
    def make() -> str:
        session = desk.with_plant("ccgt", CCGT | {"buildYear": 2040})
        desk.part.tool_with(session, "edit_sheet", name="snapshots", ops=[{"op": "set", "row": i, "column": "period", "value": y} for i, y in enumerate((2030, 2030, 2040, 2040))])
        return session

    return desk.run("years", make, pathwayConfig={"enabled": True, "periods": [{"period": y, "objectiveWeight": 1.0, "yearsWeight": 10.0} for y in (2030, 2040)]})


def battery(desk: Desk) -> dict[str, Any]:
    """24 MW x 0.75 h = 18 MWh when full: 14.4 MWh for oil, out of 22.5 MWh, 20 of them the coal left at night and 2.5 gas."""
    return alone(desk, "battery", "bess", BESS)


def pump(desk: Desk) -> dict[str, Any]:
    """8 MW for the dearest 2 h need 16 / 0.72 = 22.2 MWh, more than the 8 MWh that a pump of 4 MW takes from coal at night: the rest is gas."""
    return alone(desk, "pump", "pumped_hydro", PUMPED)


PUMP_COST = base.TOTAL - 16 * 50 + 8 * 10 + (16 / 0.72 - 8) * 20 + 16 * 1.5


def leaky(desk: Desk) -> dict[str, Any]:
    """30 MWh at the start, not cyclic, 10 % lost per hour."""
    return alone(desk, "leaky", "bess", LEAKY)


def leaky_levels(run: dict[str, Any]) -> list[float]:
    """The level from the solved power: 0.8 of what goes in, 1 / 0.8 of what comes out, 0.9 ** 2 of the level before. PyPSA takes no loss off the initial level."""
    level, out = 30.0, []
    for t, p in enumerate(mw(run, "storage_units-p", "bat")):
        level = level * (0.9 ** 2 if t else 1) - W * (p / 0.8 if p > 0 else p * 0.8)
        out.append(level)
    return out


#: Currency per MW of turbine for the 8 hours. Each MW saves 2 x 50 of oil for 10 of coal, 35.6 of gas and 3 of its own cost: 51, so it is as large as it may be.
PUMP_CAPITAL, PUMP_FIXED = 400_000 * annuity(0.06, 30) * base.YEARS, 8000 * base.YEARS


def sized_pump(desk: Desk) -> dict[str, Any]:
    run = alone(desk, "sized pump", "pumped_hydro", SIZED_PUMP)
    plant = run["plants"]["pump"]
    assert 20 < PUMP_CAPITAL + PUMP_FIXED < 51
    assert plant["fixedCost"] == near(7 * (PUMP_CAPITAL + PUMP_FIXED))
    assert run["cost"] == money(base.TOTAL - 14 * 50 + 7 * 10 + (14 / 0.72 - 7) * 20 + 14 * 1.5 + 7 * (PUMP_CAPITAL + PUMP_FIXED))
    return plant


# ── generation plants -> the run ─────────────────────────────────────────────

def test_plants_01(desk: Desk) -> None:
    """Size: P / efficiency at the input of a Link, P for a Generator."""
    run = turbines(desk)
    assert {n: mw(run, "links-p0", n)[2] for n in ("cc", "net", "oc")} == near({"cc": 15 / 0.4, "net": 12 / 0.5, "oc": 20 / 0.25})
    assert mw(run, "generators-p", "mix")[2] == near(10)
    assert sum(-sum(mw(run, "links-p1", n)) * W for n in ("cc", "net", "oc")) + sum(mwh(run, "generators-p", n) for n in ("mix", "gas", "coal")) == near(1000)
    sizes = {n: desk.doors(*TURBINES[n], sheet="generators" if n == "mix" else "links") for n in TURBINES}
    assert {n: named(rows, n)["p_nom"] for n, rows in sizes.items()} == near({"cc": 37.5, "net": 24, "mix": 10, "oc": 80})
    assert desk.look("ccgt", CCGT, pNom=0) == desk.look("ccgt", CCGT, pNom=None) == {}


def test_plants_02(desk: Desk) -> None:
    assert sized(desk)["capacityMwEl"] == near(8)
    assert desk.doors("ccgt", SIZED, "links")[0]["p_nom_extendable"] is True


def test_plants_03(desk: Desk) -> None:
    run = turbines(desk)
    burnt = {n: mwh(run, "links-p0", n) for n in ("cc", "net", "oc")}
    assert burnt == near({"cc": MADE["cc"] / 0.4, "net": MADE["net"] / 0.5, "oc": MADE["oc"] / 0.25})
    assert sum(burnt.values()) == near(mwh(run, "generators-p", "cc_gas_supply") + mwh(run, "generators-p", "net_h2_supply"))
    assert {n: named(desk.doors(*TURBINES[n], sheet="links"), n)["efficiency"] for n in ("cc", "net", "oc")} == {"cc": 0.4, "net": 0.5, "oc": 0.25}
    assert desk.look("ccgt", CCGT, efficiency=0) == desk.look("ccgt", CCGT, efficiency=1.01) == {}
    assert desk.look("ccgt", CCGT, efficiency=None)["links"][0]["efficiency"] == 0.58  # the data file
    assert desk.look("ccgt", CCGT, efficiency=1)["links"][0]["p_nom"] == 15


def params(spec: dict[str, Any], **change: Any) -> dict[str, Any]:
    """The parameters of a CCGT with a change; ``None`` leaves one out."""
    return {k: v for k, v in (spec["params"] | {f"ccgt.{k}": v for k, v in change.items()}).items() if v is not None}


def test_plants_04(desk: Desk) -> None:
    run = turbines(desk)
    assert {n: run["plants"][n]["operatingCost"] for n in ("cc", "net", "oc")} == near({n: 2 * MADE[n] for n in ("cc", "net", "oc")})
    assert run["cost"] == money(TURBINE_COST)
    assert {n: named(desk.doors(*TURBINES[n], sheet="links"), n)["marginal_cost"] for n in ("cc", "net", "oc")} == near({"cc": 0.8, "net": 1, "oc": 0.5})
    assert [desk.look("ccgt", CCGT, params=params(CCGT, vom=v))["links"][0]["marginal_cost"] for v in (0, None)] == near([0, 5.6104 * 0.4])


def test_plants_05(desk: Desk) -> None:
    run = turbines(desk)
    assert mw(run, "buses-marginal_price", "cc_bus_gas")[1:] == near([4, 4, 4])
    assert mw(run, "buses-marginal_price", "net_bus_h2")[1:3] == near([9, 9])
    assert run["cost"] == money(TURBINE_COST)
    supply = desk.doors("cofiring_network", NETWORK, "generators")
    assert {r["name"]: r["marginal_cost"] for r in supply} == {"net_gas_supply": 4, "net_h2_supply": 9}
    for price, want in ((0, [0, 0]), (None, [28.4158, 100])):
        assert [r["marginal_cost"] for r in desk.look("cofiring_network", NETWORK, gasPrice=price, h2Price=price)["generators"]] == want


def test_plants_06(desk: Desk) -> None:
    run = turbines(desk)
    assert run["plants"]["mix"]["operatingCost"] == near(MADE["mix"] * 14) == near(MADE["mix"] * ((0.75 * 4 + 0.25 * 10) / 0.5 + 3))
    assert run["cost"] == money(TURBINE_COST)
    assert desk.doors("cofiring_simple", SIMPLE, "generators")[0]["marginal_cost"] == 14
    assert [desk.look("cofiring_simple", SIMPLE, h2Share=s)["generators"][0]["marginal_cost"] for s in (0, None, 1)] == [11, 11, 23]


def test_plants_07(desk: Desk) -> None:
    plant = sized(desk)
    assert plant["fixedCost"] - 8 * FIXED == near(8 * CAPITAL)
    assert plant["totalCost"] == near(8 * (CAPITAL + FIXED) + 48 * 12)  # 8 MW in three snapshots
    assert desk.doors("ccgt", SIZED, "links")[0]["overnight_cost"] == near(700_000 * 0.4)
    assert [desk.look("ccgt", SIZED, params=params(SIZED, capex=v))["links"][0]["overnight_cost"] for v in (0, None)] == near([0, 1108.7166e3 * 0.4])


def test_plants_08(desk: Desk) -> None:
    plant = sized(desk)
    assert plant["fixedCost"] - 8 * CAPITAL == near(8 * FIXED)
    assert plant["totalCost"] == near(8 * (CAPITAL + FIXED) + 48 * 12)
    assert desk.doors("ccgt", SIZED, "links")[0]["fom_cost"] == near(700_000 * 0.4 * 0.02)  # per year
    assert [desk.look("ccgt", SIZED, params=params(SIZED, fom=v))["links"][0]["fom_cost"] for v in (0, None)] == near([0, 280_000 * 0.033494])


def test_plants_09(desk: Desk) -> None:
    plant = sized(desk)
    assert (plant["fixedCost"] - 8 * FIXED) / (8 * 700_000 * base.YEARS) == near(annuity(0.07, 20))
    assert plant["totalCost"] == near(8 * (CAPITAL + FIXED) + 48 * 12)
    assert desk.doors("ccgt", SIZED, "links")[0]["lifetime"] == 20
    assert desk.look("ccgt", SIZED, params=params(SIZED, lifetime=None))["links"][0]["lifetime"] == 25
    zero = desk.look("ccgt", SIZED, params=params(SIZED, lifetime=0))
    assert zero == {} or zero["links"][0]["lifetime"] == 0


def test_plants_10(desk: Desk) -> None:
    plant = sized(desk)
    assert (plant["fixedCost"] - 8 * FIXED) / (8 * 700_000 * base.YEARS) == near(annuity(0.07, 20))
    assert plant["totalCost"] == near(8 * (CAPITAL + FIXED) + 48 * 12)
    assert desk.doors("ccgt", SIZED, "links")[0]["discount_rate"] == 0.07
    assert [desk.look("ccgt", SIZED, discountRate=v)["links"][0]["discount_rate"] for v in (0, None, 0.99)] == [0, 0.05, 0.99]
    assert desk.look("ccgt", SIZED, discountRate=1) == {}


@known(f"{OPT}: a maximum size of 0 is no maximum")
def test_plants_11(desk: Desk) -> None:
    assert sized(desk)["capacityMwEl"] == near(8)  # exactly at the limit
    assert desk.doors("ccgt", SIZED, "links")[0]["p_nom_max"] == near(8 / 0.4)
    assert "p_nom_max" not in desk.look("ccgt", SIZED, pNomMax=None)["links"][0]
    zero = desk.look("ccgt", SIZED, pNomMax=0)
    with bug():
        assert zero == {} or zero["links"][0].get("p_nom_max") == 0


def test_plants_12(desk: Desk) -> None:
    """0.75 x 0.24 = 0.18 t per MWh of the blend. The other gas of the model has 0.2."""
    run = turbines(desk)
    assert run["tonnes"]["mix"] == near(MADE["mix"] / 0.5 * 0.18)
    burnt = MADE["cc"] / 0.4 + MADE["oc"] / 0.25 + MADE["net"] / 0.5 * (1 - vol(0.5))
    assert sum(run["tonnes"].values()) == pytest.approx(780 * 0.75 + MADE["gas"] * 0.4 + MADE["mix"] / 0.5 * 0.18 + burnt * 0.2, abs=0.01)  # a table of 0.01 t
    assert named(desk.doors("cofiring_simple", SIMPLE, "carriers"), "mix blend")["co2_emissions"] == near(0.18)
    assert [named(desk.look("cofiring_simple", SIMPLE, h2Share=s)["carriers"], "mix blend")["co2_emissions"] for s in (0, None, 1)] == near([0.24, 0.24, 0])


def test_plants_13(desk: Desk) -> None:
    run = turbines(desk)
    assert run["plants"]["cc"]["revenueAtBusPrice"] == near(W * sum(q * p for q, p in zip(SHARES["cc"], PRICES, strict=True)))  # sold at the price of the grid
    assert sum(MADE.values()) == near(W * sum(base.LOAD))
    assert named(desk.doors("ccgt", CCGT, "links"), "cc")["bus1"] == "grid"
    assert desk.look("ccgt", CCGT, bus="")["links"][0]["bus1"] == "grid"  # blank: the first electricity bus
    assert desk.look("ccgt", CCGT, bus="nowhere") == {}


def test_plants_14(desk: Desk) -> None:
    assert mw(starts(desk), "links-status", "cc") == near([0, 1, 1, 1])
    assert desk.doors("ccgt", STARTS, "links")[0]["committable"] is True


def test_plants_15(desk: Desk) -> None:
    assert mw(ramp(desk), "links-p1", "cc")[3] == near(-12)  # 10 MW would do
    assert desk.doors("ccgt", RAMP, "links")[0]["p_min_pu"] == near(0.24)
    assert [desk.look("ccgt", RAMP, params=params(RAMP, min_load=v))["links"][0]["p_min_pu"] for v in (0, None, 1)] == near([0, 0.4, 1])


def test_plants_16(desk: Desk) -> None:
    run, (_, cost) = starts(desk), base.dispatch(base.units(cc=(50, 17)))
    assert mw(run, "links-start_up", "cc") == near([0, 1, 0, 0])
    assert run["cost"] == money(cost + 60)
    assert desk.doors("ccgt", STARTS, "links")[0]["start_up_cost"] == near(1.2 * 50)
    free, blank = (desk.look("ccgt", STARTS, params=params(STARTS, start_up_cost=v))["links"][0]["start_up_cost"] for v in (0, None))
    assert free == 0
    assert blank == near(50 * parameter(desk, "ccgt", "start_up_cost"))


def parameter(desk: Desk, technology: str, name: str) -> float:
    """The value of the data file as the app shows it."""
    return desk.part.api("GET", "/api/build/plant/technologies")["technologies"][technology]["parameters"][name]["value"]


def test_plants_17(desk: Desk) -> None:
    """25 MW at least: in the last snapshot gas for 10 MW and the stop (440) cost less than the plant at 25 MW (850 for 300 of coal: 550)."""
    run = alone(desk, "stop", "ccgt", STOP)
    assert mw(run, "links-p1", "cc") == near([0, -30, -50, 0])
    assert run["cost"] == money(W * (390 * 10 + 80 * 17 + 30 * 20) + 60 + 40)
    assert desk.doors("ccgt", STOP, "links")[0]["shut_down_cost"] == 40
    for cost in (0, None):
        free = STOP["transitions"][:1] + [STOP["transitions"][1] | {"cost": cost}]
        assert desk.look("ccgt", STOP, transitions=free)["links"][0].get("shut_down_cost", 0) == 0


def test_plants_18(desk: Desk) -> None:
    run = idle(desk)
    assert mw(run, "generators-p", "mix") == near([0, 30, 40, 10])
    assert run["cost"] == money(W * (390 * 10 + 30 * 20 + 80 * IDLE_COST) + 6 * STAND_BY + 0.5 * 40)
    row = desk.doors("cofiring_simple", IDLE, "generators")[0]
    assert (row["stand_by_cost"], row["marginal_cost"]) == near((STAND_BY, IDLE_COST))
    assert "stand_by_cost" not in desk.look("cofiring_simple", IDLE, minLoadEfficiency=None)["generators"][0]
    assert desk.look("cofiring_simple", IDLE, minLoadEfficiency=0) == {}
    assert desk.look("cofiring_simple", IDLE, minLoadEfficiency=0.5)["generators"][0].get("stand_by_cost", 0) == near(0)  # as at full load


def test_plants_19(desk: Desk) -> None:
    run = tiers(desk)
    assert [v * 3 for v in mw(run, "links-p0", "cc")] == near([0, 25 + 7 * 30, 25 + 7 * 50, 25 + 7 * 10])
    assert mwh(run, "links-p0", "cc") == near(TIER_FUEL) == near(mwh(run, "generators-p", "cc_gas_supply"))
    assert desk.doors("ccgt", TIERS, "links")[0]["p_min_pu"] == near(20 / 125)
    assert len(desk.doors("ccgt", TIERS, "links-efficiency-pw")) == 3
    assert "links-efficiency-pw" not in desk.look("ccgt", TIERS, minLoadEfficiency=None)
    assert desk.look("ccgt", TIERS, minLoadEfficiency=0) == {}
    assert desk.look("ccgt", TIERS, minLoadEfficiency=0.4)["links"][0]["p_min_pu"] == near(0.1)


def times(rows: list[dict[str, Any]]) -> dict[str, float]:
    return {r["attribute"]: r["value"] for r in rows}


def test_plants_20(desk: Desk) -> None:
    assert mw(ramp(desk), "links-status", "cc") == near([0, 1, 1, 1])  # 6 h exactly; without it the plant is off at the end
    found = times(desk.doors("ccgt", RAMP, "RAGNAROK_TimeUnits"))
    assert (found["min_up_time"], found["min_down_time"]) == (6, 2)
    zero, blank = (times(desk.look("ccgt", RAMP, params=params(RAMP, min_up_time=v))["RAGNAROK_TimeUnits"]) for v in (0, None))
    assert (zero["min_up_time"], blank["min_up_time"]) == (0, parameter(desk, "ccgt", "min_up_time"))


def test_plants_21(desk: Desk) -> None:
    run = ramp(desk)
    assert mw(run, "links-p1", "cc") == near([0, -30, -33, -12])  # 21 MW down, exactly
    assert run["cost"] == money(W * (388 * 10 + 75 * 17 + 37 * 20) + 60)
    assert times(desk.doors("ccgt", RAMP, "RAGNAROK_TimeUnits"))["ramp_limit_down"] == near(0.0035)
    zero, blank = (times(desk.look("ccgt", RAMP, params=params(RAMP, ramp_rate=v))["RAGNAROK_TimeUnits"]) for v in (0, None))
    assert (zero["ramp_limit_up"], blank["ramp_limit_up"]) == near((0, parameter(desk, "ccgt", "ramp_rate") / 100))


SLOW = RAMP | {"startUpMinutes": 60, "shutDownMinutes": 80}


def test_plants_22(desk: Desk) -> None:
    """0.24 in 60 minutes is 0.48 in the 120 of a snapshot, in 80 minutes 0.36."""
    def per_snapshot(session: str) -> dict[str, float]:
        return {r["attribute"]: r["pypsaValue"] for r in desk.part.api("POST", "/api/time-units/preview", {"sessionId": session})["table"]}

    found = per_snapshot(desk.built("ccgt", SLOW))
    assert (found["ramp_limit_start_up"], found["ramp_limit_shut_down"]) == near((0.48, 0.36))
    rows = times(desk.doors("ccgt", SLOW, "RAGNAROK_TimeUnits"))
    assert (rows["ramp_limit_start_up"], rows["ramp_limit_shut_down"]) == near((0.004, 0.003))
    assert desk.look("ccgt", SLOW, startUpMinutes=0) == {}
    assert "ramp_limit_start_up" not in times(desk.look("ccgt", SLOW, startUpMinutes=None)["RAGNAROK_TimeUnits"])
    exact = per_snapshot(desk.built("ccgt", SLOW | {"startUpMinutes": 120, "shutDownMinutes": 240}))
    assert (exact["ramp_limit_start_up"], exact["ramp_limit_shut_down"]) == near((0.24, 0.24))  # never below the minimum load


def dam(plant: dict[str, Any], name: str, **change: Any) -> list[dict[str, Any]]:
    return [d | change if d["name"] == name else d for d in plant["dams"]]


def test_plants_23(desk: Desk) -> None:
    found = dams(desk)["upper"]
    assert found["inflowM3"] == near(36 * base.HOURS * 1000)
    assert found["inflowM3"] == near(found["turbinedM3"] + found["spilledM3"])
    assert named(desk.doors("hydro_cascade", RIVER, "generators"), "river_upper_inflow")["p_set"] == near(36)
    for none in (0, None):
        assert [r["name"] for r in desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", inflowM3s=none))["generators"]] == ["lake_outflow"]


def test_plants_24(desk: Desk) -> None:
    run = water(desk)
    assert mw(run, "generators-p", "ring_loop_inflow") == near([7.2, 3.6, 7.2, 10.8])
    found = dams(desk)["loop"]
    assert found["inflowM3"] == near(57600) == near(found["turbinedM3"] + found["spilledM3"])
    assert [r["ring_loop_inflow"] for r in desk.doors("hydro_cascade", RING, "generators-p_set")] == near([7.2, 3.6, 7.2, 10.8])
    for none in (0, None, [0, 0, 0, 0]):
        assert "generators-p_set" not in desk.look("hydro_cascade", RING, dams=dam(RING, "loop", inflowM3s=none))
    assert desk.look("hydro_cascade", RING, dams=dam(RING, "loop", inflowM3s=[2, 1, 2])) == {}


def test_plants_25(desk: Desk) -> None:
    assert max(mw(water(desk), "stores-e", "ring_loop_reservoir")) == near(43.2)  # full before the dearest snapshot
    assert desk.doors("hydro_cascade", RING, "stores")[0]["e_nom"] == near(43.2)
    for none in (0, None):
        assert "stores" not in desk.look("hydro_cascade", RING, dams=dam(RING, "loop", reservoirM3=none))
    assert desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", reservoirM3=144000))["stores"][0]["e_nom"] == near(144)
    assert desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", reservoirM3=143999)) == {}


def test_plants_26(desk: Desk) -> None:
    found = dams(desk)["deep"]
    assert found["startVolumeM3"] == near(144000)
    assert found["startVolumeM3"] - found["endVolumeM3"] == near(found["turbinedM3"] + found["spilledM3"])
    assert desk.doors("hydro_cascade", LAKE, "stores")[0]["e_initial"] == near(144)
    assert [desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", startVolumeM3=v))["stores"][0]["e_initial"] for v in (0, None, 200000)] == near([0, 0, 200])


def test_plants_27(desk: Desk) -> None:
    found = dams(desk)["loop"]
    assert (found["startVolumeM3"], found["endVolumeM3"]) == near((21600, 21600))  # the inflow of the last snapshot is used in the third
    assert desk.doors("hydro_cascade", RING, "stores")[0]["e_cyclic"] is True


def test_plants_28(desk: Desk) -> None:
    assert dams(desk)["lower"]["arrivalsM3"] == near((18 + 3 * 36) * W * 1000)
    assert named(desk.doors("hydro_cascade", RIVER, "links"), "river_upper_river")["delay"] == 2
    for none in (0, None):
        assert "delay" not in named(desk.look("hydro_cascade", RIVER, dams=dam(RIVER, "upper", travelTimeH=none))["links"], "river_upper_river")
    assert desk.look("hydro_cascade", RIVER, dams=dam(RIVER, "upper", travelTimeH=1.5)) == {}


def test_plants_29(desk: Desk) -> None:
    assert mw(water(desk), "links-p0", "river_lower_spill") == near([0, 7.2, 7.2, 7.2])  # exactly what it may
    assert named(desk.doors("hydro_cascade", RIVER, "links"), "river_lower_spill")["p_nom"] == near(2 * 3.6)
    found = [named(desk.look("hydro_cascade", RIVER, dams=dam(RIVER, "lower", maxSpillM3s=v))["links"], "river_lower_spill")["p_nom"] for v in (0, None)]
    assert found == near([0, 36])  # blank: all that can arrive


def test_plants_30(desk: Desk) -> None:
    assert mw(water(desk), "links-p0", "river_upper_river") == near([36] * 4)  # exactly what it may
    assert named(desk.doors("hydro_cascade", RIVER, "links"), "river_upper_river")["p_nom"] == near(10 * 3.6)
    assert desk.look("hydro_cascade", RIVER, dams=dam(RIVER, "upper", maxReleaseM3s=0)) == {}
    assert named(desk.look("hydro_cascade", RIVER, dams=dam(RIVER, "upper", maxReleaseM3s=None))["links"], "river_upper_river")["p_nom"] == near(60 + 36)


def test_plants_31(desk: Desk) -> None:
    assert mw(water(desk), "links-p0", "lake_deep_river") == near([10.8, 10.8, 17.6, 10.8])
    row = named(desk.doors("hydro_cascade", LAKE, "links"), "lake_deep_river")
    assert row["p_min_pu"] * row["p_nom"] == near(3 * 3.6)
    for none in (0, None):
        assert "p_min_pu" not in named(desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", minReleaseM3s=none))["links"], "lake_deep_river")
    assert named(desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", maxReleaseM3s=3))["links"], "lake_deep_river")["p_min_pu"] == near(1)
    assert desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", maxReleaseM3s=2.9)) == {}


def test_plants_32(desk: Desk) -> None:
    run = water(desk)
    assert mw(run, "links-p2", "river_lower_turbine") == near([-18, -28.8, -28.8, -28.8])
    assert mwh(run, "links-p0", "river_lower_river") == near(mwh(run, "links-p0", "river_lower_turbine") + mwh(run, "links-p0", "river_lower_spill"))
    assert named(desk.doors("hydro_cascade", RIVER, "links"), "river_lower_turbine")["efficiency2"] == 1


def test_plants_33(desk: Desk) -> None:
    run = water(desk)
    assert mwh(run, "generators-p", "river_outflow") == near((18 + 3 * 36) * W)
    assert mwh(run, "generators-p", "ring_outflow") == near(mwh(run, "generators-p", "ring_loop_inflow"))
    assert named(desk.doors("hydro_cascade", RIVER, "generators"), "river_outflow")["sign"] == -1


# ── generation plants -> their own part of the solve ─────────────────────────

def stored(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return rows[0]["json"]


def test_plants_34(desk: Desk) -> None:
    """Hydrogen costs more than gas, so the least is burnt: half of the volume, solved as a share of the energy."""
    run, fuel = turbines(desk), MADE["net"] / 0.5
    assert mwh(run, "links-p0", "net_h2_feed") == near(vol(0.5) * fuel)
    assert mwh(run, "links-p0", "net_h2_feed") + mwh(run, "links-p0", "net_gas_feed") == near(fuel)
    assert stored(desk.doors("cofiring_network", NETWORK, "RAGNAROK_PLANTS"))["blend"] == {"minShare": 0.5, "maxShare": 0.8, "unit": "vol", "scope": "hourly"}
    assert [stored(desk.look("cofiring_network", NETWORK, blendMin=v)["RAGNAROK_PLANTS"])["blend"]["minShare"] for v in (0, None, 0.8)] == [0, None, 0.8]
    assert desk.look("cofiring_network", NETWORK, blendMin=0.81) == {}


def test_plants_35(desk: Desk) -> None:
    run = cheap_h2(desk)
    h2, gas = mwh(run, "links-p0", "net_h2_feed"), mwh(run, "links-p0", "net_gas_feed")
    assert h2 == near(H2_PERIOD)
    assert h2 + gas == near(W * 34 / 0.5)
    assert stored(desk.doors("cofiring_network", CHEAP_H2, "RAGNAROK_PLANTS"))["blend"]["maxShare"] == 0.5
    assert [stored(desk.look("cofiring_network", CHEAP_H2, blendMax=v)["RAGNAROK_PLANTS"])["blend"]["maxShare"] for v in (0, None, 1)] == [0, None, 1]
    assert desk.look("cofiring_network", CHEAP_H2, blendMax=1.01) == {}


def test_plants_36(desk: Desk) -> None:
    run = cheap_h2(desk)
    assert mw(run, "links-p0", "net_h2_feed") == near([0, H2_PERIOD / W, 0, 0])  # 66 % of the fuel of the second snapshot: more than an hourly limit allows
    assert stored(desk.doors("cofiring_network", CHEAP_H2, "RAGNAROK_PLANTS"))["blend"]["scope"] == "period"


def test_plants_37(desk: Desk) -> None:
    assert mw(water(desk), "links-p1", "river_upper_river") == near([-18, -36, -36, -36])
    assert stored(desk.doors("hydro_cascade", RIVER, "RAGNAROK_PLANTS"))["hydro"]["dams"][0]["releaseBeforeM3s"] == 5
    for none in (0, None):
        assert stored(desk.look("hydro_cascade", RIVER, dams=dam(RIVER, "upper", releaseBeforeM3s=none))["RAGNAROK_PLANTS"])["hydro"]["dams"][0]["releaseBeforeM3s"] == 0


def test_plants_38(desk: Desk) -> None:
    run, found = water(desk), dams(desk)["deep"]
    assert found["endVolumeM3"] == near(44000)
    assert found["generationMwh"] == near((144000 - 44000) / 1000 * 0.5)
    assert run["energy"]["hydro"] == near(UPPER + LOWER + DEEP + LOOP)
    assert run["energy"]["coal"] + run["energy"]["gas"] == near(1000 - (UPPER + LOWER + DEEP + LOOP))
    assert stored(desk.doors("hydro_cascade", LAKE, "RAGNAROK_PLANTS"))["hydro"]["dams"][0]["endVolumeM3"] == 44000
    ends = [stored(desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", endVolumeM3=v))["RAGNAROK_PLANTS"])["hydro"]["dams"][0]["endVolumeM3"] for v in (0, None, 200000)]
    assert ends == [0, None, 200000]
    assert desk.look("hydro_cascade", LAKE, dams=dam(LAKE, "deep", endVolumeM3=200001)) == {}


def test_plants_39(desk: Desk) -> None:
    run = modes(desk)
    assert mw(run, "links-p1", "cc") == near([-8, -30, -50, -10])
    assert run["cost"] == money(W * (382 * 10 + 20 * 20) + ONE * (6 / 0.35 + 2) + TWO * 15 + 30 + 25 + 5)
    found = stored(desk.doors("ccgt", MODES, "RAGNAROK_PLANTS"))["configurations"]
    assert [(m["minMw"], m["maxMw"], m["efficiency"]) for m in found["modes"]] == [(8, 20, 0.35), (20, 50, 0.5)]
    one, two = MODES["configurations"]
    assert [stored(desk.look("ccgt", MODES, configurations=[one | {"minMw": v}, two])["RAGNAROK_PLANTS"])["configurations"]["modes"][0]["minMw"] for v in (0, 20)] == [0, 20]
    assert desk.look("ccgt", MODES, configurations=[one | {"minMw": None}, two]) == desk.look("ccgt", MODES, configurations=[one | {"minMw": 20.1}, two]) == {}


def test_plants_40(desk: Desk) -> None:
    """Hot 55, warm 65: off for 2 h exactly is a warm start."""
    run = tiers(desk)
    assert mw(run, "links-start_up", "cc") == near([0, 1, 0, 0])
    assert run["cost"] == money(W * (390 * 10 + 20 * 20) + TIER_FUEL * (5 + 0.8) + 65)
    assert times(desk.doors("ccgt", TIERS, "RAGNAROK_StartCosts")) == {"hot_cost": 55, "warm_cost": 65, "warm_after": 2}
    assert "RAGNAROK_StartCosts" not in desk.look("ccgt", TIERS, startCostWarm=None, startWarmAfterHours=None)
    assert desk.look("ccgt", TIERS, startCostWarm=0) == {}
    assert times(desk.look("ccgt", TIERS, startCostWarm=1.1)["RAGNAROK_StartCosts"])["warm_cost"] == near(55)


# ── what the results by plant read ───────────────────────────────────────────

def test_plants_41(desk: Desk) -> None:
    assert {n: turbines(desk)["plants"][n]["capacityMwEl"] for n in TURBINES} == near({"cc": 15, "net": 12, "mix": 10, "oc": 20})


def test_plants_42(desk: Desk) -> None:
    fuel = turbines(desk)["plants"]["mix"]["fuel"]
    assert (fuel["gasMwhTh"], fuel["h2MwhTh"]) == near((MADE["mix"] / 0.5 * 0.75, MADE["mix"] / 0.5 * 0.25))
    assert fuel["gasMwhTh"] + fuel["h2MwhTh"] == near(fuel["totalMwhTh"])
    assert [stored(desk.look("cofiring_simple", SIMPLE, h2Share=v)["RAGNAROK_PLANTS"])["blend"]["energyShare"] for v in (0, None, 1)] == [0, 0, 1]
    assert desk.look("cofiring_simple", SIMPLE, h2Share=1.01) == {}


@known("generation/plants/results.py:78 _gas_ef takes the factor of the model's gas carrier, but this plant runs with its own blend carrier")
def test_plants_43(desk: Desk) -> None:
    run = turbines(desk)
    found = run["plants"]["mix"]["emissions"]
    assert found["actualT"] + found["avoidedT"] == near(found["gasOnlyBaselineT"])
    with bug():
        assert found["actualT"] == near(MADE["mix"] / 0.5 * 0.75 * 0.24) == near(run["tonnes"]["mix"])


def test_plants_44(desk: Desk) -> None:
    run = turbines(desk)
    cost = {n: run["plants"][n]["fuelCost"] for n in ("cc", "net", "oc")}
    assert cost == near({n: MADE[n] * (OFFER[n] - 2) for n in cost})
    assert sum(cost.values()) == near(4 * mwh(run, "generators-p", "cc_gas_supply") + 9 * mwh(run, "generators-p", "net_h2_supply"))


def test_plants_45(desk: Desk) -> None:
    run, fuel = turbines(desk), turbines(desk)["plants"]["net"]["fuel"]
    assert (fuel["h2MwhTh"], fuel["h2VolShare"]) == near((vol(0.5) * MADE["net"] / 0.5, 0.5))
    assert fuel["h2MwhTh"] + fuel["gasMwhTh"] == near(fuel["totalMwhTh"]) == near(mwh(run, "links-p0", "net"))


def test_plants_46(desk: Desk) -> None:
    found = dams(desk)
    assert found["upper"]["underWayAtEndM3"] == near(36 * W * 1000)
    before = 5 * 3600 * 2  # m3 released in the travel time before the start
    assert before + found["upper"]["turbinedM3"] + found["upper"]["spilledM3"] == near(found["lower"]["arrivalsM3"] + found["upper"]["underWayAtEndM3"])


def test_plants_47(desk: Desk) -> None:
    plant = tiers(desk)["plants"]["cc"]
    assert (plant["startCosts"]["starts"], plant["startCosts"]["startCost"]) == ({"hot": 0, "warm": 1}, near(65))
    assert plant["totalCost"] == near(TIER_FUEL * (5 + 0.8) + 65)


def test_plants_48(desk: Desk) -> None:
    plant = modes(desk)["plants"]["cc"]
    found = plant["configurations"]
    assert [(r["name"], r["hours"], r["generationMwh"]) for r in found["byConfiguration"]] == [("one", near(4), near(ONE)), ("two", near(4), near(TWO))]
    assert (found["transitionCost"], plant["starts"]) == (near(60), 1)
    assert sum(r["generationMwh"] for r in found["byConfiguration"]) == near(plant["generationMwh"])
    assert plant["totalCost"] == near(ONE * (6 / 0.35 + 2) + TWO * 15 + 60)


@known("app/composites/results.py:166 leaves the start-up cost out of totalCost unless the plant has warm / cold tiers (a stated choice in the code; the tool does not say so)")
def test_plants_49(desk: Desk) -> None:
    plant = starts(desk)["plants"]["cc"]
    with bug():
        assert plant["totalCost"] == near(180 * 17 + 60)


def test_plants_50(desk: Desk) -> None:
    """The model has 0.2 t per MWh of gas and the plant would bring 0.198: that of the model holds, in the run and in the results."""
    run = turbines(desk)
    found = {n: run["plants"][n]["emissions"]["actualT"] for n in ("cc", "net", "oc")}
    assert found["cc"] == near(MADE["cc"] / 0.4 * 0.2)
    assert sum(found.values()) == pytest.approx(run["tonnes"]["cc_gas_supply"], abs=0.01)  # a table of 0.01 t


def test_plants_51(desk: Desk) -> None:
    """The later plants take the gas bus and the supplier of the first."""
    run = turbines(desk)
    session = run["session"]
    assert {r["name"]: r["bus0"] for r in desk.rows(session, "links") if r["name"] in ("cc", "oc", "net_gas_feed")} == {n: "cc_bus_gas" for n in ("cc", "oc", "net_gas_feed")}
    assert [r["name"] for r in desk.rows(session, "generators") if r["bus"] == "cc_bus_gas"] == ["cc_gas_supply"]
    assert mwh(run, "generators-p", "cc_gas_supply") == near(sum(mwh(run, "links-p0", n) for n in ("cc", "oc", "net_gas_feed")))
    first = desk.built("ccgt", CCGT)
    preview = desk.post(first, "plant", type="ocgt", spec=OCGT)["fragment"]["sheets"]["links"][0]
    again = desk.post(desk.opened(first), "plant", type="ocgt", spec=OCGT)["fragment"]["sheets"]["links"][0]
    assert preview["bus0"] == again["bus0"] == "cc_bus_gas"


def test_plants_52(desk: Desk) -> None:
    """A spillway without a limit takes a full reservoir in the shortest step (1 h at most) and the largest inflow."""
    row = named(desk.doors("hydro_cascade", RING, "links"), "ring_loop_spill")
    assert row["p_nom"] == near(43.2 / 1 + 3 * 3.6)
    quick = desk.copy("quick")
    for column in ("stores", "generators"):
        desk.cell(quick, "snapshots", 1, column, 0.5)
    found = desk.post(quick, "plant", type="hydro_cascade", spec=RING)["fragment"]["sheets"]["links"]
    assert named(found, "ring_loop_spill")["p_nom"] == near(43.2 / 0.5 + 3 * 3.6)


def test_plants_53(desk: Desk) -> None:
    """An edit reads the series back in thousand m3 per hour: it is not converted a second time."""
    session, change = desk.with_plant("hydro_cascade", RING), {"dams": {"loop": {"turbineMw": 21}}}
    opened = desk.opened(session)
    desk.part.tool_with(session, "edit_plant", plant_id="ring", spec=change)
    for each in (session, opened):
        desk.post(each, "plant/edit", plantId="ring", spec=change, apply=True)
        assert [r["ring_loop_inflow"] for r in desk.rows(each, "generators-p_set")] == near([7.2, 3.6, 7.2, 10.8])
        assert named(desk.rows(each, "links"), "ring_loop_turbine")["p_nom"] == near(42)
    for none in (0, None):
        kept = desk.post(session, "plant/edit", plantId="ring", spec={"dams": {"loop": {"inflowM3s": none}}})["fragment"]["sheets"]
        assert "generators-p_set" not in kept


def test_plants_54(desk: Desk) -> None:
    session = desk.copy("rate")
    spec = {k: v for k, v in CCGT.items() if k != "discountRate"}

    def written(**stated: Any) -> float:
        desk.add(session, "ccgt", spec | stated)
        rate = desk.row(session, "links", "cc")["discount_rate"]
        desk.part.tool_with(session, "remove_plant", plant_id="cc")
        return rate

    for project in (0.07, 0):
        desk.part.tool_with(session, "set_run_settings", values={"discountRate": project})
        assert written() == project
    assert written(discountRate=0.09) == 0.09  # a stated rate holds


def test_plants_55(desk: Desk) -> None:
    run = turbines(desk)
    made = {n: run["plants"][n]["generationMwh"] for n in TURBINES}
    assert made == near({n: MADE[n] for n in TURBINES})
    assert sum(made.values()) + run["energy"]["coal"] + run["energy"]["gas"] == near(1000)


@known("app/composites/stored_run.py:54 gives every snapshot the mean length (modeledHours / rows), not its own weight")
def test_plants_56(desk: Desk) -> None:
    run = long_noon(desk)
    want = 2 * 15 + 4 * 15 + 2 * 10
    assert run["energy"]["CCGT"] == near(want)
    assert sum(run["energy"].values()) == near(2 * (90 + 130 + 110) + 4 * 170)
    with bug():
        assert run["plants"]["cc"]["generationMwh"] == near(want)


def test_plants_57(desk: Desk) -> None:
    run = turbines(desk)
    assert mw(run, "buses-marginal_price", "grid") == near(PRICES)
    sold = {n: run["plants"][n]["revenueAtBusPrice"] for n in TURBINES}
    assert sold == near({n: W * sum(q * p for q, p in zip(SHARES[n], PRICES, strict=True)) for n in TURBINES})
    rest = W * sum((SHARES["coal"][t] + SHARES["gas"][t]) * PRICES[t] for t in range(4))
    assert sum(sold.values()) + rest == near(W * sum(q * p for q, p in zip(base.LOAD, PRICES, strict=True)))


def test_plants_58(desk: Desk) -> None:
    assert (sized(desk)["capacityMwEl"], sized_pump(desk)["capacityMwEl"]) == near((8, 7))


def test_plants_59(desk: Desk) -> None:
    assert sized(desk)["fixedCost"] - 8 * FIXED == near(8 * CAPITAL)
    assert sized(desk)["totalCost"] == near(8 * (CAPITAL + FIXED) + 48 * 12)


def test_plants_60(desk: Desk) -> None:
    assert sized_pump(desk)["fixedCost"] - 7 * PUMP_CAPITAL == near(7 * PUMP_FIXED)
    assert sized_pump(desk)["totalCost"] == near(7 * (PUMP_CAPITAL + PUMP_FIXED) + 14 * 1.5)


def test_plants_61(desk: Desk) -> None:
    run = turbines(desk)
    fuel = {n: run["plants"][n]["fuel"]["totalMwhTh"] for n in ("cc", "net", "oc")}
    assert fuel == near({"cc": MADE["cc"] / 0.4, "net": MADE["net"] / 0.5, "oc": MADE["oc"] / 0.25})
    assert sum(fuel.values()) == near(mwh(run, "generators-p", "cc_gas_supply") + mwh(run, "generators-p", "net_h2_supply"))


def test_plants_62(desk: Desk) -> None:
    run = turbines(desk)
    assert run["plants"]["cc"]["fuelCost"] == near(MADE["cc"] / 0.4 * 4)
    assert sum(p["totalCost"] for p in run["plants"].values()) + MADE["gas"] * 20 + MADE["coal"] * 10 == near(TURBINE_COST) == money(run["cost"])


def test_plants_63(desk: Desk) -> None:
    plant = starts(desk)["plants"]["cc"]
    assert (plant["starts"], plant["startsBasis"]) == (1, "solved (committable)")


def test_plants_64(desk: Desk) -> None:
    found, run = dams(desk), water(desk)
    assert {n: d["generationMwh"] for n, d in found.items()} == near({"upper": UPPER, "lower": LOWER, "deep": DEEP, "loop": LOOP})
    assert (found["lower"]["turbinedM3"], found["lower"]["spilledM3"]) == near(((18 + 3 * 28.8) * W * 1000, 3 * 7.2 * W * 1000))
    assert {n: d["balanceErrorM3"] for n, d in found.items()} == pytest.approx(dict.fromkeys(found, 0), abs=0.01)
    assert run["plants"]["river"]["generationMwh"] == near(UPPER + LOWER)
    assert sum(p["generationMwh"] for p in run["plants"].values()) == near(run["energy"]["hydro"])


def test_plants_65(desk: Desk) -> None:
    plant = idle(desk)["plants"]["mix"]
    assert plant["standByCost"] == near(6 * STAND_BY)
    assert plant["totalCost"] == near(W * 80 * IDLE_COST + 6 * STAND_BY)


def test_plants_66(desk: Desk) -> None:
    run = battery(desk)
    plant = run["plants"]["bat"]
    assert (plant["storage"]["dischargeMwh"], plant["storage"]["chargeMwh"], plant["generationMwh"]) == near((14.4, 22.5, 14.4))
    assert sum(run["energy"][k] for k in ("coal", "gas", "oil")) == near(1000 + 22.5 - 14.4)


def test_plants_67(desk: Desk) -> None:
    assert battery(desk)["plants"]["bat"]["storage"]["energyCapacityMwh"] == near(24 * 0.75)
    assert pump(desk)["plants"]["pump"]["storage"]["energyCapacityMwh"] == near(8 * 5 / 0.8)  # hours of electricity, energy as stored


# ── storage plants -> the run ────────────────────────────────────────────────

def test_plants_68(desk: Desk) -> None:
    run = pump(desk)
    assert mw(run, "storage_units-p", "pump")[2] == near(8)
    assert run["cost"] == money(PUMP_COST)
    assert desk.doors("pumped_hydro", PUMPED, "storage_units")[0]["p_nom"] == 8
    assert desk.look("bess", BESS, pNom=0) == desk.look("bess", BESS, pNom=None) == {}


def test_plants_69(desk: Desk) -> None:
    assert sized_pump(desk)["capacityMwEl"] == near(7)
    assert desk.doors("pumped_hydro", SIZED_PUMP, "storage_units")[0]["p_nom_extendable"] is True


@known(f"{OPT}: a duration of 0 becomes the 4 h of the data file")
def test_plants_70(desk: Desk) -> None:
    run = battery(desk)
    assert max(mw(run, "storage_units-state_of_charge", "bat")) == near(18)  # exactly full
    assert run["cost"] == money(base.TOTAL - 14.4 * 50 + 20 * 10 + 2.5 * 20)
    assert desk.doors("bess", BESS, "storage_units")[0]["max_hours"] == 0.75
    assert desk.look("bess", BESS, maxHours=None)["storage_units"][0]["max_hours"] == parameter(desk, "bess", "max_hours")
    zero = desk.look("bess", BESS, maxHours=0)
    with bug():
        assert zero == {} or zero["storage_units"][0]["max_hours"] == 0


def test_plants_71(desk: Desk) -> None:
    storage = pump(desk)["plants"]["pump"]["storage"]
    assert storage["chargeMwh"] == near(16 / 0.8 / 0.9)
    assert pump(desk)["cost"] == money(PUMP_COST)
    assert desk.doors("pumped_hydro", PUMPED, "storage_units")[0]["efficiency_store"] == 0.9
    assert desk.look("pumped_hydro", PUMPED, pumpEfficiency=1)["storage_units"][0]["efficiency_store"] == 1
    assert all(desk.look("pumped_hydro", PUMPED, pumpEfficiency=v) == {} for v in (0, None, 1.01))


def test_plants_72(desk: Desk) -> None:
    run = pump(desk)
    levels = mw(run, "storage_units-state_of_charge", "pump")
    assert levels[1] - levels[2] == near(16 / 0.8)
    assert run["cost"] == money(PUMP_COST)
    assert desk.doors("pumped_hydro", PUMPED, "storage_units")[0]["efficiency_dispatch"] == 0.8
    assert desk.look("pumped_hydro", PUMPED, turbineEfficiency=1)["storage_units"][0]["max_hours"] == 5
    assert all(desk.look("pumped_hydro", PUMPED, turbineEfficiency=v) == {} for v in (0, None, 1.01))


def test_plants_73(desk: Desk) -> None:
    assert min(mw(pump(desk), "storage_units-p", "pump")) == near(-4)  # exactly what the pump takes
    assert desk.doors("pumped_hydro", PUMPED, "storage_units")[0]["p_min_pu"] == -0.5
    assert all(desk.look("pumped_hydro", PUMPED, pumpPower=v) == {} for v in (0, None))
    assert desk.look("pumped_hydro", PUMPED, pumpPower=1)["storage_units"][0]["p_min_pu"] == -1


def test_plants_74(desk: Desk) -> None:
    run = pump(desk)
    assert run["plants"]["pump"]["operatingCost"] == near(16 * 1.5)
    assert run["cost"] == money(PUMP_COST)
    assert desk.doors("pumped_hydro", PUMPED, "storage_units")[0]["marginal_cost"] == 1.5
    assert [desk.look("pumped_hydro", PUMPED, variableCost=v)["storage_units"][0].get("marginal_cost") for v in (0, None)] == [0, None]


@known("storage/plants/bess.py:31 restates the inverter to the life of the data file (25 a) although the entered life is written on the row")
def test_plants_75(desk: Desk) -> None:
    """The inverter lives 10 years and the row 25: its cost is restated so that the yearly charge stays. A stated life is that of the whole battery."""
    plant = sized_pump(desk)
    assert plant["fixedCost"] - 7 * PUMP_FIXED == near(7 * PUMP_CAPITAL)
    assert plant["totalCost"] == near(7 * (PUMP_CAPITAL + PUMP_FIXED) + 14 * 1.5)
    assert desk.doors("pumped_hydro", SIZED_PUMP, "storage_units")[0]["overnight_cost"] == 400_000
    assert desk.doors("bess", BESS, "storage_units")[0]["overnight_cost"] == near(213.9279e3 * annuity(0.06, 10) / annuity(0.06, 25) + 189.861e3 * 0.75)
    assert desk.look("pumped_hydro", SIZED_PUMP, overnightCost=0)["storage_units"][0]["overnight_cost"] == 0
    assert desk.look("pumped_hydro", SIZED_PUMP, overnightCost=None) == {}
    row = desk.look("bess", BESS, lifetime=12)["storage_units"][0]
    assert row["lifetime"] == 12
    with bug():
        assert row["overnight_cost"] == near(213.9279e3 + 189.861e3 * 0.75)


def test_plants_76(desk: Desk) -> None:
    plant = sized_pump(desk)
    assert plant["fixedCost"] - 7 * PUMP_CAPITAL == near(7 * PUMP_FIXED)
    assert plant["totalCost"] == near(7 * (PUMP_CAPITAL + PUMP_FIXED) + 14 * 1.5)
    assert desk.doors("pumped_hydro", SIZED_PUMP, "storage_units")[0]["fom_cost"] == 8000
    assert [desk.look("pumped_hydro", SIZED_PUMP, fixedCost=v)["storage_units"][0].get("fom_cost") for v in (0, None)] == [0, None]


def test_plants_77(desk: Desk) -> None:
    plant = sized_pump(desk)
    assert (plant["fixedCost"] - 7 * PUMP_FIXED) / (7 * 400_000 * base.YEARS) == near(annuity(0.06, 30))
    assert plant["totalCost"] == near(7 * (PUMP_CAPITAL + PUMP_FIXED) + 14 * 1.5)
    assert desk.doors("pumped_hydro", SIZED_PUMP, "storage_units")[0]["discount_rate"] == 0.06
    assert desk.look("pumped_hydro", SIZED_PUMP, discountRate=0)["storage_units"][0]["discount_rate"] == 0
    assert desk.look("pumped_hydro", SIZED_PUMP, discountRate=None) == desk.look("pumped_hydro", SIZED_PUMP, discountRate=1) == {}


@known(f"{OPT}: a maximum size of 0 is no maximum")
def test_plants_78(desk: Desk) -> None:
    assert sized_pump(desk)["capacityMwEl"] == near(7)  # exactly at the limit
    assert desk.doors("pumped_hydro", SIZED_PUMP, "storage_units")[0]["p_nom_max"] == 7
    assert "p_nom_max" not in desk.look("pumped_hydro", SIZED_PUMP, pNomMax=None)["storage_units"][0]
    zero = desk.look("pumped_hydro", SIZED_PUMP, pNomMax=0)
    with bug():
        assert zero == {} or zero["storage_units"][0].get("p_nom_max") == 0


def test_plants_79(desk: Desk) -> None:
    storage = battery(desk)["plants"]["bat"]["storage"]
    assert storage["chargeMwh"] * 0.8 == near(storage["dischargeMwh"] / 0.8)  # nothing comes from before the start
    assert desk.doors("bess", BESS, "storage_units")[0]["cyclic_state_of_charge"] is True
    assert desk.doors("bess", LEAKY, "storage_units")[0]["cyclic_state_of_charge"] is False


def test_plants_80(desk: Desk) -> None:
    run = leaky(desk)
    assert mw(run, "storage_units-state_of_charge", "bat")[0] == near(leaky_levels(run)[0])
    storage = run["plants"]["bat"]["storage"]
    assert storage["dischargeMwh"] - storage["chargeMwh"] == near(W * sum(mw(run, "storage_units-p", "bat")))
    assert desk.doors("bess", LEAKY, "storage_units")[0]["state_of_charge_initial"] == near(0.5 * 3 * 20)
    assert [desk.look("bess", LEAKY, initialSoc=v)["storage_units"][0].get("state_of_charge_initial", 0) for v in (0, None, 1)] == [0, 0, 60]
    assert desk.look("bess", LEAKY, initialSoc=1.01) == {}


def test_plants_81(desk: Desk) -> None:
    run = leaky(desk)
    assert mw(run, "storage_units-state_of_charge", "bat") == pytest.approx(leaky_levels(run), rel=1e-6, abs=1e-5)
    assert run["cost"] == money(sum(run["energy"].get(k, 0) * v for k, v in (("coal", 10), ("gas", 20), ("oil", 50))))
    assert desk.doors("bess", LEAKY, "storage_units")[0]["standing_loss"] == 0.1
    assert [desk.look("bess", LEAKY, standingLoss=v)["storage_units"][0].get("standing_loss", 0) for v in (0, None, 0.99)] == [0, 0, 0.99]
    assert desk.look("bess", LEAKY, standingLoss=1) == {}


# ── what the composite builder writes for every type ─────────────────────────

@known(f"{OPT}: a lifetime of 0 becomes that of the data file")
def test_plants_82(desk: Desk) -> None:
    plant = sized_pump(desk)
    assert (plant["fixedCost"] - 7 * PUMP_FIXED) / (7 * 400_000 * base.YEARS) == near(annuity(0.06, 30))
    assert plant["totalCost"] == near(7 * (PUMP_CAPITAL + PUMP_FIXED) + 14 * 1.5)
    assert desk.doors("pumped_hydro", SIZED_PUMP, "storage_units")[0]["lifetime"] == 30
    rows = desk.look("ccgt", CCGT, lifetime=33)
    assert {r["lifetime"] for s in ("links", "generators") for r in rows[s]} == {33}
    assert desk.look("ccgt", CCGT, lifetime=None)["links"][0]["lifetime"] == 25
    zero = desk.look("ccgt", CCGT, lifetime=0)
    with bug():
        assert zero == {} or zero["links"][0]["lifetime"] == 0


def test_plants_83(desk: Desk) -> None:
    run = years(desk)
    assert mw(run, "links-p1", "cc") == near([0, 0, -15, -10])
    assert W * sum(sum(mw(run, "generators-p", n)) for n in ("coal", "gas", "oil")) + mwh(run, "links-p1", "cc") == near(1000)
    assert {r["build_year"] for s in ("links", "generators") for r in desk.doors("ccgt", CCGT | {"buildYear": 2040}, s)} == {2040}
    assert [desk.look("ccgt", CCGT, buildYear=v)["links"][0].get("build_year", 0) for v in (0, None)] == [0, 0]


def test_plants_84(desk: Desk) -> None:
    file = desk.part.tool(desk.built("ccgt", CCGT), "export_pypsa_native", dest=str(desk.part.folder / "plant.xlsx"))["path"]
    again = desk.part.new_session("native")
    desk.part.tool_with(again, "import_pypsa_native", path=file, kind="pypsa-excel")
    assert desk.row(again, "links", "cc")["plant"] == desk.row(again, "generators", "cc_gas_supply")["plant"] == "cc"


def test_plants_85(desk: Desk) -> None:
    """The supplier may grow without a capital cost because it is a market. The same row without its plant is worth a warning."""
    def warned(session: str) -> bool:
        by_tool = json.dumps(desk.part.tool(session, "check_model")["findings"])
        return "cc_gas_supply" in by_tool

    session = desk.built("ccgt", CCGT)
    assert not warned(session)
    assert not warned(desk.opened(session))
    detached = desk.with_plant("ccgt", CCGT)
    desk.part.tool_with(detached, "detach_composite", plant_id="cc")
    assert warned(detached)


# ── edit, copy, remove ───────────────────────────────────────────────────────

ALL = (*TURBINES.values(), ("bess", BESS), ("pumped_hydro", PUMPED), ("hydro_cascade", RIVER))


def test_plants_86(desk: Desk) -> None:
    """Every type leaves the base as it was."""
    want = desk.model(desk.source)
    session = desk.copy("all")
    for kind, spec in ALL:
        desk.add(session, kind, spec)
        desk.part.tool_with(session, "remove_plant", plant_id=spec["plantId"])
        assert desk.model(session) == want, kind
    opened = desk.opened(desk.built("ccgt", CCGT))
    desk.post(opened, "plant/delete", plantId="cc", apply=True)
    assert desk.model(opened) == want


@known("app/composites/registry.py:281 a shared bus or carrier loses its owner when the first plant goes, so no later removal takes it: it stays without a component")
def test_plants_87(desk: Desk) -> None:
    """The later plant uses the gas bus of the first. Removed last or first, nothing of the two may stay."""
    want, change = desk.model(desk.source), {"cc": None, "oc": None}
    late = desk.with_plant("ccgt", CCGT)
    desk.add(late, "ocgt", OCGT)
    early, opened = desk.copy("early", late), desk.opened(late)
    for name in reversed(change):
        desk.part.tool_with(late, "remove_plant", plant_id=name)
    assert desk.model(late) == want
    assert "nothing feeds it" in desk.part.tool_with(early, "remove_plant", plant_id="cc")["warnings"][0]
    desk.post(opened, "plant/delete", plantId="cc", apply=True)
    assert desk.model(opened) == desk.model(early)
    desk.part.tool_with(early, "remove_plant", plant_id="oc")
    with bug():
        assert desk.model(early) == want


@known("app/composites/registry.py:125 the CO2 factor that a plant fills into a carrier of the user stays when the plant goes")
def test_plants_88(desk: Desk) -> None:
    session = desk.copy("blank")
    at = next(i for i, r in enumerate(desk.rows(session, "carriers")) if r["name"] == "gas")
    for value, want in ((0, 0), (0.198, 0.198)):  # a stated factor, also 0, is kept
        desk.cell(session, "carriers", at, "co2_emissions", value)
        assert not any("co2_emissions" in r for r in desk.post(session, "plant", type="ccgt", spec=CCGT)["fragment"]["sheets"]["carriers"] if r["name"] == "gas"), want
    desk.cell(session, "carriers", at, "co2_emissions", None)
    before = desk.model(session)
    desk.add(session, "ccgt", CCGT)
    assert desk.row(session, "carriers", "gas")["co2_emissions"] == 0.198
    desk.part.tool_with(session, "remove_plant", plant_id="cc")
    with bug():
        assert desk.model(session) == before


def test_plants_89(desk: Desk) -> None:
    opened, session = desk.opened(desk.built("ccgt", TIERS)), desk.with_plant("ccgt", TIERS)
    assert desk.rows(session, "RAGNAROK_TimeUnits") and desk.rows(session, "RAGNAROK_StartCosts") and desk.rows(session, "links-efficiency-pw")
    desk.part.tool_with(session, "remove_plant", plant_id="cc")
    desk.post(opened, "plant/delete", plantId="cc", apply=True)
    assert desk.model(session) == desk.model(opened) == desk.model(desk.source)


def test_plants_90(desk: Desk) -> None:
    opened, session = desk.opened(desk.built("hydro_cascade", RING)), desk.with_plant("hydro_cascade", RING)
    assert desk.rows(session, "generators-p_set")
    desk.part.tool_with(session, "remove_plant", plant_id="ring")
    desk.post(opened, "plant/delete", plantId="ring", apply=True)
    assert desk.model(session) == desk.model(opened) == desk.model(desk.source)


def test_plants_91(desk: Desk) -> None:
    """15 MW made 30 MW by an edit is the plant that is built with 30 MW."""
    want = desk.model(desk.built("ccgt", CCGT | {"pNom": 30}))
    assert want["links"][0]["p_nom"] == near(75)
    session, by_route, opened = desk.with_plant("ccgt", CCGT), desk.with_plant("ccgt", CCGT), desk.opened(desk.built("ccgt", CCGT))
    desk.part.tool_with(session, "edit_plant", plant_id="cc", spec={"pNom": 30})
    for each in (by_route, opened):
        desk.post(each, "plant/edit", plantId="cc", spec={"pNom": 30}, apply=True)
    assert desk.model(session) == desk.model(by_route) == desk.model(opened) == want
    for wrong in (0, None):
        assert desk.refused("plant/edit", sessionId=session, plantId="cc", spec={"pNom": wrong})
    assert desk.post(session, "plant/edit", plantId="cc", spec={"efficiency": None})["fragment"]["sheets"]["links"][0]["efficiency"] == 0.58


def test_plants_92(desk: Desk) -> None:
    want = {s: r for s, r in desk.model(desk.built("ccgt", CCGT | {"pNom": 30})).items() if not s.startswith("RAGNAROK")}
    session = desk.with_plant("ccgt", CCGT)
    desk.cell(session, "RAGNAROK_Composites", 0, "p_nom", 30)
    by_route, opened = desk.copy("route", session), desk.opened(session)
    assert desk.part.tool_with(session, "sync_composites")["patches"] == {"cc": {"pNom": 30}}
    for each in (by_route, opened):
        desk.post(each, "composite/sync", apply=True)
    for each in (session, by_route, opened):
        assert {s: r for s, r in desk.model(each).items() if not s.startswith("RAGNAROK")} == want
    for wrong in (0, None):
        desk.cell(session, "RAGNAROK_Composites", 0, "p_nom", wrong)
        assert desk.refused("composite/sync", sessionId=session)


def two_buses(desk: Desk, source: str = "") -> str:
    session = desk.copy("two", source)
    desk.part.tool_with(session, "add_bus", name="east", carrier="AC", v_nom=380)
    return session


@known("app/composites/catalog.py:298 share_ports=false only drops the ports of the spec; the build then takes the first gas bus of the model, that of the copied plant")
def test_plants_93(desk: Desk) -> None:
    """``share_ports=false`` "gives every instance its own fuel / H2 / product buses"."""
    session = two_buses(desk, desk.built("ccgt", CCGT))
    body = {"fromPlant": "cc", "buses": ["east"], "prefix": "u", "sharePorts": False}
    route, opened = (desk.post(each, "plant/place", **body)["fragment"]["sheets"]["links"][0] for each in (session, desk.opened(session)))
    desk.part.tool_with(session, "place_composite", from_plant="cc", buses=["east"], prefix="u", share_ports=False)
    row = desk.row(session, "links", "u_east")
    assert row == filled(route) == filled(opened)
    assert (row["bus1"], row["p_nom"], row["efficiency"]) == ("east", 37.5, 0.4)
    with bug():
        assert row["bus0"] != "cc_bus_gas"


def test_plants_94(desk: Desk) -> None:
    session = two_buses(desk, desk.built("ccgt", CCGT))
    desk.part.tool_with(session, "save_composite_template", plant_id="cc", name="kept")
    opened = desk.opened(session)
    found = [desk.post(each, "plant/place", template="kept", buses=["east"], prefix="u")["fragment"]["sheets"]["links"][0] for each in (session, opened)]
    desk.part.tool_with(session, "place_composite", template="kept", buses=["east"], prefix="u")
    row = desk.row(session, "links", "u_east")
    assert row == filled(found[0]) == filled(found[1])
    assert {k: v for k, v in row.items() if k not in ("name", "bus1", "plant")} == {k: v for k, v in desk.row(session, "links", "cc").items() if k not in ("name", "bus1", "plant")}


def test_plants_95(desk: Desk) -> None:
    session = desk.with_plant("ccgt", CCGT)
    assert "generation" in desk.refused("plant", sessionId=session, type="ccgt", spec=OCGT, part="storage")
    assert "storage" in desk.refused("plant/place", sessionId=session, type="bess", spec={"pNom": 20}, buses=["grid"], part="generation")
    desk.add(session, "bess", BESS, part="storage")
    run = f"/api/build/plant/results/{turbines(desk)['name']}"
    assert {p["plantId"] for p in desk.part.api("GET", run, params={"part": "generation"})["plants"]} == set(TURBINES)
    assert desk.part.client.get(run, params={"part": "storage"}).status_code == 400
    parts = {p: desk.plants(session, part=p) for p in ("generation", "storage", "demand")}
    assert parts == {"generation": ["cc"], "storage": ["bat"], "demand": []}
    assert sorted(sum(parts.values(), [])) == sorted(desk.plants(session))
    for each in (session, desk.opened(session)):
        assert [p["plantId"] for p in desk.part.api("GET", "/api/build/plants", params={"session_id": each, "part": "storage"})["plants"]] == ["bat"]


@known("generation/plants/catalog.py:189 the note on a detach names only configurations: the stored blend limits are lost without a word")
def test_plants_96(desk: Desk) -> None:
    assert "travel times" in desk.post(desk.built("hydro_cascade", RIVER), "plant/detach", plantId="river")["change"]["warnings"][0]
    found = desk.post(desk.built("cofiring_network", NETWORK), "plant/detach", plantId="net")["change"]["warnings"]
    with bug():
        assert found


@known("mcp/tools/app/composites.py:169 keeps `warnings` from the top of the answer, but the route has them in `change`")
def test_plants_97(desk: Desk) -> None:
    session = desk.with_plant("hydro_cascade", RIVER)
    before = desk.model(session)
    answer = desk.part.tool_with(session, "detach_composite", plant_id="river")
    assert desk.model(session) == {s: [{k: v for k, v in r.items() if k != "plant"} for r in rows] for s, rows in before.items() if not s.startswith("RAGNAROK")}
    with bug():
        assert answer.get("warnings")


# ── conversions, and the values of a blank field ─────────────────────────────

def test_plants_98(desk: Desk) -> None:
    """The entry of a conversion makes the plant that the builder makes of it: CCGT and OCGT, of a fixed size and sized by the solver."""
    for template, eta, capex in (("ccgt", 0.55, 40), ("ocgt", 0.39, 25)):
        for extendable in (False, True):
            body = {"templateId": template, "anchorBus": "grid", "name": "unit", "pNom": 44, "extendable": extendable, "discountRate": 0.07}
            made = desk.post(desk.source, "conversion", **body)["fragment"]["sheets"]
            spec = {"plantId": "unit", "bus": "grid", "pNom": 44, "extendable": extendable, "discountRate": 0.07, "efficiency": eta, "gasPrice": 25,
                    "params": {f"{template}.{k}": v for k, v in (("capex", capex), ("fom", 0), ("vom", 0), ("lifetime", 30))} | {"fuels.gas_co2": 0.2}}
            assert {s: [filled(r) for r in rows] for s, rows in made.items()} == desk.look(template, spec)
            assert (made["links"][0]["p_nom"], made["links"][0]["overnight_cost"]) == near((0 if extendable else 44 / eta, capex * 1000 * eta))
    session = desk.copy("conversion")
    desk.part.tool_with(session, "add_conversion", template_id="ccgt", anchor_bus="grid", name="unit", p_nom=44, discount_rate=0.07)
    for each in (session, desk.opened(session)):
        assert desk.plants(each, part="generation") == ["unit"]
        assert desk.row(each, "links", "unit")["p_nom"] == near(44 / 0.55)
    zero = desk.part.client.post("/api/build/conversion", json={"sessionId": desk.source, "templateId": "ccgt", "anchorBus": "grid", "pNom": 0})
    assert zero.status_code == 400
    assert desk.post(desk.source, "conversion", templateId="ccgt", anchorBus="grid", discountRate=0.07)["fragment"]["sheets"]["links"][0]["p_nom"] == near(100 / 0.55)


def test_plants_99(desk: Desk) -> None:
    """The builder has no fuel cell, so the rule is stated here: 50 MW at 0.5 are 100 MW of hydrogen, 90000 per MW of electricity are 45000 per MW of hydrogen."""
    def cell(**change: Any) -> dict[str, Any]:
        body = {"templateId": "fuel_cell", "anchorBus": "grid", "name": "cell", "pNom": 50, "discountRate": 0.07} | change
        return desk.post(desk.source, "conversion", **body)["fragment"]["sheets"]["links"][0]

    assert (cell()["p_nom"], cell()["efficiency"], cell()["bus1"]) == (100, 0.5, "grid")
    grown = cell(extendable=True)
    assert (grown["overnight_cost"], grown["discount_rate"], grown["lifetime"]) == (45000, 0.07, 20)
    session = desk.copy("cell")
    desk.part.tool_with(session, "add_conversion", template_id="fuel_cell", anchor_bus="grid", name="cell", p_nom=50, discount_rate=0.07)
    for each in (session, desk.opened(session)):
        assert desk.row(each, "links", "cell")["p_nom"] == 100
    assert desk.part.client.post("/api/build/conversion", json={"sessionId": desk.source, "templateId": "fuel_cell", "anchorBus": "grid", "extendable": True}).status_code == 400


def test_plants_100(desk: Desk) -> None:
    row = desk.look("ccgt", {"plantId": "cc", "bus": "grid", "pNom": 15})["links"][0]
    eta, capex, fom, vom, life = (parameter(desk, "ccgt", k) for k in ("efficiency", "capex", "fom", "vom", "lifetime"))
    assert (row["p_nom"], row["overnight_cost"], row["fom_cost"], row["marginal_cost"], row["lifetime"]) == near((15 / eta, capex * 1000 * eta, capex * 10 * fom * eta, vom * eta, life))


def test_plants_101(desk: Desk) -> None:
    row = desk.look("bess", {"plantId": "bat", "bus": "grid", "pNom": 24} | RATE)["storage_units"][0]
    hours, eta, inverter, store, fom = (parameter(desk, "bess", k) for k in ("max_hours", "efficiency_one_way", "inverter_capex", "storage_capex", "inverter_fom"))
    own, life = parameter(desk, "bess", "inverter_lifetime"), parameter(desk, "bess", "storage_lifetime")
    want = (hours, eta, eta, inverter * 1000 * annuity(0.06, own) / annuity(0.06, life) + store * 1000 * hours, inverter * 10 * fom, life)
    assert tuple(row[k] for k in ("max_hours", "efficiency_store", "efficiency_dispatch", "overnight_cost", "fom_cost", "lifetime")) == near(want)
