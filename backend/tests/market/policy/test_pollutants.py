"""Pollutants other than CO2, against cases solved by hand (docs/ALGORITHM.md, "Pollutants").

The model of the hand cases: one bus, one hour that stands for a year of 8760 h, load 100 MW, two generators of 150 MW.

* ``coal``: 20 per MWh, efficiency 0.4, 2 kg SOx per MWh of fuel -> 0.002 / 0.4 = 0.005 t per MWh of electricity
* ``gas``: 50 per MWh, efficiency 0.5, 0.5 kg SOx per MWh of fuel -> 0.001 t per MWh of electricity
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.hook_registry import module_hooks
from backend.app.session import model_store, session_store
from backend.app.main import app
from backend.run.engine.emission_charges import pollutants
from backend.results.results.analytics.assets.details import derive_asset_details
from backend.market.structure.stages.chain import plans
from backend.market.structure.stages.chain import paths
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.from_outputs import derive_imported_result
from backend.run.engine.results.run_statistics import run_statistics
from backend.run.engine.results.statistics_query import network_from_outputs
from backend.tests.market.policy import test_co2_only_baseline as co2

H = 8760.0
SCENARIO = {"carbonPrice": 0.0, "discountRate": 0.0}
FACTORS = [
    {"pollutant": "SOx", "carrier": "coal", "factor": 2.0, "unit": "kg/MWh_fuel"},
    {"pollutant": "SOx", "carrier": "gas", "factor": 0.5, "unit": "kg/MWh_fuel"},
]


def two(pollutant: dict[str, Any] | None = None, **sheets: Any) -> dict[str, Any]:
    return {
        "snapshots": [{"snapshot": "2030-01-01T00:00:00", "objective": H, "generators": H, "stores": H}],
        "buses": [{"name": "b"}],
        "carriers": [{"name": "coal", "co2_emissions": 0.34}, {"name": "gas", "co2_emissions": 0.2}],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [
            {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 150, "marginal_cost": 20, "efficiency": 0.4, "owner": "A"},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 150, "marginal_cost": 50, "efficiency": 0.5, "owner": "B"},
        ],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
        "RAGNAROK_Pollutants": [{"name": "SOx", **(pollutant or {})}],
        "RAGNAROK_EmissionFactors": FACTORS,
        **sheets,
    }


def run(model: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return run_pypsa(model, {**SCENARIO, **(scenario or {})}, {"enableLoadShedding": False, **options})


def block(result: dict[str, Any], name: str = "SOx") -> dict[str, Any]:
    return next(p for p in result["pollutants"]["pollutants"] if p["name"] == name)


def energy(result: dict[str, Any]) -> dict[str, float]:
    return {r["name"]: r["value"] for r in result["generatorEnergy"]}


def costs(result: dict[str, Any]) -> dict[str, float]:
    return {r["label"]: r["value"] for r in result["costBreakdown"]}


def close(got: float, want: float) -> None:
    np.testing.assert_allclose(got, want, rtol=1e-6, atol=1e-6)


# ── by hand ──────────────────────────────────────────────────────────────────


def test_a_price_turns_the_order_where_the_hand_calculation_says() -> None:
    """20 + 0.005 P = 50 + 0.001 P  ->  P = 7500 per t. Below it coal runs, above it gas."""
    below = run(two({"price": 7000.0}))
    assert energy(below) == {"coal": pytest.approx(100 * H)}
    close(block(below)["tonnes"], 0.005 * 100 * H)
    close(block(below)["cost"], 7000 * 0.005 * 100 * H)
    assert costs(below)["SOx cost"] == round(7000 * 0.005 * 100 * H)
    close(below["systemPriceSeries"][0]["value"], 20 + 0.005 * 7000)
    above = run(two({"price": 8000.0}))
    assert energy(above) == {"gas": pytest.approx(100 * H)}
    close(block(above)["tonnes"], 0.001 * 100 * H)
    close(above["systemPriceSeries"][0]["value"], 50 + 0.001 * 8000)


def test_a_yearly_limit_gives_the_dispatch_and_the_shadow_price_by_hand() -> None:
    """0.005 c + 0.001 (100 - c) = L / 8760 with L = 0.003 * 100 * 8760  ->  c = 50 MW; price = (50 - 20) / (0.005 - 0.001) = 7500 per t."""
    limit = 0.003 * 100 * H
    result = run(two({"limit": limit}))
    assert energy(result) == {"coal": pytest.approx(50 * H), "gas": pytest.approx(50 * H)}
    [row] = block(result)["limits"]
    close(row["limit"], limit)
    close(row["used"], limit)
    close(row["shadowPrice"], 7500.0)
    assert row["binding"] and row["year"] == 2030
    assert block(result)["cost"] == 0.0


def test_a_run_that_solves_twice_reports_the_price_of_the_last_solve() -> None:
    [row] = block(run(two({"limit": 0.003 * 100 * H}), twoStage={"enabled": True}))["limits"]
    close(row["shadowPrice"], 7500.0)
    assert row["windows"] == []


def test_unit_commitment_has_no_shadow_price() -> None:
    model = two({"limit": 0.003 * 100 * H})
    model["generators"][0].update(committable=True, p_min_pu=0.1)
    [row] = block(run(model))["limits"]
    assert row["shadowPrice"] is None and row["binding"]


def test_a_limit_that_is_not_reached_costs_nothing() -> None:
    [row] = block(run(two({"limit": 1e6})))["limits"]
    close(row["shadowPrice"], 0.0)
    assert not row["binding"]


def test_abatement_by_hand() -> None:
    """Scrubber on coal: removes 90 %, costs 3 per MWh, uses 4 % of the output.
    eta' = 0.4 * 0.96 = 0.384; rate = 0.1 * 0.002 / 0.384; the price that turns the order: 23 + P r = 50 + 0.001 P -> P = 27 / (r - 0.001) < 0: never."""
    scrubber = [{"equipment": "scrubber", "carrier": "coal", "pollutant": "SOx", "removal": 0.9, "variable_cost": 3.0, "efficiency_loss": 0.04}]
    result = run(two({"price": 8000.0}, RAGNAROK_Abatement=scrubber), {"carbonPrice": 10.0})
    rate, full = 0.1 * 0.002 / 0.384, 0.002 / 0.384
    assert energy(result) == {"coal": pytest.approx(100 * H)}
    close(block(result)["tonnes"], rate * 100 * H)
    close(block(result)["removed"], (full - rate) * 100 * H)
    close(block(result)["cost"], 8000 * rate * 100 * H)
    close(result["systemPriceSeries"][0]["value"], 20 + 3 + 8000 * rate + 10 * 0.34 / 0.384)
    [unit] = result["pollutants"]["abatement"]
    close(unit["cost"], 3 * 100 * H)
    assert costs(result)["Abatement variable cost"] == round(3 * 100 * H)
    close(block(result, "CO2")["tonnes"], 0.34 / 0.384 * 100 * H)  # the lost efficiency raises CO2 too
    close(result["emissionsBreakdown"]["totalTco2"], 0.34 / 0.384 * 100 * H)


