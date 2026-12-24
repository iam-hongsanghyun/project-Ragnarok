"""The market functions together on one run: reserves, capacity market, day-ahead and real time, companies, market rules and the stages of the market.

Every case is the base model (``backend/tests/_base_model.py``) plus one change; the expected value is the base answer plus a difference stated by hand.
A solve is shared by the cases that read the same run.

Hand-overs (who writes -> who reads), and the case of each:

- reserves -> dispatch, prices and cost of the run: ``test_reserve_moves_dispatch_from_the_dearest_provider``, ``test_reserve_equal_to_the_headroom_changes_nothing``,
  ``test_reserve_short``
- reserves -> company statement: ``test_company_statement_has_the_reserve_income``
- capacity market -> retirement -> size of the units: ``test_capacity_market_clears_at_the_missing_money``, ``test_capacity_market_short_of_the_peak``
- capacity market -> company breakdown, statement and finance: ``test_capacity_payment_reaches_the_companies_once``
- company breakdown, statement and finance -> comparison: ``test_company_comparison_joins_the_three_company_results``
- investment periods -> company statement: ``test_company_tonnes_with_investment_periods``
- reserves <-> capacity market: ``test_reserve_and_capacity_market_that_do_not_touch``, ``test_reserve_keeps_the_capacity_that_the_market_asks_for``
- forecast sheet -> day-ahead -> real time -> settlement: ``test_forecast_error_is_settled_at_the_real_time_price``,
  ``test_merged_forecast_takes_the_place_of_the_one_before``
- reserves + fixed capacity payment + day-ahead + companies in one run: ``test_all_three_in_one_run``
- settings -> project file -> run: ``test_settings_reach_the_run_through_the_project_file``
- market simulation -> units, owners, reserve products: ``test_market_simulation_pays_what_the_load_pays``, ``test_pay_as_bid_pays_the_cost``,
  ``test_auction_and_optimisation_hold_the_same_reserve``
- market rules -> a day of the market: ``test_offer_at_the_cap``, ``test_offer_above_the_cap``, ``test_day_with_a_reserve_rule``,
  ``test_reserve_of_nothing_is_refused``
- market rules -> project file -> a day of the market: ``test_market_rule_through_tool_and_project_file``
- LT / PASA / MT -> ST -> ledger: ``test_stages_leave_the_base_day_as_it_is``
"""
from __future__ import annotations

import copy as copying
import os
import queue
import sys
import tempfile
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from numpy.testing import assert_allclose

# The app reads its data folder once, when it is imported: a run of this file alone gives it one of its own.
os.environ.setdefault("RAGNAROK_DATA_DIR", str(Path(tempfile.mkdtemp(prefix="market-interaction-")) / "data"))

from backend.tests import _base_model as base
from backend.tests import _function_check as check

A_YEAR = 1 / base.YEARS  # 1095: from the run to a year
LOAD_PAYS = sum(p * mw * base.WEIGHT for p, mw in zip(base.PRICE, base.LOAD, strict=True))  # 28400
REVENUE = {"North": 19800.0, "South": 8600.0}  # coal; gas 7600 + oil 1000
FUEL = {"North": 7800.0, "South": 5000.0}

#: Fixed cost of a year per MW; in the run 40, 20 and 8 per MW.
FIXED = {"coal": 43800.0, "gas": 21900.0, "oil": 8760.0}
CREDIT = {"coal": 0.9, "gas": 0.8, "oil": 0.5}
CREDITS = [{"carrier": carrier, "credit": credit} for carrier, credit in CREDIT.items()]

RETIRE = {"enabled": True, "units": "all"}
CLEARING = {"enabled": True, "mode": "clearing", "requirement": "mw", "credits": CREDITS}
PAID = {"enabled": True, "mode": "fixed", "payment": 8760, "credits": CREDITS}  # 8 per MW in the run
#: 22 MW held by coal or gas. In snapshot 3 (170 MW) coal is full, so gas holds them: 38 MW of gas instead of 60, and 32 MW of oil instead of 10.
HELD = 22.0
RESERVE = {"enabled": True, "requirementType": "fixed", "requirementMw": HELD, "providerSelector": "carrier=coal|gas"}
RESERVE_ENERGY = {"coal": 780.0, "gas": 200 - HELD * 2, "oil": 20 + HELD * 2}
RESERVE_COST = base.TOTAL + HELD * (50 - 20) * 2  # 14120
RESERVE_PAID = HELD * (50 - 20) * 2  # 1320: the price is what one more MW costs, oil instead of gas

SOLVES: Counter[str] = Counter()


def near(got: Any, expected: Any) -> None:
    assert_allclose(got, expected, rtol=1e-6, atol=1e-6)


