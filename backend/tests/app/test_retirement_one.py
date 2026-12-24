"""The one calculation of retirement (``backend/app/retirement``) and who uses it: the age rule, the fixed cost per year, and closing on it.

Hand case of the run option, assumed for the test only. 4 days of 24 h; the snapshot weights say how many years they stand for. Load 100 MW, in the last 4 h of
each day 160 MW. ``base``: 100 MW at 10/MWh. Three old units of 20 MW at 50/MWh; load that is not served costs 150/MWh. The evening is 1,460 h a year, so a
MW of an old unit earns 1,460 * (150 - 50) = 146,000 a year and stays while its fixed cost per year is below that.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
from fastapi import HTTPException

from backend.app.exchange import run_part
from backend.app.retirement import age, fixed_cost
from backend.demand.p2x.results import _Run
from backend.market.companies import market_ledger
from backend.renewables.siting.mix_plan import Mix, _around
from backend.results.analytics.analysis.analysis import _active_in_period
from backend.run.engine.network import build_network, build_stored_network
from backend.run.engine.network import cost_basis as cb
from backend.run.engine.results.pathway_periods import active_assets
from backend.structure.stages.market_baseline.costs import avoidable
from backend.structure.stages.market_baseline.ways import decide_year
from backend.tests.app.test_retirement_capacity_market import _run
from backend.tests.structure.test_market_baseline import settings, step, system
from backend.tools.master.derive import derive_model

FOM = {"cheap": 40_000.0, "middle": 100_000.0, "dear": 300_000.0}
MARGIN = 146_000.0
ENERGY = 8760 * 100 * 10 + 1460 * 60 * 150  # base, and an evening without old units, per year
CLOSE: dict[str, Any] = {"rtol": 1e-6, "atol": 1e-4}


def _model(weight: float, column: str = "fom_cost") -> dict[str, Any]:
    times = pd.date_range("2030-01-01", periods=96, freq="h")
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "coal"}, {"name": "gas"}], "loads": [{"name": "L", "bus": "b"}],
        "snapshots": [{"snapshot": t.isoformat(), "objective": weight, "generators": weight, "stores": weight} for t in times],
        "loads-p_set": [{"snapshot": t.isoformat(), "L": 160.0 if t.hour >= 20 else 100.0} for t in times],
        "generators": [{"name": "base", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0},
                       *({"name": k, "bus": "b", "carrier": "gas", "p_nom": 20.0, "marginal_cost": 50.0, "can_retire": True, column: v} for k, v in FOM.items())],
    }


@pytest.mark.parametrize(("weight", "column"), [(91.25, "fom_cost"), (273.75, "fom_cost"), (1.0, "fom_cost"), (273.75, "retirement_fixed_cost")])
def test_the_same_units_stay_whatever_the_length_of_the_run(weight: float, column: str) -> None:
    years = 96 * weight / 8760
    res = _run(_model(weight, column), loadSheddingCost=150.0)
    rows = {r["name"]: r for r in res["retirement"]["rows"]}
    np.testing.assert_allclose([rows[k]["keptMw"] for k in FOM], [20.0 if f < MARGIN else 0.0 for f in FOM.values()], **CLOSE)
    np.testing.assert_allclose([rows[k]["fixedCostPerMwYear"] for k in FOM], list(FOM.values()), **CLOSE)
    by_hand = years * (ENERGY - sum(20 * (MARGIN - f) for f in FOM.values() if f < MARGIN))
    # the cost lines are whole numbers of currency, so a short run is compared to that
    np.testing.assert_allclose(sum(c["value"] for c in res["costBreakdown"]), by_hand, rtol=1e-6, atol=2)


# ── fom_cost: per year in the workbook, for the run in PyPSA ─────────────────

def _one(weight: float = 1.0, **row: Any) -> dict[str, Any]:
    model = _model(weight)
    model["generators"] = [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 160.0, "marginal_cost": 1.0, "fom_cost": 7.0, **row}]
    return model


@pytest.mark.parametrize(("weight", "count"), [(1.0, 96), (273.75, 96), (273.75, 48)])
def test_a_run_charges_the_years_it_stands_for(weight: float, count: int) -> None:
    n, _ = build_network(_one(weight), {}, {"snapshotCount": count})
    np.testing.assert_allclose(n.generators.at["g", "fom_cost"], 7.0 * count * weight / 8760, rtol=1e-12)


def test_a_stored_run_from_before_keeps_its_figures() -> None:
    new, _ = build_stored_network(_one(273.75), {}, {"buildVersion": 5})
    old, _ = build_stored_network(_one(273.75), {}, {"buildVersion": 4})
    assert (new.generators.at["g", "fom_cost"], old.generators.at["g", "fom_cost"]) == (pytest.approx(21.0), 7.0)


def _periods(second_weight: float) -> tuple[dict[str, Any], dict[str, Any]]:
    model = _one()
    model["snapshots"] = [{"snapshot": "2030-01-01T00:00:00", "period": p, "objective": w} for p, w in ((2030, 4380.0), (2040, second_weight))]
    model["loads-p_set"] = [{"snapshot": "2030-01-01T00:00:00", "period": p, "L": 1.0} for p in (2030, 2040)]
    return model, {"pathwayConfig": {"enabled": True, "snapshotMappingMode": "explicit_period_column",
                                     "periods": [{"period": p, "objectiveWeight": 1.0, "yearsWeight": 10.0} for p in (2030, 2040)]}}


def test_investment_periods_need_one_length() -> None:
    model, options = _periods(4380.0)
    n, _ = build_network(model, {}, options)
    assert n.generators.at["g", "fom_cost"] == pytest.approx(3.5)
    model, options = _periods(8760.0)
    with pytest.raises(HTTPException, match="different numbers of years"):
        build_network(model, {}, options)


def test_a_pypsa_file_holds_the_cost_of_its_whole_axis() -> None:
    from backend.app.session.payloads import RunPayload
    from backend.model.files.pypsa_io.network_files import _model_payload_to_network
    from backend.model.files.pypsa_io.pypsa_io import model_from_network

    n = _model_payload_to_network(RunPayload(sessionId="none", model=_one(273.75), scenario={}, options={}))
    assert n.generators.at["g", "fom_cost"] == pytest.approx(21.0)
    assert model_from_network(n)["generators"][0]["fom_cost"] == pytest.approx(7.0)


def test_an_older_workbook_is_restated_once_and_a_typed_value_is_named() -> None:
    model = _one(273.75, name="typed")
    model["links"] = [{"name": "ccgt", "plant": "p1", "fom_cost": 30.0}]
    model["stores"] = [{"name": "tank", "fom_cost": 6.0}]
    model["RAGNAROK_PLANTS"] = [{"json": '{"plantId": "p1", "horizonYears": 3.0}'}]
    model["RAGNAROK_P2X"] = [{"json": '{"components": {"storage": {"sheet": "stores", "name": "tank"}}, "fixedCosts": {"storage": {}}}'}]
    cb.stamp(model, 4)
    out, report = cb.migrate_cost_basis(model)
    assert (out["links"][0]["fom_cost"], out["stores"][0]["fom_cost"], out["generators"][0]["fom_cost"]) == (10.0, 2.0, 7.0)
    assert model["links"][0]["fom_cost"] == 30.0 and cb.schema_version(out) == 5
    assert [r["name"] for r in report.fixed_costs] == ["ccgt", "tank"] and [r["name"] for r in report.review] == ["typed"]
    assert report.noteworthy and report.as_dict()["fixedCosts"] == report.fixed_costs
    again, second = cb.migrate_cost_basis(out)
    assert again["links"] == out["links"] and not second.migrated


# ── the market simulation: one cost to decide on and to book ─────────────────

SAVES = 10 * 8760.0  # a MW of `old` saves (100 - 90) per MWh of flat use


def _sheets(**old: Any) -> Any:
    sheets = system(RAGNAROK_SimBaseline=settings(retirement="whole", retire_years=0), RAGNAROK_SimProjects=[])
    sheets["generators"][0]["fom_cost"] = 0
    sheets["generators"].append({"name": "old", "bus": "A", "carrier": "oil", "owner": "G", "p_nom": 100, "marginal_cost": 90, **old})
    return sheets


@pytest.mark.parametrize(("stated", "cost"), [
    ({"retirement_fixed_cost": 50_000.0, "fom_cost": 120_000.0}, 50_000.0), ({"retirement_fixed_cost": 120_000.0, "fom_cost": 50_000.0}, 120_000.0),
    ({"retirement_fixed_cost": 50_000.0}, 50_000.0), ({"fom_cost": 120_000.0}, 120_000.0),
])
def test_the_ledger_books_what_the_closing_is_decided_on(stated: dict[str, float], cost: float) -> None:
    sheets = _sheets(**stated)
    assert avoidable(sheets, "generators", "old") == cost == fixed_cost.per_year(sheets["generators"][1])
    assert decide_year(sheets, 2030)[0] == ({("retire", "old", 2030): 100} if cost > SAVES else {})
    state = [{"asset": r["name"], "component": "generators", "actor": r["owner"], "status": "running", "mw": r["p_nom"]} for r in sheets["generators"]]
    out = run_part("market_ledger", market_ledger.run, sheets | {"state_assets": state}, step(2030) | {"stages": "LT"})
    booked = sum(r["amount"] for r in out["ledger"] if (r["reason"], r["subject"]) == ("fixed_cost", "old"))
    np.testing.assert_allclose(booked, cost * 100, rtol=1e-12)


# ── the age rule ──────────────────────────────────────────────────────────────

HOUR = pd.Timestamp("2030-01-01")


def _pypsa(row: dict[str, Any], year: int) -> bool:
    n = pypsa.Network()
    n.set_snapshots(pd.MultiIndex.from_product([[year], [HOUR]], names=["period", "timestep"]))
    n.investment_periods = [year]
    n.add("Bus", "b")
    n.add("Generator", "g", bus="b", p_nom=1.0, **{k: v for k, v in row.items() if v is not None})
    return bool(active_assets(n, "generators", year)["g"])


def _derive(row: dict[str, Any], year: int) -> bool:
    model, _ = derive_model({"snapshots": [{"snapshot": f"{year}-01-01"}], "generators": [{"name": "g", **row}]}, years=[year], mode="remove", active_capable=frozenset())
    return bool(model["generators"])


def _p2x(row: dict[str, Any], year: int) -> bool:
    run = _Run.__new__(_Run)
    run.period, run.rows = year, {"links": {"g": row}}
    return bool(run.active("links", "g"))


def _mix(row: dict[str, Any], year: int) -> bool:
    model = {"buses": [{"name": "b", "carrier": "AC"}], "snapshots": [{"snapshot": str(HOUR), "period": year}], "loads": [{"name": "l", "bus": "b", "p_set": 5.0}],
             "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 1.0, **row}]}
    plan = Mix.model_validate({"on": True, "by": "all", "totalMw": {"solar": 1}, "residualWeight": 1, "shape": "squares", "scope": "system", "standingCarriers": ["gas"]})
    return bool(_around(model, plan, {"b"}, {"b": 0}, [], [])[1].sum() > 0)


@pytest.mark.parametrize(("built", "life", "year", "there"), [
    (2030, 10, 2029, False), (2030, 10, 2030, True), (2030, 10, 2039, True), (2030, 10, 2040, False), (2030, None, 2100, True),
    (None, None, 2030, True), (None, 40, 2030, False), (2030, 0, 2030, False),  # the last two: as the solve reads them
])
def test_every_reader_says_what_the_solve_does(built: int | None, life: int | None, year: int, there: bool) -> None:
    row = {"build_year": built, "lifetime": life}
    said = {f.__name__: bool(f(row, year)) for f in (_pypsa, age.row_exists_in, _derive, _active_in_period, _p2x, _mix)}
    assert said == dict.fromkeys(said, there)


def test_units_that_are_gone_for_want_of_a_build_year_are_named() -> None:
    rows = [{"name": "forgot", "lifetime": 40}, {"name": "old", "build_year": 1980, "lifetime": 40}, {"name": "kept"}]
    _, report = derive_model({"snapshots": [{"snapshot": "2030-01-01"}], "generators": rows}, years=[2030], mode="remove")
    assert report["excluded"] == {"generators": 2} and report["noBuildYear"] == {"generators": ["forgot"]}
    model, options = _periods(4380.0)
    model["generators"].append({"name": "forgot", "bus": "b", "carrier": "gas", "p_nom": 1.0, "lifetime": 40})
    assert any("generators forgot" in note for note in build_network(model, {}, options)[1])