def test_the_efficiency_loss_raises_the_fuel_cost_of_the_fuel_costs_module() -> None:
    model = two(RAGNAROK_Abatement=[{"equipment": "scrubber", "generator": "coal", "pollutant": "SOx", "removal": 0.9, "efficiency_loss": 0.04}])
    model["carriers"][0]["fuel_cost_thermal"] = 8.0
    result = run(model)
    close(result["systemPriceSeries"][0]["value"], 8.0 / 0.384)


def test_two_units_of_equipment_multiply() -> None:
    model = two(RAGNAROK_Abatement=[
        {"equipment": "a", "carrier": "coal", "pollutant": "SOx", "removal": 0.5, "variable_cost": 1.0},
        {"equipment": "b", "generator": "coal", "pollutant": "SOx", "removal": 0.5, "variable_cost": 2.0}])
    result = run(model)
    close(block(result)["tonnes"], 0.25 * 0.005 * 100 * H)
    assert sum(e["cost"] for e in result["pollutants"]["abatement"]) == pytest.approx(3 * 100 * H)


def test_a_factor_per_mwh_of_electricity_is_stated_without_the_equipment() -> None:
    """5 kg per MWh at 40 %. With 4 % of the output lost, one delivered MWh took 1/0.96 MWh of the old output."""
    factors = [{"pollutant": "SOx", "generator": "coal", "factor": 5.0, "unit": "kg/MWh_electric"}, FACTORS[1]]
    scrubber = [{"equipment": "s", "generator": "coal", "pollutant": "SOx", "removal": 0.9, "efficiency_loss": 0.04}]
    result = run(two(RAGNAROK_EmissionFactors=factors, RAGNAROK_Abatement=scrubber))
    close(block(result)["tonnes"], 0.1 * 0.002 / 0.384 * 100 * H)