# the app ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def part() -> Iterator[check.Part]:
    """The app in this process with a folder of its own, and the base model loaded once."""
    data = Path(os.environ["RAGNAROK_DATA_DIR"])
    assert data.name == "data", "the copy of a stored model looks for <folder>/data/session"
    from backend.app.main import app
    from backend.run.queue.files import _queue_payload_path

    assert data.resolve() in _queue_payload_path("x").resolve().parents, "the app was imported with another data folder: set RAGNAROK_DATA_DIR for the whole test run"
    app.middleware_stack = None  # another file of this process may have started the app; the counter of Part is added before a start
    kept = [(m, c, getattr(m, c)) for n, m in list(sys.modules.items()) if n.split(".")[0] == "backend" for c in ("SECRETS_PATH", "ENV_FILE") if isinstance(getattr(m, c, None), Path)]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(check.Guard, "install", lambda *_: None)  # it closes sockets and processes for good, also for the files after this one
        made = check.Part("market", data.parent)
        base.load_once(made, "market-base")
        yield made
        made.client.close()
    for module, constant, value in kept:
        setattr(module, constant, value)
    print("\nuploads, copies and runs of test_market.py:", dict(made.counts), dict(SOLVES))


def finish(part: check.Part, item: str) -> dict[str, Any]:
    """Solves a staged run in this process, as the worker does, and returns the stored result."""
    from backend.run.queue.files import _queue_payload_path
    from backend.run.queue.worker import _solve_worker

    answer: queue.Queue[Any] = queue.Queue()
    _solve_worker(str(_queue_payload_path(item)), answer)
    SOLVES["runs solved"] += 1
    outcome = answer.get(timeout=1)
    assert outcome[0] == "ok", outcome[1]
    return {"run": outcome[1], **part.api("GET", f"/api/runs/{outcome[1]}")["result"]}


def solve(part: check.Part, session: str, **options: Any) -> dict[str, Any]:
    return finish(part, part.api("POST", "/api/queue", {"sessionId": session, "scenario": {}, "options": options}, params={"staged": True})["id"])


def prices(run: dict[str, Any]) -> list[float]:
    return [r["value"] for r in run["systemPriceSeries"]]


def energy(run: dict[str, Any]) -> list[float]:
    found = {r["name"]: r["value"] for r in run["generatorEnergy"]}
    return [found[name] for name in base.SIZE]


def cost(run: dict[str, Any]) -> dict[str, float]:
    return {r["label"]: r["value"] for r in run["costBreakdown"] if r["value"]}


def reserve_prices(run: dict[str, Any]) -> list[float]:
    return [r["value"] for r in run["reserve"]["priceSeries"]]


def by(rows: list[dict[str, Any]], key: str, value: str) -> dict[str, Any]:
    return {r[key]: r.get(value) for r in rows}


def same(got: dict[str, Any], expected: dict[str, float]) -> None:
    assert set(got) == set(expected)
    near([got[k] for k in expected], list(expected.values()))


# the runs, each solved once -----------------------------------------------------


@pytest.fixture(scope="module")
def plain(part: check.Part) -> dict[str, Any]:
    return solve(part, "market-base")


@pytest.fixture(scope="module")
def held(part: check.Part) -> dict[str, Any]:
    return solve(part, "market-base", reserveConfig=RESERVE)


@pytest.fixture(scope="module")
def retiring(part: check.Part) -> str:
    """A copy of the base with the yearly fixed cost of each unit."""
    session = base.copy(part, "market-base", "market-fixed-cost")
    ops = [{"op": "set", "row": row, "column": "fom_cost", "value": FIXED[name]} for row, name in enumerate(base.SIZE)]
    assert "fom_cost" in part.api("PATCH", "/api/session/sheet/generators", {"sessionId": session, "ops": ops})["columns"]
    return session


@pytest.fixture(scope="module")
def cleared(part: check.Part, retiring: str) -> dict[str, Any]:
    return solve(part, retiring, retirementConfig=RETIRE, capacityMarketConfig=CLEARING | {"requirementMw": 150})


@pytest.fixture(scope="module")
def settled(part: check.Part) -> dict[str, Any]:
    """Settings by MCP tool, saved as a project file, opened in another session, started there by MCP tool without any option."""
    values = {
        "reserveConfig": RESERVE, "capacityMarketConfig": PAID, "dayAheadConfig": {"enabled": True, "reserveHeldPct": 100},
        "rolling": True, "rollingWindowHours": base.HOURS, "rollingOverlapHours": 0,
    }
    def stored(session: str) -> Any:
        return part.api("GET", "/api/session/run-settings", params={"session_id": session})

    session = base.copy(part, "market-base", "market-settings")
    part.tool_with(session, "set_run_settings", values=values)
    given = stored(session)
    opened = open_again(part, session, "market-opened")
    item = part.tool_with(opened, "submit_solve", staged=True)["jobId"]
    return {"given": given, "opened": stored(opened), "tool": part.tool(opened, "get_run_settings"), "session": opened} | finish(part, item)


def open_again(part: check.Part, session: str, label: str) -> str:
    """The project file of a session, opened in a new one."""
    file = part.api("GET", "/api/project-file", params={"session_id": session})
    opened = part.new_session(label)
    part.api("POST", "/api/project-file", params={"session_id": opened}, files={"file": ("project.db", file, "application/octet-stream")})
    return opened


