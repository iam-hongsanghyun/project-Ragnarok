"""Function checks of the policy part: carbon price, pollutants, budgets, output limits, constraints, switches, and the policy sets of a market run.

(1) a run without the function, (2) every required value that is missing stops the run and its dry run with the same words before any solve, (3) optional values may be
empty, (4) the result is that of the formula, (5) a value that comes from elsewhere is followed. One bus, one generator, one load, one day; a second generator only
where a share is asked for.
"""
from __future__ import annotations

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
    RATE,
    SHED,
    SIZE,
    STAMPS,
    VOLL,
    Function,
    Run,
    check_stops,
    dry_run,
    made,
    model,
    no_solve,
    price,
    rows,
    run,
    without_module,
)
from backend.tests._market_run_checks import (
    DAY,
    LT,
    YEAR,
    MarketFunction,
    Played,
    cells,
    check,
    invests,
    play,
    project,
    refused,
    server,
    words,
)
from backend.tests._market_run_checks import check_stops as check_market_stops

__all__ = ["no_solve", "server"]
RTOL = 1e-6
PART = HOURS / 8760  # of a year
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


def budget(name: str, **row: Any) -> Function:
    needed = ("measure", *(["carrier"] if "carrier" in row else []), "sense", "value")
    store = {"storage_units": [{"name": "s", "bus": "b", "carrier": "bat", "p_nom": 10.0, "max_hours": 1.0, "efficiency_store": 0.9}]} if row["measure"] == "dispatch" else {}
    return Function(name, sheets={BUDGET: [row], **store}, options=SHED, where=BUDGET, missing=cell(BUDGET, *needed),
                    blank={f"sheets.{BUDGET}.0": [c for c in ("name", "generator", "storage_unit", "period", "start", "end", "investment_period") if c not in row]})


def rule(metric: str, value: float, **more: Any) -> Function:
    """A custom constraint. Its value, its metric and the carrier it is about are needed."""
    about = {"carrier": "gas"} if metric.startswith("carrier") else {}
    return Function(metric, scenario={"constraints": [{"enabled": True, "label": "mine", "metric": metric, "value": value, **about}]},
                    missing={"scenario.constraints.0.value": "have no value", "scenario.constraints.0.metric": "unknown metric", **({"scenario.constraints.0.carrier": "carrier"} if about else {})},
                    where="mine", **more)


