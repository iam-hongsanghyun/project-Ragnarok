"""PASA optimised: maintenance goes where the system has room, the days obey it, and what is short is said and not forced.

Four days from 30 January: use of 150, 80, 80 and 150 MW. ``a`` and ``b`` have 100 MW each; ``a`` needs one outage of 48 h.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.structure.stages.market_dispatch import run as dispatch
from backend.market.structure.stages.market_optimise import notes, pasa
from backend.tests._market_dispatch_case import assets, by

START = "2030-01-30"
USE = [150, 80, 80, 150]
STEP = {"step": 1, "stage": "LT", "start": f"{START} 00:00", "end": "2030-02-02 12:00", "run": "t", "seed": 1}


def _case(use: list[float] | None = None, need: dict[str, Any] | None = None, **more: Any) -> Tables:
    times = [t.strftime("%Y-%m-%d %H:%M") for t in pd.date_range(START, periods=8, freq="12h")]
    mw = [x for x in use or USE for _ in range(2)]
    tables: Tables = {
        "snapshots": [{"snapshot": t, "objective": 12, "stores": 12, "generators": 12} for t in times], "buses": [{"name": "A", "carrier": "AC"}],
        "generators": [
            {"name": "a", "bus": "A", "carrier": "coal", "owner": "GenA", "p_nom": 100, "marginal_cost": 10, "maintainable": True, "maintenance_duration": 48,
             "maintenance_events": 1, "maintenance_pu": 1.0} | (need or {}),
            {"name": "b", "bus": "A", "carrier": "gas", "owner": "GenB", "p_nom": 100, "marginal_cost": 50},
        ],
        "loads": [{"name": "use", "bus": "A"}], "loads-p_set": [{"snapshot": t, "use": x} for t, x in zip(times, mw, strict=True)],
        "RAGNAROK_SimMarket": [{"name": k, "value": v} for k, v in {"price_rule": "uniform", "offer_rule": "cost", "price_setting": "units", "shortage_value": 3000}.items()], "decisions": [],
    } | more
    tables["state_assets"] = assets(tables)
    return tables


def _day(number: int) -> Row:
    day = pd.Timestamp(START) + pd.Timedelta(days=number)
    return {"step": 5 + number, "stage": "ST", "start": f"{day:%Y-%m-%d} 00:00", "end": f"{day:%Y-%m-%d} 12:00", "run": "t", "seed": 1}


def test_maintenance_goes_to_the_quiet_days_and_every_day_obeys_it() -> None:
    tables = _case()
    found = pasa(tables, STEP)
    assert [(r["actor"], r["kind"], r["subject"], r["time"], r["quantity"]) for r in found["decisions"]] == [
        ("GenA", "outage", "a", "2030-01-31/2030-01-31", 100), ("GenA", "outage", "a", "2030-02-01/2030-02-01", 100)]  # cut where the month ends
    assert [r["value"] for r in found["pasa"]] == [0, 0] and [r["time"] for r in found["pasa"]] == ["2030-01", "2030-02"]
    given = [by(dispatch(tables | {"decisions": found["decisions"]}, _day(d))["dispatch"], "mw") for d in range(4)]
    assert [g["a"] for g in given] == [[100, 100], [0, 0], [0, 0], [100, 100]]
    assert [g["b"] for g in given] == [[50, 50], [80, 80], [80, 80], [50, 50]]


def test_what_somebody_dated_stays_and_is_not_placed_again() -> None:
    own = [{"step": 1, "actor": "GenA", "kind": "outage", "subject": "a", "time": "2030-02", "quantity": 100, "unit": "MW"}]
    found = pasa(_case(decisions=own), STEP)
    assert found["decisions"] == []
    assert {r["time"]: r["value"] for r in found["pasa"]} == {"2030-01": 0, "2030-02": pytest.approx(50)}  # 150 MW of use, b alone: said, nothing forced
    assert any("builds nothing" in n for n in notes.read(found["state_memory"], "PASA"))
    stated = [{"component": "generators", "name": "a", "start": "2030-01-30", "end": "2030-01-31", "share_out": 1.0}]
    found = pasa(_case(RAGNAROK_MaintenanceSchedule=stated), STEP)
    assert found["decisions"] == [] and found["pasa"][0]["value"] == pytest.approx(50)


def test_the_need_is_placed_once_a_year_also_when_the_step_is_shorter() -> None:
    first = STEP | {"end": "2030-01-31 12:00"}
    tables = _case(use=[150, 80, 80, 150], need={"maintenance_duration": 24})
    found = pasa(tables, first)
    assert [r["time"] for r in found["decisions"]] == ["2030-01-31/2030-01-31"]
    second = STEP | {"step": 2, "start": "2030-02-01 00:00"}
    assert pasa(tables | {"decisions": found["decisions"]}, second)["decisions"] == []


def test_the_fleet_is_that_of_the_year_whoever_built_it() -> None:
    """A company has built 100 MW more: ``a`` can go out on any day, and the new plant itself has no need that anyone stated."""
    tables = _case(use=[150, 150, 150, 150], RAGNAROK_SimProjects=[{"project": "new", "actor": "entrant", "carrier": "wind", "bus": "A", "variable_cost": 0, "availability": 1.0}])
    assert max(r["value"] for r in pasa(tables, STEP)["pasa"]) == pytest.approx(50)
    tables["state_assets"].append({"asset": "new", "component": "generators", "actor": "E", "status": "running", "mw": 100, "project": "new"})
    found = pasa(tables, STEP)
    assert sum(r["quantity"] for r in found["decisions"]) == 100 * len(found["decisions"]) and all(r["value"] == 0 for r in found["pasa"])
    assert any(n.startswith("new: built from a project") for n in notes.read(found["state_memory"]))
    tables["state_assets"][0]["status"] = "retired"
    assert pasa(tables, STEP)["decisions"] == []


def test_an_outage_without_a_place_and_a_need_of_nothing_are_named() -> None:
    with pytest.raises(ExchangeError, match=r"PASA, maintenance of 2030: .*longer than the 4 days.*a \(5 days\)"):
        pasa(_case(need={"maintenance_duration": 120}), STEP)
    out = pasa(_case(need={"maintenance_duration": 0}), STEP)  # nothing to place: said, and the run goes on
    assert not [r for r in out["decisions"] if r["subject"] == "a"] and "a (generators): maintainable is on, but there is nothing to place" in str(out["state_memory"])
    with pytest.raises(ExchangeError, match="Unknown chain setting 'nothing'"):
        pasa(_case(), STEP, {"nothing": 1})


def test_the_days_of_an_outage_must_be_days() -> None:
    bad = [{"step": 1, "actor": "GenA", "kind": "outage", "subject": "a", "time": "2030-02-02/2030-02-01", "quantity": 100, "unit": "MW"}]
    with pytest.raises(ExchangeError, match="ends before it begins"):
        dispatch(_case(decisions=bad), _day(0))
