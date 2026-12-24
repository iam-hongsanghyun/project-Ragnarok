"""Fuel price, variable cost and contracts, from the input to the merit order, the studies, the companies and the ledger.

Every case goes on from the one model of :mod:`backend.tests._base_model`. A *session* is a copy of it with the edits named in its fixture, a *run* is one
solve of a session that several cases read. By hand, for a unit with a fuel price::

    marginal cost = fuel price / EFFICIENCY + VOM

=================================  =======================  =======================  =======================
currency per MWh                    coal                     gas                      oil
=================================  =======================  =======================  =======================
the sheet (``COST``)                10                       20                       50
prices 14 / 9 / 6, VOM 2 / 3 / 5    14 / 0.4 + 2 = 37        9 / 0.5 + 3 = 21         6 / 0.25 + 5 = 29
=================================  =======================  =======================  =======================

so the order turns from coal, gas, oil into gas, oil, coal and no cost of the sheet can hide in a result.
"""
from __future__ import annotations

import queue
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pytest import approx

from backend.tests import _base_model as base
from backend.tests import _function_check as check

PRICE = {"coal": 14.0, "gas": 9.0, "oil": 6.0}  # currency per MWh of fuel
VOM = {"coal": 2.0, "gas": 3.0, "oil": 5.0}  # currency per MWh of electricity
MC = {u: PRICE[u] / base.EFFICIENCY[u] + VOM[u] for u in PRICE}  # 37, 21, 29
OFFERS = {u: (base.SIZE[u], MC[u]) for u in MC}
#: Folders the app names once, when it is imported: another test may have imported it before, with another data folder.
FOLDERS = {"SESSION_DIR": "session", "RUNS_DIR": "runs", "_QUEUE_DIR": "queue", "_EXPORTS_DIR": "exports"}
PER_YEAR = 8760 / base.HOURS  # what the company statement makes of an amount of the run

STRIKE, SWAP_MW = 32.0, 30.0
PPA = {"ppaConfig": {"enabled": True, "owner": "South", "volumeType": "flat", "flatMW": SWAP_MW, "strikePrice": STRIKE}}
DEAR = {"enabled": True, "scenarios": [{"name": "cheap", "weight": 0.25}, {"name": "dear", "weight": 0.75}]}
GAS_SERIES = (9.0, 12.0, 24.0, 18.0)


def close(value: Any) -> Any:
    """Equal to the hand value; the studies round to 6 digits after the point."""
    return approx(value, rel=1e-6, abs=1e-5)


def money(value: Any) -> Any:
    """The cost breakdown is in whole currency units."""
    return approx(value, rel=0, abs=0.5)


# ── the app, the sessions and the runs ───────────────────────────────────────

@pytest.fixture(scope="module")
def part(tmp_path_factory: pytest.TempPathFactory) -> Iterator[check.Part]:
    """The app with a data folder of its own. What ``Part`` changes for a process of its own is left out or put back: other tests run in this one."""
    from backend.app.main import app

    folder: Path = tmp_path_factory.mktemp("fuel")
    before = list(app.user_middleware), app.middleware_stack
    with pytest.MonkeyPatch.context() as patch:
        for name, value in check.own(folder).items():
            if name.startswith("RAGNAROK_"):
                patch.setenv(name, value)
        patch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
        for name, module in list(sys.modules.items()):
            for constant, below in FOLDERS.items():
                if name.startswith("backend.") and isinstance(getattr(module, constant, None), Path):
                    patch.setattr(module, constant, folder / "data" / below)
        patch.setattr(check.Guard, "install", lambda *_: None)
        patch.setattr(check, "keep_apart", lambda *_: None)
        app.middleware_stack = None
        try:
            one = check.Part("fuel", folder)
            base.load_once(one)
            yield one
            print("\n", dict(one.counts))
        finally:
            app.user_middleware[:], app.middleware_stack = before


