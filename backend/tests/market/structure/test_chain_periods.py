r"""A chain over investment periods (docs/optimisation-chain.md, step d), on the 200 h models of test_chain_invest and test_chain_paths.

Two periods by hand. 2030 has the load of the base model (100 MW, then 200 MW), 2040 twice that. ``base`` 2,000 per MW and 10/MWh, ``peak`` 500 per MW and
40/MWh, so base carries everything: 200 MW in 2030, 400 MW from 2040. ``late`` is base that can only be built for 2040. Weights 1 and 0.5.

2030: 200 * 2,000 + 30,000 MWh * 10 = 700,000. 2040: 400 * 2,000 + 60,000 * 10 = 1,400,000. Total: 700,000 + 0.5 * 1,400,000 = 1,400,000.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.outages import maintenance_schedule as ms
from backend.app.session import model_store
from backend.market.structure.stages.chain import adequacy_loop, paths, pathway, periods, report, settings
from backend.results.results.history import run_store
from backend.run.queue.progress import parallel_parts
from backend.tests._outage_data import with_outages
from backend.tests.market.structure.test_chain_invest import _sized
from backend.tests.market.structure.test_chain_paths import SCENARIO, STAMPS, _limit_plan, _model
from backend.tests.market.structure.test_chain_run import BASE, STEP4, _chain, _work, store  # noqa: F401

START = settings.to_settings({})
BUDGETS = "RAGNAROK_PeriodBudgets"


def _pathway(*rows: tuple[int, float, float], **extra: Any) -> dict[str, Any]:
    return {"enabled": True, "periods": [{"period": p, "objectiveWeight": w, "yearsWeight": y} for p, w, y in rows], **extra}


TWO = _pathway((2030, 1.0, 10.0), (2040, 0.5, 5.0))


def _years(model: dict[str, Any], loads: dict[int, float]) -> dict[str, Any]:
    """``model`` with its snapshots in every period, and its load times a factor."""
    return {
        **model, "snapshots": [{**r, "period": p} for p in loads for r in model["snapshots"]],
        "loads-p_set": [{**r, "period": p, "L": r["L"] * f} for p, f in loads.items() for r in model["loads-p_set"]],
    }


def _built() -> dict[str, Any]:
    model = _sized(2_000.0)
    late = {**model["generators"][0], "name": "late", "build_year": 2040}
    model["generators"] = [*model["generators"], late]
    return _years(model, {2030: 1.0, 2040: 2.0})


def test_two_periods_build_once_and_run_as_single_years(store: Path) -> None:  # noqa: F811
    signal, outcome = _work(store, _built(), pathwayConfig=TWO)
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], START)
    years = seen["periods"]
    assert [r["yearCost"] for r in years["rows"]] == pytest.approx([700_000, 1_400_000], rel=1e-5)
    assert years["total"] == pytest.approx(1_400_000, rel=1e-5) and years["ltCost"] == pytest.approx(1_400_000, rel=1e-5)
    assert years["atMostPercent"] == pytest.approx(0, abs=1e-3) and [r["gapPercent"] for r in years["rows"]] == pytest.approx([0, 0], abs=1e-3)
    assert seen["warnings"] == [] and seen["lt"]["atMostPercent"] is None
    assert {r["name"]: r["periods"] for r in seen["lt"]["capacities"]} == {"base": [2030, 2040], "peak": [2030, 2040], "late": [2040]}

    # One LT run, and an MT and an ST run of each period, all with one id.
    links = [m["chain"] for m in run_store.list_runs()]
    assert sorted((x["stage"], x.get("period")) for x in links if x["stage"] != "lt") == [("mt", 2030), ("mt", 2040), ("st", 2030), ("st", 2040)]
    assert len(links) == 5 and len({x["id"] for x in links}) == 1
    listed = report.listed()
    assert [r["period"] for r in listed] == [2040, 2030] and all(r["mtRun"] for r in listed) and listed[0]["mtRun"] != listed[1]["mtRun"]

    first = run_store.get_run(listed[1]["run"])
    gens = {g["name"]: g for g in first["model"]["generators"]}
    assert (gens["late"]["p_nom"], gens["late"]["active"]) == (0.0, False) and gens["base"]["p_nom"] == pytest.approx(200, abs=1e-2)
    assert len(first["model"]["snapshots"]) == 200 and not any("period" in r for r in first["model"]["snapshots"])
    assert report.compare(listed[1]["run"], START)["periods"]["total"] == pytest.approx(years["total"])

    # ST of one period again: the others keep their runs, and the total uses the new one.
    again = report.st_again(listed[1]["run"], None, {"band": 0.5})
    assert again["options"]["chainRun"]["period"]["period"] == 2030 and again["options"]["pathwayConfig"] == {"enabled": False}

    run_store.delete_run(listed[1]["run"])
    left = report.compare(outcome["runName"], START)
    assert left["periods"]["total"] is None and "Period 2030 has no complete ST run" in left["warnings"][0]


@pytest.mark.parametrize("mapping", [{}, {"snapshotMappingMode": "shared"}])
def test_one_period_equals_a_run_of_one_year(store: Path, mapping: dict[str, str]) -> None:  # noqa: F811
    alone = report.compare(_work(store, _sized())[1]["runName"], START)
    model = _sized() if mapping else _years(_sized(), {2030: 1.0})
    seen = report.compare(_work(store, model, pathwayConfig=_pathway((2030, 1.0, 1.0), **mapping))[1]["runName"], START)
    assert alone["periods"] is None
    for key in ("st", "mt"):
        assert [seen[key][k] for k in ("cost", "shedMwh", "emissionsTco2", "averagePrice")] == pytest.approx(
            [alone[key][k] for k in ("cost", "shedMwh", "emissionsTco2", "averagePrice")], rel=1e-6)
    assert [r["value"] for r in seen["lt"]["capacities"]] == pytest.approx([r["value"] for r in alone["lt"]["capacities"]], abs=1e-6)
    assert seen["periods"]["total"] == pytest.approx(alone["lt"]["chainCost"], rel=1e-6)


def _side_by_side(store: Path) -> None:  # noqa: F811
    """What the queue's pump writes for a run with two slots."""
    (store / "job").mkdir(exist_ok=True)
    assert parallel_parts.grant(store / "job", 2, 2)


