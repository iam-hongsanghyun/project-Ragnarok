"""Function checks of the policy part: carbon price, pollutants, budgets, output limits, constraints, switches, and the policy sets of a market run.

(1) a run without the function, (2) every required value that is missing stops the run and its dry run with the same words before any solve, (3) optional values may be
empty, (4) the result is that of the formula, (5) a value that comes from elsewhere is followed. One bus, one generator, one load, one snapshot; a second
generator only where a share is asked for, a second snapshot only for a storage and a ramp.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from backend.app.exchange import Tables
from backend.tests._market_checks import (
    CO2,
    COST,
    ETA,
    HOURS,
    LOAD,
    SHED,
    SIZE,
    STAMPS,
    VOLL,
    Function,
    Run,
    check_stops,
    dry_run,
    load_of,
    made,
    model,
    needing,
    no_solve,
    price,
    run,
    without_module,
)
from backend.tests._market_checks import refused as refused_run
from backend.tests._market_run_checks import (
    DAY,
    LT,
    YEAR,
    MarketFunction,
    Played,
    check,
    invests,
    play,
    project,
    refused,
    server,
    words,
)
from backend.tests._market_run_checks import check_stops as check_market_stops
from backend.tests._market_run_checks import needing as needing_market

__all__ = ["no_solve", "server"]
RTOL = 1e-6
PART = HOURS / 8760  # of a year
MOST = 40.0  # MWh a limit leaves the generator, of 63
RATIO = CO2 / ETA  # tCO2 per MWh
CARBON, SOX = 50.0, "SOx"
#: Unserved load is cheaper than the generator: it runs only where something makes it.
CHEAP = {"enableLoadShedding": True, "loadSheddingCost": COST / 2}
#: Capacity is dear beside energy, so that no more than the peak is built unless something asks for it.
BUILDS = {"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 1e6}
BUDGET, YEARLY, POLLUTANT, FACTOR, FILTER = "RAGNAROK_PeriodBudgets", "RAGNAROK_AnnualBudgets", "RAGNAROK_Pollutants", "RAGNAROK_EmissionFactors", "RAGNAROK_Abatement"
CAP, FLOOR = "RAGNAROK_CarrierOutputCap", "RAGNAROK_CarrierOutputFloor"


def two(cost: float, **more: Any) -> dict[str, Any]:
    """The generator and one without emissions beside it."""
    unit = {"bus": "b", "p_nom": SIZE, **more}
    return {"generators": [{"name": "g", "carrier": "gas", "marginal_cost": COST, "efficiency": ETA, **unit}, {"name": "clean", "carrier": "sun", "marginal_cost": cost, **unit}],
            "carriers": [{"name": "gas", "co2_emissions": CO2}, {"name": "sun"}]}


def pollutes(**row: Any) -> dict[str, Any]:
    return {POLLUTANT: [{"name": SOX, **row}], FACTOR: [{"pollutant": SOX, "carrier": "gas", "factor": 1.0, "unit": "kg/MWh_fuel"}]}


def cell(sheet: str, *columns: str, said: dict[str, str] | None = None) -> dict[str, str]:
    return {f"sheets.{sheet}.0.{c}": (said or {}).get(c, c) for c in columns}


def budget(name: str, hours: int = HOURS, **row: Any) -> Function:
    needed = ("measure", *(["carrier"] if "carrier" in row else []), "sense", "value")
    store = {"storage_units": [{"name": "s", "bus": "b", "carrier": "bat", "p_nom": 10.0, "max_hours": 1.0, "efficiency_store": 0.9}]} if row["measure"] == "dispatch" else {}
    return Function(name, hours=hours, sheets={BUDGET: [row], **store}, options=SHED, where=BUDGET, missing=cell(BUDGET, *needed),
                    blank={f"sheets.{BUDGET}.0": [c for c in ("name", "generator", "storage_unit", "period", "start", "end", "investment_period") if c not in row]})


def rule(metric: str, value: float, **more: Any) -> Function:
    """A custom constraint. Its value, its metric and the carrier it is about are needed: asked for one metric, as every metric takes the same way."""
    about = {"carrier": "gas"} if metric.startswith("carrier") else {}
    needed = {"scenario.constraints.0.value": "have no value", "scenario.constraints.0.metric": "unknown metric", "scenario.constraints.0.carrier": "carrier"}
    return Function(metric, scenario={"constraints": [{"enabled": True, "label": "mine", "metric": metric, "value": value, **about}]},
                    missing=needed if metric == "carrier_max_gen" else {},
                    where="mine", **more)


FUNCTIONS = [
    Function("carbon price", scenario={"carbonPrice": CARBON}, blank={"options": ["carbonPriceSchedule", "carbonPricing"]}),
    Function("carbon price by year", options={"carbonPriceSchedule": [{"year": YEAR, "price": CARBON}]}, blank={"options.carbonPriceSchedule.0": ["month"], "scenario": ["carbonPrice"]},
             missing={"options.carbonPriceSchedule.0.year": "year", "options.carbonPriceSchedule.0.price": "price"}, where="Carbon price schedule"),
    Function("price of a pollutant", sheets=pollutes(price=1000.0), blank={f"sheets.{POLLUTANT}.0": ["year", "limit"], f"sheets.{FACTOR}.0": ["generator"]},
             missing={**cell(POLLUTANT, "name"), **cell(FACTOR, "pollutant", "carrier", "unit")}, where="RAGNAROK_"),
    Function("limit of a pollutant", sheets=pollutes(limit=MOST * 0.001 / ETA / PART), options=SHED, blank={f"sheets.{POLLUTANT}.0": ["year", "price"]}, missing=cell(POLLUTANT, "name"), where=POLLUTANT),
    Function("abatement", sheets={**pollutes(price=1000.0), FILTER: [{"equipment": "FGD", "carrier": "gas", "pollutant": SOX, "removal": 0.9}]},
             blank={f"sheets.{FILTER}.0": ["generator", "variable_cost", "efficiency_loss"]}, missing=cell(FILTER, "equipment", "carrier", "pollutant", "removal"), where=FILTER),
    budget("budget of energy", measure="energy", carrier="gas", sense="<=", value=MOST),
    budget("budget of emissions", measure="emissions", sense="<=", value=MOST * RATIO),
    budget("budget of storage output", hours=2, measure="dispatch", carrier="bat", sense=">=", value=8.0),
    Function("yearly energy", sheets={YEARLY: [{"component": "generators", "name": "g", "attribute": "e_sum_max", "annual": MOST / PART}]}, options=SHED,
             blank={f"sheets.{YEARLY}.0": ["year_hours"]}, missing=cell(YEARLY, "component", "name", "attribute", "annual", said={"component": "budget target", "attribute": "budget target"}), where=YEARLY),
    Function("yearly CO2 limit", options=SHED, where=YEARLY, missing=cell(YEARLY, "annual"), blank={f"sheets.{YEARLY}.0": ["year_hours"]},
             sheets={YEARLY: [{"component": "global_constraints", "name": "co2", "attribute": "constant", "annual": MOST * RATIO / PART}],
                     "global_constraints": [{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 1e9}]}),
    Function("highest output", sheets={CAP: [{"snapshot": s, "gas": 50.0} for s in STAMPS]}, options=SHED, missing=cell(CAP, "snapshot"), where=CAP),
    Function("lowest output", sheets={FLOOR: [{"snapshot": s, "gas": 30.0} for s in STAMPS]}, options=CHEAP, missing=cell(FLOOR, "snapshot"), where=FLOOR),
    rule("co2_cap", 0.75 * RATIO, sheets=two(30.0)),
    rule("max_load_shed", 10.0, options=CHEAP),
    rule("carrier_max_gen", MOST, options=SHED),
    rule("carrier_min_gen", 30.0, options=CHEAP),
    rule("carrier_max_share", 25.0, sheets=two(30.0)),
    rule("carrier_min_share", 25.0, sheets=two(10.0)),
    rule("carrier_max_cf", 40.0, options=SHED),
    rule("carrier_min_cf", 20.0, options=CHEAP),
    rule("carrier_max_cap", 50.0, unit=BUILDS | {"capital_cost": 10.0}, options=SHED),
    rule("carrier_min_cap", 80.0, unit=BUILDS),
    rule("carrier_max_cap_share", 25.0, sheets=two(30.0, **BUILDS)),
    rule("carrier_min_cap_share", 25.0, sheets=two(10.0, **BUILDS)),
    Function("constraint as text", scenario={"customDsl": f"gen(gas) <= {MOST}"}, options=SHED, blank={"scenario": ["constraints", "constraintSpecs"]}),
    Function("constraint in the sheet", sheets={"RAGNAROK_CustomDSL": [{"text": f"gen(gas) <= {MOST}"}]}, options=SHED, blank={"scenario": ["customDsl"]}),
    Function("constraint as terms", options=SHED,
             scenario={"constraintSpecs": [{"id": "mine", "lhs": [{"coef": 1, "kind": "gen", "carrier": "gas"}], "sense": "<=", "rhs": [{"coef": MOST, "kind": "const"}]}]}),
    Function("attribute switched off", hours=2, unit={"ramp_limit_up": 0.005}, options={**SHED, "controlSwitches": [{"component": "generators", "attributes": ["ramp_limit_up"], "column": "carrier", "on": False}]},
             blank={"options.controlSwitches.0": ["id", "values", "label", "offValues"]}, where="Control panel",
             missing={f"options.controlSwitches.0.{k}": said for k, said in (("component", "component"), ("attributes", "attributes"), ("column", "column"))}),
]
BY_NAME = {f.name: f for f in FUNCTIONS}


def of(name: str, scenario: dict[str, Any] | None = None, **sheets: Any) -> Run:
    """The run of a function. ``scenario`` and ``sheets`` are added, or stand in the place of its own."""
    f = BY_NAME[name]
    return run(model(f.unit, f.hours, **{**f.sheets, **sheets}), {**f.scenario, **(scenario or {})}, **f.options)


def energy(result: Run) -> float:
    return float(made(result).sum())


def size(result: Run) -> float:
    return float(result["outputs"]["static"]["generators"]["g"]["p_nom_opt"])


TWO_HOURS = float(load_of(2).sum())
#: What a run gives, and what the formula gives.
RESULTS: dict[str, tuple[Callable[[Run], Any], Any]] = {
    "carbon price": (price, COST + CARBON * RATIO),
    "carbon price by year": (price, COST + CARBON * RATIO),
    "price of a pollutant": (price, COST + 1000.0 * 0.001 / ETA),  # c + P r / eta, r: t per MWh of fuel
    "limit of a pollutant": (energy, MOST),
    "abatement": (price, COST + 1000.0 * 0.001 * 0.1 / ETA),
    "budget of energy": (lambda r: [energy(r), price(r)[0]], [MOST, VOLL]),
    "budget of emissions": (energy, MOST),
    "budget of storage output": (energy, TWO_HOURS + 8.0 * (1 / 0.9 - 1)),  # what is stored is lost by the efficiency of storing
    "yearly energy": (energy, MOST),
    "yearly CO2 limit": (energy, MOST),
    "highest output": (energy, 50.0),
    "lowest output": (energy, 30.0),
    "co2_cap": (energy, 0.75 * DAY),  # tCO2 per MWh of all: the share of gas is cap / (r / eta)
    "max_load_shed": (energy, DAY - 10.0),
    "carrier_max_gen": (energy, MOST),
    "carrier_min_gen": (energy, 30.0),
    "carrier_max_share": (energy, 0.25 * DAY),
    "carrier_min_share": (energy, 0.25 * DAY),
    "carrier_max_cf": (energy, 0.4 * SIZE * HOURS),
    "carrier_min_cf": (energy, 0.2 * SIZE * HOURS),
    "carrier_max_cap": (size, 50.0),
    "carrier_min_cap": (size, 80.0),
    "carrier_max_cap_share": (size, 0.25 * LOAD.max()),  # the capacities together are the peak
    "carrier_min_cap_share": (size, 0.25 * LOAD.max()),
    "constraint as text": (energy, MOST),
    "constraint in the sheet": (energy, MOST),
    "constraint as terms": (energy, MOST),
    "attribute switched off": (energy, TWO_HOURS),  # the load rises 1 MW an hour and the unit could 0.5
}


# ── 1: without the function ──────────────────────────────────────────────────
def test_the_model_runs_without_a_policy_and_asks_for_nothing() -> None:
    with without_module("carbon-pricing", "emissions", "constraints", "control-panel", "annual-budgets"):
        assert dry_run(model())["status"] == "checked"
        result = run(model())
    np.testing.assert_allclose([made(result), price(result)], [LOAD, [COST]], rtol=RTOL)


# ── 2: a required value is missing ───────────────────────────────────────────
@pytest.mark.usefixtures("no_solve")
@pytest.mark.parametrize("function", needing(FUNCTIONS))
def test_a_missing_value_stops_the_run_and_the_dry_run(function: Function) -> None:
    check_stops(function)


# ── 3 and 4: the optional values are empty, and the result is the one of the formula ──
@pytest.mark.parametrize("function", FUNCTIONS, ids=lambda f: f.name)
def test_the_result_is_that_of_the_formula(function: Function) -> None:
    (given, scenario), options = function.with_blanks()
    read, expected = RESULTS[function.name]
    np.testing.assert_allclose(read(run(given, scenario, **options)), expected, rtol=RTOL)


def test_a_factor_nobody_gave_is_not_counted_and_does_not_stop_the_run() -> None:
    factor = pollutes()[FACTOR][0] | {"factor": None}
    np.testing.assert_allclose(price(of("price of a pollutant", **{FACTOR: [factor]})), COST, rtol=RTOL)


def test_what_the_equipment_costs_and_uses_is_in_the_price() -> None:
    """With equipment that removes k, costs v and uses l of the output: c + P r (1 - k) / (eta (1 - l)) + v."""
    row = BY_NAME["abatement"].sheets[FILTER][0] | {"variable_cost": 3.0, "efficiency_loss": 0.2}
    np.testing.assert_allclose(price(of("abatement", **{FILTER: [row]})), COST + 1000.0 * 0.001 * 0.1 / (ETA * 0.8) + 3.0, rtol=RTOL)


def test_the_yearly_amount_of_a_year_of_one_hour() -> None:
    """A user who takes the run as the year states its hours: the whole amount holds for it."""
    row = BY_NAME["yearly energy"].sheets[YEARLY][0] | {"annual": MOST, "year_hours": HOURS}
    np.testing.assert_allclose(energy(of("yearly energy", **{YEARLY: [row]})), MOST, rtol=RTOL)


# ── 5: a value of another place arrives ──────────────────────────────────────
def test_link_emission_factor_of_the_carrier_to_the_limit_and_to_the_price_beside_that_of_a_pollutant() -> None:
    dirty = [{"name": "gas", "co2_emissions": 0.4}]
    np.testing.assert_allclose(energy(of("budget of emissions", carriers=dirty)), MOST / 2, rtol=RTOL)
    np.testing.assert_allclose(price(of("price of a pollutant", {"carbonPrice": CARBON}, carriers=dirty)), COST + 1000.0 * 0.001 / ETA + CARBON * 0.4 / ETA, rtol=RTOL)


# ── the policy sets of a market run ──────────────────────────────────────────
P = "RAGNAROK_Sim"
SET = LT | {"policy": "K"}
LOAN, LENT = {"max_debt_share": 0.5, "spread": 0.02, "dscr": 1.0, "tenor_years": 20}, {"debt_energy": 1.0}
RISK = {"equity_return": None, "equity_return_rule": "from_risk", "risk_free_rate": 0.02, "equity_risk_price": 0.4, "equity_risk_years": "operating", "volatility": "stated", "cv_uncontracted": 0.3, "cv_contracted": 0.3}
ENERGY = 0.5 * 8760  # MWh a year of 1 MW of the new plant
LINE: Tables = {"buses": [{"name": "b"}, {"name": "c"}], "lines": [{"name": "L", "bus0": "b", "bus1": "c", "s_nom": 100, "x": 0.1, "r": 0.01, "owner": "Pool"}],
                f"{P}Lines": [{"line": "L", "actor": "Pool", "max_mw": 50, "capex": 1000.0, "fixed_cost": 0, "rate": 0.05, "life_years": 10, "lead_years": 1}],
                f"{P}LinePlan": [{"line": "L", "year": YEAR + 1, "mw": 10}], f"{P}GridFinance": [{"line": "all", "source": "own", "kind": "own", "share": 1, "rate": 0.05}]}


def policies(target: str, *instruments: tuple[str, Any, str]) -> Tables:
    return {f"{P}Policies": [{"policy": "K", "instrument": i, "applies_to": target, "value": v, "unit": u} for i, v, u in instruments]}


def support(name: str, *instruments: tuple[str, Any, str], finance: dict[str, Any] | None = None, plant: dict[str, Any] | None = None) -> MarketFunction:
    """Instruments for the new plant."""
    return MarketFunction(name, invests(finance, plant) | policies("new", *instruments), SET, own=(f"{P}Policies",))


def day(name: str, *instruments: tuple[str, Any, str], **sheets: Any) -> MarketFunction:
    """Instruments for the market of a day."""
    return MarketFunction(name, policies("all", *instruments) | sheets, {"policy": "K"}, own=(f"{P}Policies",))


GRANT = ("investment_subsidy", 1e5, "currency/MW")
SETS = [
    support("investment subsidy", GRANT),
    support("public connection", ("public_connection", 0.5, "0-1"), plant={"connection_cost": 1e5}),
    support("interest support", ("interest_support", 0.01, "0-1"), finance=LOAN, plant=LENT),
    support("policy loan", ("policy_loan_share", 0.4, "0-1"), ("policy_loan_rate", 0.01, "0-1"), ("policy_loan_tenor", 20, "year"), finance=LOAN, plant=LENT),
    support("guarantee", ("guarantee", 0.8, "0-1"), ("guarantee_spread", 0.005, "0-1"), ("guarantee_dscr", 1.0, "-"), ("guarantee_default", 0.01, "0-1"), ("guarantee_loss", 0.4, "0-1"),
            ("guarantee_risk_price", 0.01, "0-1"), finance=LOAN, plant=LENT),
    support("foreign capital", ("foreign_share", 0.5, "0-1"), ("foreign_rate", 0.01, "0-1"), ("hedging_cost", 0.01, "0-1"), finance=LOAN, plant=LENT),
    support("base rate", ("base_rate", 0.02, "0-1"), finance=LOAN, plant=LENT),
    support("return of equity", ("equity_return", 0.08, "0-1")),
    support("price of risk", ("equity_risk_price", 0.3, "0-1"), finance=RISK),
    support("risk-free rate", ("risk_free_rate", 0.01, "0-1"), finance=RISK),
    support("carbon price of a project", ("carbon_price", CARBON, "currency/t"), plant={"co2": 0.3}),
    day("carbon price of a day", ("carbon_price", CARBON, "currency/t")),
    day("carbon floor", ("carbon_price", CARBON, "currency/t"), ("carbon_receiver", "outside", "actor"), ("carbon_floor", 80, "currency/t"), ("carbon_floor_receiver", "Pool", "actor")),
    day("carbon ceiling", ("carbon_price", CARBON, "currency/t"), ("carbon_receiver", "outside", "actor"), ("carbon_ceiling", 30, "currency/t")),
    day("free allowances", ("carbon_price", CARBON, "currency/t"), ("carbon_receiver", "Pool", "actor"), ("carbon_free_benchmark", 0.1, "t/MWh"), **{f"{P}Market": words(carbon_in_offer="full")}),
    day("REC income", ("rec_price", 10, "currency/MWh"), ("rec_weight", 1.5, "-"), ("rec_payer", "Pool", "actor")),
    MarketFunction("obligation", {f"{P}Obligations": [{"obligation": "rps", "applies_to": "Gen", "share": 0.1, "base": "generation", "penalty_price": 40, "penalty_to": "Pool"}],
                                  f"{P}Certificates": [{"applies_to": "g", "weight": 0.05}], f"{P}Market": words(certificate_price_rule="stated", certificate_price=30)},
                   own=(f"{P}Obligations", f"{P}Certificates")),
    MarketFunction("policies that are chosen", {**invests(), **policies("new", GRANT), f"{P}PolicyRules": [{"policy": "K", "block": "investment_subsidy", "applies": "chosen"}]}, SET,
                   own=(f"{P}PolicyRules",)),
    MarketFunction("limit of a policy", {**invests(), **policies("new", GRANT), f"{P}PolicyLimits": [{"policy": "K", "block": "investment_subsidy", "cost": 5e5}],
                                         f"{P}PolicyRules": [{"policy": "K", "block": "investment_subsidy", "applies": "chosen", "allocation": "bids", "budget_counts": "commitment", "carry_over": "no"}]},
                   SET, own=(f"{P}PolicyLimits", f"{P}PolicyRules"), missing=tuple((f"{P}PolicyRules", 0, c) for c in ("allocation", "budget_counts", "carry_over"))),
    MarketFunction("policies that do not go together", {**invests(LOAN, LENT), **policies("new", GRANT, ("interest_support", 0.01, "0-1")),
                                                        f"{P}PolicyRules": [{"policy": "K", "block": b, "applies": "automatic"} for b in ("investment_subsidy", "interest_support")],
                                                        f"{P}PolicyPairs": [{"policy": "K", "first": "investment_subsidy", "second": "interest_support"}]}, SET, own=(f"{P}PolicyPairs",)),
    MarketFunction("public grant for lines", {**LINE, **policies("all", ("grid_grant_share", 0.5, "0-1"), ("grid_grant_payer", "Pool", "actor"))}, SET | {"toYear": YEAR + 1, "seriesYear": YEAR},
                   own=(f"{P}Policies",)),
    MarketFunction("public loan for lines", {**LINE, **policies("all", ("grid_loan_share", 0.5, "0-1"), ("grid_loan_rate", 0.01, "0-1"), ("grid_loan_tenor", 10, "year"), ("grid_loan_lender", "outside", "actor"))},
                   SET | {"toYear": YEAR + 1, "seriesYear": YEAR}, own=(f"{P}Policies",)),
]
SET_OF = {f.name: f for f in SETS}
#: Instruments that are nothing without each other: one that is left out is named.
TOGETHER = {n: [r["instrument"] for r in SET_OF[n].sheets[f"{P}Policies"]]
            for n in ("policy loan", "guarantee", "foreign capital", "REC income", "public grant for lines", "public loan for lines")} | {"carbon floor": ["carbon_price", "carbon_receiver"]}


def annuity(rate: float, years: int = 20) -> float:
    """a = r / (1 - (1 + r)^-N), 1/yr."""
    return rate / (1 - (1 + rate) ** -years)


def outcome(name: str, **sheets: Any) -> Played:
    f = SET_OF[name]
    return play(project(**{**f.sheets, **sheets}), f.settings)


@pytest.mark.parametrize("function", needing_market(SETS))
def test_a_missing_value_of_a_policy_set_stops_the_start_and_its_dry_run(server: dict[str, Any], function: MarketFunction) -> None:
    check_market_stops(server, function)


@pytest.mark.parametrize("name", TOGETHER)
def test_an_instrument_that_another_needs_is_named(server: dict[str, Any], name: str) -> None:
    function = SET_OF[name]
    for instrument in TOGETHER[name]:
        given = function.without()
        given[f"{P}Policies"] = [r for r in given[f"{P}Policies"] if r["instrument"] != instrument]
        said = check(server, given, function.settled())
        assert refused(server, given, function.settled()) == said
        assert [t for t in said if f"{P}Policies" in t and instrument in t], (instrument, said)


def test_a_policy_set_that_does_not_exist_is_named(server: dict[str, Any]) -> None:
    f = SET_OF["investment subsidy"]
    assert check(server, f.without(), f.settled() | {"policy": "other"}) == [f"policy: other is not in {P}Policies"]


def needed(yearly: float) -> tuple[Callable[[Played], Any], float]:
    """p = (A + F) / E + v, with A the yearly capital cost with the instrument: (I - S) a(r_e); D a(r_d) + (I - D) a(r_e); r_e = r_f + lambda x volatility."""
    return lambda d: d.seen("needed_price", "new"), (yearly + 20_000) / ENERGY + 2


def line_cost(done: Played) -> float:
    return next(float(r["recovery"]) for r in done.state["state_grid_years"] if r["year"] == YEAR + 1)


EQUITY = 0.5e6 * annuity(0.1)
#: What a run gives, and what the formula gives.
SET_RESULTS: dict[str, tuple[Callable[[Played], Any], Any]] = {
    "investment subsidy": needed(0.9e6 * annuity(0.1)),
    "public connection": needed(1.05e6 * annuity(0.1)),
    "interest support": needed(0.5e6 * annuity(0.05 - 0.01) + EQUITY),
    "policy loan": needed(0.2e6 * annuity(0.01) + 0.3e6 * annuity(0.05) + EQUITY),
    "guarantee": needed(0.5e6 * annuity(0.03 + 0.005) + EQUITY),
    "foreign capital": needed(0.5e6 * annuity(0.5 * 0.05 + 0.5 * (0.01 + 0.01)) + EQUITY),
    "base rate": needed(0.5e6 * annuity(0.02 + 0.02) + EQUITY),
    "return of equity": needed(1e6 * annuity(0.08)),
    "price of risk": needed(1e6 * annuity(0.02 + 0.3 * 0.3)),
    "risk-free rate": needed(1e6 * annuity(0.01 + 0.4 * 0.3)),
    "carbon price of a project": needed(1e6 * annuity(0.1) + CARBON * 0.3 * ENERGY),
    #: p = min(max(P, F), K); the offer is c + p (r - free). What is paid up to P goes to its receiver, what is above it to that of the floor.
    "carbon price of a day": (lambda d: d.smp(), COST + CARBON * RATIO),
    "carbon floor": (lambda d: [*d.smp(), d.paid("carbon", "Gen", "outside"), d.paid("carbon_floor", "Gen", "Pool")], [COST + 80 * RATIO, CARBON * RATIO * DAY, 30 * RATIO * DAY]),
    "carbon ceiling": (lambda d: d.smp(), COST + 30 * RATIO),
    "free allowances": (lambda d: [*d.smp(), d.paid("carbon", "Gen", "Pool")], [COST + CARBON * (RATIO - 0.1), CARBON * (RATIO - 0.1) * DAY]),
    "REC income": (lambda d: d.paid("certificates", "Pool", "Gen"), 1.5 * 10 * DAY),
    "obligation": (lambda d: d.paid("certificate_shortfall", "Gen", "Pool"), 40 * (0.1 - 0.05) * DAY),
    "policies that are chosen": needed(1e6 * annuity(0.1)),  # nobody applied for it
    "limit of a policy": needed(1e6 * annuity(0.1)),
    "policies that do not go together": needed(0.9e6 * (0.5 * annuity(0.05) + 0.5 * annuity(0.1))),  # the first is had, the second is not
    "public grant for lines": (line_cost, 5000 * annuity(0.05, 10)),  # 10 MW for 1000 each: half granted, or half lent at 1 %
    "public loan for lines": (line_cost, 5000 * (annuity(0.05, 10) + annuity(0.01, 10))),
}


@pytest.mark.parametrize("function", SETS, ids=lambda f: f.name)
def test_the_result_of_a_policy_set_is_that_of_the_formula(server: dict[str, Any], function: MarketFunction) -> None:
    assert check(server, function.with_blanks(), function.settled()) == []
    read, expected = SET_RESULTS[function.name]
    np.testing.assert_allclose(read(play(function.with_blanks(), function.settings)), expected, rtol=1e-8)


def test_a_user_who_has_to_hold_certificates_buys_them_at_the_price() -> None:
    duty = SET_OF["obligation"].sheets[f"{P}Obligations"][0] | {"applies_to": "Works", "share": 0.05, "base": "use"}
    np.testing.assert_allclose(outcome("obligation", **{f"{P}Obligations": [duty]}).paid("certificates", "Works", "Gen"), 30 * 0.05 * DAY, rtol=RTOL)


def test_a_limit_gives_the_grant_to_the_lowest_bid_that_fits() -> None:
    """The money is for 5 MW. Two plants of 5 MW apply: the one that bids less has it."""
    plants = [r | {"project": n, "max_mw": 5} for r in invests()[f"{P}Projects"] for n in ("new", "other")]
    asked = [{"step": 1, "actor": "Gen", "kind": "apply", "subject": n, "time": str(YEAR), "quantity": 5, "unit": "MW", "combination": "investment_subsidy", "price": bid}
             for n, bid in (("new", 9e4), ("other", 8e4))]
    grants = [r | {"applies_to": "all"} for r in SET_OF["limit of a policy"].sheets[f"{P}Policies"]]
    done = outcome("limit of a policy", **{f"{P}Projects": plants, f"{P}Policies": grants, f"{P}_decisions": asked})
    assert [r["project"] for r in done.state["state_awards"]] == ["other"]


def test_link_carbon_price_of_the_policy_set_to_the_day_and_to_the_project() -> None:
    """One row for all: the offer of the day and the cost of the new plant follow it."""
    rows_ = [r | {"value": 100.0} for r in SET_OF["carbon price of a day"].sheets[f"{P}Policies"]]
    both = outcome("carbon price of a project", **{f"{P}Policies": rows_})
    np.testing.assert_allclose(both.smp(), COST + 100.0 * RATIO, rtol=RTOL)
    np.testing.assert_allclose(both.seen("needed_price", "new"), (1e6 * annuity(0.1) + 20_000) / ENERGY + 2 + 100.0 * 0.3, rtol=1e-8)


# ── what a user gets wrong is said ───────────────────────────────────────────


def test_a_carbon_price_that_is_no_number_is_refused_and_a_schedule_says_that_it_goes_first() -> None:
    assert "scenario.carbonPrice" in refused_run(dry_run, model(), {"carbonPrice": "x"})
    notes = dry_run(model(), {"carbonPrice": 9.0}, carbonPriceSchedule=[{"year": 2030, "price": 5.0}])["built"]["notes"]
    assert any("schedule is used, not the flat price of 9" in x for x in notes)


def test_a_budget_stated_twice_and_a_period_of_no_pathway_are_said() -> None:
    row = {"measure": "energy", "carrier": "gas", "sense": "<=", "value": 40.0, "investment_period": 2050}
    notes = " ".join(dry_run(model(None, **{BUDGET: [row, row]}), **SHED)["built"]["notes"])
    assert "row 2 limits the same as row 1" in notes and "investment_period 2050 counts only in a run over investment periods" in notes


def test_a_limit_that_is_no_number_is_named() -> None:
    mine = {"enabled": True, "label": "mine", "metric": "carrier_max_gen", "carrier": "gas", "value": "x"}
    assert "'x', which is no number" in refused_run(dry_run, model(), {"constraints": [mine]})