def solve(part: check.Part, session: str, options: dict[str, Any] | None = None, **scenario: Any) -> dict[str, Any]:
    """One run through the queue's own worker function, in this process. ``["run"]`` is its name."""
    from backend.run.queue import queue as jobs
    from backend.run.queue import worker

    job = part.api("POST", "/api/queue", {"sessionId": session, "scenario": {"discountRate": 0.0, **scenario},
                                          "options": {"enableLoadShedding": False, "runLabel": session, **(options or {})}}, params={"staged": True})
    item = jobs._find_queue_item(job["id"])
    assert item is not None
    answer: queue.Queue[Any] = queue.Queue()
    worker._solve_worker(str(item.payload_path), answer, 1)  # type: ignore[arg-type]
    status, name = answer.get()
    assert status == "ok", name
    part.counts["runs"] += 1
    return part.api("GET", f"/api/runs/{name}/analytics")["result"] | {"run": name}


@pytest.fixture(scope="module")
def priced(part: check.Part) -> str:
    """Prices and VOM of the table above; one of each by the route, the others by the tool. For oil a row of the carrier stands beside the row of the unit."""
    s = base.copy(part, "base", "priced")
    part.tool_with(s, "set_fuel_price", carrier="coal", price=PRICE["coal"])
    part.api("POST", "/api/fuel-costs/price/set", {"sessionId": s, "carrier": "gas", "price": PRICE["gas"]})
    part.tool_with(s, "set_fuel_price", carrier="oil", price=PRICE["oil"])
    part.tool_with(s, "set_vom", component="Generator", carrier="coal", vom=VOM["coal"])
    part.api("POST", "/api/fuel-costs/vom/set", {"sessionId": s, "component": "Generator", "name": "gas", "vom": VOM["gas"]})
    part.tool_with(s, "set_vom", component="Generator", carrier="oil", vom=11)
    part.tool_with(s, "set_vom", component="Generator", name="oil", vom=VOM["oil"])
    return s


@pytest.fixture(scope="module")
def series(part: check.Part, priced: str) -> str:
    """Gas has another price at every snapshot."""
    s = base.copy(part, priced, "series")
    part.tool_with(s, "set_fuel_price", carrier="gas", series=points(GAS_SERIES))
    return s


@pytest.fixture(scope="module")
def short(part: check.Part, priced: str) -> str:
    """Coal has a price at the first and the last snapshot only; the price of gas is 0 at the third."""
    s = base.copy(part, priced, "short")
    part.tool_with(s, "set_fuel_price", carrier="coal", series=[points([PRICE["coal"]] * 4)[i] for i in (0, 3)])
    part.tool_with(s, "set_fuel_price", carrier="gas", series=points((9, 9, 0, 9)))
    return s


@pytest.fixture(scope="module")
def contracted(part: check.Part, priced: str) -> str:
    """For the 8 hours: gas 1200 MWh of fuel at 7, all to be paid, 4 for what is not used; coal at most 500 MWh of fuel at 13."""
    s = base.copy(part, priced, "contracted")
    part.tool_with(s, "set_fuel_contracts", contracts=[
        {"name": "lng", "carrier": "gas", "price": 7, "quantity": 1200 * PER_YEAR, "take_or_pay": 1200 * PER_YEAR, "unused_price": 4},
        {"name": "mine", "carrier": "coal", "price": 13, "quantity": 500 * PER_YEAR}])
    return s


@pytest.fixture(scope="module")
def dear(part: check.Part, priced: str) -> str:
    """In the scenario ``dear`` gas costs twice as much: 18 / 0.5 + 3 = 39."""
    s = base.copy(part, priced, "dear")
    part.tool_with(s, "set_fuel_price_scenario", scenario="dear", carrier="gas", multiplier=2)
    return s


@pytest.fixture(scope="module")
def run_sheet(part: check.Part, priced: str) -> dict[str, Any]:
    """The priced session with the fuel module off: the base."""
    return solve(part, priced, {"fuelCosts": {"enabled": False}, **PPA})