@pytest.mark.parametrize("unit, factor", [("g/MWh_fuel", 2000.0), ("kg/MWh_fuel", 2.0), ("t/MWh_fuel", 0.002), ("g/MWh_electric", 5000.0), ("t/MWh_electric", 0.005)])
def test_every_unit_means_the_same_emission(unit: str, factor: float) -> None:
    rules = pollutants.read_rules(two(RAGNAROK_EmissionFactors=[{"pollutant": "SOx", "carrier": "coal", "factor": factor, "unit": unit}]))
    [f] = rules.factors
    close(f.tonnes / (0.4 if f.basis == "fuel" else 1.0), 0.005)


# ── what is not known ────────────────────────────────────────────────────────


def test_a_generator_without_a_factor_is_named_and_never_counted_as_zero() -> None:
    blank = [FACTORS[0], {"pollutant": "SOx", "carrier": "gas", "unit": "kg/MWh_fuel"}]
    result = run(two({"price": 8000.0}, RAGNAROK_EmissionFactors=blank))
    assert block(result)["notCounted"] == [{"name": "gas", "carrier": "gas"}]
    assert [u["name"] for u in block(result)["byGenerator"]] == ["coal"]
    assert any("Not counted, no factor given: gas" in n for n in result["narrative"])
    zero = [FACTORS[0], {**blank[1], "factor": 0.0}]
    assert block(run(two(RAGNAROK_EmissionFactors=zero)))["notCounted"] == []


def test_the_value_of_a_generator_replaces_that_of_its_carrier() -> None:
    own = [*FACTORS, {"pollutant": "SOx", "generator": "coal", "factor": 1.0, "unit": "kg/MWh_fuel"}]
    close(block(run(two(RAGNAROK_EmissionFactors=own)))["tonnes"], 0.0025 * 100 * H)


def test_without_the_sheets_the_result_has_no_pollutants() -> None:
    model = {k: v for k, v in two().items() if k not in pollutants.SHEETS}
    assert run(model)["pollutants"] is None


# ── entries that stop the run ────────────────────────────────────────────────