FUNCTIONS = [
    Function("carbon price", scenario={"carbonPrice": CARBON}, blank={"options": ["carbonPriceSchedule", "carbonPricing"]}),
    Function("carbon price by year", options={"carbonPriceSchedule": [{"year": YEAR, "price": CARBON}]}, blank={"options.carbonPriceSchedule.0": ["month"], "scenario": ["carbonPrice"]},
             missing={"options.carbonPriceSchedule.0.year": "year", "options.carbonPriceSchedule.0.price": "price"}, where="Carbon price schedule"),
    Function("price of a pollutant", sheets=pollutes(price=1000.0), blank={f"sheets.{POLLUTANT}.0": ["year", "limit"], f"sheets.{FACTOR}.0": ["generator"]},
             missing={**cell(POLLUTANT, "name"), **cell(FACTOR, "pollutant", "carrier", "unit")}, where="RAGNAROK_"),
    Function("limit of a pollutant", sheets=pollutes(limit=1.0 / PART), options=SHED, blank={f"sheets.{POLLUTANT}.0": ["year", "price"]}, missing=cell(POLLUTANT, "name"), where=POLLUTANT),
    Function("abatement", sheets={**pollutes(price=1000.0), FILTER: [{"equipment": "FGD", "carrier": "gas", "pollutant": SOX, "removal": 0.9}]},
             blank={f"sheets.{FILTER}.0": ["generator", "variable_cost", "efficiency_loss"]}, missing=cell(FILTER, "equipment", "carrier", "pollutant", "removal"), where=FILTER),
    budget("budget of energy", measure="energy", carrier="gas", sense="<=", value=1000.0),
    budget("budget of emissions", measure="emissions", sense="<=", value=1000.0 * RATIO),
    budget("budget of storage output", measure="dispatch", carrier="bat", sense=">=", value=8.0),
    Function("yearly energy", sheets={YEARLY: [{"component": "generators", "name": "g", "attribute": "e_sum_max", "annual": 1000.0 / PART}]}, options=SHED,
             blank={f"sheets.{YEARLY}.0": ["year_hours"]}, missing=cell(YEARLY, "component", "name", "attribute", "annual", said={"component": "budget target", "attribute": "budget target"}), where=YEARLY),
    Function("yearly CO2 limit", options=SHED, where=YEARLY, missing=cell(YEARLY, "annual"), blank={f"sheets.{YEARLY}.0": ["year_hours"]},
             sheets={YEARLY: [{"component": "global_constraints", "name": "co2", "attribute": "constant", "annual": 1000.0 * RATIO / PART}],
                     "global_constraints": [{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 1e9}]}),
    Function("highest output", sheets={CAP: [{"snapshot": s, "gas": 50.0} for s in STAMPS]}, options=SHED, missing=cell(CAP, "snapshot"), where=CAP),
    Function("lowest output", sheets={FLOOR: [{"snapshot": s, "gas": 30.0} for s in STAMPS]}, options=CHEAP, missing=cell(FLOOR, "snapshot"), where=FLOOR),
    rule("co2_cap", 0.75 * RATIO, sheets=two(30.0)),
    rule("max_load_shed", 100.0, options=CHEAP),
    rule("carrier_max_gen", 1000.0, options=SHED),
    rule("carrier_min_gen", 500.0, options=CHEAP),
    rule("carrier_max_share", 25.0, sheets=two(30.0)),
    rule("carrier_min_share", 25.0, sheets=two(10.0)),
    rule("carrier_max_cf", 40.0, options=SHED),
    rule("carrier_min_cf", 20.0, options=CHEAP),
    rule("carrier_max_cap", 50.0, unit=BUILDS | {"capital_cost": 10.0}, options=SHED),
    rule("carrier_min_cap", 80.0, unit=BUILDS),
    rule("carrier_max_cap_share", 25.0, sheets=two(30.0, **BUILDS)),
    rule("carrier_min_cap_share", 25.0, sheets=two(10.0, **BUILDS)),
    Function("constraint as text", scenario={"customDsl": "gen(gas) <= 1000"}, options=SHED, blank={"scenario": ["constraints", "constraintSpecs"]}),
    Function("constraint in the sheet", sheets={"RAGNAROK_CustomDSL": [{"text": "gen(gas) <= 1000"}]}, options=SHED, blank={"scenario": ["customDsl"]}),
    Function("constraint as terms", options=SHED,
             scenario={"constraintSpecs": [{"id": "mine", "lhs": [{"coef": 1, "kind": "gen", "carrier": "gas"}], "sense": "<=", "rhs": [{"coef": 1000, "kind": "const"}]}]}),
    Function("attribute switched off", unit={"ramp_limit_up": 0.005}, options={**SHED, "controlSwitches": [{"component": "generators", "attributes": ["ramp_limit_up"], "column": "carrier", "on": False}]},
             blank={"options.controlSwitches.0": ["id", "values", "label", "offValues"]}, where="Control panel",
             missing={f"options.controlSwitches.0.{k}": said for k, said in (("component", "component"), ("attributes", "attributes"), ("column", "column"))}),
]
BY_NAME = {f.name: f for f in FUNCTIONS}


def of(name: str, **changes: Any) -> Run:
    """The run of a function. ``changes``: ``sheets__RAGNAROK_X__0__price=5`` states a value of it."""
    f = BY_NAME[name]
    (given, scenario), options = f.without()
    parts: dict[str, Any] = {"sheets": given, "scenario": scenario, "options": options}
    for path, value in changes.items():
        *way, last = path.split("__")
        at: Any = parts
        for step in way:
            at = at[int(step)] if isinstance(at, list) else at[step]
        at[last] = value
    return run(given, scenario, **options)


