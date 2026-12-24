"""Policy: does a value that one function hands to another (price, budget, limit, support) arrive, and is it used once?

Every case is the one base model (:mod:`backend.tests._base_model`) plus one change on a copy of its stored session. The model is put in the server once.
"""
from __future__ import annotations

import queue
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.tests import _base_model as base
from backend.tests._base_model import (
    CO2,
    COST,
    EFFICIENCY,
    ENERGY,
    LOAD,
    OWNER,
    SIZE,
    TIMES,
    TONNES,
    TOTAL,
    WEIGHT,
    YEARS,
    dispatch,
    units,
)
from backend.tests._function_check import Guard, Part, own

Rows = list[dict[str, Any]]

RTOL, ATOL = 1e-6, 1e-4
WHOLE = 0.51  # the cost table of a run holds whole numbers
CENT = 0.0051  # these tables hold two decimals
RATE = {name: CO2[name] / EFFICIENCY[name] for name in CO2}  # t per MWh of electricity: 0.75, 0.4 and 0.6
SHIFTED = {"coal": 700.0, "gas": 280.0, "oil": 20.0}  # MWh with 80 MWh moved from coal to gas: 80 * (0.75 - 0.4) = 28 t less than the base
CAP = sum(TONNES.values()) - 28.0  # 649 t, the budget that needs just this shift
CAP_ROW = {"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 5555}  # the constant is replaced by the annual budget
BUDGET = {"component": "global_constraints", "name": "co2", "attribute": "constant", "annual": CAP / YEARS}  # 649 * 1095 = 710655 t in a year
WINDOWS = {"rolling": True, "rollingWindowHours": 4, "rollingOverlapHours": 0}  # two windows of two snapshots


class App:
    """The app with the base in it: copies, tools and solves in this process."""

    def __init__(self, part: Part) -> None:
        self.part, self.api = part, part.api

    def new(self, source: str = "base") -> str:
        return base.copy(self.part, source, "case")

    def tool(self, session: str, name: str, /, **arguments: Any) -> Any:
        answer = self.part.tool_with(session, name, **arguments)
        assert not (isinstance(answer, dict) and answer.get("error")), f"{name}: {answer}"
        return answer

    def rows(self, session: str, sheet: str) -> Rows:
        return self.tool(session, "get_sheet_page", name=sheet)["rows"]

    def sheets(self, session: str, **rows: Rows) -> None:
        """Writes whole sheets of the stored project; the others stay."""
        self.api("POST", "/api/session/model/static", {"sessionId": session, "model": rows})

    def settings(self, session: str, **values: Any) -> None:
        self.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": values})

    def lp(self, session: str, **body: Any) -> str:
        """The problem as the solver would get it; nothing is solved."""
        self.tool(session, "export_lp", file_name="case.lp", **body)
        self.part.counts["problems written"] += 1
        return (self.part.folder / "data" / "exports" / "lp" / "case.lp").read_text(encoding="utf-8")

    def solve(self, session: str, **body: Any) -> Run:
        """A run of the project: the queue item, the worker (in this process) and the store."""
        from backend.run.queue.worker import _solve_worker

        job = self.api("POST", "/api/queue", {"sessionId": session, **body}, params={"staged": True})["id"]
        done: queue.Queue[Any] = queue.Queue()
        _solve_worker(str(self.part.folder / "data" / "queue" / job / "payload.json"), done)  # type: ignore[arg-type]
        self.part.counts["runs"] += 1
        said, answer = done.get()[:2]
        assert said == "ok", f"the run failed: {answer}"
        return Run(self, str(answer))


class Run:
    """A stored run, read through its routes."""

    def __init__(self, app: App, name: str) -> None:
        self.app, self.name = app, name
        self.result: dict[str, Any] = app.api("GET", f"/api/runs/{name}/analytics")["result"]

    def get(self, what: str, **params: Any) -> Any:
        return self.app.api("GET", f"/api/runs/{self.name}/{what}", params=params)


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:
    """The app with its data in a folder of its own, also when another test of this process has started it before; the base is put in once."""
    folder = tmp_path_factory.mktemp("policy")
    with pytest.MonkeyPatch.context() as patch:
        from backend.app.project_settings.data_root import data_root

        before = data_root()
        for name, value in (own(folder) | {"RAGNAROK_MCP_AUTONOMY": "auto"}).items():
            patch.setenv(name, value)
        from backend.app.main import app as served
        from backend.mcp import server

        (folder / "files").mkdir(parents=True, exist_ok=True)
        patch.setattr(server, "_FILE_DIR", folder / "files")
        for module in [m for name, m in list(sys.modules.items()) if name.startswith("backend.")]:  # folders worked out when the module was loaded
            for name, value in list(vars(module).items()):
                if name.isupper() and isinstance(value, Path) and name != "EXAMPLES_DIR" and value.is_relative_to(before):
                    patch.setattr(module, name, folder / "data" / value.relative_to(before))
        patch.setattr(Guard, "install", lambda self, folder: None)  # it changes the whole process; conftest keeps real servers away
        patch.setattr(served, "middleware_stack", None)
        patch.setattr(served, "user_middleware", list(served.user_middleware))
        made = App(Part("policy", folder))
        base.load_once(made.part)
        yield made
        print("\ncounts:", dict(made.part.counts))


@pytest.fixture(autouse=True)
def _one_journal(app: App, monkeypatch: pytest.MonkeyPatch, _isolated_journal: None) -> None:
    """The journal stays beside the sessions of this file: a copy of a session takes its journal along."""
    monkeypatch.setenv("RAGNAROK_JOURNAL_DIR", str(app.part.folder / "journal"))


# ── what every run has to say ────────────────────────────────────────────────

def near(value: float) -> Any:
    return pytest.approx(value, rel=RTOL, abs=ATOL)


def offers(price: float) -> dict[str, tuple[float, float]]:
    """The base with a carbon price: marginal cost + price * CO2 / EFFICIENCY."""
    return units(**{name: (SIZE[name], COST[name] + price * RATE[name]) for name in SIZE})


def mwh_of(price: float) -> dict[str, float]:
    return {name: WEIGHT * sum(mw) for name, mw in dispatch(offers(price))[0].items()}


def check_run(run: Run, mwh: dict[str, float], price: float = 0.0, **other_costs: float) -> None:
    """Energy, tonnes and money of a run, each once and the same in every place that states it."""
    result, derived = run.result, run.get("derived")["generators"]
    assert {r["name"]: r["value"] for r in result["generatorEnergy"]} == pytest.approx(mwh, rel=RTOL, abs=ATOL)
    assert sum(mwh.values()) == near(WEIGHT * sum(LOAD))  # generation = load
    tonnes = {name: mwh[name] * RATE[name] for name in mwh}
    emissions = result["emissionsBreakdown"]
    assert {r["name"]: r["emissions_tco2"] for r in emissions["byGenerator"]} == pytest.approx(tonnes, abs=CENT)
    assert sum(r["emissions_tco2"] for r in emissions["byGenerator"]) == pytest.approx(emissions["totalTco2"], abs=2 * CENT)  # parts = whole
    for name, energy in mwh.items():
        assert derived[name]["emissionsTco2"] == near(tonnes[name])
        assert derived[name]["carbonCost"] == near(price * tonnes[name])
        assert derived[name]["operatingCost"] - derived[name]["carbonCost"] - derived[name]["pollutantCost"] == near(energy * COST[name])
    costs = {r["label"]: r["value"] for r in result["costBreakdown"] if r["value"]}
    fuel = sum(mwh[name] * COST[name] for name in mwh)
    expected = {"Fuel cost": fuel, "Carbon cost": price * sum(tonnes.values()), **other_costs}
    assert costs == pytest.approx({k: v for k, v in expected.items() if v}, abs=WHOLE)


def prices(run: Run) -> list[float]:
    return [r["value"] for r in run.result["systemPriceSeries"]]


def capped(app: App) -> str:
    """The base with an emission budget of 649 t in the 8 h of the run, stated for a year."""
    s = app.new()
    app.sheets(s, global_constraints=[CAP_ROW])
    app.tool(s, "set_annual_budget", **BUDGET)
    return s


# ── carbon price ─────────────────────────────────────────────────────────────

def check_price_40(run: Run) -> None:
    """coal 10 + 40 * 0.75 = 40, gas 20 + 40 * 0.4 = 36, oil 50 + 40 * 0.6 = 74: gas goes before coal."""
    mwh = {"coal": 500.0, "gas": 480.0, "oil": 20.0}
    assert mwh == mwh_of(40)
    check_run(run, mwh, price=40)  # 15600 + 40 * 579 = 38760
    assert prices(run) == near_list([40, 40, 74, 40])


def near_list(values: Any) -> Any:
    return pytest.approx(list(values), rel=RTOL, abs=ATOL)


def test_carbon_price_reaches_merit_order_prices_and_costs_once(app: App) -> None:
    s = app.new()
    app.settings(s, carbonPrice=40)
    run = app.solve(s)
    check_price_40(run)
    assert [(r["name"], r["marginal_cost"]) for r in run.result["meritOrder"]] == [("gas", near(36)), ("coal", near(40)), ("oil", near(74))]
    # the statement of a company is a year of such days: * 8760 / 8, by owner
    statement = {r["company"]: r for r in run.result["companyStatement"]["companies"]}
    for owner in ("North", "South"):
        own_units = [name for name in SIZE if OWNER[name] == owner]
        assert statement[owner]["carbonCost"] == pytest.approx(sum(40 * mwh_of(40)[n] * RATE[n] for n in own_units) / YEARS, rel=RTOL, abs=CENT)
        assert statement[owner]["fuelVomCost"] == pytest.approx(sum(mwh_of(40)[n] * COST[n] for n in own_units) / YEARS, rel=RTOL, abs=CENT)
        assert statement[owner]["emissionsTonnes"] == pytest.approx(sum(mwh_of(40)[n] * RATE[n] for n in own_units) / YEARS, rel=RTOL, abs=CENT)


def test_carbon_price_in_a_rolling_run_is_counted_once_over_the_windows(app: App) -> None:
    s = app.new()
    app.settings(s, carbonPrice=40, **WINDOWS)
    run = app.solve(s)
    assert run.result["rolling"]
    check_price_40(run)


def test_schedule_goes_before_the_flat_price_and_the_last_year_reached_holds(app: App) -> None:
    s = app.new()
    app.settings(s, carbonPrice=40, carbonPriceSchedule=[{"year": 2029, "price": 20}, {"year": 2031, "price": 90}])
    run = app.solve(s)  # 2030 is after 2029 and before 2031: 20. coal 25, gas 28, oil 62: the order of the base
    check_run(run, ENERGY, price=20)  # 12800 + 20 * 677 = 26340
    assert prices(run) == near_list([25, 28, 62, 28])


def test_one_price_by_every_way_in_is_one_problem(app: App) -> None:
    """Run settings by the route and by the tool, the options of the run, a scenario, a curve of the library, a schedule and the project file."""
    s = app.new()
    app.settings(s, carbonPrice=20)
    want = app.lp(s)
    assert want != app.lp("base")
    app.settings(s, carbonPrice=20)
    assert app.lp(s) == want, "twice"

    other = app.new()
    app.tool(other, "set_run_settings", values={"carbonPrice": 20})
    assert app.lp(other) == want, "tool"

    file = app.part.client.get("/api/project-file", params={"session_id": s})
    assert file.status_code == 200
    opened = app.part.new_session("opened")
    answer = app.part.client.post("/api/project-file", params={"session_id": opened}, files={"file": ("case.db", file.content)})
    assert answer.status_code == 200, answer.text
    app.part.counts["project files opened"] += 1
    assert app.lp(opened) == want, "project file"

    preset = app.new()
    app.tool(preset, "set_carbon_price", scenario_id="taxed", price=20)
    assert app.lp(preset, scenario_id="taxed") == want, "scenario"
    app.tool(preset, "set_carbon_price", scenario_id="taxed", price=70, schedule=[{"year": 2030, "price": 20}, {"year": 2031, "price": 90}])
    assert app.lp(preset, scenario_id="taxed") == want, "schedule of the scenario, in its own first year"
    app.tool(preset, "set_carbon_schedule", schedule_id="late", schedule=[{"year": 2035, "price": 20}, {"year": 2040, "price": 90}])
    body = app.api("POST", "/api/scenarios/resolve", {"sessionId": preset, "scenarioId": "taxed", "carbonScheduleId": "late"})
    assert app.lp(preset, scenario=body["scenario"], options=body["options"]) == want, "curve of the library, before its first year"


def test_price_0_and_no_price_are_the_base(app: App) -> None:
    want = app.lp("base")
    s = app.new()
    for values in ({"carbonPrice": 0}, {"carbonPrice": None}, {"carbonPrice": 0, "carbonPriceSchedule": [{"year": 2030, "price": 0}]}):
        app.settings(s, **values)
        assert app.lp(s) == want, values


def test_carbon_price_preview_is_the_price_that_the_run_adds(app: App) -> None:
    rows = {r["generator"]: r for r in app.tool("base", "get_carbon_price", price=40)["generators"]}
    assert {name: rows[name]["adderMean"] for name in SIZE} == pytest.approx({name: 40 * RATE[name] for name in SIZE}, rel=RTOL)  # 30, 16 and 24


@pytest.mark.xfail(strict=True, reason="presets.py _scenario_from_row: the window that set_carbon_price leaves blank is read back as snapshots 0 to 24 (found 24, by hand 30)")
def test_a_scenario_with_only_a_price_runs_the_whole_time_of_the_model(app: App) -> None:
    s = app.new()
    app.sheets(s, snapshots=[{"snapshot": f"2030-06-{1 + h // 24:02d} {h % 24:02d}:00:00", "objective": 2, "stores": 2, "generators": 2} for h in range(0, 60, 2)])
    saved = app.tool(s, "set_carbon_price", scenario_id="taxed", price=20)["scenario"]
    assert saved["snapshotStart"] is None and saved["snapshotEnd"] is None  # the tool stated no window
    options = app.api("POST", "/api/scenarios/resolve", {"sessionId": s, "scenarioId": "taxed"})["options"]
    assert options["snapshotCount"] == 60 / 2


# ── investment periods: a price for each ─────────────────────────────────────

STAGES = {2030: {"price": 20, "objectiveWeight": 3, "yearsWeight": 5}, 2040: {"price": 40, "objectiveWeight": 2, "yearsWeight": 7}}


@pytest.fixture(scope="module")
def pathway(app: App) -> Run:
    s = app.new()
    app.settings(
        s,
        carbonPriceSchedule=[{"year": y, "price": p["price"]} for y, p in STAGES.items()],
        pathwayConfig={
            "enabled": True,
            "periods": [{"period": y, "objectiveWeight": p["objectiveWeight"], "yearsWeight": p["yearsWeight"]} for y, p in STAGES.items()],
            "snapshotMappingMode": "repeat_all_snapshots",
        },
    )
    return app.solve(s)


@pytest.mark.parametrize("year", STAGES)
def test_each_period_has_its_own_carbon_price(pathway: Run, year: int) -> None:
    result = pathway.get(f"period/{year}")["result"]
    mw, _ = dispatch(offers(STAGES[year]["price"]))
    assert [r["value"] for r in result["systemPriceSeries"]] == near_list({2030: [25, 28, 62, 28], 2040: [40, 40, 74, 40]}[year])
    for name in SIZE:
        assert [r["values"].get(name, 0.0) for r in result["dispatchSeries"]] == near_list(mw[name]), name


@pytest.mark.xfail(strict=True, reason="snapshots.py imported_weightings: repeated snapshots lose the 2 h of the sheet, every one counts 1 h (found 34800 and 43470, half)")
def test_repeated_snapshots_keep_their_hours(pathway: Run) -> None:
    costs = {r["label"]: r["value"] for r in pathway.result["costBreakdown"] if r["value"]}
    # 3 * 12800 + 2 * 15600 = 69600 and 3 * 20 * 677 + 2 * 40 * 579 = 86940
    assert costs == pytest.approx({"Fuel cost": 69600, "Carbon cost": 86940}, abs=WHOLE)


@pytest.mark.xfail(strict=True, reason="snapshots.py imported_weightings, as above: the budgets of the periods are half (found 3894 and 700)")
def test_annual_budgets_with_periods_use_the_hours_of_the_sheet(app: App) -> None:
    s = capped(app)
    app.tool(s, "set_annual_budget", component="generators", name="coal", attribute="e_sum_max", annual=700 / YEARS)
    stages = {"enabled": True, "snapshotMappingMode": "repeat_all_snapshots", "periods": [{"period": y, **p} for y, p in STAGES.items()]}
    rows = {r["name"]: r["value"] for r in app.tool(s, "get_annual_budgets", pathway_config=stages)["table"]}
    # emissions: 649 t in the 8 h of a period, times its 5 or 7 years; energy: 700 MWh in 8 h, over two periods
    assert rows == pytest.approx({"co2": CAP * (5 + 7), "coal": 700 * 2}, rel=RTOL)


@pytest.mark.xfail(strict=True, reason="company_statement.py: with periods the tonnes are times the years of each period, the energy and the carbon cost beside them are not (found 3038625, by hand 525600 t)")
def test_company_statement_with_periods_has_the_tonnes_of_its_energy(pathway: Run) -> None:
    north = next(r for r in pathway.result["companyStatement"]["companies"] if r["company"] == "North")  # coal alone
    assert north["emissionsTonnes"] == pytest.approx(north["energyMWh"] * RATE["coal"], rel=RTOL)


# ── annual budgets ───────────────────────────────────────────────────────────

def test_annual_emission_budget_is_scaled_to_the_run_and_moves_80_mwh(app: App) -> None:
    s = capped(app)
    for _ in range(2):  # written into the row twice; the annual value stays in its own sheet
        app.tool(s, "apply_annual_budgets")
    assert app.rows(s, "global_constraints")[0]["constant"] == near(CAP)  # annual * 8 / 8760
    run = app.solve(s)
    check_run(run, SHIFTED)  # 12800 + 80 * (20 - 10) = 13600
    assert abs(run.result["co2Shadow"]["shadow_price"]) == pytest.approx((20 - 10) / 0.35, rel=1e-4)
    (row,) = run.get("annual-budgets")["items"]
    assert (row["annual"], row["value"], row["achieved"]) == (near(CAP / YEARS), near(CAP), near(CAP))
    assert row["binding"] is True


def test_budget_by_route_tool_applied_or_not_is_one_problem(app: App) -> None:
    s = capped(app)
    want = app.lp(s)
    assert want != app.lp("base")
    app.tool(s, "set_annual_budget", **BUDGET)
    app.tool(s, "apply_annual_budgets")
    assert app.lp(s) == want, "set twice and applied"
    other = app.new()
    app.sheets(other, global_constraints=[CAP_ROW])
    app.api("POST", "/api/annual-budgets/set", {"sessionId": other, **BUDGET})
    assert app.lp(other) == want, "route"
    written = app.new()
    app.sheets(written, global_constraints=[{**CAP_ROW, "constant": CAP}])
    assert app.lp(written) == want, "the value of the run in the row itself"


def test_budget_exactly_at_the_tonnes_of_the_base_changes_nothing(app: App) -> None:
    s = capped(app)
    app.tool(s, "set_annual_budget", **{**BUDGET, "annual": sum(TONNES.values()) / YEARS})  # 677 t
    check_run(app.solve(s), ENERGY)
    assert sum(ENERGY[n] * COST[n] for n in ENERGY) == TOTAL


def test_budget_and_price_together_are_each_counted_once(app: App) -> None:
    s = capped(app)
    app.settings(s, carbonPrice=20)
    run = app.solve(s)  # coal 25 and gas 28: the budget is still what moves the 80 MWh
    check_run(run, SHIFTED, price=20)  # 13600 + 20 * 649 = 26580
    assert abs(run.result["co2Shadow"]["shadow_price"]) == pytest.approx((28 - 25) / 0.35, rel=1e-4)


def test_annual_energy_limit_of_a_unit(app: App) -> None:
    s = app.new()
    app.tool(s, "set_annual_budget", component="generators", name="coal", attribute="e_sum_max", annual=700 / YEARS)  # 766500 MWh
    check_run(app.solve(s), SHIFTED)


def test_annual_budget_0_is_a_limit_and_blank_is_refused(app: App) -> None:
    s = app.new()
    row = {"component": "generators", "name": "coal", "attribute": "e_sum_max"}
    app.tool(s, "set_annual_budget", **row, annual=0)
    (seen,) = app.api("POST", "/api/annual-budgets/preview", {"sessionId": s})["table"]
    assert seen["value"] == 0
    for annual in (None, -7):
        assert app.part.client.post("/api/annual-budgets/set", json={"sessionId": s, **row, "annual": annual}).status_code in (400, 422)


# ── limits over windows: what the first window used is carried to the second ─

def test_rolling_emission_budget_is_carried(app: App) -> None:
    """Window 1 may use 649 / 2 = 324.5 t and uses 380 * 0.75 + 60 * 0.4 = 309 t.

    Window 2 has the 340 t that are left and wants 368: 28 t less, 80 MWh from coal to gas.
    """
    s = capped(app)
    app.settings(s, **WINDOWS)
    check_run(app.solve(s), SHIFTED)


@pytest.mark.parametrize("way", ["annual budget", "constraint"])
def test_rolling_energy_limit_is_carried(app: App, way: str) -> None:
    """770 MWh of coal: window 1 may use 385 and uses 380, window 2 has 390 of the 400 it wants. A flat half each would give 380 + 385."""
    s = app.new()
    app.settings(s, **WINDOWS)
    if way == "annual budget":
        app.tool(s, "set_annual_budget", component="generators", name="coal", attribute="e_sum_max", annual=770 / YEARS)
    else:
        app.settings(s, constraints=[{"metric": "carrier_max_gen", "carrier": "coal", "value": 770, "enabled": True, "label": "coal limit"}])
    check_run(app.solve(s), {"coal": 770, "gas": 210, "oil": 20})  # 12800 + 10 * 10


def test_rolling_constraint_text_has_a_flat_share_by_its_definition(app: App) -> None:
    """The constraint language does not carry over (shares.py says so): each window has 324.5 t.

    Window 1 uses 309. Window 2 wants 368: 43.5 t less. 140 MWh of coal to gas would be 49 t, so 43.5 / 0.35 = 124.2857 MWh are moved.
    """
    s = app.new()
    app.settings(s, **WINDOWS)
    app.tool(s, "set_custom_dsl", text=f"emissions <= {CAP:g}")
    moved = 43.5 / 0.35
    gas_room = 2 * (SIZE["gas"] - 10)  # 100 MWh at the last snapshot, none at the third
    # beyond the room of gas, oil takes over from coal: 43.5 - 100 * 0.35 = 8.5 t at 0.75 - 0.6 = 0.15 t each
    to_oil = (43.5 - gas_room * 0.35) / 0.15
    assert moved > gas_room
    check_run(app.solve(s), {"coal": 780 - gas_room - to_oil, "gas": 200 + gas_room, "oil": 20 + to_oil})


def period_budget(app: App) -> str:
    """At most 370 MWh of coal from 02:00 to before 06:00, where the base has 400."""
    s = app.new()
    app.sheets(s, RAGNAROK_PeriodBudgets=[
        {"name": "coal at noon", "measure": "energy", "carrier": "coal", "start": TIMES[1], "end": TIMES[3], "sense": "<=", "value": 370},
    ])
    return s


def test_period_budget_holds_in_its_hours_only(app: App) -> None:
    check_run(app.solve(period_budget(app)), {"coal": 750, "gas": 230, "oil": 20})  # 30 MWh to gas at 02:00, which has room: 13100


def test_period_budget_over_two_windows(app: App) -> None:
    """Each window has half of its hours: 185 MWh. 02:00: 15 MWh to gas; 04:00: gas is full, 15 MWh to oil."""
    s = period_budget(app)
    app.settings(s, **WINDOWS)
    check_run(app.solve(s), {"coal": 750, "gas": 215, "oil": 35})


# ── limits of the constraint language, the standard constraints and pollutants ───

def test_constraint_text_binds_at_its_value(app: App) -> None:
    s = app.new()
    for _ in range(2):  # the text is replaced, not added
        app.tool(s, "set_custom_dsl", text="gen(gas) >= 240")
    want = app.lp(s)
    other = app.new()
    app.api("PUT", "/api/scenarios/dsl", {"sessionId": other, "text": "gen(gas) >= 240"})
    assert app.lp(other) == want, "route"
    run = app.solve(s)
    check_run(run, {"coal": 740, "gas": 240, "oil": 20})  # 12800 + 40 * (20 - 10)
    (row,) = run.result["appliedConstraints"]
    assert abs(row["shadowPrice"]) == near(10)


def test_standard_emission_constraint(app: App) -> None:
    s = app.new()
    app.settings(s, constraints=[{"metric": "co2_cap", "carrier": "", "value": CAP / 1000, "enabled": True, "label": "cap"}])  # t per MWh of the 1000 MWh
    check_run(app.solve(s), SHIFTED)


def test_output_cap_of_a_carrier_at_one_snapshot(app: App) -> None:
    s = app.new()
    app.tool(s, "edit_sheet", name="RAGNAROK_CarrierOutputCap", ops=[{"op": "addRow", "values": {"snapshot": TIMES[2], "coal": 75}}])  # 25 MW less at 04:00, where only oil has room
    check_run(app.solve(s), {"coal": 730, "gas": 200, "oil": 70})


@pytest.fixture(scope="module")
def charged(app: App) -> Run:
    """Carbon at 20 per t, and SOx with a price and a limit.

    SOx 2 kg per MWh of coal burnt / 0.4 = 0.005 t per MWh; at 500 per t coal costs 25 + 2.5, still under the 28 of gas. The limit of 3.5 t leaves 700 MWh."""
    s = app.new()
    app.settings(s, carbonPrice=20)
    app.tool(
        s, "set_pollutants",
        pollutants=[{"name": "SOx", "year": 2030, "price": 500, "limit": 3.5 / YEARS}],
        factors=[{"pollutant": "SOx", "carrier": "coal", "factor": 2, "unit": "kg/MWh_fuel"}],
    )
    return app.solve(s)


def test_price_and_limit_of_a_second_pollutant_beside_the_carbon_price(charged: Run) -> None:
    check_run(charged, SHIFTED, price=20, **{"SOx cost": 500 * 3.5})
    sox = next(p for p in charged.result["pollutants"]["pollutants"] if p["name"] == "SOx")
    assert (sox["tonnes"], sox["cost"]) == (near(3.5), near(1750))


def test_every_reader_of_the_charges_gives_the_same_money(charged: Run) -> None:
    """One solve; 13600 of fuel, 20 * 649 of carbon and 500 * 3.5 of SOx."""
    result, total = charged.result, 13600 + 20 * CAP + 500 * 3.5
    derived = charged.get("derived")["generators"]
    assert sum(r["value"] for r in result["costBreakdown"]) == pytest.approx(total, abs=3 * WHOLE)
    assert sum(r["operatingCost"] for r in derived.values()) == near(total)
    assert sum(r["variableCost"] for r in result["generatorEconomics"]["generators"]) == pytest.approx(total, abs=3 * WHOLE)
    assert result["companyStatement"]["totals"]["variableCost"] * YEARS == pytest.approx(total, abs=CENT)
    assert result["companyStatement"]["totals"]["emissionsTonnes"] * YEARS == pytest.approx(CAP, abs=CENT)
    assert result["companies"]["companies"][0]["emissionsTonnes"] == pytest.approx(700 * RATE["coal"], abs=CENT)  # North: coal alone
    assert WEIGHT * sum(r["value"] for r in result["systemEmissionsSeries"]) == pytest.approx(CAP, abs=CENT)
    assert {r["name"]: r["marginal_cost"] for r in result["meritOrder"]} == pytest.approx({"coal": 27.5, "gas": 28, "oil": 62}, rel=RTOL)
    totals = charged.app.tool("base", "get_run_totals", run_name=charged.name)["items"]
    assert totals == derived


# ── support, on a day of the market ──────────────────────────────────────────

def plan(rows: dict[str, tuple[Any, str]]) -> dict[str, Rows]:
    policies = [{"policy": "plan", "instrument": k, "applies_to": "all", "value": v, "unit": unit} for k, (v, unit) in rows.items()]
    return {"RAGNAROK_SimMarket": [{"name": "price_rule", "value": "uniform"}], "RAGNAROK_SimPolicies": policies}


def day(app: App, rows: dict[str, tuple[Any, str]], by_tool: bool = False) -> dict[str, Any]:
    """The day under a policy; nothing is written to the project."""
    app.part.counts["days of the market"] += 1
    stated = {"day": TIMES[0][:10], "policy": "plan", "tables": plan(rows)}
    if by_tool:
        return app.tool("base", "try_market_day", **stated, rows=["dispatch"])
    return app.api("POST", "/api/market/dispatch", {"sessionId": "base", **stated})


def check_day(out: dict[str, Any], offered: dict[str, float]) -> None:
    mw, cost = dispatch(units(**{name: (SIZE[name], offered[name]) for name in SIZE}))
    assert {r["asset"]: r["mwh"] for r in out["assets"]} == pytest.approx({n: WEIGHT * sum(mw[n]) for n in mw}, rel=RTOL)
    assert {r["asset"]: r["offer_price"] for r in out["tables"]["dispatch"]} == pytest.approx(offered, rel=RTOL)
    assert out["costs"]["actual"]["total"] == near(cost)


TAX = {"carbon_price": (40, "currency/t")}
FREE = TAX | {"carbon_free_benchmark": (0.25, "t/MWh"), "carbon_paid_share": (0.2, "0-1"), "carbon_receiver": ("outside", "actor")}
CERTIFICATES = {"rec_price": (6, "currency/MWh"), "rec_weight": (1.5, "-"), "rec_payer": ("outside", "actor")}


@pytest.mark.parametrize("by_tool", [False, True], ids=["route", "tool"])
def test_carbon_price_of_a_policy_is_in_the_offer_once(app: App, by_tool: bool) -> None:
    out = day(app, TAX, by_tool)
    check_day(out, {"coal": 40, "gas": 36, "oil": 74})
    assert [r["value"] for r in out["tables"]["prices"]] == near_list([40, 40, 74, 40])


def test_policy_written_by_the_tool_is_read_by_the_day_until_it_is_switched_off(app: App) -> None:
    s = app.new()
    app.tool(s, "set_policy_values", policy="plan", values={"carbon_price": 40})
    market = {"RAGNAROK_SimMarket": plan({})["RAGNAROK_SimMarket"]}
    ask = {"sessionId": s, "day": TIMES[0][:10], "policy": "plan", "tables": market}
    check_day(app.api("POST", "/api/market/dispatch", ask), {"coal": 40, "gas": 36, "oil": 74})
    app.tool(s, "switch_policy_instrument", policy="plan", instrument="carbon_price", active=False)
    check_day(app.api("POST", "/api/market/dispatch", ask), COST)
    app.part.counts["days of the market"] += 2


def test_free_allowances_per_mwh_lower_the_offer_once(app: App) -> None:
    check_day(day(app, FREE), {"coal": 32, "gas": 28, "oil": 66})  # 40 * 0.25 * (1 - 0.2) = 8 per MWh less


def test_certificates_change_no_offer(app: App) -> None:
    """By their definition: a company offers lower for them only by a rule of its own."""
    check_day(day(app, CERTIFICATES), COST)