BAD = {
    "both targets": ("RAGNAROK_EmissionFactors", [{"pollutant": "SOx", "carrier": "coal", "generator": "coal", "factor": 1, "unit": "kg/MWh_fuel"}], "not both"),
    "no target": ("RAGNAROK_EmissionFactors", [{"pollutant": "SOx", "factor": 1, "unit": "kg/MWh_fuel"}], "one of the two is needed"),
    "no unit": ("RAGNAROK_EmissionFactors", [{"pollutant": "SOx", "carrier": "coal", "factor": 1}], "unit is blank"),
    "unknown unit": ("RAGNAROK_EmissionFactors", [{"pollutant": "SOx", "carrier": "coal", "factor": 1, "unit": "kg/MWh"}], "is not known"),
    "text": ("RAGNAROK_EmissionFactors", [{"pollutant": "SOx", "carrier": "coal", "factor": "high", "unit": "kg/MWh_fuel"}], "'high' is not a number"),
    "twice": ("RAGNAROK_EmissionFactors", [FACTORS[0], FACTORS[0]], "stated twice"),
    "typing error": ("RAGNAROK_EmissionFactors", [{**FACTORS[0], "pollutant": "SO"}], "'SO' has no row"),
    "unknown carrier": ("RAGNAROK_EmissionFactors", [{**FACTORS[0], "carrier": "cole"}], "no carrier 'cole'"),
    "co2": ("RAGNAROK_Pollutants", [{"name": "CO2", "price": 5}], "CO2 has its own places"),
    "same year twice": ("RAGNAROK_Pollutants", [{"name": "SOx", "price": 1}, {"name": "SOx", "price": 2}], "already has a row"),
    "bad year": ("RAGNAROK_Pollutants", [{"name": "SOx", "year": "soon", "price": 1}], "is not a year"),
    "percent": ("RAGNAROK_Abatement", [{"equipment": "s", "carrier": "coal", "pollutant": "SOx", "removal": 90}], "0.9 is 90 %"),
    "no removal": ("RAGNAROK_Abatement", [{"equipment": "s", "carrier": "coal", "pollutant": "SOx"}], "no removal"),
    "whole output": ("RAGNAROK_Abatement", [{"equipment": "s", "carrier": "coal", "pollutant": "SOx", "removal": 1, "efficiency_loss": 1}], "less than 1"),
}


@pytest.mark.parametrize("case", BAD)
def test_a_wrong_entry_stops_the_run_and_says_why(case: str) -> None:
    sheet, rows, reason = BAD[case]
    with pytest.raises(HTTPException) as stopped:
        run(two(**{sheet: rows}))
    assert stopped.value.status_code == 400 and reason in str(stopped.value.detail) and sheet in str(stopped.value.detail)


def test_two_costs_for_one_equipment_contradict() -> None:
    rows = [{"equipment": "s", "carrier": "coal", "pollutant": p, "removal": 0.5, "variable_cost": c} for p, c in (("SOx", 1.0), ("dust", 2.0))]
    with pytest.raises(ValueError, match="another row of s on carrier 'coal' says 1"):
        pollutants.read_rules(two(RAGNAROK_Pollutants=[{"name": "SOx"}, {"name": "dust"}], RAGNAROK_Abatement=rows))


def test_negative_pollutant_price_and_abatement_cost_are_accepted_with_sign_and_note() -> None:
    model = two({"price": -50.0}, RAGNAROK_Abatement=[{"equipment": "s", "carrier": "coal", "pollutant": "SOx", "removal": 0.5, "variable_cost": -2.0}])
    res = run(model)
    sox = next(p for p in res["pollutants"]["pollutants"] if p["name"] == "SOx")
    assert sox["cost"] < 0
    assert any("negative price" in n.lower() for n in res["narrative"])
    assert any("negative variable cost" in n.lower() for n in res["narrative"])


def test_a_limit_is_refused_where_it_could_not_be_kept() -> None:
    model = two({"limit": 100.0})
    with pytest.raises(HTTPException, match="cannot be kept in near-optimal"):
        run(model, mgaConfig={"enabled": True, "slack": 0.05})
    model["generators-efficiency"] = [{"snapshot": "2030-01-01T00:00:00", "coal": 0.4}, {"snapshot": "2030-01-01T01:00:00", "coal": 0.3}]
    model["snapshots"] = [{"snapshot": r["snapshot"]} for r in model["generators-efficiency"]]
    with pytest.raises(HTTPException, match="efficiency that changes over time"):
        run(model)


