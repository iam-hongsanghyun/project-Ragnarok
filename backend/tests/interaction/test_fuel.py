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

``test_fuel_NN`` is the hand-over ``fuel-NN`` of ``handovers/fuel.tsv``: the value arrives, the parts add up, every door says the same, the edges.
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
    """For the 8 hours: gas 1200 MWh of fuel at 7, all to be paid, 4 for what is not used; coal at most 500 MWh of fuel at 13, all to be paid."""
    s = base.copy(part, priced, "contracted")
    part.tool_with(s, "set_fuel_contracts", contracts=[
        {"name": "lng", "carrier": "gas", "price": 7, "quantity": 1200 * PER_YEAR, "take_or_pay": 1200 * PER_YEAR, "unused_price": 4},
        {"name": "mine", "carrier": "coal", "price": 13, "quantity": 500 * PER_YEAR, "take_or_pay": 500 * PER_YEAR}])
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
    return solve(part, priced, PPA | {"financeConfig": {"enabled": True}}, carbonPrice=20)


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


def edited(part: check.Part, source: str, label: str, *calls: tuple[str, dict[str, Any]]) -> str:
    """A copy of a session with calls of tools on it."""
    s = base.copy(part, source, label)
    for name, arguments in calls:
        part.call_tool(s, name, arguments | ({"confirm": True} if name != "get_fuel_costs" else {}))
    return s


def add_up(result: dict[str, Any]) -> float:
    """What the run cost: every line of the cost breakdown."""
    return sum(costs(result).values())


def companies(result: dict[str, Any], study_name: str) -> dict[str, dict[str, Any]]:
    return {c["company"]: c for c in result[study_name]["companies"]}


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


# ── the inputs, up to the solve ──────────────────────────────────────────────

ADDER = {u: 20 * base.CO2[u] / base.EFFICIENCY[u] for u in MC}  # 15, 8, 12 at 20 per tonne
MWH = {"coal": 220.0, "gas": 480.0, "oil": 300.0}  # gas, oil, coal in this order
SERIES = {"coal": [37.0] * 4, "gas": [2 * p + 3 for p in GAS_SERIES], "oil": [29.0] * 4}  # gas 21, 27, 51, 39


def test_fuel_01(part: check.Part, priced: str, run_carbon: dict[str, Any]) -> None:
    """A constant price for a carrier."""
    mw, total = base.dispatch({u: (base.SIZE[u], MC[u] + ADDER[u]) for u in MC})
    assert dispatched(run_carbon) == {u: close(v) for u, v in mw.items()}
    assert prices(run_carbon) == close([41, 52, 52, 52])
    assert costs(run_carbon) == {"Fuel cost": money(220 * 37 + 480 * 21 + 300 * 29), "Carbon cost": money(220 * 15 + 480 * 8 + 300 * 12)}
    assert add_up(run_carbon) == approx(total, abs=1)
    assert part.tool(priced, "get_fuel_costs")["units"] == list(preview(part, priced).values())
    assert mean_mc(part, priced) == close(MC)  # coal and oil set by the tool, gas by the route
    s = edited(part, priced, "constant", ("set_fuel_price", {"carrier": "gas", "price": 0}), ("set_fuel_price", {"carrier": "oil", "remove": True}))
    assert mean_mc(part, s) == close(MC | {"gas": 0 / 0.5 + 3, "oil": 5})  # 0 is a price; without one a unit with a VOM costs its VOM, as documented


def test_fuel_02(part: check.Part, priced: str) -> None:
    """The VOM. The row of a unit (5) stands before the row of its carrier (11)."""
    assert preview(part, priced)["oil"]["timeMean"]["vom"] == close(5)
    by_tool = edited(part, priced, "vom", ("set_vom", {"component": "Generator", "name": "gas", "vom": 7}))
    by_route = base.copy(part, priced, "vom")
    part.api("POST", "/api/fuel-costs/vom/set", {"sessionId": by_route, "component": "Generator", "name": "gas", "vom": 7})
    assert inputs(part, by_tool) == inputs(part, by_route)
    assert mean_mc(part, by_tool) == close(MC | {"gas": 18 + 7})
    part.tool_with(by_tool, "set_vom", component="Generator", name="gas", vom=0)
    part.tool_with(by_tool, "set_vom", component="Generator", name="oil", remove=True)
    part.tool_with(by_tool, "set_vom", component="Generator", carrier="coal", remove=True)
    assert mean_mc(part, by_tool) == close({"coal": 35, "gas": 18, "oil": 24 + 11})
    assert part.client.post("/api/fuel-costs/vom/set", json={"sessionId": by_tool, "component": "Generator", "name": "gas", "vom": -3}).status_code == 400