def test_periods_side_by_side_give_the_sequential_result(store: Path) -> None:  # noqa: F811
    one = report.compare(_work(store, _built(), pathwayConfig=TWO)[1]["runName"], START)
    _side_by_side(store)
    signal, outcome = _work(store, _built(), pathwayConfig=TWO)
    assert signal == "ok", outcome
    two = report.compare(outcome["runName"], START)
    assert two["warnings"] == [] and two["periods"]["period"] == 2040
    assert two["periods"]["total"] == pytest.approx(one["periods"]["total"], rel=1e-9)
    for a, b in zip(one["periods"]["rows"], two["periods"]["rows"]):
        assert a["run"] != b["run"]
        assert {k for k, v in a.items() if v is None} == {k for k, v in b.items() if v is None}  # approx cannot compare None
        old, new = ({k: v for k, v in row.items() if v is not None and k not in ("run", "mtRun")} for row in (a, b))
        assert new == pytest.approx(old, rel=1e-9)
        first, second = run_store.get_run(a["run"]), run_store.get_run(b["run"])
        assert first["model"] == second["model"]
        own = ("id", "mtRun", "capacities")
        assert {k: v for k, v in first["options"]["chainRun"].items() if k not in own} == {k: v for k, v in second["options"]["chainRun"].items() if k not in own}
    mine = {(m["chain"]["stage"], m["chain"].get("period")): m for m in run_store.list_runs()[:5]}  # newest first
    assert len(mine) == 5 and mine["mt", 2040]["startedAt"] < mine["st", 2030]["finishedAt"]  # sequential: after it
    assert not (store / "job" / "parts").exists()


@pytest.mark.parametrize("together", [False, True])
def test_a_failing_period_is_named_and_the_others_finish(store: Path, together: bool) -> None:  # noqa: F811
    """One hour of 2030 above what LT sees in its step: ST of that year has no solution."""
    if together:
        _side_by_side(store)
    model = _built()
    model["loads-p_set"][1]["L"] *= 10
    signal, outcome = _work(store, model, pathwayConfig=TWO)
    assert signal == "err" and outcome["error"].startswith("Period 2030: ST 2030: ") and "2040" not in outcome["error"]
    assert "other 1 period(s) are solved" in outcome["error"]
    assert [r["period"] for r in report.listed()] == [2040]


def _capped(**cap: Any) -> dict[str, Any]:
    """Fixed model A without its own limit on C; ``cap`` on the energy of coal instead."""
    model = _model(limit=True)
    del model["generators"][-1]["e_sum_max"]
    model["global_constraints"] = [{"name": "cap", "type": "operational_limit", "carrier_attribute": "coal", "sense": "<=", **cap}]
    return _years(model, {2030: 1.0, 2040: 1.0})


def _constants(run: str) -> dict[int, float]:
    chain = {r["period"]: r["run"] for r in report.compare(run, START)["periods"]["rows"]}
    return {p: run_store.get_run(name)["model"]["global_constraints"][0]["constant"] for p, name in chain.items()}


def test_a_limit_over_all_periods_is_divided_by_what_lt_used(store: Path) -> None:  # noqa: F811
    """100,000 MWh over 10 + 5 years. LT may put them anywhere; each year keeps its part, and the parts add up."""
    run = _work(store, _capped(constant=100_000.0), pathwayConfig=TWO)[1]["runName"]
    yearly = _constants(run)
    assert 10 * yearly[2030] + 5 * yearly[2040] == pytest.approx(100_000, rel=1e-6)
    used = {r["period"]: sum(g.get("C", 0.0) for g in run_store.get_run(r["run"])["result"]["outputs"]["series"]["generators-p"])
            for r in report.compare(run, START)["periods"]["rows"]}
    assert 10 * used[2030] + 5 * used[2040] == pytest.approx(100_000, rel=1e-4)
    assert report.compare(run, START)["periods"]["atMostPercent"] == pytest.approx(0, abs=0.1)


def test_a_limit_of_one_period_covers_all_its_years(store: Path) -> None:  # noqa: F811
    model = _capped(constant=50_000.0, investment_period=2030)
    model["global_constraints"].append({**model["global_constraints"][0], "name": "cap40", "investment_period": 2040, "constant": 50_000.0})
    assert _constants(_work(store, model, pathwayConfig=TWO)[1]["runName"]) == pytest.approx({2030: 5_000, 2040: 10_000})


def test_a_yearly_energy_limit_of_a_unit_is_divided_too(store: Path) -> None:  # noqa: F811
    """PyPSA adds up ``e_sum_max`` over one year of every period."""
    model = _years(_model(limit=True), {2030: 1.0, 2040: 1.0})
    run = _work(store, model, pathwayConfig=TWO)[1]["runName"]
    parts = [
        next(g["e_sum_max"] for g in run_store.get_run(r["run"])["model"]["generators"] if g["name"] == "C")
        for r in report.compare(run, START)["periods"]["rows"]
    ]
    assert sum(parts) == pytest.approx(10_000, rel=1e-6)


def test_storage_starts_every_period_at_its_level(store: Path) -> None:  # noqa: F811
    """B in both periods: each year has its own 10,000 MWh, in LT too, so LT stays a lower bound: 600,000 a year. ST costs what it costs in a run of
    one year."""
    alone = report.compare(_work(store, _model(reservoir=True))[1]["runName"], START)["st"]["cost"]
    run = _work(store, _years(_model(reservoir=True), {2030: 1.0, 2040: 1.0}), pathwayConfig=TWO)[1]["runName"]
    years = report.compare(run, START)["periods"]
    assert years["ltCost"] == pytest.approx(900_000, rel=1e-4)
    assert years["total"] == pytest.approx(1.5 * alone, rel=1e-6)