# ── 1: without the function ──────────────────────────────────────────────────
def test_the_model_runs_without_a_policy_and_asks_for_nothing() -> None:
    result = run(model())
    np.testing.assert_allclose([made(result), price(result)], [LOAD, np.full(HOURS, COST)], rtol=RTOL)


@pytest.mark.parametrize("module", ["carbon-pricing", "emissions", "constraints", "control-panel", "annual-budgets"])
def test_the_core_runs_with_the_module_not_loaded(module: str) -> None:
    with without_module(module):
        np.testing.assert_allclose(made(run(model())), LOAD, rtol=RTOL)


# ── 2 and 3: missing and empty values ────────────────────────────────────────
@pytest.mark.usefixtures("no_solve")
@pytest.mark.parametrize(("function", "path", "said"), rows(FUNCTIONS))
def test_a_missing_value_stops_the_run_and_the_dry_run(function: Function, path: str, said: str) -> None:
    check_stops(function, path, said)


@pytest.mark.parametrize("function", FUNCTIONS, ids=lambda f: f.name)
def test_an_empty_optional_value_changes_nothing(function: Function) -> None:
    (given, scenario), options = function.without()
    absent = run(given, scenario, **options)
    (given, scenario), options = function.with_blanks()
    empty = run(given, scenario, **options)
    assert dry_run(given, scenario, **options)["status"] == "checked"
    np.testing.assert_allclose([made(empty).sum(), price(empty).sum()], [made(absent).sum(), price(absent).sum()], rtol=RTOL)


def test_a_factor_nobody_gave_is_not_counted_and_does_not_stop_the_run() -> None:
    np.testing.assert_allclose(price(of("price of a pollutant", **{f"sheets__{FACTOR}__0__factor": None})), COST, rtol=RTOL)


# ── 4: the result is the one of the formula ──────────────────────────────────
def test_what_a_tonne_costs_is_in_the_price() -> None:
    """price = c + P r / eta (r: t per MWh of fuel); with equipment that removes k, costs v and uses l of the output: c + P r (1 - k) / (eta (1 - l)) + v."""
    for name in ("carbon price", "carbon price by year"):
        np.testing.assert_allclose(price(of(name)), COST + CARBON * CO2 / ETA, rtol=RTOL)
    np.testing.assert_allclose(price(of("price of a pollutant")), COST + 1000.0 * 0.001 / ETA, rtol=RTOL)
    np.testing.assert_allclose(price(of("abatement")), COST + 1000.0 * 0.001 * 0.1 / ETA, rtol=RTOL)
    row = f"sheets__{FILTER}__0__"
    np.testing.assert_allclose(price(of("abatement", **{row + "variable_cost": 3.0, row + "efficiency_loss": 0.2})), COST + 1000.0 * 0.001 * 0.1 / (ETA * 0.8) + 3.0, rtol=RTOL)


@pytest.mark.parametrize(("name", "energy"), [
    ("limit of a pollutant", 1.0 / (0.001 / ETA)),                    # L (24 / 8760) / (r / eta)
    ("budget of energy", 1000.0),
    ("budget of emissions", 1000.0),                                  # B / (r / eta)
    ("budget of storage output", DAY + 8.0 * (1 / 0.9 - 1)),          # what is stored is lost by the efficiency of storing
    ("yearly energy", 1000.0),                                        # A (24 / 8760)
    ("yearly CO2 limit", 1000.0),
    ("highest output", float(np.minimum(LOAD, 50.0).sum())),
    ("lowest output", 30.0 * HOURS),
    ("co2_cap", 0.75 * DAY),                                          # tCO2 per MWh of all: the share of gas is cap / (r / eta)
    ("max_load_shed", DAY - 100.0),
    ("carrier_max_gen", 1000.0),
    ("carrier_min_gen", 500.0),
    ("carrier_max_share", 0.25 * DAY),
    ("carrier_min_share", 0.25 * DAY),
    ("carrier_max_cf", 0.4 * SIZE * HOURS),
    ("carrier_min_cf", 0.2 * SIZE * HOURS),
    ("carrier_max_cap", float(np.minimum(LOAD, 50.0).sum())),
    ("constraint as text", 1000.0),
    ("constraint in the sheet", 1000.0),
    ("constraint as terms", 1000.0),
    ("attribute switched off", DAY),
])
def test_the_energy_that_a_limit_leaves(name: str, energy: float) -> None:
    np.testing.assert_allclose(made(of(name)).sum(), energy, rtol=RTOL)