# ── the same limit on CO2 and on SOx gives the same run ──────────────────────
# SOx gets the CO2 factors (t per MWh of fuel) and the CO2 limit, so each run must repeat the CO2 run (test_co2_only_baseline).

LIKE_CO2 = [{"pollutant": "SOx", "carrier": c, "factor": f, "unit": "t/MWh_fuel"} for c, f in (("gas", 0.2), ("oil", 0.3))]


def _as_sox(limit_per_year: float | None = None, **price: float) -> dict[str, Any]:
    row = {"name": "SOx", **price, **({} if limit_per_year is None else {"limit": limit_per_year})}
    return co2.model(RAGNAROK_Pollutants=[row], RAGNAROK_EmissionFactors=LIKE_CO2)


def _same(sox: dict[str, Any], other: dict[str, Any]) -> None:
    assert energy(sox) == pytest.approx(energy(other), rel=1e-7, abs=1e-6)
    close(block(sox)["tonnes"], other["emissionsBreakdown"]["totalTco2"])
    assert costs(sox)["Fuel cost"] == costs(other)["Fuel cost"]


def test_single_run_repeats_the_co2_limit() -> None:
    result, other = co2._run(_as_sox(1_350.0 * H / 48)), co2.CASES["yearly_limit"]()
    _same(result, other)
    [row] = block(result)["limits"]
    close(row["shadowPrice"], 180.0)
    close(other["co2Shadow"]["shadow_price"], 180.0)


def test_rolling_run_repeats_the_co2_limit_and_gives_a_price_per_window() -> None:
    result, other = co2._run(_as_sox(1_800.0 * H / 48, price=10.0), **co2.ROLLING), co2.CASES["yearly_limit_rolling"]()
    _same(result, other)
    [row] = block(result)["limits"]
    assert len(row["windows"]) == 3 and row["shadowPrice"] is None
    assert max(w["price"] for w in row["windows"]) > 1.0 and row["used"] <= row["limit"] * (1 + 1e-9)
    close(block(result)["cost"], 10.0 * block(result)["tonnes"])


def test_price_repeats_the_carbon_price() -> None:
    _same(co2._run(_as_sox(price=35.0)), co2.CASES["price"]())


def test_scenarios_repeat_the_carbon_price() -> None:
    override = {"sheet": "generators", "attribute": "marginal_cost", "scope": "carrier", "scope_value": "gas", "op": "multiply", "value": 2}
    config = {"enabled": True, "scenarios": [{"name": "base", "weight": 0.6, "overrides": []}, {"name": "dear", "weight": 0.4, "overrides": [override]}]}
    result, other = co2._run(_as_sox(price=40.0), stochasticConfig=config), co2.CASES["stochastic"]()
    _same(result, other)
    mine, theirs = result["stochastic"]["scenarios"], other["stochastic"]["scenarios"]
    assert [s["totalOperatingCost"] for s in mine] == pytest.approx([s["totalOperatingCost"] for s in theirs], rel=1e-7)


def test_mt_plan_and_st_repeat_the_co2_limit() -> None:
    model = _as_sox(1_350.0 * H / 48)
    data = module_hooks.run_submit({
        "model": model, "scenario": dict(SCENARIO),
        "options": {"snapshotStart": 0, "snapshotCount": 48, "snapshotWeight": 1.0, "enableLoadShedding": False, "chainStage": {"kind": "dispatch"},
                    "chainSettings": {"stepHours": 4}, "rollingConfig": {"enabled": True, "horizonHours": 24, "overlapHours": 0}},
    })
    mt, other = run_pypsa(data["model"], data["scenario"], data["options"]), co2.CASES["chain_stages"]()
    rows, theirs = mt["chainPlan"]["rows"], other["mt"]["chainPlan"]["rows"]
    assert {(r["name"], r["unit"]) for r in rows} == {("SOx limit 2030", "t SOx")}
    for key in ("value", "price"):
        np.testing.assert_allclose([r[key] for r in rows], [r[key] for r in theirs], rtol=1e-6, atol=1e-6)
    assert [c["name"] for c in plans.candidates(model)[paths.LIMIT]] == ["SOx limit 2030"]
    st = co2._run({**model, paths.SHEET: rows}, rollingConfig={"enabled": True, "horizonHours": 24, "overlapHours": 0})
    _same(st, other["st"])