# companies ----------------------------------------------------------------------


def test_companies_of_the_base_run_add_up(plain: dict[str, Any]) -> None:
    near(energy(plain), list(base.ENERGY.values()))
    near(prices(plain), base.PRICE)
    assert cost(plain) == {"Fuel cost": base.TOTAL}
    rows = plain["companies"]["companies"]
    same(by(rows, "company", "revenue"), REVENUE)
    near(sum(r["revenue"] for r in rows), LOAD_PAYS)  # what the load pays is what the companies get
    same(by(rows, "company", "emissionsTonnes"), {"North": base.TONNES["coal"], "South": base.TONNES["gas"] + base.TONNES["oil"]})
    statement = plain["companyStatement"]
    same(by(statement["companies"], "company", "revenue"), {k: v * A_YEAR for k, v in REVENUE.items()})
    same(by(statement["companies"], "company", "fuelVomCost"), {k: v * A_YEAR for k, v in FUEL.items()})
    same(by(statement["companies"], "company", "netMargin"), {k: (REVENUE[k] - FUEL[k]) * A_YEAR for k in REVENUE})  # 12000 and 3600 in the run
    for line in ("revenue", "fuelVomCost", "netMargin", "emissionsTonnes", "energyMWh"):
        near(statement["totals"][line], sum(r[line] for r in statement["companies"]))
    same(by(plain["companyFinance"]["companies"], "company", "annualMargin"), {k: (REVENUE[k] - FUEL[k]) * A_YEAR for k in REVENUE})


def test_company_tonnes_with_investment_periods(part: check.Part) -> None:
    """The tonnes of a company follow its energy, also where a period stands for several years."""
    periods = [{"period": year, "objectiveWeight": 1, "yearsWeight": years} for year, years in ((2030, 5), (2035, 3))]
    run = solve(part, "market-base", pathwayConfig={"enabled": True, "planningMode": "pathway", "snapshotMappingMode": "repeat_all_snapshots", "periods": periods})
    rows = run["companyStatement"]["companies"]
    tonnes = {"North": base.TONNES["coal"] / 780, "South": (base.TONNES["gas"] + base.TONNES["oil"]) / 220}  # t per MWh
    same({r["company"]: r["emissionsTonnes"] / r["energyMWh"] for r in rows}, tonnes)
    near(run["companyStatement"]["totals"]["emissionsTonnes"] * run["companyStatement"]["totals"]["energyMWh"] ** -1, sum(base.TONNES.values()) / 1000)


def test_company_comparison_joins_the_three_company_results(part: check.Part, cleared: dict[str, Any]) -> None:
    """The comparison of a stored run: size from the breakdown, a year of revenue and margin from the statement, value from the finance block."""
    rows = part.api("GET", f"/api/runs/{cleared['run']}/companies")["items"]
    same(by(rows, "company", "capacityMW"), {"North": 100, "South": 60 + 24})
    same(by(rows, "company", "revenue"), {k: v * A_YEAR for k, v in REVENUE.items()})
    for key, block in (("netMargin", "companyStatement"), ("npv", "companyFinance")):
        same(by(rows, "company", key), by(cleared[block]["companies"], "company", key))
    assert part.tool("market-base", "compare_companies", run_name=cleared["run"])["items"] == rows


# reserves -----------------------------------------------------------------------


def test_reserve_moves_dispatch_from_the_dearest_provider(held: dict[str, Any]) -> None:
    same(dict(zip(base.SIZE, energy(held), strict=True)), RESERVE_ENERGY)
    near(cost(held)["Fuel cost"], RESERVE_COST)
    near(prices(held), base.PRICE)  # oil sets the price of snapshot 3 as before
    near(reserve_prices(held), [0, 0, 50 - 20, 0])
    near([r["value"] for r in held["reserve"]["providedMwSeries"]], [HELD] * 4)
    paid = by(held["reserve"]["byGenerator"], "name", "meanReservePriceRevenue")
    near([paid["gas"], sum(paid.values())], [RESERVE_PAID, RESERVE_PAID])
    # Gas earns with energy and reserve what it earned with energy alone, for its cost is lower by the energy it does not make.
    gas = sum(p * mw * 2 for p, mw in zip(base.PRICE, (0, 30, 60 - HELD, 10), strict=True))
    near(gas + paid["gas"] - RESERVE_ENERGY["gas"] * 20, 7600 - 4000)
    # The load pays energy at the price of the base; the reserve comes on top.
    near(sum(by(held["companies"]["companies"], "company", "revenue").values()), LOAD_PAYS)
    near(held["companies"]["companies"][1]["emissionsTonnes"], 80 + 12 + HELD * 2 * (0.6 - 0.4))