def _without_lt() -> dict[str, Any]:
    chain = _chain()
    chain["stages"] = [s for s in chain["stages"] if s["kind"] != "invest"]
    chain["links"] = [x for x in chain["links"] if x["from"] != "lt"]
    return chain


def test_without_lt_the_years_divide_a_limit(store: Path) -> None:  # noqa: F811
    """150,000 MWh over 10 + 5 years: 10,000 MWh in each year, so each year is model A, 700,000 at best. C is worth more than D in both periods."""
    signal, outcome = _work(store, _capped(constant=150_000.0), _without_lt(), pathwayConfig=TWO)
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], START)
    years = seen["periods"]
    assert _constants(outcome["runName"]) == pytest.approx({2030: 10_000, 2040: 10_000})
    assert [r["investment"] for r in years["rows"]] == [0, 0] and years["total"] == pytest.approx(1.5 * 700_000, rel=0.1)
    assert seen["lt"] is None and years["ltCost"] is None and years["limitsNote"] == pathway.BY_YEARS
    assert any(pathway.BY_YEARS in x for x in run_store.get_run(outcome["runName"])["result"]["narrative"])
    assert sorted(m["chain"]["stage"] for m in run_store.list_runs()) == ["mt", "mt", "st", "st"]


def test_limits_by_years() -> None:
    """Parts of all years add up to the whole; a limit of one period is its own; an annual budget and ``e_sum_max`` give the same year to each period."""
    model = _capped(constant=90_000.0)
    cap = model["global_constraints"][0]
    model["global_constraints"] += [
        {**cap, "name": "least", "sense": ">=", "constant": 30_000.0}, {**cap, "name": "own", "investment_period": 2040, "constant": 50_000.0},
        {**cap, "name": "yearly", "constant": 0.0},
    ]
    model["RAGNAROK_AnnualBudgets"] = [{"component": "global_constraints", "name": "yearly", "attribute": "constant", "annual": 8_760.0}]
    model["generators"][0]["e_sum_max"] = 8_000.0
    model["generators"][1] |= {"e_sum_max": 8_000.0, "build_year": 2040}
    first, second = pathway.by_years(model, {"pathwayConfig": {**TWO, "snapshotMappingMode": "explicit_period_column"}})
    assert first["limits"] == pytest.approx({"cap": 6_000, "least": 2_000, "yearly": 200})  # 200 h of 8,760 h
    assert second["limits"] == pytest.approx({"cap": 6_000, "least": 2_000, "own": 10_000, "yearly": 200})
    assert 10 * first["limits"]["cap"] + 5 * second["limits"]["cap"] == pytest.approx(90_000)
    assert first["energy"] == {"D": {"e_sum_max": 4_000}} and second["energy"] == {"D": {"e_sum_max": 4_000}, "diesel": {"e_sum_max": 8_000}}
    assert first["gone"] == [["generators", "diesel"]] and second["gone"] == []


def _free(*, own_dates: bool = False, **sheets: Any) -> dict[str, Any]:
    """Model A over two periods with no limit on C (coal): 100 MW at 10/MWh, so 20,000 MWh a year if nothing limits it. ``own_dates``: 2040 has dates of 2040."""
    model = _model(limit=True)
    del model["generators"][-1]["e_sum_max"]
    model = _years(model, {2030: 1.0, 2040: 1.0})
    if own_dates:
        for sheet in ("snapshots", "loads-p_set"):
            model[sheet] = [{**r, "snapshot": r["snapshot"].replace("2030-", f"{r['period']}-")} for r in model[sheet]]
    return {**model, **sheets}


def _limited(store: Path, model: dict[str, Any], chain: Any = True, scenario: dict[str, Any] | None = None) -> tuple[dict[int, Any], dict[str, Any]]:  # noqa: F811
    """Run it: ``(stored ST run of each period, the periods of the report)``."""
    before = dict(SCENARIO)
    SCENARIO.update(scenario or {})
    try:
        signal, outcome = _work(store, model, chain, pathwayConfig=TWO)
    finally:
        SCENARIO.clear()
        SCENARIO.update(before)
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], START)["periods"]
    return {r["period"]: run_store.get_run(r["run"]) for r in seen["rows"]}, seen


def _use(run: dict[str, Any], gen: str = "C") -> list[float]:
    return [float(r.get(gen, 0.0)) for r in run["result"]["outputs"]["series"]["generators-p"]]


def _notes(run: dict[str, Any]) -> str:
    return " ".join(run["result"]["narrative"])


def _lt_binds(seen: dict[str, Any]) -> None:
    """LT and the years cost the same, so LT had the limit that the years have."""
    assert seen["atMostPercent"] == pytest.approx(0, abs=0.1)


def test_a_period_budget_over_both_periods_is_divided(store: Path) -> None:  # noqa: F811
    """The same limit as a global constraint over 10 + 5 years, in a month that both periods have; a second row whose dates hold nothing is named."""
    rows = [{"name": "coal", "carrier": "coal", "period": "2030-01", "value": 100_000.0}, {"carrier": "coal", "period": "2031", "value": 1.0}]
    runs, seen = _limited(store, _free(**{BUDGETS: rows}))
    part = {p: r["model"][BUDGETS][0]["value"] for p, r in runs.items()}
    used = {p: sum(_use(r)) for p, r in runs.items()}
    assert 10 * part[2030] + 5 * part[2040] == pytest.approx(100_000, rel=1e-6)
    assert 10 * used[2030] + 5 * used[2040] == pytest.approx(100_000, rel=1e-4) and all(used[p] <= part[p] * (1 + 1e-6) for p in part)
    _lt_binds(seen)
    assert all("'coal' is one limit over all years of 2 investment periods" in _notes(r) and "holds none of the modelled snapshots" in _notes(r) for r in runs.values())