@pytest.fixture(scope="module")
def run_carbon(part: check.Part, priced: str) -> dict[str, Any]:
    """The priced session with 20 per tonne: adders 15, 8 and 12, so 52, 29 and 41."""
    return solve(part, priced, PPA, carbonPrice=20)


@pytest.fixture(scope="module")
def run_series(part: check.Part, series: str) -> dict[str, Any]:
    return solve(part, series)


@pytest.fixture(scope="module")
def run_short(part: check.Part, short: str) -> dict[str, Any]:
    return solve(part, short)


@pytest.fixture(scope="module")
def run_contracted(part: check.Part, contracted: str) -> dict[str, Any]:
    return solve(part, contracted)


@pytest.fixture(scope="module")
def run_dear(part: check.Part, dear: str) -> dict[str, Any]:
    return solve(part, dear, {"stochasticConfig": DEAR})


def points(prices: Any) -> list[dict[str, Any]]:
    return [{"snapshot": t, "price": p} for t, p in zip(base.TIMES, prices, strict=True)]


def inputs(part: check.Part, session: str) -> Any:
    """What the module will read: the route and the tool must say the same."""
    by_route = part.api("GET", "/api/fuel-costs/inputs", params={"session_id": session})
    assert part.tool(session, "get_fuel_inputs") == by_route
    return by_route | {"vom": sorted(by_route["vom"], key=str)}  # a row that is stated again goes to the end of its sheet


def preview(part: check.Part, session: str) -> dict[str, dict[str, Any]]:
    """``{unit: row}`` of the marginal costs a run would get."""
    return {u["name"]: u for u in part.api("POST", "/api/fuel-costs/preview", {"sessionId": session})["units"]}


def mean_mc(part: check.Part, session: str) -> dict[str, float]:
    return {name: u["marginalCost"]["newMean"] for name, u in preview(part, session).items()}


def dispatched(result: dict[str, Any]) -> dict[str, list[float]]:
    return {u: [row["values"].get(u, 0.0) for row in result["dispatchSeries"]] for u in base.SIZE}


def energy(result: dict[str, Any]) -> dict[str, float]:
    return {row["name"]: row["value"] for row in result["generatorEnergy"]}


def prices(result: dict[str, Any]) -> list[float]:
    return [row["value"] for row in result["systemPriceSeries"]]


def costs(result: dict[str, Any]) -> dict[str, float]:
    return {row["label"]: row["value"] for row in result["costBreakdown"] if row["value"]}


