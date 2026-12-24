"""Outages and maintenance: the value one function writes, in every function that reads it, once.

Every case is the base model of :mod:`backend.tests._base_model` plus one change on a copy, or goes on from the state of the case before. Its expected value
is the answer of the base plus a difference stated by hand. The hand-overs:

- the settings of the units (``POST /api/outages``, ``set_outages``, ``set_maintenance``) -> the unit table and the samples of the chain, the average loss in
  MT, and the outage studies;
- the dates (``RAGNAROK_MaintenanceSchedule``: the user, ``place_maintenance``, PASA of the chain) -> the build of a run, the studies and the placement;
- the sample (``RAGNAROK_OutageSamples`` + the option ``outageSample``) -> the dispatch, the day-ahead stages, and the studies, which draw it anew.

The studies give hours and MWh of a year: a run of 8 h stands for 8 / 8760 of it, so 2 h short are 2190 h and 1 MWh short is 1095 MWh.
"""
from __future__ import annotations

import json
import logging
import queue
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from backend.tests import _base_model as base
from backend.tests import _function_check as check

SHED = 2000.0  # currency per MWh not served
YEAR = 1 / base.YEARS  # 1095 runs of 8 h in a year
SHORT = 1e4  # MW of the shedding unit in the hand rule: more than any load
T0, T2, T4, T6 = (f"2030-06-01T{hour:02d}:00:00" for hour in (0, 2, 4, 6))
ROLLING = {"rollingConfig": {"enabled": True, "horizonHours": 4, "overlapHours": 0}}
CLOSE = {"rtol": 1e-6, "atol": 1e-4}


class Outages:
    """The app in this process: one upload, copies of it, and runs solved by the queue's own worker function."""

    def __init__(self, folder: Path) -> None:
        self.part = check.Part("ix-outages", folder)
        base.load_once(self.part)
        self.solves = 0

    def copy(self, label: str, source: str = "base") -> str:
        return base.copy(self.part, source, label)

    def set(self, session: str, part: str = "generation", **row: Any) -> Any:
        """One row of ``POST /api/outages``."""
        return self.part.api("POST", "/api/outages", {"sessionId": session, "part": part, "rows": [row]})

    def coal(self, session: str, **values: Any) -> Any:
        return self.set(session, component="generators", name="coal", **values)

    def dates(self, session: str, *rows: dict[str, Any]) -> Any:
        return self.part.tool_with(session, "set_maintenance_schedule", schedule=list(rows))

    def sheets(self, session: str, **sheets: list[dict[str, Any]]) -> None:
        self.part.api("POST", "/api/session/merge-fragment", {"sessionId": session, "fragment": {"sheets": sheets}, "apply": True})

    def fails(self, session: str, **settings: Any) -> dict[str, tuple[float, int]]:
        """``{unit: (rate, units)}`` that the chain would draw outages for. No problem is solved."""
        said = self.part.api("POST", "/api/chain/preview", {"sessionId": session, "options": {"chainSettings": {"outages": "samples", "defaultRepairHours": 3, **settings}}})
        assert not said["problem"], said["problem"]
        return {u["name"]: (u["rate"], u["units"]) for u in (said.get("outages") or {}).get("units", [])}

    def run(self, session: str, scenario: dict[str, Any] | None = None, **options: Any) -> Run:
        """A run put in the queue by its route and solved here, with load shedding."""
        from backend.run.queue import files, worker

        options = {"enableLoadShedding": True, "loadSheddingCost": SHED, **options}
        job = self.part.api("POST", "/api/queue", {"sessionId": session, "options": options, "scenario": scenario or {}}, params={"staged": True})
        payload = files._queue_payload_path(job["id"])
        worker._solve_worker(str(payload), queue.Queue())
        self.solves += 1
        outcome = json.loads((payload.parent / "outcome.json").read_text(encoding="utf-8"))
        if outcome["error"]:
            raise RuntimeError(outcome["error"])
        return Run(self.part, outcome["runName"])


