"""Stages of both kinds after each other: what one gives is what the next one takes, whoever made it. The test does what the clock does between them."""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import pytest

from backend.app.exchange import Row, Tables, run_part
from backend.market.market.companies.project_finance import run as finance
from backend.market.structure.stages import market_dispatch
from backend.market.structure.stages.market_clock.apply import due, standing
from backend.market.structure.stages.market_optimise import lt, mt, pasa, settle, st
from backend.tests._market_dispatch_case import by, with_words
from backend.tests.market.structure.test_market_baseline import play, step, system

PATHS = "RAGNAROK_ChainPaths"
FIRST = "2032-01-01"
USE = 100 * 8760 / 8784  # MW: the use of a year in the hours of a leap year


def _days(sheets: Tables, state: Tables, days: int) -> Tables:
    """The tables of days in 2032, in steps of 6 h, with the fleet that the years before left."""
    times = [t.strftime("%Y-%m-%d %H:%M") for t in pd.date_range(FIRST, periods=4 * days, freq="6h")]
    return with_words({
        **sheets, "state_assets": state["state_assets"], "state_accounts": [{"actor": a, "account": "cash", "value": 1e9} for a in ("G", "E", "C", "T")],
        "snapshots": [{"snapshot": t, "objective": 6, "stores": 6, "generators": 6} for t in times],
        "RAGNAROK_SimShapes": [{"snapshot": t, "flat": 1} for t in times],
        "RAGNAROK_SimMarket": [*sheets["RAGNAROK_SimMarket"], {"name": "buyer", "value": "T"}],
    })


def _step(day: int, days: int = 1, stage: str = "ST") -> Row:
    first = pd.Timestamp(FIRST) + pd.Timedelta(days=day)
    return {"step": 10 + day, "stage": stage, "start": f"{first:%Y-%m-%d %H:%M}", "end": f"{first + pd.Timedelta(hours=24 * days - 6):%Y-%m-%d %H:%M}", "run": "t", "seed": 1}


def _simulate(tables: Tables, days: int) -> tuple[Tables, list[Tables]]:
    out = []
    for d in range(days):
        month = _step(d)["start"][:7]
        given = tables | {"decisions": due(standing(tables.get("decisions") or [], month), month)}
        out.append(run_part("market_dispatch", market_dispatch.run, given, _step(d)))
        tables = tables | {"state_operation": out[-1]["state_operation"]}
    return tables, out


def _company(tables: Tables, now: Row) -> Tables:
    """An LT that is simulated: a company builds 20 MW, whatever a planner would do."""
    build = {"step": now["step"], "actor": "E", "kind": "build", "subject": "new", "time": "2030", "quantity": 20, "unit": "MW", "reason": "its own rule"}
    return {"decisions": [build] if now["step"] == 2030 else [], "state_memory": []}


def _optimised(tables: Tables, now: Row) -> Tables:
    return lt(system() | tables, now, "yearly")  # the clock gives an optimised stage the sheets that actors do not see


@pytest.mark.parametrize(("decide", "built"), [(_optimised, 50), (_company, 20)])
def test_days_and_an_optimised_st_run_the_fleet_that_either_kind_of_lt_built(decide: Callable[[Tables, Row], Tables], built: float) -> None:
    sheets = system()
    _, state = play(sheets, decide, 2030, 2032)
    tables = _days(sheets, state, 1)
    for out in (_simulate(tables, 1)[1][0], st(tables, _step(0), 24, 0)):
        given = by(out["dispatch"], "mw")
        assert given["new"] == pytest.approx([built] * 4)
        assert given["gas"] == pytest.approx([USE - built] * 4)
        assert [r["value"] for r in out["prices"] if r["name"] == "smp"] == pytest.approx([100] * 4)


def test_a_simulated_lt_an_optimised_pasa_a_plan_and_simulated_days() -> None:
    """The company built 20 MW. Of the two old plants one is out for a day; the cheap one may give 3000 MWh of the 7200 in three days."""
    sheets = system()
    sheets["generators"] = [
        {"name": "gas", "bus": "A", "carrier": "gas", "owner": "G", "p_nom": 90, "marginal_cost": 100},
        {"name": "coal", "bus": "A", "carrier": "coal", "owner": "G", "p_nom": 80, "marginal_cost": 20, "maintainable": True, "maintenance_duration": 24, "maintenance_events": 1, "maintenance_pu": 1.0},
    ]
    sheets["RAGNAROK_PeriodBudgets"] = [{"name": "coal cap", "measure": "energy", "carrier": "coal", "sense": "<=", "value": 3000, "period": "2032"}]
    _, state = play(sheets, _company, 2030, 2032)
    tables = _days(sheets, state, 3)
    placed = pasa(tables, _step(0, 3, "LT"))
    assert [(r["actor"], r["subject"], r["quantity"]) for r in placed["decisions"]] == [("G", "coal", 80)]
    assert [r["value"] for r in placed["pasa"]] == [0]  # 90 of gas and 20 new serve the use
    tables |= {"decisions": placed["decisions"]}
    plan = mt(tables, _step(0, 3, "MT"), 0, {"method": "hard", "stepHours": 6})
    end, days = _simulate(tables | {PATHS: plan[PATHS]}, 3)
    coal = [6 * sum(by(d["dispatch"], "mw")["coal"]) for d in days]
    assert min(coal) == 0 and sum(coal) == pytest.approx(3000, abs=1e-2)
    assert next(r["used"] for r in end["state_operation"] if r["asset"] == "limit: coal cap") == pytest.approx(3000, abs=1e-2)
    whole = st(tables | {PATHS: plan[PATHS]}, _step(0, 3), 24, 0)  # an optimised ST obeys the same outage and the same plan
    assert 6 * sum(by(whole["dispatch"], "mw")["coal"]) == pytest.approx(3000, abs=1e-2)
    assert not [r for r in whole["shortage"]]


def test_finance_reads_the_income_out_of_an_optimised_st_as_out_of_days() -> None:
    sheets = system()
    _, state = play(sheets, _company, 2030, 2032)
    tables = _days(sheets, state, 2)
    _, days = _simulate(tables, 2)
    whole = st(tables, _step(0, 2), 24, 0)
    seen = []
    for prices, dispatch, steps in (
        ([r for d in days for r in d["prices"]], [r for d in days for r in d["dispatch"]], [_step(0), _step(1)]), (whole["prices"], whole["dispatch"], [_step(0, 2)]),
    ):
        now = step(2033)
        given = {**tables, "state_loans": state["state_loans"], "prices": prices, "dispatch": dispatch, "step": [*steps, now]}
        given["RAGNAROK_SimOutlooks"] = [{**sheets["RAGNAROK_SimOutlooks"][0], "curtailment": "bus_carrier"}]
        seen.append(run_part("project_finance", finance, given, now)["seen"])
    assert seen[0] and seen[0] == seen[1]
    books = settle(tables | whole, _step(0, 2))
    assert sum(r["amount"] for r in books["ledger"] if r["receiver"] == "E") == pytest.approx(20 * 48 * 100)