def test_company_statement_has_the_reserve_income(held: dict[str, Any]) -> None:
    margin = by(held["companyStatement"]["companies"], "company", "netMargin")
    near(margin["North"], 12000 * A_YEAR)
    near(margin["South"], (8600 + RESERVE_PAID - (5000 + RESERVE_PAID)) * A_YEAR)  # 3600 as without reserve
    income = by(held["companyStatement"]["companies"], "company", "reserveIncome")
    same(income, {"North": 0, "South": RESERVE_PAID * A_YEAR})
    near(held["companyStatement"]["totals"]["reserveIncome"], RESERVE_PAID * A_YEAR)


def test_reserve_short(part: check.Part) -> None:
    """37 MW asked, 30 MW free at 170 MW of load: 7 MW short. One more MWh of load is served by oil and leaves one more MW short."""
    run = solve(part, "market-base", reserveConfig=RESERVE | {"requirementMw": 37, "providerSelector": "", "shortfallPrice": 70})
    near(energy(run), list(base.ENERGY.values()))
    near([r["value"] for r in run["reserve"]["shortfallMwSeries"]], [0, 0, 7, 0])
    near([run["reserve"]["shortfallMwh"], run["reserve"]["shortfallCost"]], [7 * 2, 7 * 2 * 70])
    same(cost(run), {"Fuel cost": base.TOTAL, "Reserve shortfall": 980})
    near(reserve_prices(run), [0, 0, 70, 0])
    near(prices(run), [10, 20, 50 + 70, 20])


# capacity market ----------------------------------------------------------------


def test_capacity_market_clears_at_the_missing_money(cleared: dict[str, Any]) -> None:
    """150 MW asked: coal 100 * 0.9 + gas 60 * 0.8 = 138 are kept for their energy, oil closes the gap with 12 / 0.5 = 24 of its 40 MW.

    Oil runs at its own cost only, so the price is its whole fixed cost per credited MW. A payment is price * credit * MW * years of the run.
    """
    market = cleared["capacityMarket"]
    price = FIXED["oil"] / CREDIT["oil"]  # 17520 per MW and year
    near([market["price"], market["requirementMw"], market["creditedMw"], market["shortfallMw"]], [price, 150, 150, 0])
    same(by(market["rows"], "name", "capacityMw"), {"coal": 100, "gas": 60, "oil": 24})
    same(by(market["rows"], "name", "incomeRun"), {"coal": 1440, "gas": 768, "oil": 192})
    near([market["paidRun"], market["paidPerYear"]], [150 * price * base.YEARS, 150 * price])
    near(market["paidRun"], sum(r["incomeRun"] for r in market["rows"]))
    near(prices(cleared), base.PRICE)
    near(energy(cleared), list(base.ENERGY.values()))
    same(cost(cleared), {"Fuel cost": base.TOTAL, "Fixed O&M (fom_cost)": 100 * 40 + 60 * 20 + 24 * 8})
    same({r["name"]: r["retiredMw"] for r in cleared["retirement"]["rows"]}, {"coal": 0, "gas": 0, "oil": 16})


def test_capacity_payment_reaches_the_companies_once(cleared: dict[str, Any]) -> None:
    income = {"North": 1440.0, "South": 768.0 + 192}
    fixed = {"North": 4000.0, "South": 1200.0 + 192}
    margin = {k: (REVENUE[k] + income[k] - FUEL[k] - fixed[k]) * A_YEAR for k in income}  # 9440 and 3168 in the run
    same(by(cleared["companies"]["companies"], "company", "capacityIncome"), income)
    same(by(cleared["companies"]["companies"], "company", "revenue"), REVENUE)
    statement = cleared["companyStatement"]
    same(by(statement["companies"], "company", "netMargin"), margin)
    near(statement["totals"]["capacityIncome"], cleared["capacityMarket"]["paidPerYear"])
    near(statement["totals"]["netMargin"], sum(margin.values()))
    same(by(cleared["companyFinance"]["companies"], "company", "annualMargin"), margin)


def test_capacity_market_short_of_the_peak(part: check.Part, retiring: str) -> None:
    """The peak of the load plus 10 %: 187 MW, of which all units give 158. The price is the shortfall price, 24 per MW in the run, and all is kept."""
    run = solve(part, retiring, retirementConfig=RETIRE, capacityMarketConfig=CLEARING | {"requirement": "peak", "marginPct": 10, "shortfallPrice": 26280})
    market = run["capacityMarket"]
    near([market["peakMw"], market["requirementMw"], market["creditedMw"], market["shortfallMw"]], [170, 187, 158, 29])
    near([market["price"], market["shortfallCostRun"], market["paidRun"]], [26280, 29 * 24, 158 * 24])
    same(cost(run), {"Fuel cost": base.TOTAL, "Missing capacity at the shortfall price": 696, "Fixed O&M (fom_cost)": 4000 + 1200 + 40 * 8})
    near(prices(run), base.PRICE)