class Run:
    """What a stored run says."""

    def __init__(self, part: check.Part, name: str) -> None:
        self.part, self.name = part, name
        self.result = part.api("GET", f"/api/runs/{name}/analytics")["result"]
        self.stored = part.api("GET", f"/api/runs/{name}")

    @property
    def mw(self) -> dict[str, list[float]]:
        rows = self.stored["result"]["outputs"]["series"]["generators-p"]
        return {("shed" if "shedding" in unit else unit): [float(r[unit]) for r in rows] for unit in rows[0] if unit in base.SIZE or "shedding" in unit}

    @property
    def cost(self) -> float:
        """Fuel and load shedding, currency."""
        return sum(float(c["value"]) for c in self.result["costBreakdown"])

    @property
    def short(self) -> dict[str, tuple[float, float]]:
        """``{study: (h per year, MWh per year)}``, the mean over the members."""
        mc, conv, elcc = (self.result[k] for k in ("outageMc", "convergenceSampling", "elcc"))
        return {"mc": (mc["loleDistribution"]["mean"], mc["eueDistribution"]["mean"]), "convergence": (float("nan"), conv["estimate"]), "elcc": (elcc["baselineLoleHrs"], float("nan"))}


def by_hand(coal: tuple[float, ...], load: tuple[float, ...] = base.LOAD) -> tuple[dict[str, list[float]], float]:
    """``({unit: MW}, cost)`` with ``coal`` MW of the coal unit at each snapshot; what is missing is shed."""
    out: dict[str, list[float]] = {}
    cost = 0.0
    for size, need in zip(coal, load, strict=True):
        mw, paid = base.dispatch(base.units(coal=(size, base.COST["coal"]), shed=(SHORT, SHED)), (need,))
        cost += paid
        for unit, values in mw.items():
            out.setdefault(unit, []).extend(values)
    return out, cost


def studies(members: int, rate: float = 0.0, place: bool = True) -> dict[str, Any]:
    """The three studies that draw forced outages, on the same members; the convergence study may place maintenance (2 h of coal)."""
    same = {"enabled": True, "seed": 7, "forcedOutageRate": rate, "mttrHours": 3}
    return {
        "outageMcConfig": {**same, "nMembers": members},
        "elccConfig": {**same, "nMembers": members, "carriers": ["coal"]},
        "convergenceConfig": {
            **same, "batchSize": 2, "maxMembers": members, "tolerance": 1e-9, "maintenanceEnabled": place, "maintenanceWeeks": 2 / 168, "maintenanceCarriers": ["coal"],
        },
    }


def check_run(run: Run, coal: tuple[float, ...], load: tuple[float, ...] = base.LOAD) -> None:
    mw, cost = by_hand(coal, load)
    for unit, values in run.mw.items():
        np.testing.assert_allclose(values, mw[unit], err_msg=unit, **CLOSE)
    np.testing.assert_allclose(run.cost, cost, **CLOSE)


def check_short(run: Run, hours: float, mwh: float, year: float = YEAR) -> None:
    """Every study: ``hours`` and ``mwh`` short in the run, as a year."""
    want = {"mc": (hours, mwh), "convergence": (float("nan"), mwh), "elcc": (hours, float("nan"))}
    for study, found in run.short.items():
        for value, hand in zip(found, want[study], strict=True):
            if not np.isnan(hand):  # NaN: the study does not give this measure
                np.testing.assert_allclose(value, hand * year, err_msg=study, **CLOSE)


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Outages]:
    from backend.app.main import app as server
    from backend.app.session import session_store
    from backend.results.history import run_store
    from backend.run.queue import files, worker
    from backend.run.queue.progress import solve_progress

    class NoGuard:
        """The check guards a whole process; a test process goes on after this file."""

        def install(self, folder: Path) -> None:
            pass

    folder = tmp_path_factory.mktemp("outages")
    level = logging.root.manager.disable
    with pytest.MonkeyPatch.context() as patch:
        for name, value in {"RAGNAROK_DATA_DIR": folder / "data", "RAGNAROK_JOURNAL_DIR": folder / "journal", "RAGNAROK_REGISTRY_DIR": folder / "registry"}.items():
            patch.setenv(name, str(value))
        patch.setattr(session_store, "SESSION_DIR", folder / "data" / "session")
        patch.setattr(run_store, "RUNS_DIR", folder / "data" / "runs")
        patch.setattr(files, "_QUEUE_DIR", folder / "data" / "queue")
        patch.setattr(worker, "log_to_terminal", lambda: None)
        patch.setattr(check, "Guard", NoGuard)
        patch.setattr(check, "keep_apart", lambda _folder: None)
        patch.setattr(server, "add_middleware", lambda *_a, **_k: None)  # refused once another file has started the app
        logging.disable(logging.INFO)
        made = Outages(folder)
        yield made
        solve_progress.activate(None)
        logging.disable(level)
        print(f"\n1 upload, {made.part.counts['copies of a stored model']} copies, {made.solves} runs")