@pytest.mark.parametrize("own_dates", [True, False])
def test_a_period_budget_inside_one_period_is_that_years(store: Path, own_dates: bool) -> None:  # noqa: F811
    """5,000 MWh in the modelled year 2040, by its dates or by the stated period. 2030 is free: 20,000 MWh."""
    row = {"name": "coal", "carrier": "coal", "value": 5_000.0, **({"period": "2040"} if own_dates else {"investment_period": 2040})}
    runs, seen = _limited(store, _free(own_dates=own_dates, **{BUDGETS: [row]}))
    assert not runs[2030]["model"].get(BUDGETS) and runs[2040]["model"][BUDGETS][0]["value"] == 5_000
    assert [sum(_use(runs[p])) for p in (2030, 2040)] == pytest.approx([20_000, 5_000], rel=1e-5)
    _lt_binds(seen)


def test_period_budgets_without_lt_and_of_units_that_exist_in_one_period() -> None:
    """By years: 150,000 MWh over 10 + 5 years is 10,000 a year. A budget of diesel, built for 2040, is all of 2040's. Storage dispatch counts too."""
    model = _free(**{BUDGETS: [
        {"name": "coal", "carrier": "coal", "value": 150_000.0}, {"carrier": "oil", "value": 50_000.0, "investment_period": "2030, 2040"},
        {"name": "water", "measure": "dispatch", "carrier": "water", "value": 30_000.0},
    ]})
    model["storage_units"] = _model(reservoir=True)["storage_units"]
    model["generators"][1]["build_year"] = 2040
    options = {"pathwayConfig": {**TWO, "snapshotMappingMode": "explicit_period_column"}}
    first, second = pathway.by_years(model, options)
    assert first["budgets"] == pytest.approx({"0": 10_000, "2": 2_000}) and second["budgets"] == pytest.approx({"0": 10_000, "1": 10_000, "2": 2_000})
    one, own = pathway.single_year(model, options, first)
    assert [(r["name"], r["value"]) for r in one[BUDGETS]] == [("coal", pytest.approx(10_000)), ("water", pytest.approx(2_000))]
    assert "'row2'" in str(own["chainYearLimits"]["notes"]) and "no part" in str(own["chainYearLimits"]["notes"])


def test_output_limits_hold_in_lt_and_in_their_year(store: Path) -> None:  # noqa: F811
    """Coal at most 40 MW in 2040 and free in 2030; diesel, built for 2040, at least 7 MW in every period in which it exists."""
    model = _free()
    model["generators"][1]["build_year"] = 2040
    model["generators"].append({"name": "rest", "bus": "b", "carrier": "other", "p_nom": 1000.0, "marginal_cost": 150.0})
    model["RAGNAROK_CarrierOutputCap"] = [{"snapshot": r["snapshot"], "period": r["period"], "coal": 40.0 if r["period"] == 2040 else None} for r in model["snapshots"]]
    model["RAGNAROK_CarrierOutputFloor"] = [{"snapshot": s.isoformat(), "oil": 7.0} for s in STAMPS]
    runs, seen = _limited(store, model)
    assert max(_use(runs[2040])) == pytest.approx(40, rel=1e-6) and min(_use(runs[2030])) == pytest.approx(100, rel=1e-6)
    assert min(_use(runs[2040], "diesel")) == pytest.approx(7, rel=1e-6) and max(_use(runs[2030], "diesel")) == 0
    assert "none of the generators of 'oil' is active in this run" in _notes(runs[2030])
    _lt_binds(seen)


@pytest.mark.parametrize("scenario", [
    {"constraints": [{"enabled": True, "metric": "carrier_max_gen", "carrier": "coal", "label": "coal cap", "value": 20_000.0}]},
    {"customDsl": "40000 >= 2*gen(coal)  # the same limit"},
    {"constraintSpecs": [{"id": "coal cap", "lhs": [{"coef": 1, "kind": "gen", "column": "carrier", "values": ["coal"]}], "sense": "<=", "rhs": [{"coef": 20_000, "kind": "const"}]}]},
])
def test_a_custom_total_is_divided(store: Path, scenario: dict[str, Any]) -> None:  # noqa: F811
    """20,000 MWh over one year of each period, as a pathway run counts it. Both years could use 20,000."""
    runs, seen = _limited(store, _free(), scenario=scenario)
    used, part = {}, {}
    for p, r in runs.items():
        mine = r["options"]["chainYearLimits"]["scenario"]
        part[p] = mine["constraints"][0]["value"] if mine["constraints"] else mine["constraintSpecs"][0]["rhs"][0]["coef"] / mine["constraintSpecs"][0]["lhs"][0]["coef"]
        used[p] = sum(_use(r))
        assert used[p] <= part[p] * (1 + 1e-6) and "counts one year of every investment period together" in _notes(r)
    assert sum(part.values()) == pytest.approx(20_000, rel=1e-6) and sum(used.values()) == pytest.approx(20_000, rel=1e-4)
    assert seen["ltCost"] == pytest.approx(1_050_000, rel=1e-5)  # model A in both years: 10,000 MWh in the high hours, 1.5 * 700,000
    if "constraints" in scenario:
        # ST of one period again keeps its part.
        run = next(r["run"] for r in seen["rows"] if r["period"] == 2040)
        assert report.st_again(run, None, {})["options"]["chainYearLimits"]["scenario"]["constraints"][0]["value"] == part[2040]


def test_custom_emissions_floors_and_capacity_limits(store: Path) -> None:  # noqa: F811
    """Coal (base and late) at most 250 MW. It emits 1 t/MWh and gas nothing: at most 40,000 t in one year of each period."""
    model = _built()
    model["carriers"] = [{**c, "co2_emissions": 1.0 if c["name"] == "coal" else 0.0} for c in model["carriers"]]
    dsl = "cap(coal) <= 250\nemissions <= 40000\ngen(gas) >= 1000"
    runs, _ = _limited(store, model, scenario={"customDsl": dsl})
    built = {g["name"]: g["p_nom"] for g in runs[2040]["model"]["generators"]}
    assert built["base"] + built["late"] <= 250 * (1 + 1e-6)
    coal = {p: sum(_use(r, "base")) + sum(_use(r, "late")) for p, r in runs.items()}
    parts = {p: [s["rhs"][0]["coef"] for s in r["options"]["chainYearLimits"]["scenario"]["constraintSpecs"]] for p, r in runs.items()}
    assert sum(x[0] for x in parts.values()) == pytest.approx(40_000) and sum(x[1] for x in parts.values()) == pytest.approx(1_000)
    assert sum(coal.values()) == pytest.approx(40_000, rel=0.01) and all(coal[p] <= parts[p][0] * (1 + 1e-6) for p in coal)
    assert all("'cap(coal) <= 250' limits capacity. LT applied it" in _notes(r) for r in runs.values())