def test_the_yearly_amount_of_a_year_of_24_hours() -> None:
    """A user who takes the day as the year states year_hours = 24: the whole amount holds for it."""
    row = f"sheets__{YEARLY}__0__"
    np.testing.assert_allclose(made(of("yearly energy", **{row + "annual": 1000.0, row + "year_hours": 24})).sum(), 1000.0, rtol=RTOL)


@pytest.mark.parametrize(("name", "size"), [
    ("carrier_min_cap", 80.0), ("carrier_max_cap_share", 0.25 * LOAD.max()), ("carrier_min_cap_share", 0.25 * LOAD.max()),
])
def test_the_capacity_that_a_limit_leaves(name: str, size: float) -> None:
    """The sum of the capacities is the peak; of it the share, or the least MW that is asked for."""
    np.testing.assert_allclose(of(name)["outputs"]["static"]["generators"]["g"]["p_nom_opt"], size, rtol=RTOL)


def test_an_attribute_that_is_switched_on_holds() -> None:
    """The load rises 1 MW an hour and the unit 0.5: what it misses is not served."""
    on = made(of("attribute switched off", options__controlSwitches__0__on=True))
    assert np.diff(on).max() <= 0.005 * SIZE + 1e-6 and on.sum() < DAY - 1.0


# ── 5: a value of another place arrives ──────────────────────────────────────
@pytest.mark.parametrize("factor", [0.1, 0.3])
def test_link_emission_factor_of_the_carrier_to_price_and_limit(factor: float) -> None:
    np.testing.assert_allclose(price(of("carbon price", sheets__carriers__0__co2_emissions=factor)), COST + CARBON * factor / ETA, rtol=RTOL)
    np.testing.assert_allclose(made(of("budget of emissions", sheets__carriers__0__co2_emissions=factor)).sum(), min(DAY, 1000.0 * RATIO / (factor / ETA)), rtol=RTOL)


def test_link_price_of_a_pollutant_to_the_cost_beside_the_carbon_price() -> None:
    np.testing.assert_allclose(price(of("price of a pollutant", scenario__carbonPrice=CARBON)), COST + 1000.0 * 0.001 / ETA + CARBON * CO2 / ETA, rtol=RTOL)


def test_link_the_price_of_unserved_load_to_the_hours_of_a_budget() -> None:
    assert price(of("budget of energy")).max() == pytest.approx(VOLL, rel=RTOL)
    assert price(of("budget of energy", options__loadSheddingCost=300.0)).max() == pytest.approx(300.0, rel=RTOL)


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
TOGETHER = [(f, r["instrument"]) for f in SETS if f.name in ("policy loan", "guarantee", "foreign capital", "REC income", "public grant for lines", "public loan for lines")
            for r in f.sheets[f"{P}Policies"]] + [(SET_OF["carbon floor"], "carbon_price"), (SET_OF["carbon floor"], "carbon_receiver")]


def annuity(rate: float, years: int = 20) -> float:
    """a = r / (1 - (1 + r)^-N), 1/yr."""
    return rate / (1 - (1 + rate) ** -years)


def outcome(name: str, **sheets: Any) -> Played:
    f = SET_OF[name]
    return play(project(**{**f.sheets, **sheets}), f.settings)


@pytest.mark.parametrize(("function", "sheet", "row", "column"), cells(SETS))
def test_a_missing_value_of_a_policy_set_stops_the_start_and_its_dry_run(server: dict[str, Any], function: MarketFunction, sheet: str, row: int, column: str) -> None:
    check_market_stops(server, function, sheet, row, column)