# ── settings of the units -> who can fail ────────────────────────────────────

def test_blank_takes_the_default_rate_and_zero_never_fails(app: Outages) -> None:
    """Blank -> the default of the chain; a stated 0 -> never; a stated rate -> that rate, not that rate and the default."""
    s = app.copy("rate")
    assert app.fails(s, defaultOutageRate=0.2) == {name: (0.2, 1) for name in base.SIZE}
    assert app.fails(s, defaultOutageRate=0) == {}
    others = {"gas": (0.2, 1), "oil": (0.2, 1)}
    app.coal(s, forced_outage_rate=0)
    assert app.fails(s, defaultOutageRate=0.2) == others
    for _twice in range(2):
        app.coal(s, forced_outage_rate=0.3)
        assert app.fails(s, defaultOutageRate=0.2) == {"coal": (0.3, 1), **others}
    with pytest.raises(RuntimeError, match="400"):  # exactly 1: never there is not an outage rate
        app.coal(s, forced_outage_rate=1)
    assert app.fails(s, defaultOutageRate=0) == {"coal": (0.3, 1)}
    app.coal(s, forced_outage_rate=0.3, outage_unit_mw=25)
    assert app.fails(s, defaultOutageRate=0) == {"coal": (0.3, 4)}  # 100 MW / 25 MW
    app.coal(s, forced_outage_rate=None, outage_unit_mw=None)
    assert app.fails(s, defaultOutageRate=0.2) == {name: (0.2, 1) for name in base.SIZE}


def test_a_generation_setting_does_not_act_on_storage(app: Outages) -> None:
    """The default rate and the part ``generation`` stay with generation; the link of a store fails only by a rate of its own."""
    s = app.copy("storage")
    app.sheets(
        s, carriers=[{"name": "battery"}], buses=[{"name": "tank", "carrier": "battery"}],
        storage_units=[{"name": "bat", "bus": "grid", "carrier": "battery", "p_nom": 25, "max_hours": 4}],
        stores=[{"name": "cells", "bus": "tank", "carrier": "battery", "e_nom": 80}],
        links=[{"name": "empty", "bus0": "tank", "bus1": "grid", "carrier": "battery", "p_nom": 35, "efficiency": 0.8}],
    )
    generation = {name: (0.2, 1) for name in base.SIZE}
    assert app.fails(s, defaultOutageRate=0.2) == generation
    for component, name in (("storage_units", "bat"), ("links", "empty")):
        with pytest.raises(RuntimeError, match="400"):
            app.set(s, component=component, name=name, forced_outage_rate=0.3)
    assert app.fails(s, defaultOutageRate=0.2) == generation
    app.set(s, "storage", component="links", name="empty", forced_outage_rate=0.15)
    assert app.fails(s, defaultOutageRate=0.2) == generation | {"empty": (0.15, 1)}