def test_fuel_03(part: check.Part, series: str, run_series: dict[str, Any]) -> None:
    """A price of its own at every snapshot, also where a run starts later."""
    mw, total = by_hand(SERIES)
    assert dispatched(run_series) == {u: close(v) for u, v in mw.items()}
    assert prices(run_series) == close([29, 37, 51, 37])
    assert costs(run_series) == {"Fuel cost": money(total)}  # 400 * 37 + 120 * 21 + 120 * 27 + 60 * 51 + 300 * 29 = 32320
    by_route = base.copy(part, series, "route")
    part.api("POST", "/api/fuel-costs/price/set", {"sessionId": by_route, "carrier": "gas", "series": points(GAS_SERIES)})
    assert inputs(part, by_route) == inputs(part, series)
    late = solve(part, series, {"snapshotStart": 2, "snapshotCount": 2})
    assert (prices(late), costs(late)) == (close([51, 37]), {"Fuel cost": money(by_hand({u: c[2:] for u, c in SERIES.items()})[1])})
    s = edited(part, series, "one", ("set_fuel_price", {"carrier": "gas", "series": points(GAS_SERIES)[1:2]}))
    assert mean_mc(part, s)["gas"] == close((20 + 27 + 20 + 20) / 4)  # shorter than the snapshots: the sheet stands where nothing is stated
    blank = {"sessionId": s, "carrier": "gas", "series": points((9, None, 9, 9))}
    assert part.client.post("/api/fuel-costs/price/set", json=blank).status_code == 422


def test_fuel_04(part: check.Part, priced: str) -> None:
    """The efficiency of the sheet divides the price."""
    def with_efficiency(value: float | None) -> str:
        return edited(part, priced, "efficiency", ("edit_sheet", {"name": "generators", "ops": [{"op": "set", "row": 1, "column": "efficiency", "value": value}]}))

    assert mean_mc(part, with_efficiency(0.6)) == close(MC | {"gas": 9 / 0.6 + 3})
    for value in (0, None):  # no efficiency to divide by: refused, never taken as 1
        assert part.client.post("/api/fuel-costs/preview", json={"sessionId": with_efficiency(value)}).status_code == 400


def test_fuel_05(run_short: dict[str, Any]) -> None:
    """The cost of the sheet stands alone, without the VOM, where no price is stated; 0 is a price."""
    mw, total = by_hand({"coal": [37, 10, 10, 37], "gas": [21, 21, 0 / 0.5 + 3, 21], "oil": [29] * 4})
    assert dispatched(run_short) == {u: close(v) for u, v in mw.items()}
    assert prices(run_short) == close([29, 21, 29, 37])
    assert costs(run_short) == {"Fuel cost": money(total)}  # 400 * 10 + 20 * 37 + 300 * 21 + 120 * 3 + 160 * 29 = 16040


def test_fuel_06(run_sheet: dict[str, Any]) -> None:
    """Switched off, the run is the base."""
    assert energy(run_sheet) == close(base.ENERGY)
    assert prices(run_sheet) == close(list(base.PRICE))
    assert costs(run_sheet) == {"Fuel cost": money(base.TOTAL)}
    assert run_sheet["fuelCosts"] is None