def study(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {u["name"]: u for u in result["fuelCosts"]["units"]}


def by_hand(offers: dict[str, list[float]]) -> tuple[dict[str, list[float]], float]:
    """The hand rule with a cost of its own at every snapshot: ``{unit: [currency per MWh]}``."""
    mw: dict[str, list[float]] = {u: [] for u in offers}
    total = 0.0
    for i, load in enumerate(base.LOAD[-len(next(iter(offers.values()))):]):
        at, cost = base.dispatch({u: (base.SIZE[u], c[i]) for u, c in offers.items()}, (load,))
        total += cost
        for u in mw:
            mw[u] += at[u]
    return mw, total


# ── the inputs ───────────────────────────────────────────────────────────────

def test_marginal_cost_is_fuel_over_efficiency_plus_vom(part: check.Part, priced: str) -> None:
    rows = preview(part, priced)
    assert part.tool(priced, "get_fuel_costs")["units"] == list(rows.values())
    assert {u: row["marginalCost"]["newMean"] for u, row in rows.items()} == close(MC)
    row = rows["oil"]
    assert row["marginalCost"]["oldMean"] == close(base.COST["oil"])
    assert (row["timeMean"]["fuel"], row["timeMean"]["vom"]) == close((6 / 0.25, 5))  # the row of the unit, not the 11 of its carrier


def test_an_edit_made_twice_is_made_once(part: check.Part, priced: str) -> None:
    s = base.copy(part, priced, "twice")
    before = inputs(part, s)
    part.tool_with(s, "set_fuel_price", carrier="gas", price=PRICE["gas"])
    part.tool_with(s, "set_vom", component="Generator", name="gas", vom=VOM["gas"])
    part.api("POST", "/api/fuel-costs/vom/set", {"sessionId": s, "component": "Generator", "carrier": "coal", "vom": VOM["coal"]})
    assert inputs(part, s) == before
    assert mean_mc(part, s) == close(MC)


def test_a_price_per_mmbtu_becomes_one_per_mwh(part: check.Part, priced: str) -> None:
    s = base.copy(part, priced, "native")
    part.tool_with(s, "set_fuel_price", carrier="gas", price=9, unit="MMBtu")
    assert mean_mc(part, s) == close(MC | {"gas": 9 * 3.412142 / 0.5 + 3})  # 3.412142 MMBtu are one MWh


def test_without_price_and_vom_the_sheet_is_back(part: check.Part, priced: str) -> None:
    s = base.copy(part, priced, "removed")
    for carrier in PRICE:
        part.tool_with(s, "set_fuel_price", carrier=carrier, remove=True)
    assert mean_mc(part, s) == close(VOM)  # as documented: a unit with a VOM and no fuel price costs its VOM
    for unit in ({"carrier": "coal"}, {"name": "gas"}, {"carrier": "oil"}, {"name": "oil"}):
        part.tool_with(s, "set_vom", component="Generator", **unit, remove=True)
    answer = part.tool(s, "get_fuel_costs")
    assert (answer["active"], answer["units"]) == (False, [])


def test_a_series_beats_the_constant_and_merge_fills_it(part: check.Part, series: str) -> None:
    s = base.copy(part, series, "merged")
    assert mean_mc(part, s)["gas"] == close((21 + 27 + 51 + 39) / 4)  # 2 * price + 3
    part.tool_with(s, "set_fuel_price", carrier="gas", series=points(GAS_SERIES)[1:2])  # only the second: the others have no price
    gas = preview(part, s)["gas"]
    assert (gas["unpricedSnapshots"], gas["marginalCost"]["newMean"]) == (3, close((20 + 27 + 20 + 20) / 4))
    part.tool_with(s, "set_fuel_price", carrier="gas", series=points(GAS_SERIES)[2:], merge=True)
    assert mean_mc(part, s)["gas"] == close((20 + 27 + 51 + 39) / 4)


def test_a_blank_price_and_a_negative_vom_are_refused(part: check.Part, series: str) -> None:
    before = inputs(part, series)
    for path, body in (("price/set", {"carrier": "gas", "series": points((9, None, 9, 9))}), ("vom/set", {"component": "Generator", "name": "gas", "vom": -3})):
        assert part.client.post(f"/api/fuel-costs/{path}", json={"sessionId": series, **body}).status_code in (400, 422)
    assert inputs(part, series) == before


def test_the_project_file_keeps_every_input(part: check.Part, series: str) -> None:
    s = base.copy(part, series, "saved")
    part.tool_with(s, "set_fuel_price_scenario", scenario="dear", carrier="coal", multiplier=3)
    part.tool_with(s, "set_fuel_contracts", contracts=[{"name": "lng", "carrier": "gas", "price": 7, "quantity": 1200 * PER_YEAR}])
    file = part.api("GET", "/api/project-file", params={"session_id": s})
    opened = part.new_session("opened")
    part.api("POST", "/api/project-file", files={"file": ("project.db", file, "application/octet-stream")}, params={"session_id": opened})
    assert inputs(part, opened) == inputs(part, s)
    assert part.tool(opened, "get_fuel_contracts") == part.tool(s, "get_fuel_contracts")
    assert mean_mc(part, opened) == close(MC | {"gas": (21 + 27 + 51 + 39) / 4})


# ── the merit order and the cost ─────────────────────────────────────────────

def test_switched_off_the_run_is_the_base(run_sheet: dict[str, Any]) -> None:
    assert energy(run_sheet) == close(base.ENERGY)
    assert prices(run_sheet) == close(list(base.PRICE))
    assert costs(run_sheet) == {"Fuel cost": money(base.TOTAL)}
    assert run_sheet["fuelCosts"] is None


def test_prices_vom_and_carbon_turn_the_order(run_carbon: dict[str, Any]) -> None:
    adder = {u: 20 * base.CO2[u] / base.EFFICIENCY[u] for u in MC}  # 15, 8, 12
    mw, total = base.dispatch({u: (base.SIZE[u], MC[u] + adder[u]) for u in MC})
    assert dispatched(run_carbon) == {u: close(v) for u, v in mw.items()}
    assert prices(run_carbon) == close([41, 52, 52, 52])
    mwh = {u: base.WEIGHT * sum(v) for u, v in mw.items()}
    fuel, carbon = sum(mwh[u] * MC[u] for u in mwh), sum(mwh[u] * adder[u] for u in mwh)
    assert (fuel, carbon, total) == close((26920, 10740, 37660))
    assert costs(run_carbon) == {"Fuel cost": money(fuel), "Carbon cost": money(carbon)}


def test_the_study_splits_the_cost_of_the_run(run_carbon: dict[str, Any]) -> None:
    rows = study(run_carbon)
    for u, row in rows.items():
        fuel, vom, carbon = PRICE[u] / base.EFFICIENCY[u], VOM[u], 20 * base.CO2[u] / base.EFFICIENCY[u]
        assert [row["lcoe"][k] for k in ("fuel", "vom", "carbon", "other", "value")] == close([fuel, vom, carbon, 0, fuel + vom + carbon])
        assert row["dispatchWeighted"]["total"] == close(fuel + vom + carbon)
        assert row["generationMwh"] == close(energy(run_carbon)[u])
        assert row["generationMwh"] * row["lcoe"]["fuel"] == close(energy(run_carbon)[u] / base.EFFICIENCY[u] * PRICE[u])  # fuel burnt * price
    assert sum(r["generationMwh"] * r["lcoe"]["value"] for r in rows.values()) == approx(sum(costs(run_carbon).values()), abs=1)


def test_a_series_makes_an_order_of_its_own_at_every_snapshot(run_series: dict[str, Any]) -> None:
    mw, total = by_hand({"coal": [37] * 4, "oil": [29] * 4, "gas": [2 * p + 3 for p in GAS_SERIES]})
    assert total == close(32320)
    assert dispatched(run_series) == {u: close(v) for u, v in mw.items()}
    assert prices(run_series) == close([29, 37, 51, 37])
    assert costs(run_series) == {"Fuel cost": money(total)}
    assert study(run_series)["gas"]["lcoe"]["value"] == close((120 * 21 + 120 * 27 + 60 * 51) / 300)


def test_a_part_of_the_horizon_reads_its_own_prices(part: check.Part, series: str) -> None:
    r = solve(part, series, {"snapshotStart": 2, "snapshotCount": 2})
    mw, total = by_hand({"coal": [37] * 2, "oil": [29] * 2, "gas": [2 * p + 3 for p in GAS_SERIES[2:]]})
    assert dispatched(r) == {u: close(v) for u, v in mw.items()}
    assert (prices(r), costs(r)) == (close([51, 37]), {"Fuel cost": money(total)})


def test_where_a_price_is_missing_the_sheet_stands_and_0_is_a_price(run_short: dict[str, Any]) -> None:
    mw, total = by_hand({"coal": [37, 10, 10, 37], "gas": [21, 21, 0 / 0.5 + 3, 21], "oil": [29] * 4})  # 10 is the sheet's cost, without the VOM
    assert total == close(16040)
    assert dispatched(run_short) == {u: close(v) for u, v in mw.items()}
    assert prices(run_short) == close([29, 21, 29, 37])
    assert costs(run_short) == {"Fuel cost": money(total)}
    company = {c["company"]: c for c in run_short["companyStatement"]["companies"]}
    assert company["North"]["fuelVomCost"] == close((400 * 10 + 20 * 37) * PER_YEAR)


def test_the_study_agrees_where_a_price_is_0(run_short: dict[str, Any]) -> None:
    assert study(run_short)["gas"]["lcoe"]["value"] == close((300 * 21 + 120 * 3) / 420)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="market/fuel/report.py components(): the VOM is added on snapshots without a price, where the run paid the sheet's cost alone")