def test_settings_are_the_same_by_route_tool_and_project_file(app: Outages) -> None:
    """Written by route and tools, read by both, saved, opened again: one answer, and the reopened project draws the same units."""
    s, opened = app.copy("file"), "ix-outages-opened"
    values = {"forced_outage_rate": 0.3, "mean_time_to_repair": 3, "outage_unit_mw": 25, "partial_outage_rate": 0.2, "partial_outage_capacity_pu": 0.4}
    app.part.tool_with(s, "set_outages", part="generation", rows=[{"component": "generators", "name": "coal", **values}])
    app.dates(s, {"component": "generators", "name": "coal", "start": T4, "end": T6, "share_out": 0.4})
    app.part.tool_with(s, "set_chain_settings", values={"outages": "samples", "outageSeed": 7})
    file = app.part.api("GET", "/api/project-file", params={"session_id": s})
    app.part.api("POST", "/api/project-file", files={"file": ("project.db", file)}, params={"session_id": opened})
    told = app.part.tool(s, "get_outages")
    assert told == app.part.api("GET", "/api/outages", params={"session_id": s}) == app.part.api("GET", "/api/outages", params={"session_id": opened})
    [coal] = [a for p in told["parts"] for a in p["assets"] if a["name"] == "coal"]
    assert {k: coal["values"][k] for k in values} == values
    assert [row["share_out"] for row in coal["schedule"]] == [0.4]
    assert app.fails(opened, defaultOutageRate=0) == app.fails(s, defaultOutageRate=0) == {"coal": (0.3, 4)}


# ── dates -> dispatch, studies, placement ────────────────────────────────────

def test_rate_zero_gives_the_base_answers(app: Outages) -> None:
    """Rate 0 on every unit beside a study rate of 0.4: nothing fails, 0 h short, and the dispatch is that of the base."""
    s = app.copy("zero")
    for name in base.SIZE:
        app.set(s, component="generators", name=name, forced_outage_rate=0)
    run = app.run(s, **studies(3, rate=0.4, place=False))
    assert run.cost == pytest.approx(base.TOTAL, rel=1e-9)
    check_run(run, (100, 100, 100, 100))
    check_short(run, 0, 0)


def test_coal_out_for_one_snapshot(app: Outages) -> None:
    """Coal out from 04:00: 100 MW of 200 MW are left for 170 MW, 70 MW * 2 h short. The convergence study, told to place 2 h of maintenance, places none."""
    s = app.copy("dates")
    for _twice in range(2):
        app.dates(s, {"component": "generators", "name": "coal", "start": T4, "end": T6, "share_out": 1.0})
    run = app.run(s, **studies(3))
    check_run(run, (100, 100, 0, 100))
    assert sum(run.mw["coal"]) * base.WEIGHT == pytest.approx(base.ENERGY["coal"] - 100 * 2)
    assert run.mw["shed"] == pytest.approx([0, 0, 70, 0], abs=1e-6)
    check_short(run, 2, 70 * 2)
    assert run.result["convergenceSampling"]["maintenance"]["schedule"] == []
    for key, study in (("outageMc", "outage-mc"), ("elcc", "elcc"), ("convergenceSampling", "convergence")):
        assert app.part.tool(s, "get_study_result", run_name=run.name, study=study, max_rows=100)["result"] == {key: run.result[key]}


def test_dates_in_a_window_of_the_run(app: Outages) -> None:
    """The same dates in a run that starts at 02:00: they stay at 04:00, and the year is 8760 / 6 runs."""
    s = app.copy("window")
    app.dates(s, {"component": "generators", "name": "coal", "start": T4, "end": T6, "share_out": 0.6})
    run = app.run(s, **studies(3), snapshotStart=1, snapshotEnd=4)
    check_run(run, (100, 40, 100), base.LOAD[1:])
    check_short(run, 2, 30 * 2, 8760 / 6)