def test_custom_constraints_without_lt_and_with_one_period(store: Path) -> None:  # noqa: F811
    """Without LT each year gets half of a limit that counts one year of each. One period: nothing is divided, so a share is allowed."""
    cap = {"enabled": True, "metric": "carrier_max_gen", "carrier": "coal", "label": "coal cap", "value": 20_000.0}
    runs, _ = _limited(store, _free(), _without_lt(), scenario={"constraints": [cap]})
    assert [sum(_use(r)) for r in runs.values()] == pytest.approx([10_000, 10_000], rel=1e-4)
    assert all("Divided equally, because there is no LT stage" in _notes(r) for r in runs.values())
    share = {"constraints": [{**cap, "metric": "carrier_max_share", "value": 30.0}]}
    pathway.check(_free(), share, {"pathwayConfig": _pathway((2030, 1.0, 1.0))})


def test_split() -> None:
    years = {1: 10.0, 2: 5.0}
    assert periods.split(90.0, {1: 60.0, 2: 30.0}, years, "<=") == pytest.approx({1: 60, 2: 30})
    assert periods.split(120.0, {1: 60.0, 2: 0.0}, years, "<=") == pytest.approx({1: 100, 2: 20})  # what is left over goes by years
    assert periods.split(45.0, {1: 60.0, 2: 30.0}, years, ">=") == pytest.approx({1: 30, 2: 15})
    assert periods.split(30.0, {1: 0.0, 2: 0.0}, years, ">=") == pytest.approx({1: 20, 2: 10})


def test_the_carbon_price_of_a_period_does_not_follow_the_dates() -> None:
    given = {"period": 2040, "gone": [], "limits": {}, "energy": {}}
    _, options = pathway.single_year(_years(_model(), {2030: 1.0, 2040: 1.0}), {"carbonPriceSchedule": [{"year": 2030, "price": 5}, {"year": 2035, "price": 50}]}, given)
    assert options["carbonPriceSchedule"] == [{"year": 2040, "price": 50.0}] and options["snapshotCount"] == 200


def test_a_plan_reaches_only_the_model_of_its_period() -> None:
    plan = [*_limit_plan(5.0), *_limit_plan(7.0, period=2030), *_limit_plan(9.0, period=2040.0), *_limit_plan(1.0, period=2050)]
    model = {**_years(_model(limit=True), {2030: 1.0, 2040: 1.0}), paths.SHEET: plan}
    for year, price in ((2030, 7.0), (2040, 9.0)):
        one, _ = pathway.single_year(model, {}, {"period": year, "gone": [], "limits": {}, "energy": {}})
        assert one[paths.SHEET] == _limit_plan(price)
    assert pathway.plans_left_out(model, [2030, 2040]) == ["C-e_sum_max (no period)", "C-e_sum_max (period 2050)"]
    assert [p.prices[0] for p in paths.read_paths(model)] == [5.0]  # a run of one year


def test_a_run_follows_the_plan_of_the_period_and_names_the_others(store: Path) -> None:  # noqa: F811
    """MT passes no yearly limit here, so ST follows the project's own plan: nothing of C in the first 100 h of 2040."""
    chain = _chain()
    chain["links"] = [x for x in chain["links"] if x["quantity"] != "yearly_limits"]
    plan = [{**r, "value": r["value"] * 0.5} for r in _limit_plan(None, method="hard", period=2040)]
    model = {**_years(_model(limit=True), {2030: 1.0, 2040: 1.0}), paths.SHEET: [*plan, *_limit_plan(20.0)]}
    model["generators"][-1] |= {"p_max_pu": 0.25}
    _, outcome = _work(store, model, chain, pathwayConfig=TWO)
    runs = {r["period"]: run_store.get_run(r["run"]) for r in report.compare(outcome["runName"], START)["periods"]["rows"]}
    assert paths.SHEET not in runs[2030]["model"] or not runs[2030]["model"][paths.SHEET]
    assert len(runs[2040]["model"][paths.SHEET]) == 3
    early = {p: sum(float(r.get("C", 0.0)) for r in b["result"]["outputs"]["series"]["generators-p"][:100]) for p, b in runs.items()}
    assert early[2040] == pytest.approx(0, abs=1e-3) and early[2030] > 100
    for bundle in runs.values():
        assert any("C-e_sum_max (no period)" in n for n in bundle["result"]["narrative"])


def test_a_plan_that_cannot_be_read_stops_before_lt() -> None:
    model = {**_built(), paths.SHEET: _limit_plan(None, period=2040)}
    with pytest.raises(HTTPException, match="needs a price"):
        pathway.check(model, {}, {"pathwayConfig": TWO})


def test_maintenance_is_placed_in_each_year_where_the_unit_exists(store: Path) -> None:  # noqa: F811
    model = _built()
    model["generators"][2] |= {"maintainable": True, "maintenance_duration": 24.0}
    _, outcome = _work(store, model, pathwayConfig=TWO, enableLoadShedding=True, loadSheddingCost=3000)
    placed = {r["period"]: report.compare(r["run"], START)["maintenance"] for r in report.compare(outcome["runName"], START)["periods"]["rows"]}
    assert placed[2030] is None and placed[2040]["placed"] == 1