def test_fuel_07(part: check.Part, dear: str, run_dear: dict[str, Any]) -> None:
    """The price of a scenario: 39 for gas, and an order of its own."""
    cheap, low = base.dispatch(OFFERS)
    expensive, high = base.dispatch(OFFERS | {"gas": (base.SIZE["gas"], 18 / 0.5 + 3)})
    found = {s["name"]: s["totalOperatingCost"] for s in run_dear["stochastic"]["scenarios"]}
    assert found == close({"cheap": low, "dear": high})  # 26920 and 34560
    rows = {s["name"]: {u["name"]: u["generationMwh"] for u in s["units"]} for s in run_dear["fuelCosts"]["scenarios"]}
    for name, mw in (("cheap", cheap), ("dear", expensive)):
        assert rows[name] == close({u: base.WEIGHT * sum(v) for u, v in mw.items()})
    expected = {u["name"]: u["generationMwh"] for u in run_dear["fuelCosts"]["expected"]["units"]}
    assert expected == close({u: 0.25 * rows["cheap"][u] + 0.75 * rows["dear"][u] for u in MC})
    by_route = part.api("POST", "/api/fuel-costs/preview", {"sessionId": dear, "stochasticConfig": DEAR})["scenarios"]
    assert part.tool(dear, "get_fuel_costs", stochastic_config=DEAR)["scenarios"] == by_route
    assert [{u["name"]: u["marginalCost"]["newMean"] for u in s["units"]} for s in by_route] == [close(MC), close(MC | {"gas": 39})]


@pytest.mark.parametrize(("operation", "value", "gas"), [("multiply", 3, 27), ("set", 24, 24), ("multiply", 0, 0)])
def test_fuel_08(part: check.Part, priced: str, operation: str, value: float, gas: float) -> None:
    """The price of a scenario as an override of the run."""
    row = {"sheet": "carriers", "attribute": "fuel_price", "scopeType": "name", "scopeValue": "gas", "operation": operation, "value": value}
    config = {"enabled": True, "scenarios": [{"name": "cheap", "weight": 0.25}, {"name": "dear", "weight": 0.75, "overrides": [row]}]}
    found = part.tool(priced, "get_fuel_costs", stochastic_config=config)["scenarios"]
    assert part.api("POST", "/api/fuel-costs/preview", {"sessionId": priced, "stochasticConfig": config})["scenarios"] == found
    assert [{u["name"]: u["marginalCost"]["newMean"] for u in s["units"]} for s in found] == [close(MC), close(MC | {"gas": gas / 0.5 + 3})]


def test_fuel_09(part: check.Part, priced: str) -> None:
    """The importer writes over the price of the carrier, per MWh of fuel: one MWh is 3.412142 MMBtu. A price of 0 is not imported."""
    s = edited(part, priced, "imported", ("import_dataset", {"country_iso": "KOR", "dataset_ids": ["fuel_prices"], "filters": {"gas_price": 9, "oil_price": 0}}))
    assert mean_mc(part, s) == approx(MC | {"gas": 9 * 3.412142 / 0.5 + 3}, abs=2e-4)  # the price is kept with 4 digits
    typed = edited(part, priced, "typed", ("set_fuel_price", {"carrier": "gas", "price": 9, "unit": "MMBtu"}))
    assert mean_mc(part, typed) == close(MC | {"gas": 9 * 3.412142 / 0.5 + 3})


def test_fuel_10(part: check.Part, contracted: str, run_contracted: dict[str, Any]) -> None:
    """Fuel contracts change the cost by their difference; gas runs in full and coal at 13 / 0.4 + 2 = 34.5 is still the last, so the order stays."""
    mw, market = base.dispatch(OFFERS)
    assert dispatched(run_contracted) == {u: close(v) for u, v in mw.items()}
    assert costs(run_contracted) == {
        "Fuel cost": money(market), "Fuel contracts, difference from the market price": money(960 * (7 - 9) + 500 * (13 - 14)), "Take-or-pay payments": money((1200 - 960) * 4)}
    by_route = part.api("GET", "/api/fuel-costs/contracts", params={"session_id": contracted, "effective": "true"})
    assert part.tool(contracted, "get_fuel_contracts") == by_route
    assert [(q["quantity"], q["takeOrPay"]) for q in by_route["quantities"]] == [(close(1200), close(1200)), (close(500), close(500))]  # 8 / 8760 of a year