def test_dates_of_one_period_stay_in_it(app: Outages) -> None:
    """Dates with the period 2040: 2030 is the base, 2040 is short 70 MW * 2 h. Two periods of 8 h: the year is 8760 / 16 runs."""
    s = app.copy("period")
    app.dates(s, {"component": "generators", "name": "coal", "start": T4, "end": T6, "share_out": 1.0, "period": 2040})
    periods = [{"period": 2030, "objectiveWeight": 1, "yearsWeight": 10}, {"period": 2040, "objectiveWeight": 0.5, "yearsWeight": 10}]
    pathway = {"enabled": True, "planningMode": "pathway", "snapshotMappingMode": "repeat_all_snapshots", "periods": periods}
    run = app.run(s, {"discountRate": 0.05}, **studies(3), pathwayConfig=pathway)
    np.testing.assert_allclose(run.mw["coal"], [90, 100, 100, 100, 90, 100, 0, 100], **CLOSE)
    np.testing.assert_allclose(run.mw["shed"], [0, 0, 0, 0, 0, 0, 70, 0], **CLOSE)
    check_short(run, 2, 70 * 2, 8760 / 16)


CORRELATED = {
    "enabled": True, "nMembers": 3, "loadStd": 0, "renewableStd": 0, "inflowStd": 0, "loadSensitivity": 0, "renewableSensitivity": 0, "inflowSensitivity": 0,
}  # no driver moves: the study counts the hours short of the run as it is


@pytest.fixture(scope="module")
def solver_placed(app: Outages) -> tuple[str, Run]:
    """4 h of maintenance whose hours the solver chooses: 00 and 02 cost least, 30 MW * 2 h short at 02."""
    s = app.copy("solver")
    app.part.tool_with(s, "set_maintenance", component="Generator", name="coal", maintenance_duration=4, maintenance_events=1)
    return s, app.run(s, **studies(3), correlatedSamplingConfig=CORRELATED)


def test_maintenance_the_solver_places(solver_placed: tuple[str, Run]) -> None:
    """The studies take the hours of the solve, and the convergence study places no second outage."""
    run = solver_placed[1]
    check_run(run, (0, 0, 100, 100))
    assert [(u["name"], u["hoursInMaintenance"]) for u in run.result["maintenance"]["units"]] == [("coal", 4.0)]
    check_short(run, 2, 30 * 2)
    assert run.result["convergenceSampling"]["maintenance"]["schedule"] == []


@pytest.mark.xfail(strict=True, reason="app bug: correlated_sampling reads p_max_pu without the maintenance the solver placed")
def test_maintenance_the_solver_places_in_the_correlated_study(solver_placed: tuple[str, Run]) -> None:
    found = solver_placed[1].result["correlatedSampling"]
    assert found["loleDistribution"]["mean"] == pytest.approx(2 * YEAR)
    assert found["eueDistribution"]["mean"] == pytest.approx(30 * 2 * YEAR)


def test_dates_take_the_place_of_the_solver(app: Outages, solver_placed: tuple[str, Run]) -> None:
    """The case before, then dates for the same hours: out once, by the dates; every study, the correlated one too, sees it."""
    s = app.copy("both", solver_placed[0])
    app.dates(s, {"component": "generators", "name": "coal", "start": T0, "end": T4, "share_out": 0.8})
    run = app.run(s, **studies(3), correlatedSamplingConfig=CORRELATED)
    check_run(run, (20, 20, 100, 100))  # 20 + 60 + 40 MW for 90 and 130 MW: 10 MW * 2 h short
    assert not (run.result["maintenance"] or {}).get("units")
    check_short(run, 2, 10 * 2)
    assert run.result["correlatedSampling"]["eueDistribution"]["mean"] == pytest.approx(10 * 2 * YEAR)


@pytest.fixture(scope="module")
def placed(app: Outages) -> str:
    """0.4 of the coal unit needs 2 h of maintenance; PASA places whole days, so the one day of the base."""
    s = app.copy("placed")
    app.part.tool_with(s, "set_maintenance", component="Generator", name="coal", maintenance_duration=2, maintenance_events=1, maintenance_pu=0.4)
    return s