def test_fixed_payment_and_the_price_of_energy(part: check.Part, retiring: str) -> None:
    """A payment of 4 per MW in the run leaves oil 8 - 4 * 0.5 = 6 per MW to earn in the two hours it is needed: 10 MW are kept and the price is 50 + 6 / 2."""
    run = solve(part, retiring, retirementConfig=RETIRE, capacityMarketConfig=PAID | {"payment": 4380})
    same(by(run["capacityMarket"]["rows"], "name", "capacityMw"), {"coal": 100, "gas": 60, "oil": 10})
    near(prices(run), [10, 20, 53, 20])
    near(run["capacityMarket"]["paidRun"], (90 + 48 + 5) * 4)
    revenue = by(run["companies"]["companies"], "company", "revenue")
    same(revenue, {"North": 19800 + 3 * 200, "South": 8600 + 3 * 140})


# reserves and the capacity market -----------------------------------------------


def test_reserve_and_capacity_market_that_do_not_touch(part: check.Part, retiring: str, held: dict[str, Any], cleared: dict[str, Any]) -> None:
    """156 MW asked: 36 MW of oil, more than the 32 MW that run while gas holds the reserve. Each market gives what it gives alone."""
    run = solve(part, retiring, retirementConfig=RETIRE, reserveConfig=RESERVE, capacityMarketConfig=CLEARING | {"requirementMw": 156})
    near(energy(run), energy(held))
    near(prices(run), prices(held))
    near(reserve_prices(run), reserve_prices(held))
    near(run["capacityMarket"]["price"], cleared["capacityMarket"]["price"])
    near([run["capacityMarket"]["creditedMw"], run["capacityMarket"]["paidRun"]], [156, 2400 + 6 * 16])
    same(cost(run), {"Fuel cost": RESERVE_COST, "Fixed O&M (fom_cost)": 5392 + 12 * 8})
    income = by(run["companies"]["companies"], "company", "capacityIncome")
    same(income, {"North": 90 * 16, "South": (48 + 18) * 16})  # the payment for capacity alone, not the reserve


def test_reserve_keeps_the_capacity_that_the_market_asks_for(part: check.Part, retiring: str) -> None:
    """150 MW asked: the 32 MW of oil that run give 154, so capacity has no price and oil earns its 8 per MW in the two hours: 50 + 8 / 2 = 54, reserve 54 - 20."""
    run = solve(part, retiring, retirementConfig=RETIRE, reserveConfig=RESERVE, capacityMarketConfig=CLEARING | {"requirementMw": 150})
    same(by(run["capacityMarket"]["rows"], "name", "capacityMw"), {"coal": 100, "gas": 60, "oil": 10 + HELD})
    near([run["capacityMarket"]["price"], run["capacityMarket"]["creditedMw"], run["capacityMarket"]["paidRun"]], [0, 154, 0])
    near(prices(run), [10, 20, 54, 20])
    near(reserve_prices(run), [0, 0, 34, 0])


# day-ahead and real time --------------------------------------------------------


def give_forecast(part: check.Part, session: str, third: float, **sheets: Any) -> dict[str, list[dict[str, Any]]]:
    """Merges a forecast of the load with ``third`` MW in snapshot 3; the forecast and the loads of the session after it."""
    rows = [{"snapshot": t, "town": mw} for t, mw in zip(base.TIMES, (90.0, 130.0, third, 110.0), strict=True)]
    fragment = {"snapshots": list(base.TIMES), "sheets": {"RAGNAROK_ForecastLoad": rows, **sheets}}
    part.api("POST", "/api/session/merge-fragment", {"sessionId": session, "fragment": fragment, "apply": True})
    return {name: part.api("GET", f"/api/session/sheet/{name}", params={"session_id": session})["rows"] for name in ("RAGNAROK_ForecastLoad", "loads")}


def test_merged_forecast_takes_the_place_of_the_one_before(part: check.Part) -> None:
    """The hours of a forecast are matched as those of every other time series; the forecast of a load that gets another name goes to that load."""
    session = base.copy(part, "market-base", "market-forecast-again")
    give_forecast(part, session, 160)
    got = give_forecast(part, session, 150)["RAGNAROK_ForecastLoad"]
    assert [(r["snapshot"], r["town"]) for r in got] == list(zip(base.TIMES, (90, 130, 150, 110), strict=True))
    got = give_forecast(part, session, 140, loads=[{"name": "town", "bus": "grid"}])
    new = got["loads"][1]["name"]
    assert new != "town"
    assert [(r["town"], r[new]) for r in got["RAGNAROK_ForecastLoad"]] == [(90, 90), (130, 130), (150, 140), (110, 110)]