def test_the_study_agrees_where_a_price_is_missing(run_short: dict[str, Any]) -> None:
    assert study(run_short)["coal"]["lcoe"]["value"] == close((400 * 10 + 20 * 37) / 420)  # found: (400 * (10 + 2) + 20 * 37) / 420


def test_every_scenario_has_its_own_order(part: check.Part, dear: str, run_dear: dict[str, Any]) -> None:
    cheap, low = base.dispatch(OFFERS)
    dispatch, high = base.dispatch(OFFERS | {"gas": (base.SIZE["gas"], 18 / 0.5 + 3)})
    found = {s["name"]: s for s in run_dear["stochastic"]["scenarios"]}
    assert (low, high) == close((26920, 34560))
    assert {n: s["totalOperatingCost"] for n, s in found.items()} == close({"cheap": low, "dear": high})
    rows = {s["name"]: {u["name"]: u for u in s["units"]} for s in run_dear["fuelCosts"]["scenarios"]}
    for name, mw in (("cheap", cheap), ("dear", dispatch)):
        assert {u: r["generationMwh"] for u, r in rows[name].items()} == close({u: base.WEIGHT * sum(v) for u, v in mw.items()})
    expected = {u["name"]: u for u in run_dear["fuelCosts"]["expected"]["units"]}
    assert expected["gas"]["generationMwh"] == close(0.25 * 480 + 0.75 * 60)
    before = {s["name"]: {u["name"]: u["marginalCost"]["newMean"] for u in s["units"]} for s in part.tool(dear, "get_fuel_costs", stochastic_config=DEAR)["scenarios"]}
    assert before == {"cheap": close(MC), "dear": close(MC | {"gas": 39})}


