"""What the market functions ask for, as the MCP tools say it: the same words as the run and the routes.

The real client talks to the real app through an ASGI transport, on the smallest models of the function checks (1 bus, 1 generator, 1 load, 1 snapshot). A dry run
solves nothing. The cases are those of ``backend/tests/market/**/test_function_checks*.py``.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.app.exchange import Tables
from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokAPIError, RagnarokClient
from backend.mcp.tools.analysis import studies
from backend.mcp.tools.market import fuel_costs, market_rules
from backend.mcp.tools.policy import annual_budgets, carbon_pricing, control_panel, emissions
from backend.mcp.tools.run import queue
from backend.mcp.tools.structure import chain, market_clock, market_dispatch, market_price_outlook
from backend.results.results.history import run_store
from backend.tests._market_checks import ETA, RATE, Function, model, refused, run
from backend.tests._market_run_checks import PROJECT, YEAR, invests, project
from backend.tests.market.market import test_function_checks as market_cases
from backend.tests.market.market import test_function_checks_companies as company_cases
from backend.tests.market.policy import test_function_checks as policy_cases
from backend.tests.market.structure import test_function_checks as chain_cases

SID = "test-mcp-market-checks"
P = "RAGNAROK_Sim"


@pytest.fixture(autouse=True)
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[RagnarokClient]:
    """The MCP client on the app in this process, with a folder of its own."""
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    made = RagnarokClient(Config("http://test", SID, 30.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", made)
    try:
        yield made
    finally:
        model_store.clear(SID)
        asyncio.run(made.aclose())


def load(given: dict[str, Any]) -> None:
    model_store.save_model(SID, given, filename="case.xlsx", scenario_name="")


def window(given: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    return {"snapshotStart": 0, "snapshotCount": len(given["snapshots"]), "enableLoadShedding": False, **options}


def dry(given: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any]) -> Any:
    """``submit_solve`` as a dry run on a loaded model."""
    load(given)
    return asyncio.run(queue.submit_solve(scenario={"discountRate": RATE, **scenario}, options=window(given, {**options, "dryRun": True}), confirm=True))


def said_by_tool(given: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any]) -> str:
    with pytest.raises(RagnarokAPIError) as stopped:
        dry(given, scenario, options)
    assert stopped.value.status == 400
    return str(stopped.value.detail).removeprefix("Dry run: ")


# ── submit_solve and preview_chain ───────────────────────────────────────────

CASES: list[tuple[Function, str]] = [
    *((market_cases.BY_NAME[name], f"options.marketSimConfig.{key}") for name, key in (
        ("market simulation, short of supply", "voll"), ("market simulation, storage", "chargeQuantile"), ("auction, short of supply", "voll"), ("auction, short in one zone", "voll"))),
    *((chain_cases.CHAIN_OF[name], path) for name, path in (
        ("chain reliability target in energy", "options.chainSettings.eueTarget"), ("chain inflow scenarios", "sheets.RAGNAROK_InflowScenarios.0.name"))),
    (chain_cases.ORDINARY_OF["stochastic"], "options.stochasticConfig.scenarios.0.weight"),
]


def preview(given: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    load(given)
    return asyncio.run(chain.preview_chain(options["chainRun"], {"discountRate": RATE}, window(given, {k: v for k, v in options.items() if k != "chainRun"})))


@pytest.mark.parametrize(("function", "path"), [pytest.param(f, p, id=f.name) for f, p in CASES])
def test_submit_solve_and_preview_chain_name_the_missing_value_as_the_run_does(function: Function, path: str) -> None:
    (given, scenario), options = function.without(path)
    by_run = refused(run, given, scenario, **options)
    assert said_by_tool(given, scenario, options) == by_run
    if "chainRun" in options:
        seen = preview(given, options)
        assert not seen["canRun"] and seen["problem"] == by_run


def test_an_overnight_cost_without_a_discount_rate_is_said_by_submit_solve_and_preview_chain() -> None:
    given, options = model(chain_cases.OVERNIGHT, chain_cases.SPAN), chain_cases.chained()
    expected = refused(run, given)
    assert "discount_rate" in expected
    assert said_by_tool(given, {}, {}) == said_by_tool(given, {}, options) == expected
    seen = preview(given, options)
    assert not seen["canRun"] and seen["problem"] == expected


def test_get_built_chain_paths_has_a_plan_to_the_end_of_a_run_that_is_one_step_of_mt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Two hours and a step of 3 h: the plan ended an hour after its start, and ST refused it."""
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    units = chain_cases.TWO_OWNED[0] | {"e_sum_max": 50.0}, chain_cases.TWO_OWNED[1]
    _, said = chain_cases.chain(model(None, 2, generators=list(units)), **chain_cases.chained(stepHours=3))
    built = asyncio.run(chain.get_built_chain_paths(said["mtRun"], rows=True))
    last = built["paths"][0]["rows"][-1]
    assert last["time"] == "2030-01-01T02:00:00" and last["value"] == pytest.approx(50.0)