def test_placed_maintenance_acts_once(app: Outages, placed: str) -> None:
    """Placed twice = once: coal 60 MW all day, never 36 = 100 * 0.6 * 0.6, though the unit is still maintainable. 10 MW * 2 h short at 04."""
    rows = [app.part.tool_with(placed, "place_maintenance")["rows"] for _twice in range(2)]
    assert rows[0] == rows[1]
    assert [(r["name"], r["share_out"]) for r in rows[0]] == [("coal", 0.4)]
    run = app.run(placed, **studies(3))
    check_run(run, (60, 60, 60, 60))
    check_short(run, 2, 10 * 2)


def test_the_placement_counts_the_reserve_once(app: Outages, placed: str) -> None:
    """The highest load to cover: 170 MW, with 40 MW out 210; the 15 MW of the reserve only when the setting says so."""
    app.part.api("PUT", "/api/session/run-settings", {"sessionId": placed, "values": {"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 15}}})
    for setting, reserve in (("on", 15), ("off", 0)):
        said = app.part.api("POST", "/api/chain/maintenance/place", {"sessionId": placed, "settings": {"pasaReserve": setting}, "apply": False})
        assert (said["peakBefore"], said["peakAfter"]) == pytest.approx((170 + reserve, 210 + reserve))


@pytest.mark.xfail(strict=True, reason="app bug: the placement writes share_out 0 for maintenance_pu 0, which every reader of the dates refuses")
def test_maintenance_of_share_zero_is_none(app: Outages) -> None:
    """Edge: maintenance that takes 0 of the unit out leaves the base answers."""
    s = app.copy("share-zero")
    app.part.tool_with(s, "set_maintenance", component="Generator", name="coal", maintenance_duration=2, maintenance_events=1, maintenance_pu=0)
    app.part.tool_with(s, "place_maintenance")
    check_run(app.run(s), (100, 100, 100, 100))


@pytest.mark.parametrize(
    "hours",
    [(T0, T2), pytest.param((T4, T6), marks=pytest.mark.xfail(strict=True, reason="app bug: maintenance_schedule.spans gives the only day of a run 1 h, so dates after 01:00 are not seen"))],
    ids=["from midnight", "from 04"],
)
def test_the_placement_sees_the_dates_of_other_units(app: Outages, hours: tuple[str, str]) -> None:
    """Coal is out by dates and one unit at most may be out in a day: the gas unit has no day left, whatever the hours of coal. No problem is solved."""
    s = app.copy("crew")
    dates = {"component": "generators", "name": "coal", "start": hours[0], "end": hours[1], "share_out": 0.4}
    app.part.tool_with(s, "set_maintenance_schedule", schedule=[dates], rules=[{"rule": "crew", "max_units": 1}])
    app.part.tool_with(s, "set_maintenance", component="Generator", name="gas", maintenance_duration=2, maintenance_events=1, maintenance_pu=0.5)
    with pytest.raises(RuntimeError, match="crew limit"):
        app.part.api("POST", "/api/chain/maintenance/place", {"sessionId": s, "settings": {}, "apply": False})


def test_a_rolling_run_refuses_a_need_without_dates(app: Outages, solver_placed: tuple[str, Run]) -> None:
    """Windows cannot share one outage: refused by name. ``relax_maintenance`` takes the need away, and the run is the base."""
    s = app.copy("relax", solver_placed[0])
    with pytest.raises(RuntimeError, match="coal"):
        app.run(s, **ROLLING)
    app.part.tool_with(s, "relax_maintenance")
    check_run(app.run(s, **ROLLING), (100, 100, 100, 100))


# ── forced outages: the chain and the studies draw the same ──────────────────

CHAIN = {"outageSamples": 4, "outageSeed": 7, "defaultOutageRate": 0, "defaultRepairHours": 3, "stepHours": 2, "ltStepHours": 2}


def left(rows: list[dict[str, Any]], sample: int) -> tuple[float, ...]:
    """MW of coal at each snapshot in a sample; the shares of units out together add up."""
    out = [sum(r["share_out"] for r in rows if r["sample"] == sample and r["start"] <= t < r["end"]) for t in (T0, T2, T4, T6)]
    return tuple(base.SIZE["coal"] * (1 - share) for share in out)


@pytest.mark.parametrize(
    ("values", "average"),
    [({"outage_unit_mw": 25}, 0.3), ({"partial_outage_rate": 0.2, "partial_outage_capacity_pu": 0.4, "partial_outage_repair_hours": 5}, 0.3 + 0.2 * (1 - 0.4))],
    ids=["four units", "partial"],
)
def test_the_chain_and_the_studies_draw_the_same_outages(app: Outages, values: dict[str, float], average: float) -> None:
    """Rate 0.3 with seed 7: member m of the studies is sample m of the chain, each ST run obeys its sample, and MT loses the average share once."""
    s = app.copy("draw")
    app.coal(s, forced_outage_rate=0.3, mean_time_to_repair=3, **values)
    run = app.run(s, chainRun=True, chainSettings={**CHAIN, "outages": "samples"}, **studies(4, place=False))
    rows = run.stored["model"]["RAGNAROK_OutageSamples"]
    told = run.stored["options"]["chainRun"]
    hand = [by_hand(left(rows, sample)) for sample in (1, 2, 3, 4)]
    np.testing.assert_allclose([x["cost"] for x in told["outages"]["samples"]], [cost for _, cost in hand], **CLOSE)
    assert len({cost for _, cost in hand}) > 1, "the samples differ"
    short = np.array([mw["shed"] for mw, _ in hand])
    assert short.any(), "some sample is short"
    np.testing.assert_allclose([x["shedMwh"] for x in told["outages"]["samples"]], short.sum(axis=1) * base.WEIGHT, **CLOSE)
    check_run(run, left(rows, told["outages"]["shown"]))
    # the run obeys one sample already; the studies draw theirs from the unit before it, so the rate acts once
    check_short(run, (short > 1e-6).sum() * base.WEIGHT / 4, short.sum() * base.WEIGHT / 4)
    check_run(Run(app.part, told["mtRun"]), (base.SIZE["coal"] * (1 - average),) * 4)


@pytest.fixture(scope="module")
def full_chain(app: Outages) -> tuple[str, Run]:
    """Rate 0.3 and 0.4 of the unit to maintain; PASA of the chain places it, ranks the samples and counts the hours short."""
    s = app.copy("chain")
    app.coal(s, forced_outage_rate=0.3, mean_time_to_repair=3, maintainable=True, maintenance_duration=2, maintenance_events=1, maintenance_pu=0.4)
    settings = {**CHAIN, "outages": "samples", "outageSamples": 2, "outagePick": "middle", "adequacyLoop": "on", "loleSamples": 4, "loleSeed": 7, "loleTarget": 1, "maxRounds": 0}
    return s, app.run(s, chainRun=True, chainSettings=settings, **studies(4))


def test_maintenance_and_rate_in_the_whole_chain(app: Outages, full_chain: tuple[str, Run]) -> None:
    """PASA places 0.4 for the day once: MT has 100 * 0.6 * 0.7 = 42 MW, ST 60 MW less its sample, and the study places no second."""
    session, run = full_chain
    assert [(r["name"], r["share_out"]) for r in run.stored["model"]["RAGNAROK_MaintenanceSchedule"]] == [("coal", 0.4)]
    told = run.stored["options"]["chainRun"]
    check_run(Run(app.part, told["mtRun"]), (42, 42, 42, 42))
    rows, shown = run.stored["model"]["RAGNAROK_OutageSamples"], told["outages"]["shown"]
    check_run(run, tuple(0.6 * mw for mw in left(rows, shown)))
    assert run.result["convergenceSampling"]["maintenance"]["schedule"] == []
    for sample in told["outages"]["samples"]:  # the ranking of PASA and the dispatch of ST are short by the same MWh
        assert sample["unservedMwh"] == pytest.approx(sample["shedMwh"] * YEAR)
    assert app.fails(session, defaultOutageRate=0) == {"coal": (0.3, 1)}
    [coal] = [a for p in app.part.tool(session, "get_outages")["parts"] for a in p["assets"] if a["name"] == "coal"]
    assert not coal["schedule"], "the chain does not change the project"


def test_the_loss_of_load_of_the_chain_is_that_of_the_studies(full_chain: tuple[str, Run]) -> None:
    """The same four members, rate and dates: one number from the loop of the chain, the outage study, the convergence study and ELCC."""
    run = full_chain[1]
    hours, mwh = run.short["mc"]
    assert hours > 0
    assert run.stored["options"]["chainRun"]["adequacy"]["lole"] == pytest.approx(hours)
    assert run.short["elcc"][0] == pytest.approx(hours)
    assert run.short["convergence"][1] == pytest.approx(mwh)


def test_the_average_loss_acts_once(app: Outages) -> None:
    """Outages ``average``: coal 0.7 * 100 MW in the run, exactly enough at 04 (70 + 60 + 40 = 170). A study rate beside the stated one does not add to it."""
    s = app.copy("average")
    app.coal(s, forced_outage_rate=0.3, mean_time_to_repair=3)
    for name in ("gas", "oil"):  # a blank rate would take the 0.15 of the study
        app.set(s, component="generators", name=name, forced_outage_rate=0)
    chain = app.run(s, chainRun=True, chainSettings={**CHAIN, "outages": "average"}, **studies(4, place=False))
    check_run(chain, (70, 70, 70, 70))
    plain = app.run(s, **studies(4, rate=0.15, place=False))
    check_run(plain, (100, 100, 100, 100))
    assert plain.short["mc"][1] > 0
    for study, found in plain.short.items():  # the studies draw from the whole unit in both
        np.testing.assert_allclose(chain.short[study], found, err_msg=study, **CLOSE)


def test_the_uplift_adds_to_the_rate_once(app: Outages) -> None:
    """Rate 0.1 and an uplift of 0.2 for its carrier = rate 0.3, member by member."""
    s = app.copy("uplift")
    app.coal(s, forced_outage_rate=0.1, mean_time_to_repair=3)
    only = studies(20)["outageMcConfig"]
    added = app.run(s, outageMcConfig={**only, "forRateUplift": {"coal": 0.2}}).result["outageMc"]
    app.coal(s, forced_outage_rate=0.3)
    stated = app.run(s, outageMcConfig=only).result["outageMc"]
    assert stated["eueDistribution"]["mean"] > 0
    for key in ("loleDistribution", "eueDistribution"):
        assert added[key] == pytest.approx(stated[key])


# ── a sample in the run ──────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def sampled(app: Outages) -> str:
    """Sample 3: 0.6 of coal out from 02 to 06. Dates: 0.4 out from 04 to 06. Sample 2 is there to be mistaken for it."""
    s = app.copy("sample")
    row = {"component": "generators", "name": "coal"}
    app.sheets(s, RAGNAROK_OutageSamples=[{**row, "sample": 3, "start": T2, "end": T6, "share_out": 0.6}, {**row, "sample": 2, "start": T0, "end": T6, "share_out": 1}])
    app.dates(s, {**row, "start": T4, "end": T6, "share_out": 0.4})
    return s


@pytest.mark.parametrize(
    "options", [{}, ROLLING, {**ROLLING, "dayAheadConfig": {"enabled": True, "outages": "surprise"}}], ids=["one solve", "rolling", "day-ahead surprise"],
)
def test_a_sample_and_the_dates_in_one_run(app: Outages, sampled: str, options: dict[str, Any]) -> None:
    """Each acts once: coal 100, 40, 100 * 0.4 * 0.6 = 24 and 100 MW, in the last stage of every kind of run. The studies see the dates, not the sample."""
    run = app.run(sampled, outageSample=3, **options, **studies(3))
    check_run(run, (100, 40, 24, 100))
    check_short(run, 2, 10 * 2)  # the dates alone: 60 + 60 + 40 MW for 170 MW


def test_without_the_option_no_sample_acts(app: Outages, sampled: str) -> None:
    check_run(app.run(sampled), (100, 100, 60, 100))