def test_fuel_11(run_contracted: dict[str, Any]) -> None:
    """The fuel that is burnt, ``ENERGY / EFFICIENCY``, is what the contracts and the market deliver."""
    fuels = {f["carrier"]: f for f in run_contracted["fuelContracts"]["fuels"]}
    found = {c["name"]: c for c in run_contracted["fuelContracts"]["contracts"]}
    for carrier, burnt in (("gas", 480 / 0.5), ("coal", 220 / 0.4)):
        assert fuels[carrier]["burnt"] == close(burnt)
        assert fuels[carrier]["fromContracts"] + fuels[carrier]["spot"] == close(burnt)
    assert (found["lng"]["taken"], found["lng"]["unused"], found["lng"]["cost"]) == close((960, 240, 960 * 7 + 240 * 4))
    assert sum(f["cost"] for f in fuels.values()) + 300 / 0.25 * 6 + 480 * 3 + 220 * 2 + 300 * 5 == approx(add_up(run_contracted), abs=2)  # and oil, and the VOM
    assert (found["mine"]["taken"], found["mine"]["unused"], found["mine"]["takeOrPayCost"]) == close((500, 0, 0))  # exactly at both limits
    assert (fuels["coal"]["spot"], fuels["coal"]["cost"]) == close((50, 500 * 13 + 50 * 14))


# ── the inputs, when the model is changed or saved ───────────────────────────

RESAMPLED = ("temporal_cluster", {"method": "resample", "offset": "4h"})
SLICED = ("slice_model", {"start": 1, "end": 3})


def test_fuel_12(part: check.Part, series: str) -> None:
    """A series follows the time axis: the mean of the snapshots that are put together, or the snapshots that are kept."""
    assert mean_mc(part, edited(part, series, "resampled", RESAMPLED))["gas"] == close((2 * (9 + 12) / 2 + 3 + 2 * (24 + 18) / 2 + 3) / 2)
    row = preview(part, edited(part, series, "sliced", SLICED))["gas"]["marginalCost"]
    assert (row["newMin"], row["newMax"]) == close((27, 51))


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="run/engine/network/serialize.py network_to_model(): only columns of PyPSA are kept, so carriers.fuel_cost_thermal is lost")
@pytest.mark.parametrize("change", [RESAMPLED, SLICED], ids=["resampled", "sliced"])
def test_fuel_13(part: check.Part, priced: str, change: tuple[str, dict[str, Any]]) -> None:
    """A constant price has nothing to do with the time axis."""
    assert mean_mc(part, edited(part, priced, "reduced", change)) == close(MC)  # found: the VOM alone, 2, 3 and 5


def test_fuel_14(part: check.Part, series: str) -> None:
    """More snapshots: the series starts again."""
    s = edited(part, series, "longer", ("retarget_snapshots", {"start": base.TIMES[0], "end": "2030-06-01 10:00:00", "step_hours": 2}))
    assert mean_mc(part, s) == close({"coal": 37, "gas": (21 + 27 + 51 + 39 + 21 + 27) / 6, "oil": 29})


def test_fuel_15(part: check.Part, series: str) -> None:
    """The project file keeps every input."""
    s = edited(part, series, "saved", ("set_fuel_price_scenario", {"scenario": "dear", "carrier": "coal", "multiplier": 3}),
               ("set_fuel_contracts", {"contracts": [{"name": "lng", "carrier": "gas", "price": 7, "quantity": 1200 * PER_YEAR}]}))
    file = part.api("GET", "/api/project-file", params={"session_id": s})
    opened = part.new_session("opened")
    part.api("POST", "/api/project-file", files={"file": ("project.db", file, "application/octet-stream")}, params={"session_id": opened})
    assert mean_mc(part, opened) == close(MC | {"gas": (21 + 27 + 51 + 39) / 4})
    assert inputs(part, opened) == inputs(part, s)
    assert part.tool(opened, "get_fuel_contracts") == part.tool(s, "get_fuel_contracts")


# ── what reads the run ───────────────────────────────────────────────────────