@pytest.mark.parametrize(("function", "instrument"), [pytest.param(f, i, id=f"{f.name}: {i}") for f, i in TOGETHER])
def test_an_instrument_that_another_needs_is_named(server: dict[str, Any], function: MarketFunction, instrument: str) -> None:
    given = function.without()
    given[f"{P}Policies"] = [r for r in given[f"{P}Policies"] if r["instrument"] != instrument]
    said = check(server, given, function.settled())
    assert refused(server, given, function.settled()) == said
    assert [t for t in said if f"{P}Policies" in t and instrument in t], said


@pytest.mark.parametrize("function", SETS, ids=lambda f: f.name)
def test_optional_values_of_a_policy_set_may_be_empty(server: dict[str, Any], function: MarketFunction) -> None:
    assert check(server, function.with_blanks(), function.settled()) == []
    np.testing.assert_allclose(play(function.with_blanks(), function.settings).smp(), play(function.without(), function.settings).smp(), rtol=RTOL)


def test_a_policy_set_that_does_not_exist_is_named(server: dict[str, Any]) -> None:
    f = SET_OF["investment subsidy"]
    assert check(server, f.without(), f.settled() | {"policy": "other"}) == [f"policy: other is not in {P}Policies"]


EQUITY = 0.5e6 * annuity(0.1)


@pytest.mark.parametrize(("name", "yearly"), [
    ("investment subsidy", 0.9e6 * annuity(0.1)),
    ("public connection", 1.05e6 * annuity(0.1)),
    ("interest support", 0.5e6 * annuity(0.05 - 0.01) + EQUITY),
    ("policy loan", 0.2e6 * annuity(0.01) + 0.3e6 * annuity(0.05) + EQUITY),
    ("guarantee", 0.5e6 * annuity(0.03 + 0.005) + EQUITY),
    ("foreign capital", 0.5e6 * annuity(0.5 * 0.05 + 0.5 * (0.01 + 0.01)) + EQUITY),
    ("base rate", 0.5e6 * annuity(0.02 + 0.02) + EQUITY),
    ("return of equity", 1e6 * annuity(0.08)),
    ("price of risk", 1e6 * annuity(0.02 + 0.3 * 0.3)),
    ("risk-free rate", 1e6 * annuity(0.01 + 0.4 * 0.3)),
    ("carbon price of a project", 1e6 * annuity(0.1) + CARBON * 0.3 * ENERGY),
    ("policies that are chosen", 1e6 * annuity(0.1)),                       # nobody applied for it
    ("policies that do not go together", 0.9e6 * (0.5 * annuity(0.05) + 0.5 * annuity(0.1))),  # the first is had, the second is not
])
def test_the_price_a_project_needs_under_a_policy(name: str, yearly: float) -> None:
    """p = (A + F) / E + v, where A is the yearly capital cost with the instrument: (I - S) a(r_e); D a(r_d) + (I - D) a(r_e); r_e = r_f + lambda x volatility."""
    np.testing.assert_allclose(outcome(name).seen("needed_price", "new"), (yearly + 20_000) / ENERGY + 2, rtol=1e-8)


def test_the_carbon_price_of_a_day() -> None:
    """p = min(max(P, F), K); the offer is c + p (r - free). What is paid up to P goes to its receiver, what is above it to that of the floor."""
    np.testing.assert_allclose(outcome("carbon price of a day").smp(), COST + CARBON * RATIO, rtol=RTOL)
    floor = outcome("carbon floor")
    np.testing.assert_allclose(floor.smp(), COST + 80 * RATIO, rtol=RTOL)
    np.testing.assert_allclose([floor.paid("carbon", "Gen", "outside"), floor.paid("carbon_floor", "Gen", "Pool")], [CARBON * RATIO * DAY, 30 * RATIO * DAY], rtol=RTOL)
    np.testing.assert_allclose(outcome("carbon ceiling").smp(), COST + 30 * RATIO, rtol=RTOL)
    free = outcome("free allowances")
    np.testing.assert_allclose(free.smp(), COST + CARBON * (RATIO - 0.1), rtol=RTOL)
    np.testing.assert_allclose(free.paid("carbon", "Gen", "Pool"), CARBON * (RATIO - 0.1) * DAY, rtol=RTOL)