@pytest.mark.parametrize("change,message", [
    ({"chainSettings": {"adequacyLoop": "on"}, "lt": False, "fixed": True}, "adequacyLoop.*needs the LT and PASA stages"),
    ({"pathwayConfig": {"enabled": True, "periods": []}}, "states no period"),
    ({"sheets": {BUDGETS: [{"carrier": "coal", "value": 1.0, "investment_period": 2050}]}}, "row 1.*2050, which is not in the pathway"),
    ({"sheets": {BUDGETS: [{"carrier": "coal", "value": 1.0, "period": "2031", "investment_period": 2040}]}}, "its dates hold no snapshot"),
    ({"sheets": {"RAGNAROK_CarrierOutputCap": [{"snapshot": "2030-01-01", "period": 2030, "coal": 1}, {"snapshot": "2030-01-01", "coal": 1}]}},
     "row 2 has no period"),
    ({"scenario": {"customDsl": "x"}}, "'x' cannot be read"),
    ({"scenario": {"customDsl": "gen(coal) <= 5\ngen(coal) - 0.3*gen <= 0"}}, r"constraint 'gen\(coal\) - 0.3\*gen <= 0' is not a plain total.*State it as a total"),
    ({"scenario": {"constraints": [{"enabled": True, "metric": "co2_cap", "label": "intensity", "value": 0.1}]}}, "'intensity' is not a plain total"),
    ({"lt": False}, "Extendable: generators base.*chain with LT"),
])
def test_what_cannot_be_taken_apart_is_refused(change: dict[str, Any], message: str) -> None:
    from backend.market.structure.stages.chain import runner

    chain = _without_lt() if change.get("lt") is False else _chain()
    options = {**BASE, "pathwayConfig": TWO, "chainRun": chain, **{k: v for k, v in change.items() if k in ("chainSettings", "pathwayConfig")}}
    model = _built()
    if change.get("fixed"):
        model["generators"] = [{**g, "p_nom_extendable": False} for g in model["generators"]]
    with pytest.raises(HTTPException, match=message):
        runner.prepare({"model": {**model, **change.get("sheets", {})}, "scenario": {**SCENARIO, **change.get("scenario", {})}, "options": options})


def test_preview_names_the_periods(store: Path) -> None:  # noqa: F811
    model_store.save_model("default", _built(), filename="case.xlsx", scenario_name="")
    seen = TestClient(app).post("/api/chain/preview", json={"options": {**BASE, "pathwayConfig": TWO}}).json()
    assert seen["canRun"], seen["problem"]
    assert seen["periods"] == [{"period": 2030, "weight": 1.0, "years": 10.0}, {"period": 2040, "weight": 0.5, "years": 5.0}]


def test_a_single_year_run_does_not_change(store: Path) -> None:  # noqa: F811
    """Without a pathway nothing of it is stored."""
    run = _work(store, _sized())[1]["runName"]
    assert not {"period", "periods"} & run_store.get_run(run)["options"]["chainRun"].keys()
    assert all("period" not in m["chain"] for m in run_store.list_runs()) and pd.Timestamp(STAMPS[0]).year == 2030


# ── the reliability target ───────────────────────────────────────────────────

LOOP = {**STEP4, "adequacyLoop": "on", "loleTarget": 100, "loleSamples": 50}


def _units(loads: dict[int, float], *more: dict[str, Any]) -> dict[str, Any]:
    """The model of test_chain_invest in rows of 20 MW units, with the load of each period. ``more``: changed copies of the peak unit."""
    model = _sized()
    model["generators"] += [{**model["generators"][1], **row} for row in more]
    for g in model["generators"]:
        g["outage_unit_mw"] = 20.0
    return _years(model, loads)


def _measured_again(run: str) -> float:
    """LOLE of the model a stored ST run was solved on."""
    stored = run_store.get_run(run)
    return adequacy_loop.System(stored["model"], stored["options"], settings.of_run(stored["options"])).lole()[0]


def test_lt_builds_for_the_period_that_misses_the_target(store: Path) -> None:  # noqa: F811
    """2030 has half the load, so what LT builds for 2040 is plenty there. LT builds 200 MW for the 200 MW peak of 2040: any outage is a shortfall."""
    signal, outcome = _work(store, with_outages(_units({2030: 0.5, 2040: 1.0}), 0.1, 10), pathwayConfig=TWO, chainSettings=LOOP)
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], START)
    a = seen["adequacy"]
    lole = [{y["period"]: round(y["lole"], 2) for y in p["periods"]} for p in a["passes"]]
    print("LOLE per pass (h/yr):", lole)
    assert a["met"] and a["status"] == "met" and len(a["passes"]) > 1
    assert lole[0][2030] <= 100 < lole[0][2040] and all(y["met"] and y["lole"] <= 100 for y in a["periods"])
    for p in a["passes"][1:]:
        first, second = p["periods"]
        assert first["requiredMw"] is None and second["firmMw"] >= second["requiredMw"] - 1e-3
    assert {c["period"] for c in a["credits"]} == {2040}
    for y in seen["periods"]["rows"]:  # what was measured is what ST ran on
        assert _measured_again(y["run"]) == next(x["lole"] for x in a["periods"] if x["period"] == y["period"])
    assert [m["chain"]["stage"] for m in run_store.list_runs()].count("lt") == 1
    assert not any("reliability" in w for w in seen["warnings"])
    assert seen["periods"]["atMostPercent"] is not None and seen["periods"]["total"] >= seen["periods"]["ltCost"] - 1e-3