def test_fuel_16(run_carbon: dict[str, Any], run_short: dict[str, Any]) -> None:
    """The study splits the cost of a unit into fuel, VOM and carbon."""
    rows = study(run_carbon)
    for u, row in rows.items():
        parts = [PRICE[u] / base.EFFICIENCY[u], VOM[u], ADDER[u], 0]
        assert [row["lcoe"][k] for k in ("fuel", "vom", "carbon", "other")] == close(parts)
        assert (row["lcoe"]["value"], row["dispatchWeighted"]["total"], row["generationMwh"]) == close((sum(parts), sum(parts), MWH[u]))
    assert sum(r["generationMwh"] * r["lcoe"]["value"] for r in rows.values()) == approx(add_up(run_carbon), abs=1)
    assert study(run_short)["gas"]["lcoe"]["value"] == close((300 * 21 + 120 * 3) / 420)  # a price of 0 at one snapshot


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="market/fuel/report.py components(): the VOM is added where no price is stated, and the run paid the sheet's cost alone")
def test_fuel_17(run_short: dict[str, Any]) -> None:
    """The study where no price is stated."""
    assert study(run_short)["coal"]["lcoe"]["value"] == close((400 * 10 + 20 * 37) / 420)  # found: (400 * (10 + 2) + 20 * 37) / 420


def test_fuel_18(run_carbon: dict[str, Any], run_series: dict[str, Any]) -> None:
    """The merit order: the mean marginal cost, with the carbon."""
    assert [(r["name"], r["marginal_cost"]) for r in run_carbon["meritOrder"]] == [("gas", close(29)), ("oil", close(41)), ("coal", close(52))]
    assert {r["name"]: r["marginal_cost"] for r in run_series["meritOrder"]} == close({"coal": 37, "gas": (21 + 27 + 51 + 39) / 4, "oil": 29})


@pytest.mark.parametrize("run", ["run_carbon", "run_series", "run_short"])
def test_fuel_19(request: pytest.FixtureRequest, run: str) -> None:
    """The variable cost and the revenue of every unit."""
    r = request.getfixturevalue(run)
    cost = {"run_carbon": {"coal": 220 * 52, "gas": 480 * 29, "oil": 300 * 41}, "run_series": {"coal": 400 * 37, "gas": 120 * 21 + 120 * 27 + 60 * 51, "oil": 300 * 29},
            "run_short": {"coal": 400 * 10 + 20 * 37, "gas": 300 * 21 + 120 * 3, "oil": 160 * 29}}[run]
    rows = {g["name"]: g for g in r["generatorEconomics"]["generators"]}
    assert {u: g["variableCost"] for u, g in rows.items()} == {u: money(c) for u, c in cost.items()}
    assert {u: g["revenue"] for u, g in rows.items()} == {u: money(sum(base.WEIGHT * mw * p for mw, p in zip(v, prices(r), strict=True))) for u, v in dispatched(r).items()}
    assert r["generatorEconomics"]["system"]["variableCost"] == approx(add_up(r), abs=2)


def test_fuel_20(run_series: dict[str, Any], run_short: dict[str, Any]) -> None:
    """Which carrier sets the price at each snapshot."""
    assert [s["marginalCarrier"] for s in run_series["priceFormation"]["series"]] == ["oil", "coal", "gas", "coal"]
    assert [s["marginalCarrier"] for s in run_short["priceFormation"]["series"]] == ["oil", "gas", "oil", "coal"]
    assert sum(s["hours"] for s in run_series["priceFormation"]["marginalSummary"]) == close(base.HOURS)


@pytest.mark.parametrize("run", ["run_carbon", "run_short"])
def test_fuel_21(part: check.Part, request: pytest.FixtureRequest, run: str) -> None:
    """The operating cost that is computed again from the stored run."""
    r = request.getfixturevalue(run)
    rows = part.tool("base", "get_run_totals", run_name=r["run"])["items"]
    cost = {"run_carbon": {"coal": 220 * 52, "gas": 480 * 29, "oil": 300 * 41}, "run_short": {"coal": 400 * 10 + 20 * 37, "gas": 300 * 21 + 120 * 3, "oil": 160 * 29}}[run]
    assert {u: row["operatingCost"] for u, row in rows.items()} == close(cost)
    assert sum(row["operatingCost"] for row in rows.values()) == approx(add_up(r), abs=1)


def test_fuel_22(part: check.Part, run_contracted: dict[str, Any]) -> None:
    """The total cost among the headline numbers, with the lines of the contracts."""
    by_route = part.api("GET", f"/api/runs/{run_contracted['run']}/kpis")
    assert part.tool("base", "get_kpis", run_name=run_contracted["run"]) == by_route
    assert by_route["kpis"]["totalCost"] == "$25,460"  # 26920 - 2420 + 960