def test_forecast_error_is_settled_at_the_real_time_price(part: check.Part) -> None:
    """150 MW forecast in snapshot 3 where 170 come: gas sets the day-ahead price there (20), and the 20 MW more are paid at 50 in real time."""
    session = base.copy(part, "market-base", "market-forecast")
    give_forecast(part, session, 150)
    run = solve(part, session, dayAheadConfig={"enabled": True}, rollingConfig={"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 0})
    ahead = run["dayAhead"]
    near([r["priceDayAhead"] for r in ahead["series"]], [10, 20, 20, 20])
    near([r["priceRealTime"] for r in ahead["series"]], base.PRICE)
    same(by(ahead["assets"], "name", "dayAheadRevenue"), {
        "coal": 19800 - 100 * 2 * (50 - 20), "gas": 7600 - 60 * 2 * 50 + 50 * 2 * 20, "oil": 0, "town": -(LOAD_PAYS - 170 * 2 * 50 + 150 * 2 * 20)})
    same(by(ahead["assets"], "name", "realTimeRevenue"), {"coal": 0, "gas": 10 * 2 * 50, "oil": 10 * 2 * 50, "town": -20 * 2 * 50})
    near(sum(r["revenue"] for r in ahead["assets"]), 0)  # paid = received
    near([ahead["cost"]["dayAhead"], ahead["cost"]["realTime"]], [base.TOTAL - 10 * 2 * 50 - 10 * 2 * 20, base.TOTAL])
    near(ahead["forecast"]["load"]["forecastMwh"], 1000 - 20 * 2)
    near(energy(run), list(base.ENERGY.values()))
    # The company blocks value the real-time schedule at the real-time price (price * dispatch), not at the two settlements.
    same(by(run["companies"]["companies"], "company", "revenue"), REVENUE)


# all in one run -----------------------------------------------------------------


def test_settings_reach_the_run_through_the_project_file(part: check.Part, settled: dict[str, Any]) -> None:
    assert settled["given"] == settled["opened"] == settled["tool"]
    assert settled["given"]["problems"] == []
    for study, block in (("reserves", "reserve"), ("capacity-market", "capacityMarket"), ("company-breakdown", "companies"), ("company-statement", "companyStatement"), ("day-ahead", "dayAhead")):
        answer = part.tool(settled["session"], "get_study_result", run_name=settled["run"], study=study)
        assert holds(answer, settled[block]), study


def holds(answer: Any, block: Any) -> bool:
    """Whether a block is somewhere in an answer as it is."""
    return answer == block or any(holds(v, block) for v in (answer.values() if isinstance(answer, dict) else answer if isinstance(answer, list) else ()))


def test_all_three_in_one_run(settled: dict[str, Any], held: dict[str, Any]) -> None:
    """Day-ahead without a forecast error, 22 MW of reserve and 8 per credited MW for fixed units: each gives what it gives alone."""
    near(energy(settled), energy(held))
    near(prices(settled), prices(held))
    near(reserve_prices(settled), reserve_prices(held))
    assert cost(settled) == cost(held)  # a payment to units that no one sizes is no cost of the run
    income = {"North": 90 * 8.0, "South": (48 + 20) * 8.0}
    near([settled["capacityMarket"]["creditedMw"], settled["capacityMarket"]["paidRun"]], [158, sum(income.values())])
    same(by(settled["companies"]["companies"], "company", "capacityIncome"), income)
    same(by(settled["companies"]["companies"], "company", "revenue"), REVENUE)
    # Each payment once: the margin is that of the reserve run plus the capacity payment.
    alone = by(held["companyStatement"]["companies"], "company", "netMargin")
    same(by(settled["companyStatement"]["companies"], "company", "netMargin"), {k: alone[k] + income[k] * A_YEAR for k in income})
    ahead = settled["dayAhead"]
    same(by(ahead["assets"], "name", "reserveRevenue"), {"coal": 0, "gas": RESERVE_PAID, "oil": 0, "town": 0})
    same(by(ahead["assets"], "name", "dayAheadRevenue"), {"coal": 19800, "gas": 7600 - HELD * 2 * 50, "oil": 1000 + HELD * 2 * 50, "town": -LOAD_PAYS})
    near([r["realTimeRevenue"] for r in ahead["assets"]], [0] * 4)
    near([ahead["cost"]["dayAhead"], ahead["cost"]["realTime"]], [RESERVE_COST] * 2)


# market simulation --------------------------------------------------------------


def test_market_simulation_pays_what_the_load_pays(part: check.Part) -> None:
    """Merit order with offers at cost: prices and dispatch of the optimisation."""
    run = solve(part, "market-base", marketSimConfig={"enabled": True})
    market = run["marketSimulation"]
    near(prices(run), base.PRICE)
    near(energy(run), list(base.ENERGY.values()))
    same(by(market["units"], "name", "profit"), {"coal": 12000, "gas": 3600, "oil": 0})
    same(by(market["participants"], "participant", "revenue"), REVENUE)
    same(by(market["participants"], "participant", "cost"), FUEL)
    near([market["summary"]["totalCost"], sum(u["revenue"] for u in market["units"])], [LOAD_PAYS] * 2)


def test_pay_as_bid_pays_the_cost(part: check.Part) -> None:
    market = solve(part, "market-base", marketSimConfig={"enabled": True, "pricing": "payAsBid"})["marketSimulation"]
    same(by(market["participants"], "participant", "revenue"), FUEL)
    near([market["summary"]["totalCost"], sum(u["revenue"] for u in market["units"])], [base.TOTAL] * 2)
    near([u["profit"] for u in market["units"]], [0] * 3)


def test_auction_and_optimisation_hold_the_same_reserve(part: check.Part, held: dict[str, Any]) -> None:
    run = solve(part, "market-base", marketSimConfig={"enabled": True, "engine": "auction"}, reserveConfig=RESERVE)
    near(energy(run), energy(held))
    near(prices(run), prices(held))
    near(reserve_prices(run), reserve_prices(held))
    market = run["marketSimulation"]
    # The owners get energy and reserve, once each: together what the load pays for both.
    same(by(market["participants"], "participant", "revenue"), {"North": 19800, "South": 8600 + RESERVE_PAID})
    same(by(market["participants"], "participant", "profit"), {"North": 12000, "South": 3600})
    near([market["auction"]["settlement"]["loadPayment"], market["auction"]["settlement"]["reservePayment"]], [LOAD_PAYS, RESERVE_PAID])
    near(market["summary"]["totalCost"], LOAD_PAYS + RESERVE_PAID)


# market rules on one day --------------------------------------------------------


def offers(oil: float) -> list[dict[str, Any]]:
    """Each owner offers all of a unit at its cost, and oil at a price of its own."""
    return [{"actor": base.OWNER[u], "kind": "offer", "subject": u, "quantity": base.SIZE[u], "unit": "MW", "price": p} for u, p in (base.COST | {"oil": oil}).items()]


def day(rules: dict[str, Any], **tables: Any) -> dict[str, Any]:
    return {"day": "2030-06-01", "tables": {"RAGNAROK_SimMarket": [{"name": k, "value": v} for k, v in rules.items()], **tables}}


def zone_or_system(answer: dict[str, Any], name: str) -> list[float]:
    return [r["value"] for r in answer["tables"]["prices"] if r["name"] == name]


CAPPED = {"price_rule": "uniform", "offer_rule": "offer"}


@pytest.mark.parametrize(("rules", "oil", "third"), [
    ({"price_cap": 55}, 55, 55),  # exactly at the cap, above its cost of 50: accepted, and it sets the price of snapshot 3 only
    ({"price_cap": 40, "offer_above_cap": "at_cost"}, 50, 50),  # dearer than the cap, but at its own cost
], ids=["at the cap", "at its cost"])
def test_offer_at_the_cap(part: check.Part, rules: dict[str, Any], oil: float, third: float) -> None:
    body = {"sessionId": "market-base", **day(CAPPED | rules, decisions=offers(oil))}
    answer = part.api("POST", "/api/market/dispatch", body)
    near(zone_or_system(answer, "smp"), [10, 20, third, 20])
    same(by(answer["assets"], "asset", "mwh"), base.ENERGY)
    near(answer["costs"]["actual"]["total"], base.TOTAL)  # the cost, not the offer
    tool = part.tool("market-base", "try_market_day", day=body["day"], tables=body["tables"])
    assert (tool["assets"], tool["costs"], tool["tables"]["prices"]) == (answer["assets"], answer["costs"], answer["tables"]["prices"])


@pytest.mark.parametrize(("rules", "oil", "said"), [
    ({"price_cap": 55}, 56, "price 56 is above price_cap 55"),
    ({"price_cap": 40, "offer_above_cap": "at_cost"}, 51, "price 51 is above price_cap 40"),
    ({"price_cap": 40, "offer_above_cap": "refuse"}, 50, "price 50 is above price_cap 40"),
])
def test_offer_above_the_cap(part: check.Part, rules: dict[str, Any], oil: float, said: str) -> None:
    """The cap is a limit of an offer, not of the price: an offer above it is refused by name."""
    with pytest.raises(RuntimeError, match=f"422.*{said}"):
        part.api("POST", "/api/market/dispatch", {"sessionId": "market-base", **day(CAPPED | rules, decisions=offers(oil))})


@pytest.mark.parametrize(("need", "providers", "moved", "price"), [
    (HELD, "carrier=coal|gas", HELD, 30),
    (30, "", 0, 0),  # exactly the 200 - 170 MW that are free
], ids=["22 MW", "the headroom"])
def test_day_with_a_reserve_rule(part: check.Part, need: float, providers: str, moved: float, price: float) -> None:
    """The rule ``reserve.*`` of the market gives on one day what ``reserveConfig`` gives in a run."""
    rules = {"price_rule": "zonal", "reserve.requirementType": "fixed", "reserve.requirementMw": need} | ({"reserve.providerSelector": providers} if providers else {})
    answer = part.api("POST", "/api/market/dispatch", {"sessionId": "market-base", **day(rules)})
    same(by(answer["assets"], "asset", "mwh"), {"coal": 780, "gas": 200 - moved * 2, "oil": 20 + moved * 2})
    near(answer["costs"]["actual"]["total"], base.TOTAL + moved * 2 * 30)
    near(zone_or_system(answer, "zone"), base.PRICE)
    if need != 30:  # at the limit any price from 0 up is right
        near(zone_or_system(answer, "reserve") or [0] * 4, [0, 0, price, 0])


def test_reserve_of_nothing_is_refused(part: check.Part) -> None:
    rules = {"price_rule": "zonal", "reserve.requirementType": "fixed", "reserve.requirementMw": 0}
    with pytest.raises(RuntimeError, match="422.*needs requirementMw > 0"):
        part.api("POST", "/api/market/dispatch", {"sessionId": "market-base", **day(rules)})


def test_market_rule_through_tool_and_project_file(part: check.Part) -> None:
    session = base.copy(part, "market-base", "market-rule")
    for name, value in (CAPPED | {"price_cap": 55}).items():
        part.tool_with(session, "set_market_rule", name=name, value=value)
    opened = open_again(part, session, "market-rule-opened")
    sheets = [part.api("GET", "/api/session/sheet/RAGNAROK_SimMarket", params={"session_id": s})["rows"] for s in (session, opened)]
    assert sheets[0] == sheets[1]
    assert sorted(r["name"] for r in sheets[0]) == sorted([*CAPPED, "price_cap"])
    asked = {"sessionId": opened, "day": "2030-06-01"}
    near(zone_or_system(part.api("POST", "/api/market/dispatch", asked | {"tables": {"decisions": offers(55)}}), "smp"), [10, 20, 55, 20])
    with pytest.raises(RuntimeError, match="price 56 is above price_cap 55"):
        part.api("POST", "/api/market/dispatch", asked | {"tables": {"decisions": offers(56)}})


# the stages of the market -------------------------------------------------------

WAYS = ("off", "optimise", "simulate")
#: Every pair of ways of two stages, in nine runs. All 54 with an ST were run once by hand when this was written.
MIXES = [(WAYS[lt], WAYS[pasa], WAYS[(lt + pasa) % 3], "simulate" if lt == pasa else "optimise") for lt in range(3) for pasa in range(3)]
ACTORS = {"North": "generation company", "South": "generation company", "Users": "company with demand", "Pool": "market operator"}
STAGED = {
    "RAGNAROK_SimActors": [{"actor": actor, "type": kind} for actor, kind in ACTORS.items()],
    "RAGNAROK_SimMarket": [{"name": k, "value": v} for k, v in {"price_rule": "uniform", "constrained_on": "none", "constrained_off": "none", "buyer": "Pool", "shortage_value": 3000}.items()],
    "RAGNAROK_SimBaseline": [{"name": k, "value": v} for k, v in {"time": "all", "demand": "uses", "retirement": "none", "project_cost": "policy", "discount_rate": 0.05, "last_year": 2030}.items()],
}


@pytest.mark.parametrize("ways", MIXES, ids="-".join)
def test_stages_leave_the_base_day_as_it_is(ways: tuple[str, str, str, str]) -> None:
    """One year of one day in which no one builds, retires, services or offers away from cost: ST gives the base, whatever is planned before it."""
    pytest.importorskip("mago", reason="the stages need the mago power pack")
    from backend.structure.stages.market_clock.inputs import check_inputs
    from backend.structure.stages.market_clock.parts import resolve
    from backend.structure.stages.market_clock.runner import Simulation
    from backend.structure.stages.market_clock.settings import (
        deciding,
        missing,
        optimised,
        running,
    )

    chosen: dict[str, Any] = {"fromYear": 2030, "toYear": 2030, "seriesYear": 2030, "days": "all", "stages": dict(zip(("LT", "PASA", "MT", "ST"), ways, strict=True))}
    chosen |= {"seed": 7, "actors": "table"} if deciding(chosen) else {}
    tables = copying.deepcopy(base.SHEETS | STAGED)
    assert missing(chosen) == []
    assert check_inputs(tables, chosen)["problems"] == []
    run = Simulation(tables, chosen, resolve(tables, chosen.get("actors"), running(chosen), optimised(chosen)), "market", history=None)
    found: dict[str, list[dict[str, Any]]] = {"dispatch": [], "prices": [], "ledger": [], "shortage": [], "retirements": []}
    while not run.finished:
        results = run.advance().results
        for name in found:
            found[name] += results.get(name) or []
    SOLVES["runs of the stages"] += 1
    mw, _ = base.dispatch(base.units())
    for unit, expected in mw.items():
        near([r["mw"] for r in found["dispatch"] if r["asset"] == unit], expected)
    near([r["value"] for r in found["prices"] if r["name"] == "smp"], base.PRICE)
    assert found["shortage"] == found["retirements"] == []
    for company, revenue in REVENUE.items():  # the ledger pays each owner once
        near(sum(r["amount"] for r in found["ledger"] if r["receiver"] == company and r["reason"] == "energy"), revenue)
        near(sum(r["amount"] for r in found["ledger"] if r["payer"] == company and r["reason"] == "fuel"), FUEL[company])