def test_one_period_to_a_target_equals_the_loop_of_one_year(store: Path) -> None:  # noqa: F811
    alone = report.compare(_work(store, with_outages(_units({2030: 1.0}), 0.1, 10) | {k: v for k, v in _sized().items() if k in ("snapshots", "loads-p_set")},
                                 chainSettings=LOOP)[1]["runName"], START)
    seen = report.compare(_work(store, with_outages(_units({2030: 1.0}), 0.1, 10), pathwayConfig=_pathway((2030, 1.0, 1.0)), chainSettings=LOOP)[1]["runName"], START)
    one, many = alone["adequacy"], seen["adequacy"]
    assert "periods" not in one and len(one["passes"]) > 1
    for key in ("status", "met", "used", "lole", "target", "samples", "seed", "peakLoadMw"):
        assert many[key] == pytest.approx(one[key], rel=1e-6) if isinstance(one[key], float) else many[key] == one[key]
    for a, b in zip(one["passes"], many["passes"], strict=True):
        (year,) = b["periods"]
        for key in ("requiredMw", "firmMw", "lole", "shortfallMw"):
            assert year[key] == (None if a[key] is None else pytest.approx(a[key], rel=1e-5, abs=1e-3))
    assert [r["value"] for r in seen["lt"]["capacities"]] == pytest.approx([r["value"] for r in alone["lt"]["capacities"]], abs=1e-2)
    assert seen["periods"]["total"] == pytest.approx(alone["lt"]["chainCost"], rel=1e-5)


def test_an_asset_gives_credit_only_where_it_exists(store: Path) -> None:  # noqa: F811
    """``early`` is gone in 2040 and ``late`` is not there in 2030, both at half the price of the peak unit. With the same load, both years miss."""
    model = _units({2030: 1.0, 2040: 1.0}, {"name": "early", "build_year": 2030, "lifetime": 5.0, "capital_cost": 250.0}, {"name": "late", "build_year": 2040, "capital_cost": 250.0})
    signal, outcome = _work(store, with_outages(model, 0.1, 10), pathwayConfig=TWO, chainSettings=LOOP)
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], START)
    a, built = seen["adequacy"], {r["name"]: r["value"] for r in seen["lt"]["capacities"]}
    credit = {p: {c["name"]: c["credit"] for c in a["credits"] if c["period"] == p} for p in (2030, 2040)}
    assert "late" not in credit[2030] and "early" in credit[2030] and "early" not in credit[2040] and "late" in credit[2040]
    assert a["met"] and built["early"] > 0 and built["late"] > 0
    for y in a["passes"][-1]["periods"]:
        assert y["firmMw"] == pytest.approx(sum(k * built[name] for name, k in credit[y["period"]].items()))
        assert y["firmMw"] >= y["requiredMw"] - 1e-3


@pytest.mark.parametrize("together", [False, True])
def test_maintenance_of_the_loop_is_that_of_each_year(store: Path, together: bool) -> None:  # noqa: F811
    """Both periods use the same dates, so LT's schedule states the period; the single years keep the dates LOLE was measured with."""
    if together:
        _side_by_side(store)
    model = {**_units({2030: 1.0}), **{k: v for k, v in _sized().items() if k in ("snapshots", "loads-p_set")}}
    model["generators"][0] |= {"maintainable": True, "maintenance_duration": 24.0}
    signal, outcome = _work(store, with_outages(model, 0.1, 10), pathwayConfig=_pathway((2030, 1.0, 10.0), (2040, 0.5, 5.0), snapshotMappingMode="shared"), chainSettings={**LOOP, "loleTarget": 400})
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], START)
    assert len(seen["adequacy"]["passes"]) > 1 and seen["adequacy"]["met"]
    lt = next(m["name"] for m in run_store.list_runs() if m["chain"]["stage"] == "lt")
    assert [r["period"] for r in run_store.get_run(lt)["model"][ms.SHEET]] == [2030, 2040]
    for y in seen["periods"]["rows"]:
        assert report.compare(y["run"], START)["maintenance"]["placed"] == 1
        assert _measured_again(y["run"]) == next(x["lole"] for x in seen["adequacy"]["periods"] if x["period"] == y["period"])


def test_an_outage_of_one_period_leaves_the_others_alone() -> None:
    times = pd.DatetimeIndex(STAMPS[:48]).append(pd.DatetimeIndex(STAMPS[:48]))
    day = pd.Timestamp(STAMPS[0]).date().isoformat()
    (row,) = ms.read({ms.SHEET: [{"component": "generators", "name": "a", "start": day, "end": day, "period": 2040}]})
    share = ms.out_share([row], times, np.repeat([2030, 2040], 48))
    assert share[:48].sum() == 0 and share[48:72].sum() == 24 == share.sum()


def test_periods_that_miss_the_target_are_named(store: Path) -> None:  # noqa: F811
    """One round is not enough when the peak row fails as one block."""
    model = _years(_sized(), {2030: 0.5, 2040: 1.0})
    seen = report.compare(_work(store, with_outages(model, 0.1, 10), pathwayConfig=TWO, chainSettings={**LOOP, "maxRounds": 1})[1]["runName"], START)
    a = seen["adequacy"]
    assert a["status"] == "rounds" and not a["met"]
    (text,) = [w for w in seen["warnings"] if "reliability target" in w]
    assert all((f"{y['period']}: LOLE" in text) != y["met"] for y in a["periods"]) and "maxRounds" in text


# ── what one period hands to the next ─────────────────────────────────────────

def test_carry() -> None:
    """2030 stands for 10 years and leaves 20 a year: 200 over the later 5 + 15 years is 10 a year in each."""
    years = {2030: 10.0, 2040: 5.0, 2050: 15.0}
    rest, later = periods.carry(2030, 80.0, {2030: 100.0, 2040: 50.0, 2050: 70.0}, years)
    assert rest == pytest.approx(200) and later == pytest.approx({2040: 60, 2050: 80})
    rest, later = periods.carry(2030, 110.0, {2030: 100.0, 2040: 50.0, 2050: 70.0}, years)  # used too much: the later years get less
    assert rest == pytest.approx(-100) and later == pytest.approx({2040: 45, 2050: 65})
    assert periods.carry(2030, 100.0 + 1e-8, {2030: 100.0, 2040: 0.0}, years) == (0.0, {2040: 0.0})  # noise
    assert periods.carry(2050, 1.0, {2050: 70.0}, years) == (0.0, {})


def _stored(run: str) -> dict[int, dict[str, Any]]:
    return {r["period"]: run_store.get_run(r["run"]) for r in report.compare(run, START)["periods"]["rows"]}


def _used(run: dict[str, Any], *names: str) -> float:
    return sum(float(g.get(x) or 0.0) for g in run["result"]["outputs"]["series"]["generators-p"] for x in names)