def test_fuel_23(part: check.Part, run_carbon: dict[str, Any], run_contracted: dict[str, Any]) -> None:
    """Two runs beside each other."""
    items = part.tool("base", "compare_runs", run_names=[run_carbon["run"], run_contracted["run"]], topics=["cost"])["items"]
    assert [{c["label"]: c["value"] for c in i["costBreakdown"] if c["value"]} for i in items] == [costs(run_carbon), costs(run_contracted)]
    assert [sum(c["value"] for c in i["costBreakdown"]) for i in items] == approx([37660, 25460], abs=1)


def test_fuel_24(part: check.Part, run_contracted: dict[str, Any]) -> None:
    """The system cost in the report."""
    sections = {s["id"]: s for s in part.tool("base", "get_report", run_name=run_contracted["run"], perspective="policy-maker")["sections"]}
    assert "$25,460" in str(sections["cost"])


# ── companies and contracts for electricity ──────────────────────────────────

@pytest.mark.parametrize("run", ["run_sheet", "run_carbon", "run_series", "run_short"])
def test_fuel_25(request: pytest.FixtureRequest, run: str) -> None:
    """What the owners receive is what the load pays."""
    r = request.getfixturevalue(run)
    mw, rows = dispatched(r), companies(r, "companies")
    received = {u: sum(base.WEIGHT * v * p for v, p in zip(mw[u], prices(r), strict=True)) for u in mw}
    assert {c: row["revenue"] for c, row in rows.items()} == close({"North": received["coal"], "South": received["gas"] + received["oil"]})
    assert sum(row["revenue"] for row in rows.values()) == close(sum(base.WEIGHT * load * p for load, p in zip(base.LOAD, prices(r), strict=True)))


@pytest.mark.parametrize("run", ["run_sheet", "run_carbon", "run_series", "run_short", "run_contracted"])
def test_fuel_26(request: pytest.FixtureRequest, run: str) -> None:
    """The statement of a year. Fuel contracts are not in it: companies keep the market price, as documented."""
    r = request.getfixturevalue(run)
    north = {"run_sheet": 780 * 10, "run_carbon": 220 * 37, "run_series": 400 * 37, "run_short": 400 * 10 + 20 * 37, "run_contracted": 220 * 37}[run]
    assert companies(r, "companyStatement")["North"]["fuelVomCost"] == close(north * PER_YEAR)
    totals = r["companyStatement"]["totals"]
    paid = sum(base.WEIGHT * load * p for load, p in zip(base.LOAD, prices(r), strict=True))
    for key, value in {"revenue": paid, "fuelVomCost": costs(r)["Fuel cost"], "carbonCost": costs(r).get("Carbon cost", 0.0)}.items():
        assert totals[key] == approx(value * PER_YEAR, abs=PER_YEAR)
        assert sum(c[key] for c in companies(r, "companyStatement").values()) == close(totals[key])


def test_fuel_27(run_carbon: dict[str, Any]) -> None:
    """The margin of a year: South 480 * (price - 29) and 300 * (price - 41), and North sets the price where it runs."""
    south = 120 * (41 - 29) + 360 * (52 - 29) + 60 * 0 + 240 * (52 - 41)
    assert {c: row["annualMargin"] for c, row in companies(run_carbon, "companyFinance").items()} == close({"North": 0, "South": south * PER_YEAR})
    assert run_carbon["generatorEconomics"]["system"]["grossMargin"] == money(south)


def test_fuel_28(part: check.Part, run_carbon: dict[str, Any]) -> None:
    """The companies beside each other."""
    listed = part.api("GET", f"/api/runs/{run_carbon['run']}/companies")
    found = {c["company"]: (c["revenue"], c["netMargin"]) for c in listed["items"]}
    assert found == {"North": close((220 * 52 * PER_YEAR, 0)), "South": close(((120 * 41 + 360 * 52 + 60 * 41 + 240 * 52) * PER_YEAR, 12360 * PER_YEAR))}
    paid = sum(base.WEIGHT * load * p for load, p in zip(base.LOAD, prices(run_carbon), strict=True))
    assert sum(net for _, net in found.values()) == approx((paid - add_up(run_carbon)) * PER_YEAR, abs=PER_YEAR)
    assert part.tool("base", "compare_companies", run_name=run_carbon["run"]) == listed