# ── fuel contracts ───────────────────────────────────────────────────────────

def test_a_fuel_contract_changes_the_cost_by_its_difference(part: check.Part, contracted: str, run_contracted: dict[str, Any]) -> None:
    mw, market = base.dispatch(OFFERS)  # gas runs in full and coal at 13 / 0.4 + 2 = 34.5 is still the last: the order stays
    assert dispatched(run_contracted) == {u: close(v) for u, v in mw.items()}
    burnt = {u: base.WEIGHT * sum(mw[u]) / base.EFFICIENCY[u] for u in mw}
    assert (burnt["gas"], burnt["coal"]) == close((960, 550))
    assert [(q["quantity"], q["takeOrPay"]) for q in part.tool(contracted, "get_fuel_contracts")["quantities"]] == [(close(1200), close(1200)), (close(500), None)]
    assert costs(run_contracted) == {
        "Fuel cost": money(market), "Fuel contracts, difference from the market price": money(960 * (7 - 9) + 500 * (13 - 14)), "Take-or-pay payments": money((1200 - 960) * 4)}


def test_the_contract_study_adds_up(run_contracted: dict[str, Any]) -> None:
    fuels = {f["carrier"]: f for f in run_contracted["fuelContracts"]["fuels"]}
    contracts = {c["name"]: c for c in run_contracted["fuelContracts"]["contracts"]}
    for carrier, burnt in (("gas", 480 / 0.5), ("coal", 220 / 0.4)):
        assert fuels[carrier]["burnt"] == close(burnt) == close(fuels[carrier]["fromContracts"] + fuels[carrier]["spot"])
    assert (contracts["lng"]["taken"], contracts["lng"]["unused"], contracts["lng"]["cost"]) == close((960, 240, 960 * 7 + 240 * 4))
    assert (contracts["mine"]["taken"], fuels["coal"]["spot"], fuels["coal"]["cost"]) == close((500, 50, 500 * 13 + 50 * 14))
    paid = sum(costs(run_contracted).values())
    assert sum(f["cost"] for f in fuels.values()) + 300 / 0.25 * 6 + 480 * 3 + 220 * 2 + 300 * 5 == approx(paid, abs=1.5)  # contracts, oil, the three VOM