def test_calendar_years_keep_their_own_limit() -> None:
    """One hour of 2030 and one of 2031, each standing for a year; the limit falls from 0.004 to 0.002 t per MWh of load."""
    model = two()
    model["snapshots"] = [{**model["snapshots"][0], "snapshot": f"{y}-01-01T00:00:00"} for y in (2030, 2031)]
    model["RAGNAROK_Pollutants"] = [{"name": "SOx", "limit": 0.4 * H}, {"name": "SOx", "year": 2031, "limit": 0.2 * H}]
    first, second = block(run(model))["limits"]
    assert (first["year"], second["year"]) == (2030, 2031)
    close(first["used"], 0.4 * H)
    close(second["used"], 0.2 * H)
    close(first["shadowPrice"], 7500.0)


def test_a_pathway_keeps_one_limit_per_period_and_its_price_in_money_of_the_period() -> None:
    model = two()
    model["snapshots"] = [{**model["snapshots"][0], "period": p} for p in (2030, 2040)]
    model["RAGNAROK_Pollutants"] = [{"name": "SOx", "limit": 0.4 * H}, {"name": "SOx", "year": 2040, "limit": 0.2 * H, "price": 100.0}]
    periods = [{"period": 2030, "objectiveWeight": 1.0, "yearsWeight": 10.0}, {"period": 2040, "objectiveWeight": 0.5, "yearsWeight": 5.0}]
    result = run(model, pathwayConfig={"enabled": True, "periods": periods, "snapshotMappingMode": "explicit_period_column"})
    first, second = block(result)["limits"]
    close(first["used"], 0.4 * H)
    close(second["used"], 0.2 * H)
    close(first["shadowPrice"], 7500.0)
    close(second["shadowPrice"], 7400.0)  # the price of 100 already does a part
    close(block(result)["tonnes"], 0.4 * H * 10 + 0.2 * H * 5)
    close(block(result)["cost"], 100 * 0.2 * H * 0.5)


# ── API ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def api(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path)
    model_store.save_model("p", {k: v for k, v in two().items() if k not in pollutants.SHEETS})
    return TestClient(app)


def _set(api: TestClient, status: int = 200, **body: Any) -> dict[str, Any]:
    reply = api.post("/api/pollutants/set", json={"sessionId": "p", **body})
    assert reply.status_code == status, reply.text
    return reply.json()


def test_api_changes_one_row_at_a_time_and_shows_what_a_run_uses(api: TestClient) -> None:
    empty = api.get("/api/pollutants", params={"session_id": "p"}).json()
    assert empty["pollutants"] == [] and empty["problem"] is None and "kg/MWh_fuel" in empty["units"]
    _set(api, pollutants=[{"name": "SOx", "limit": H}], factors=[FACTORS[0]])
    out = _set(api, pollutants=[{"name": "SOx", "price": 5}], abatement=[{"equipment": "s", "carrier": "coal", "pollutant": "SOx", "removal": 0.9}])
    assert out["pollutants"] == [{"name": "SOx", "limit": H, "price": 5}]
    [seen] = api.post("/api/pollutants/preview", json={"sessionId": "p"}).json()["pollutants"]
    assert seen["notCounted"] == ["gas"] and seen["generators"][0]["name"] == "coal"
    close(seen["generators"][0]["kgPerMwh"], 0.5)
    close(seen["generators"][0]["removedKgPerMwh"], 4.5)
    close(seen["horizonLimits"][0]["tonnes"], H)
    assert _set(api, abatement=[{"equipment": "s", "carrier": "coal", "pollutant": "SOx", "remove": True}])["abatement"] == []
    assert _set(api, replace=True, pollutants=[], factors=[])["pollutants"] == []