@pytest.mark.parametrize("run", ["run_sheet", "run_carbon"])
def test_fuel_29(request: pytest.FixtureRequest, run: str) -> None:
    """A contract of 30 MW at 32 against the price of the run: 1680, and -4140 where every price is above it."""
    r = request.getfixturevalue(run)
    seller = sum(base.WEIGHT * SWAP_MW * (STRIKE - p) for p in prices(r))
    assert r["ppa"]["sellerNet"] == close(seller)
    assert r["ppa"]["contractValue"] - r["ppa"]["spotValue"] == close(seller)
    assert r["ppa"]["buyerNet"] == close(-seller)


@pytest.mark.parametrize("run", ["run_sheet", "run_carbon"])
def test_fuel_30(request: pytest.FixtureRequest, run: str) -> None:
    """The same contract for the output of South, for a flat block and for the dearest quarter of the hours, which is one snapshot."""
    r = request.getfixturevalue(run)
    mw = dispatched(r)
    as_produced = sum(base.WEIGHT * (g + o) * (STRIKE - p) for g, o, p in zip(mw["gas"], mw["oil"], prices(r), strict=True))
    shapes = {row["shape"].split(" ")[0]: row for row in r["ppaExplorer"]["shapes"]}
    assert {n: s["sellerNet"] for n, s in shapes.items()} == close({"Generation": as_produced, "Flat": r["ppa"]["sellerNet"], "Peak": base.WEIGHT * SWAP_MW * (STRIKE - max(prices(r)))})
    assert all(s["sellerNet"] == -s["buyerNet"] for s in shapes.values())


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="mcp/tools/analysis/procurement.py optimize_procurement(run_name): the weights of the snapshots are dropped, two hours count as one")
def test_fuel_31(part: check.Part, run_carbon: dict[str, Any]) -> None:
    """30 MW bought at the price of the run."""
    r = part.tool("base", "optimize_procurement", run_name=run_carbon["run"], load_mw=SWAP_MW, ppa={"enabled": True, "strike": STRIKE, "maxMw": SWAP_MW}, bootstrap=0)
    assert r["baseline"]["expectedCost"] == close(base.WEIGHT * SWAP_MW * (41 + 3 * 52))  # 11820; found: 5910


# ── the market simulation ────────────────────────────────────────────────────

FUEL_PAID = {"coal": 400 * 37, "gas": 120 * 21 + 120 * 27 + 60 * 51, "oil": 300 * 29}


@pytest.fixture(scope="module")
def market(part: check.Part, series: str) -> str:
    """Three contracts: South sells North 30 MW at 32 for the difference, and the output of oil to the pool at 45; the pool pays 60 MW of coal for being ready."""
    s = base.copy(part, series, "market")
    sheets = {"RAGNAROK_SimActors": [{"actor": a, "type": t} for a, t in (("North", "generator"), ("South", "generator"), ("Pool", "operator"))],
              "RAGNAROK_SimMarket": [{"name": k, "value": v} for k, v in (("price_rule", "uniform"), ("constrained_on", "cost"), ("constrained_off", "none"), ("buyer", "Pool"))]}
    part.api("POST", "/api/session/merge-fragment", {"sessionId": s, "fragment": {"sheets": sheets}, "apply": True})
    for contract in (
        {"contract": "swap", "kind": "cfd", "seller": "South", "buyer": "North", "price": STRIKE, "price_unit": "currency/MWh", "quantity": SWAP_MW, "quantity_unit": "MW"},
        {"contract": "output", "kind": "ppa", "seller": "South", "subject": "oil", "buyer": "Pool", "price": 45, "price_unit": "currency/MWh"},
        {"contract": "ready", "kind": "capacity", "seller": "North", "subject": "coal", "buyer": "Pool", "price": 7300, "price_unit": "currency/MW/year", "quantity": 60, "quantity_unit": "MW"},
    ):
        part.tool_with(s, "set_market_contract", sheet="contracts", values=contract)
    return s