# ── companies and contracts of electricity ───────────────────────────────────

@pytest.mark.parametrize("run", ["run_sheet", "run_carbon", "run_series", "run_short", "run_contracted"])
def test_the_companies_add_up_to_the_system(part: check.Part, request: pytest.FixtureRequest, run: str) -> None:
    r = request.getfixturevalue(run)
    statement = r["companyStatement"]
    paid = sum(base.WEIGHT * mw * price for mw, price in zip(base.LOAD, prices(r), strict=True))
    money_out = {"revenue": paid, "fuelVomCost": costs(r)["Fuel cost"], "carbonCost": costs(r).get("Carbon cost", 0.0)}
    for key, value in money_out.items():
        assert statement["totals"][key] == approx(value * PER_YEAR, abs=PER_YEAR)  # what the load paid; the breakdown is in whole units
        assert sum(c[key] for c in statement["companies"]) == close(statement["totals"][key])
    listed = part.api("GET", f"/api/runs/{r['run']}/companies")
    assert part.tool("base", "compare_companies", run_name=r["run"]) == listed
    assert {c["company"]: (c["revenue"], c["netMargin"]) for c in listed["items"]} == {c["company"]: (close(c["revenue"]), close(c["netMargin"])) for c in statement["companies"]}
    assert sum(c["netMargin"] for c in listed["items"]) == approx((paid - money_out["fuelVomCost"] - money_out["carbonCost"]) * PER_YEAR, abs=2 * PER_YEAR)


@pytest.mark.parametrize("run", ["run_sheet", "run_carbon"])
def test_the_ppa_is_settled_against_the_price_of_the_run(request: pytest.FixtureRequest, run: str) -> None:
    r = request.getfixturevalue(run)
    seller = sum(base.WEIGHT * SWAP_MW * (STRIKE - price) for price in prices(r))  # 1680, and -4140 where all prices are above the strike
    ppa = r["ppa"]
    assert (ppa["sellerNet"], ppa["buyerNet"]) == close((seller, -seller))
    assert ppa["contractValue"] - ppa["spotValue"] == close(seller)
    shapes = {row["shape"].split(" ")[0]: row for row in r["ppaExplorer"]["shapes"]}
    mw = dispatched(r)
    as_produced = sum(base.WEIGHT * (mw["gas"][i] + mw["oil"][i]) * (STRIKE - price) for i, price in enumerate(prices(r)))
    dearest = base.WEIGHT * SWAP_MW * (STRIKE - max(prices(r)))  # a quarter of the 8 hours is one snapshot
    assert {name: row["sellerNet"] for name, row in shapes.items()} == close({"Generation": as_produced, "Flat": seller, "Peak": dearest})


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="mcp/tools/analysis/procurement.py optimize_procurement(run_name): the weights of the snapshots are dropped, two hours count as one")
def test_procurement_pays_for_every_hour_of_the_run(part: check.Part, run_carbon: dict[str, Any]) -> None:
    r = part.tool("base", "optimize_procurement", run_name=run_carbon["run"], load_mw=SWAP_MW, ppa={"enabled": True, "strike": STRIKE, "maxMw": SWAP_MW}, bootstrap=0)
    assert r["baseline"]["expectedCost"] == close(base.WEIGHT * SWAP_MW * (41 + 3 * 52))  # 11820; found: 5910