@pytest.mark.parametrize("body, reason", [
    ({"factors": [{**FACTORS[0], "carrier": "cole"}]}, "no carrier 'cole'"),
    ({"factors": [{**FACTORS[0], "unit": "lb/MWh"}]}, "is not known"),
    ({"factors": [{"pollutant": "SOx", "carrier": "gas", "remove": True}]}, "to remove"),
])
def test_api_refuses_a_wrong_row_and_writes_nothing(api: TestClient, body: dict[str, Any], reason: str) -> None:
    before = _set(api, pollutants=[{"name": "SOx"}], factors=[])
    assert reason in _set(api, 400, **body)["detail"]
    after = api.get("/api/pollutants", params={"session_id": "p"}).json()
    assert after["factors"] == before["factors"] == []


# ── a stored run read again, and the company statement ───────────────────────


def test_a_run_read_back_from_its_outputs_gives_the_same_figures() -> None:
    scrubber = [{"equipment": "s", "carrier": "coal", "pollutant": "SOx", "removal": 0.5, "variable_cost": 3.0, "efficiency_loss": 0.04}]
    model, scenario = two({"price": 500.0, "limit": 0.0025 * 100 * H}, RAGNAROK_Abatement=scrubber), {**SCENARIO, "carbonPrice": 10.0}
    options = {"enableLoadShedding": False}
    first = run_pypsa(model, scenario, options)
    again = derive_imported_result(model, scenario, options, first["outputs"])
    for name in ("CO2", "SOx"):
        a, b = block(first, name), block(again, name)
        for key in ("tonnes", "removed", "cost"):
            close(b[key], a[key])
    assert block(again)["limits"][0]["shadowPrice"] is None and block(again)["limits"][0]["binding"]  # stored outputs have no dual
    stats = run_statistics(network_from_outputs(model, scenario, options, first["outputs"]))["generators"]
    assert sum(g["pollutantCost"] for g in stats.values()) == pytest.approx(block(first)["cost"] + first["pollutants"]["abatement"][0]["cost"])
    assert sum(g["emissionsTco2"] for g in stats.values()) == pytest.approx(block(first, "CO2")["tonnes"])
    detail = derive_asset_details(model, first["outputs"], "$")["generators"]["coal"]
    series = sum(p["emissions"] for p in detail["emissionsSeries"]) * H
    assert series == pytest.approx(next(g["tonnes"] for g in block(first, "CO2")["byGenerator"] if g["name"] == "coal"))


def test_the_company_statement_has_the_charges_as_a_cost_of_the_owner() -> None:
    result = run(two({"price": 100.0}))
    owner = next(c for c in result["companyStatement"]["companies"] if c["company"] == "A")
    close(owner["pollutantCost"], 100 * 0.005 * 100 * H)
    close(owner["variableCost"], owner["pollutantCost"] + owner["fuelVomCost"] + owner["carbonCost"])


def test_the_rules_are_saved_in_the_project_and_come_back(api: TestClient) -> None:
    scrubber = {"equipment": "s", "carrier": "coal", "pollutant": "SOx", "removal": 0.9}
    _set(api, pollutants=[{"name": "SOx", "price": 5}, {"name": "SOx", "year": 2035, "limit": 7.5}], factors=FACTORS, abatement=[scrubber])
    saved = api.get("/api/project-file", params={"session_id": "p"})
    assert api.post("/api/project-file", params={"session_id": "q"}, files={"file": ("x.db", saved.content)}).status_code == 200
    back, model = (pollutants.read_rules(model_store.load_full_model(s)) for s in ("q", "p"))
    assert back == model and back is not None and back.pollutants[0].limits == ((2035, 7.5),)