@pytest.fixture(scope="module")
def ledger(part: check.Part, market: str) -> dict[str, Any]:
    """The day in the market simulation: ``rows`` of payments and the statement of the ``actors``."""
    settings = {"stages": {"LT": "off", "PASA": "off", "MT": "off", "ST": "simulate"}, "fromYear": 2030, "toYear": 2030, "days": "all", "seriesYear": 2030, "seed": 7, "actors": "table"}
    run = part.api("POST", "/api/market/runs", {"sessionId": market, "settings": settings, "title": "fuel"})["run"]
    part.counts["market runs"] += 1
    until = time.monotonic() + 300
    while (at := part.api("GET", f"/api/market/runs/{run}"))["status"] in ("starting", "running") and time.monotonic() < until:
        time.sleep(0.2)
    assert at["status"] == "done", at["error"]
    return {"rows": part.api("GET", f"/api/market/runs/{run}/table", params={"table": "ledger", "limit": 100})["rows"],
            "actors": {a["actor"]: a for a in part.api("GET", f"/api/market/runs/{run}/statement")["actors"]}}


def paid(ledger: dict[str, Any], reason: str) -> list[tuple[str, str, str, float]]:
    return [(r["payer"], r["receiver"], r["subject"], r["amount"]) for r in ledger["rows"] if r["reason"] == reason]


def test_fuel_32(part: check.Part, market: str, run_series: dict[str, Any]) -> None:
    """The day that is tried has the dispatch and the cost of the run."""
    day = part.api("POST", "/api/market/dispatch", {"sessionId": market, "day": "2030-06-01"})
    part.counts["market days"] += 1
    assert {a["asset"]: a["energy_cost"] for a in day["assets"]} == close(FUEL_PAID)
    assert {a["asset"]: a["mwh"] for a in day["assets"]} == close(energy(run_series))
    assert sum(a["energy_cost"] for a in day["assets"]) == money(add_up(run_series))


def test_fuel_33(ledger: dict[str, Any], run_series: dict[str, Any]) -> None:
    """The owners pay the fuel, once."""
    assert paid(ledger, "fuel") == [(base.OWNER[u], "outside", u, close(FUEL_PAID[u])) for u in ("coal", "gas", "oil")]
    assert sum(r[3] for r in paid(ledger, "fuel")) == money(add_up(run_series))


def test_fuel_34(ledger: dict[str, Any], run_series: dict[str, Any]) -> None:
    """The difference to the price: 60 * (4 * 32 - 154) = -1560, so South pays."""
    due = sum(base.WEIGHT * SWAP_MW * (STRIKE - p) for p in prices(run_series))
    assert paid(ledger, "cfd") == [("South", "North", "swap", close(-due))]


def test_fuel_35(ledger: dict[str, Any]) -> None:
    """The output of oil has the price of its contract and is not sold a second time."""
    assert paid(ledger, "ppa") == [("Pool", "South", "output", close(300 * 45))]
    assert paid(ledger, "energy") == [("Pool", "North", "coal", close(60 * 37 + 200 * 51 + 140 * 37)), ("Pool", "South", "gas", close(120 * 29 + 120 * 37 + 60 * 51))]
    assert sum(r["quantity"] for r in ledger["rows"] if r["reason"] in ("energy", "ppa")) == close(1000)


def test_fuel_36(ledger: dict[str, Any]) -> None:
    """A price per MW and year for the 8 hours."""
    assert paid(ledger, "capacity") == [("Pool", "North", "ready", close(7300 * 60 * 8 / 8760))]


def test_fuel_37(ledger: dict[str, Any]) -> None:
    """What the actors have in the end."""
    net = {name: a["net"] for name, a in ledger["actors"].items()}
    south = 10980 + 13500 - 8820 - 8700 - 1560  # gas sold, oil sold, their fuel, the difference
    assert net == close({"North": 17600 - 14800 + 1560 + 400, "South": south, "Pool": -(17600 + 10980 + 13500 + 400)})
    assert sum(net.values()) == close(-sum(FUEL_PAID.values()))