# ── the market simulation ────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def ledger(part: check.Part, series: str) -> dict[str, Any]:
    """The day in the market simulation, with 30 MW sold by South to North at 32: a contract for the difference."""
    s = base.copy(part, series, "market")
    sheets = {"RAGNAROK_SimActors": [{"actor": a, "type": t} for a, t in (("North", "generator"), ("South", "generator"), ("Pool", "operator"))],
              "RAGNAROK_SimMarket": [{"name": k, "value": v} for k, v in (("price_rule", "uniform"), ("constrained_on", "cost"), ("constrained_off", "none"), ("buyer", "Pool"))]}
    part.api("POST", "/api/session/merge-fragment", {"sessionId": s, "fragment": {"sheets": sheets}, "apply": True})
    swap = {"contract": "swap", "kind": "cfd", "seller": "South", "buyer": "North", "price": STRIKE, "price_unit": "currency/MWh", "quantity": SWAP_MW, "quantity_unit": "MW"}
    for _ in range(2):  # stated twice, it is one contract
        part.tool_with(s, "set_market_contract", sheet="contracts", values=swap)
    settings = {"stages": {"LT": "off", "PASA": "off", "MT": "off", "ST": "simulate"}, "fromYear": 2030, "toYear": 2030, "days": "all", "seriesYear": 2030, "seed": 7, "actors": "table"}
    run = part.api("POST", "/api/market/runs", {"sessionId": s, "settings": settings, "title": "fuel"})["run"]
    part.counts["market runs"] += 1
    until = time.monotonic() + 300
    while (at := part.api("GET", f"/api/market/runs/{run}"))["status"] in ("starting", "running") and time.monotonic() < until:
        time.sleep(0.2)
    assert at["status"] == "done", at["error"]
    return {"rows": part.api("GET", f"/api/market/runs/{run}/table", params={"table": "ledger", "limit": 100})["rows"],
            "actors": {a["actor"]: a for a in part.api("GET", f"/api/market/runs/{run}/statement")["actors"]}}


def test_the_market_pays_the_fuel_the_run_paid(ledger: dict[str, Any], run_series: dict[str, Any]) -> None:
    fuel = {r["subject"]: r["amount"] for r in ledger["rows"] if r["reason"] == "fuel"}
    assert fuel == close({"coal": 400 * 37, "gas": 120 * 21 + 120 * 27 + 60 * 51, "oil": 300 * 29})
    assert sum(fuel.values()) == money(costs(run_series)["Fuel cost"])
    sold = {r["subject"]: r["quantity"] for r in ledger["rows"] if r["reason"] == "energy"}
    assert sold == close(energy(run_series))


def test_the_market_settles_the_contract_once(ledger: dict[str, Any], run_series: dict[str, Any]) -> None:
    swaps = [r for r in ledger["rows"] if r["reason"] == "cfd"]
    assert [r["subject"] for r in swaps] == ["swap"]
    to_south = sum(r["amount"] * (1 if r["receiver"] == "South" else -1) for r in swaps)
    assert {r["payer"] for r in swaps} | {r["receiver"] for r in swaps} == {"North", "South"}
    assert to_south == close(sum(base.WEIGHT * SWAP_MW * (STRIKE - p) for p in prices(run_series)))  # 60 * (128 - 154) = -1560


def test_the_market_accounts_add_up(ledger: dict[str, Any]) -> None:
    actors = ledger["actors"]
    outside = sum(r["amount"] for r in ledger["rows"] if r["receiver"] == "outside")
    assert sum(a["net"] for a in actors.values()) == close(-outside)
    assert actors["Pool"]["paid"]["energy"] == close(sum(actors[a]["received"]["energy"] for a in ("North", "South")))
    south = 120 * (29 - 21) + 120 * (37 - 27) + 60 * 0 + 60 * 0 + 80 * (37 - 29) * 2 + 80 * (51 - 29)  # gas, then oil at hours 2, 6 and 4
    assert actors["South"]["net"] == close(south - 1560)
    assert actors["North"]["net"] == close(200 * (51 - 37) + 1560)