def _set(**values: str) -> dict[str, Any]:
    return {**BASE["chainSettings"], **values}


THREE = _pathway((2030, 1.0, 10.0), (2040, 0.5, 5.0), (2050, 0.5, 15.0))


def test_unused_limits_go_to_the_later_periods(store: Path) -> None:  # noqa: F811
    """Without LT, 300,000 MWh over 30 years: 10,000 a year. 2030 has a fifth of the load and cannot use that much, so its rest over 10 years is
    spread over the 20 later years. C has its own limit of 30,000 over one year of each period, 10,000 each; a limit stated for 2030 stays there."""
    _side_by_side(store)  # the queue would allow two at a time
    model = _capped(constant=300_000.0)
    factors = {2030: 0.2, 2040: 1.0, 2050: 1.0}
    model = _years({k: [{kk: v for kk, v in r.items() if kk != "period"} for r in rows[:200]] if k in ("snapshots", "loads-p_set") else rows
                    for k, rows in model.items()}, factors)
    model["generators"][-1]["e_sum_max"] = 30_000.0
    model["global_constraints"].append({**model["global_constraints"][0], "name": "only2030", "investment_period": 2030, "constant": 100_000.0})
    signal, outcome = _work(store, model, _without_lt(), pathwayConfig=THREE, chainSettings=_set(carryLimits="on"))
    assert signal == "ok", outcome
    runs = _stored(outcome["runName"])
    caps = {p: {r["name"]: r["constant"] for r in run["model"]["global_constraints"]} for p, run in runs.items()}
    units = {p: next(g["e_sum_max"] for g in run["model"]["generators"] if g["name"] == "C") for p, run in runs.items()}
    used = {p: _used(run, "C") for p, run in runs.items()}
    assert used[2030] < 9_000
    rest = 10 * (10_000 - used[2030])
    assert caps[2030] == pytest.approx({"cap": 10_000, "only2030": 10_000}) and "only2030" not in caps[2040]
    assert caps[2040]["cap"] == pytest.approx(10_000 + rest / 20, rel=1e-5)
    assert caps[2050]["cap"] == pytest.approx(caps[2040]["cap"] + 5 * (caps[2040]["cap"] - used[2040]) / 15, rel=1e-5)
    assert units[2040] == pytest.approx(10_000 + (10_000 - used[2030]) / 2, rel=1e-5)  # no years in PyPSA's e_sum_max
    assert sum(y * used[p] for p, y in ((2030, 10), (2040, 5), (2050, 15))) <= 300_000 * (1 + 1e-5) and used[2040] > 10_100
    notes = {p: " ".join(run["result"]["narrative"]) for p, run in runs.items()}
    assert "one after the other" in notes[2030] and "first one" in notes[2030]
    assert f"Left by 2030 for all later years together: cap {rest:+.6g} MWh" in notes[2040] and "C-e_sum_max +" in notes[2040] and "only2030" not in notes[2040].split("Left by")[1]


def test_the_end_level_is_the_next_start_level(store: Path) -> None:  # noqa: F811
    """The reservoir starts 2030 with 10,000 MWh and has no inflow: 2040 gets what is left. LT carries the level too, so it stays a lower bound."""
    model = _years(_model(reservoir=True), {2030: 1.0, 2040: 1.0})
    signal, outcome = _work(store, model, pathwayConfig=TWO, chainSettings=_set(carryStorage="on"))
    assert signal == "ok", outcome
    runs = _stored(outcome["runName"])
    left = {s["name"]: s["level"] for s in runs[2030]["result"][pathway.HAND_OVER]["storage"]}
    row = next(r for sheet in ("storage_units", "stores") for r in runs[2040]["model"].get(sheet) or [])
    key = "state_of_charge_initial" if "state_of_charge_initial" in row else "e_initial"
    assert row[key] == left[row["name"]] and row[key] < 10_000
    note = next(x for x in runs[2040]["result"]["narrative"] if "Storage levels at the end of 2030" in x)
    assert f"{row['name']} {round(row[key], 6) + 0.0:.6g} MWh" in note and "Left by" not in note
    years = report.compare(outcome["runName"], START)["periods"]
    assert years["total"] >= years["ltCost"] * (1 - 1e-6) and years["ltCost"] > 900_000 * 1.01


def test_a_storage_that_ends_before_the_next_period_hands_nothing_over() -> None:
    given = [{"period": 2030, "years": 1.0, "limits": {}, "energy": {}, "gone": []}, {"period": 2031, "years": 1.0, "limits": {}, "energy": {}, "gone": [["stores", "old"]]}]
    left = {"limits": [], "storage": [{"sheet": "stores", "name": x, "level": 5.0, "unit": "MWh"} for x in ("old", "both")]}
    pathway.pass_on({}, given, 0, {pathway.HAND_OVER: left}, settings.to_settings({"carryStorage": "on"}))
    assert given[1]["start"] == {"stores": {"both": 5.0}} and given[1]["received"]["limits"] is None


def test_a_failing_period_stops_those_that_need_its_hand_over(store: Path) -> None:  # noqa: F811
    model = _built()
    model["loads-p_set"][1]["L"] *= 10
    signal, outcome = _work(store, model, pathwayConfig=TWO, chainSettings=_set(carryLimits="on"))
    assert signal == "err" and outcome["error"].startswith("Period 2030: ST 2030: ")
    assert "later period(s) 2040 were not solved" in outcome["error"] and report.listed() == []


def test_without_a_hand_over_nothing_is_passed(store: Path) -> None:  # noqa: F811
    run = _work(store, _capped(constant=300_000.0), _without_lt(), pathwayConfig=TWO)[1]["runName"]
    assert _constants(run) == pytest.approx({2030: 20_000, 2040: 20_000})
    for stored in _stored(run).values():
        assert stored["result"][pathway.HAND_OVER] is None and "received" not in stored["options"]["chainRun"]
        assert not any("one after the other, whatever" in x for x in stored["result"]["narrative"])