# ── fuel costs ───────────────────────────────────────────────────────────────


def test_get_fuel_costs_counts_an_empty_efficiency_as_1_and_says_so() -> None:
    load(model({"efficiency": None}, **market_cases.GAS))
    seen = asyncio.run(fuel_costs.get_fuel_costs())
    assert seen["units"][0]["marginalCost"]["newMean"] == pytest.approx(market_cases.FUEL, rel=1e-9)
    assert "no efficiency is stated for Generator g" in json.dumps(seen["notes"])
    assert dry(model({"efficiency": None}, **market_cases.GAS), {}, {})["status"] == "checked"


def test_get_fuel_costs_refuses_an_efficiency_of_0_as_the_run_does() -> None:
    given = model({"efficiency": 0}, **market_cases.GAS)
    load(given)
    with pytest.raises(RagnarokAPIError) as stopped:
        asyncio.run(fuel_costs.get_fuel_costs())
    said = refused(run, given)
    assert said.endswith(str(stopped.value.detail)) and said == said_by_tool(given, {}, {})


def test_a_scenario_fuel_price_that_changes_nothing_is_a_note_of_the_dry_run() -> None:
    row = {"sheet": "carriers", "scopeType": "name", "scopeValue": "gas", "attribute": "fuel_price", "operation": "multiply", "value": 2.0}
    options = {"stochasticConfig": {"enabled": True, "scenarios": [{"name": "low", "weight": 0.5, "overrides": []}, {"name": "high", "weight": 0.5, "overrides": [row]}]}}
    assert "fuel_price overrides change nothing" in json.dumps(dry(model(), {}, options))


def test_a_column_or_a_unit_that_does_not_exist_is_not_stored() -> None:
    load(model())
    for ask, words in (
        (lambda: emissions.set_pollutants(pollutants=[{"name": "SOx", "prise": 1}], confirm=True), "unknown column prise"),
        (lambda: fuel_costs.set_fuel_contracts([{"name": "c", "carrier": "gas", "price": 1, "quantty": 1}], confirm=True), "unknown column quantty"),
        (lambda: annual_budgets.set_annual_budget("generators", "zz", "e_sum_max", 5.0, confirm=True), "no row 'zz' in generators"),
        (lambda: control_panel.get_column_values("generators", "zz"), "no column 'zz'"),
    ):
        with pytest.raises(RagnarokAPIError) as stopped:
            asyncio.run(ask())
        assert words in str(stopped.value.detail)


def test_a_carbon_curve_keeps_its_months_and_a_wrong_one_is_refused() -> None:
    load(model())
    rows = [{"year": 2030, "month": 7, "price": 9.0}, {"year": 2030, "price": 5.0}]
    asyncio.run(carbon_pricing.set_carbon_schedule("s", rows, confirm=True))
    kept = asyncio.run(server.get_client().list_carbon_schedules())["schedules"][0]["schedule"]
    assert [(r.get("month"), r["price"]) for r in kept] == [(None, 5.0), (7, 9.0)]
    twice = [{"year": 2030, "price": 5.0}, {"year": 2030, "price": 6.0}]
    for ask in (lambda: carbon_pricing.set_carbon_schedule("t", twice, confirm=True), lambda: carbon_pricing.get_carbon_price(schedule=twice),
                lambda: carbon_pricing.set_carbon_price("a", 5.0, schedule=twice, confirm=True)):
        with pytest.raises(RagnarokAPIError, match="both start in 2030"):
            asyncio.run(ask())


# ── the check of a market run ────────────────────────────────────────────────


def market_check(sheets: Tables, settings: dict[str, Any]) -> dict[str, Any]:
    """``check_market_inputs`` on a loaded project; a start is refused with the same problems."""
    load(sheets)
    found = asyncio.run(market_clock.check_market_inputs(settings))
    if found["problems"]:
        with pytest.raises(RagnarokAPIError) as stopped:
            asyncio.run(market_clock.start_market_run(settings=settings, confirm=True))
        assert str(stopped.value.detail).split("\n") == found["problems"]
    return found


def test_check_market_inputs_names_the_sheet_and_the_column() -> None:
    function = company_cases.BY_NAME["loan"]
    for sheet, column in ((f"{P}Finance", "dscr"), (f"{P}Projects", "capex")):
        found = market_check(function.without(sheet, 0, column), function.settled())
        assert [t for t in found["problems"] if sheet in t and column in t], found["problems"]