def test_certificates_are_paid_and_missing_ones_are_penalised() -> None:
    """REC income: weight x price x energy. Obligation: share x energy - weight x energy certificates are missing, at the penalty. A user who has to hold them buys at the price."""
    np.testing.assert_allclose(outcome("REC income").paid("certificates", "Pool", "Gen"), 1.5 * 10 * DAY, rtol=RTOL)
    np.testing.assert_allclose(outcome("obligation").paid("certificate_shortfall", "Gen", "Pool"), 40 * (0.1 - 0.05) * DAY, rtol=RTOL)
    duty = SET_OF["obligation"].sheets[f"{P}Obligations"][0] | {"applies_to": "Works", "share": 0.05, "base": "use"}
    np.testing.assert_allclose(outcome("obligation", **{f"{P}Obligations": [duty]}).paid("certificates", "Works", "Gen"), 30 * 0.05 * DAY, rtol=RTOL)


def test_public_money_for_a_line() -> None:
    """10 MW for 1000 each, over 10 years: half granted, (I / 2) a(5 %); half lent at 1 %, (I / 2) (a(5 %) + a(1 %))."""
    def yearly(name: str) -> float:
        return next(float(r["recovery"]) for r in outcome(name).state["state_grid_years"] if r["year"] == YEAR + 1)

    np.testing.assert_allclose(yearly("public grant for lines"), 5000 * annuity(0.05, 10), rtol=RTOL)
    np.testing.assert_allclose(yearly("public loan for lines"), 5000 * (annuity(0.05, 10) + annuity(0.01, 10)), rtol=RTOL)


def test_a_limit_gives_the_grant_to_the_lowest_bid_that_fits() -> None:
    """The money is for 5 MW. Two plants of 5 MW apply: the one that bids less has it."""
    plants = [r | {"project": n, "max_mw": 5} for r in invests()[f"{P}Projects"] for n in ("new", "other")]
    asked = [{"step": 1, "actor": "Gen", "kind": "apply", "subject": n, "time": str(YEAR), "quantity": 5, "unit": "MW", "combination": "investment_subsidy", "price": bid}
             for n, bid in (("new", 9e4), ("other", 8e4))]
    grants = [r | {"applies_to": "all"} for r in SET_OF["limit of a policy"].sheets[f"{P}Policies"]]
    done = outcome("limit of a policy", **{f"{P}Projects": plants, f"{P}Policies": grants, f"{P}_decisions": asked})
    assert [r["project"] for r in done.state["state_awards"]] == ["other"]


@pytest.mark.parametrize("stated", [20.0, 100.0])
def test_link_carbon_price_of_the_policy_set_to_the_day_and_to_the_project(stated: float) -> None:
    rows_ = [r | {"value": stated} for r in SET_OF["carbon price of a day"].sheets[f"{P}Policies"]]
    np.testing.assert_allclose(outcome("carbon price of a day", **{f"{P}Policies": rows_}).smp(), COST + stated * RATIO, rtol=RTOL)
    both = outcome("carbon price of a project", **{f"{P}Policies": rows_})
    np.testing.assert_allclose(both.seen("needed_price", "new"), (1e6 * annuity(0.1) + 20_000) / ENERGY + 2 + stated * 0.3, rtol=1e-8)


def test_link_discount_rate_of_the_settings_does_not_change_a_day() -> None:
    """The rate of the Settings is read where years are compared; a day with a carbon price costs the same at any."""
    for rate in (RATE, 0.5):
        np.testing.assert_allclose(price(of("carbon price", scenario__discountRate=rate)), COST + CARBON * RATIO, rtol=RTOL)