def test_check_market_inputs_asks_no_terms_of_a_loan_that_is_not_taken() -> None:
    assert market_check(project(**invests()), company_cases.BY_NAME["project finance"].settled())["problems"] == []


def test_check_market_inputs_names_the_instrument_another_one_needs() -> None:
    function = policy_cases.SET_OF["policy loan"]
    instrument = policy_cases.TOGETHER["policy loan"][0]
    given = function.without()
    given[f"{P}Policies"] = [r for r in given[f"{P}Policies"] if r["instrument"] != instrument]
    found = market_check(given, function.settled())
    assert [t for t in found["problems"] if f"{P}Policies" in t and instrument in t], found["problems"]


def test_check_market_inputs_names_the_plants_nobody_offers_for() -> None:
    settled = company_cases.BY_NAME["project finance"].settled() | {"stages": {k: "off" for k in ("LT", "PASA", "MT")} | {"ST": "simulate"}}
    rules = [r for r in project()[f"{P}Market"] if r["name"] not in ("offer_rule", "missing_price", "payment_rule")]
    given = project(**{f"{P}Market": [*rules, {"name": "offer_rule", "value": "offer"}, {"name": "payment_rule", "value": "uniform"}]})
    assert any("nobody makes an offer for g" in t for t in market_check(given, settled)["problems"])


def test_check_market_inputs_says_what_a_later_year_and_a_blank_queue_can_stop() -> None:
    settled = company_cases.BY_NAME["project finance"].settled()
    later = market_check(project(**invests()), settled | company_cases.TWO_YEARS)
    assert later["problems"] == [] and any(f"{P}OutlookValues: no row for new in {YEAR + 1}" in n for n in later["notes"])
    limit = {f"{P}BuildLimits": [{"kind": "building", "applies_to": "sun", "mw": 3.0}], f"{P}Projects": [PROJECT, PROJECT | {"project": "other"}]}
    found = market_check(project(**invests(**limit)), settled)
    assert found["problems"] == [] and any("BuildLimits, row 1: queue is blank" in n for n in found["notes"])


# ── a stored result ──────────────────────────────────────────────────────────


def test_get_study_result_says_why_a_company_has_no_finance(client: RagnarokClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A unit without a lifetime has no last year, so no yearly cash flow; the result names it and where to enter it."""
    result = run(model({"owner": "Gen", "efficiency": ETA}))

    async def stored(_: str) -> Any:
        return {"result": json.loads(json.dumps(result, default=str))}

    monkeypatch.setattr(client, "get_analytics", stored)
    seen = asyncio.run(studies.get_study_result("r", "company-finance"))
    block = seen["result"]["companyFinance"]
    assert seen["ran"] and block["companies"] == []
    assert any("financeConfig.defaultLifetimeYears" in n and "Gen" in n for n in block["notes"]), block["notes"]


def test_an_argument_a_tool_does_not_have_is_refused() -> None:
    with pytest.raises(Exception, match=r"(?s)withPlan.*not permitted"):
        asyncio.run(server.mcp.call_tool("check_market_inputs", {"withPlan": True}))


def test_a_trial_refuses_a_policy_set_or_a_sheet_there_is_not() -> None:
    """A trial of a day or of the prices ahead does not run without the policy or the table that was asked for, and a rule stated twice says it is there already."""
    load(project(**invests()))
    day = {"day": f"{YEAR}-01-01"}
    with pytest.raises(RagnarokAPIError, match="no row with policy 'K'"):
        asyncio.run(market_dispatch.try_market_day(**day, policy="K"))
    with pytest.raises(RagnarokAPIError, match="there is no sheet 'RAGNAROK_SimMarkets'"):
        asyncio.run(market_dispatch.try_market_day(**day, tables={"RAGNAROK_SimMarkets": []}))
    with pytest.raises(RagnarokAPIError, match="no row with policy 'K'"):
        asyncio.run(market_price_outlook.get_price_outlook(YEAR, policy="K", tables={"RAGNAROK_SimOutlookDays": [{"weight": 1}]}))
    again = asyncio.run(market_rules.set_market_rule("offer_rule", "cost", confirm=True))
    assert again["status"] == "unchanged" and "says this already" in again["notes"][0]


def test_the_carbon_price_of_a_scenario_says_which_run_has_it() -> None:
    """The price of a saved scenario is not the live one, which submit_solve takes; stated twice, the answer says it is there already."""
    load(model())
    first, again = (asyncio.run(carbon_pricing.set_carbon_price("taxed", 30.0, confirm=True))["notes"] for _ in range(2))
    assert len(first) == 1 and "submit_solve and the screen use the live carbon price" in first[0]
    assert again == ["The scenario 'taxed' has this carbon price already, so nothing changes.", *first]
