"""The project file, the network and siting: does a value that one function hands to another arrive, and is it used once?

Every case is the one base model (:mod:`backend.tests._base_model`) plus one change on a copy of its stored session. The model is put in the server once.

==============================================  =====================================================  ============================================
writer                                          hand-over                                              reader
==============================================  =====================================================  ============================================
the setter of each function (route or tool)     ``_app_state`` and the sheets of ``project.db``        the reader of each function; the run
export (project file, workbook, zip, sheets)    the file                                               import in another session; the run
export of a PyPSA file (four kinds)             the file, PyPSA's columns only                         import; the run
each edit of a sheet, import, transform         the journal entry and its copy of the model            undo, revert
``lines.s_nom``                                 the network                                            flow, two prices, loading
seasonal rating                                 ``lines-s_max_pu``                                     flow; the N-1 constraint
N-1 settings                                    run settings of the project                            the solve (constraint), the load flow (check)
clustering and slicing                          the smaller model in the session                       the run; outages, retirement and owners
time units                                      ``RAGNAROK_TimeUnits`` and the length of a snapshot    ramp limit in the run
siting dataset -> potential -> plan             generators and ``generators-p_max_pu``                 the run; the expansion room
the plants that stand from a potential          the mark of the application in the project             a second application, also after import
==============================================  =====================================================  ============================================
"""
from __future__ import annotations

import json
import queue
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from backend.tests import _base_model as base
from backend.tests._base_model import (
    LOAD,
    PRICE,
    SIZE,
    TIMES,
    TOTAL,
    WEIGHT,
    YEARS,
    dispatch,
    units,
)
from backend.tests._function_check import Guard, Part, own

RTOL, ATOL = 1e-6, 1e-4
Rows = list[dict[str, Any]]


# ── the app in a folder of its own ───────────────────────────────────────────

class App:
    """The app with the base in it: copies, tools and solves."""

    def __init__(self, part: Part) -> None:
        self.part, self.api = part, part.api

    def new(self, source: str = "base") -> str:
        return base.copy(self.part, source, "case")

    def empty(self) -> str:
        return self.part.new_session("empty")

    def tool(self, session: str, name: str, /, **arguments: Any) -> Any:
        answer = self.part.tool_with(session, name, **arguments)
        assert not (isinstance(answer, dict) and answer.get("error")), f"{name}: {answer}"
        return answer

    def rows(self, session: str, sheet: str) -> Rows:
        return self.tool(session, "get_sheet_page", name=sheet)["rows"]

    def model(self, session: str) -> dict[str, Rows]:
        """Every sheet of the stored project."""
        meta = self.api("GET", "/api/session/meta", params={"session_id": session})
        return {s["name"]: self.api("GET", f"/api/session/sheet/{s['name']}", params={"session_id": session})["rows"] for s in meta["sheets"]}

    def solve(self, session: str) -> Run:
        """A run of the project with its own settings: the queue, the worker (in this process) and the store."""
        from backend.run.queue.worker import _solve_worker

        job = self.api("POST", "/api/queue", {"sessionId": session}, params={"staged": True})["id"]
        done: queue.Queue[Any] = queue.Queue()
        _solve_worker(str(self.part.folder / "data" / "queue" / job / "payload.json"), done)  # type: ignore[arg-type]
        self.part.counts["solves"] += 1
        said, answer = done.get()[:2]
        assert said == "ok", f"the run failed: {answer}"
        return Run(self, str(answer))


class Run:
    """A stored run, read through its routes."""

    def __init__(self, app: App, name: str) -> None:
        self.app, self.name = app, name
        self.result = app.api("GET", f"/api/runs/{name}")["result"]

    def series(self, sheet: str) -> dict[str, list[float]]:
        rows = self.app.api("GET", f"/api/runs/{self.name}/series/{sheet}")["rows"]
        return {k: [r[k] for r in rows] for k in rows[0] if k != "snapshot"}


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:
    folder = tmp_path_factory.mktemp("project-network")
    with pytest.MonkeyPatch.context() as patch:
        yield start(folder, patch)


def start(folder: Path, patch: pytest.MonkeyPatch) -> App:
    """The app with its data below ``folder``, also when another test of this process has started it before; the base is put in once."""
    from backend.app.project_settings.data_root import data_root

    before = data_root()
    for name, value in (own(folder) | {"RAGNAROK_MCP_AUTONOMY": "auto"}).items():
        patch.setenv(name, value)
    from backend.app.main import app as served
    from backend.mcp import server

    (folder / "files").mkdir(parents=True, exist_ok=True)
    patch.setattr(server, "_FILE_DIR", folder / "files")
    for module in [m for name, m in list(sys.modules.items()) if name.startswith("backend.")]:  # folders that a module worked out when it was loaded
        for name, value in list(vars(module).items()):
            if name.isupper() and isinstance(value, Path) and name != "EXAMPLES_DIR" and value.is_relative_to(before):
                patch.setattr(module, name, folder / "data" / value.relative_to(before))
    patch.setattr(Guard, "install", lambda self, folder: None)  # it changes the whole process; conftest keeps real servers away
    patch.setattr(served, "middleware_stack", None)
    patch.setattr(served, "user_middleware", list(served.user_middleware))
    made = App(Part("project-network", folder))
    base.load_once(made.part)
    return made


@pytest.fixture(autouse=True)
def _one_journal(app: App, monkeypatch: pytest.MonkeyPatch, _isolated_journal: None) -> None:
    """The journal stays beside the sessions of this file: a copy of a session takes its journal along."""
    monkeypatch.setenv("RAGNAROK_JOURNAL_DIR", str(app.part.folder / "journal"))


# ── small readers ────────────────────────────────────────────────────────────

def differences(before: Any, after: Any, at: str = "") -> list[str]:
    """Where two stored values differ. A blank cell is the same as no cell, and an empty sheet the same as no sheet (docstring of the journal)."""
    if isinstance(before, dict) and isinstance(after, dict):
        return [line for key in sorted(set(before) | set(after), key=str) for line in differences(before.get(key), after.get(key), f"{at}.{key}")]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [line for i, pair in enumerate(zip(before, after, strict=True)) for line in differences(*pair, f"{at}[{i}]")]
    blank = (None, "", [], {})
    return [] if before == after or (before in blank and after in blank) else [f"{at}: {str(before)[:120]} -> {str(after)[:120]}"]


def near(found: Any, wanted: Any) -> None:
    np.testing.assert_allclose(found, wanted, rtol=RTOL, atol=ATOL)


def cost(run: Run, label: str = "Fuel cost") -> float:
    """A line of the cost table, which the app gives in whole currency units."""
    return next(float(line["value"]) for line in run.result["costBreakdown"] if line["label"] == label)


def same_dispatch(run: Run, wanted: dict[str, list[float]]) -> None:
    found = run.series("generators-p")
    for name, mw in wanted.items():
        near(found[name], mw)


def balanced(run: Run, load: list[float]) -> None:
    """Generation is load at every snapshot, over the whole model."""
    near(np.sum(list(run.series("generators-p").values()), axis=0), load)


def setting(app: App, session: str, name: str) -> Any:
    return next(r["value"] for r in app.tool(session, "get_run_settings")["settings"] if r["setting"] == name)


def journal(app: App, session: str) -> dict[str, Any]:
    return app.api("GET", "/api/session/journal", params={"session_id": session})


def undo(app: App, session: str) -> None:
    app.tool(session, "undo_journal_entry", entry_id=journal(app, session)["entries"][0]["id"])


def contents(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    """Every table of a project file, without the two facts that belong to one saving: when, and from which session."""
    with closing(sqlite3.connect(path)) as db:
        names = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        tables = {n: sorted(db.execute(f'SELECT * FROM "{n}"').fetchall(), key=repr) for n in names}
    return {n: [r for r in rows if n != "_project" or r[0] not in ("savedAt", "sessionId")] for n, rows in tables.items()}


# ── project: every setting goes through the file ─────────────────────────────

READERS: dict[str, dict[str, Any]] = {
    "get_run_settings": {}, "get_fuel_inputs": {}, "get_outages": {"part": "generation"}, "list_expansion_room": {}, "get_capacity_limits": {},
    "get_chain_definition": {}, "describe_scenario": {"scenario_id": "high"}, "get_time_units": {}, "get_app_state": {}, "list_retirement_units": {}, "get_annual_budgets": {},
}
STATE = {"ui:check:empty": "", "ui:check:zero": "0", "ragnarok:check:json": '{"a": [1.50, null, false]}'}


def everything_set(app: App) -> str:
    """The base with one value in each function that has settings; the edges 0, blank and an explicit no among them."""
    s = app.new()
    app.tool(s, "set_run_settings", values={
        "carbonPrice": 30, "discountRate": 0.07, "loadShedding": True, "loadSheddingCost": 4000, "queuePollSeconds": 0, "currencyCode": "KRW",
        "rolling": True, "rollingWindowHours": 6, "rollingOverlapHours": 2, "reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 17},
        "retirementConfig": {"enabled": False, "units": "selected", "rules": [{"component": "generators", "column": "carrier", "values": ["oil"]}]}})
    app.tool(s, "set_run_settings", values={"rolling": False})
    app.tool(s, "set_fuel_price", carrier="gas", price=7)
    app.tool(s, "set_outages", part="generation", rows=[
        {"component": "generators", "name": "coal", "forced_outage_rate": 0.06, "mean_time_to_repair": 50}, {"component": "generators", "name": "gas", "forced_outage_rate": 0.0}])
    app.tool(s, "set_component", component="Generator", name="oil", attributes={"retirement_fixed_cost": 1234.5})
    app.tool(s, "set_capacity_limit", mw=57.5, applies_to="gas", from_year=2030)
    app.tool(s, "set_chain_settings", values={"band": 0.213})
    app.tool(s, "save_scenario", scenario_id="high", fields={"label": "High", "carbonPrice": 41.5})
    app.tool(s, "set_time_units", rows=[{"component": "generators", "name": "coal", "attribute": "ramp_limit_up", "value": 0.005, "unit": "per_minute"}])
    app.tool(s, "set_annual_budget", component="generators", name="gas", attribute="e_sum_max", annual=1_000_000)
    app.tool(s, "set_app_state", state=STATE)
    return s


def read_all(app: App, session: str) -> dict[str, Any]:
    """The answer of every reader. The controls of the screen hold two facts of the saving itself, the file name and a count, which are left out here."""
    read = {name: app.tool(session, name, **arguments) for name, arguments in READERS.items()}
    state = read["get_app_state"]["state"]
    controls = json.loads(state["ragnarok:session:controls"])
    for name in ("filename", "savedAt"):
        controls.pop(name, None)
    for rolling in (controls["rollingConfig"], controls["scenario"]["rollingConfig"]):
        rolling.setdefault("window", "hours")  # a workbook writes the default out
    read["get_app_state"] = {**read["get_app_state"], "state": {**state, "ragnarok:session:controls": controls}}
    return read


@pytest.fixture(scope="module")
def full(app: App) -> tuple[str, dict[str, Rows], dict[str, Any]]:
    """The session with everything set, its sheets, and the answer of every reader."""
    s = everything_set(app)
    return s, app.model(s), read_all(app, s)


def test_what_was_set_is_what_is_read(app: App, full: tuple[str, dict[str, Rows], dict[str, Any]]) -> None:
    s, model, _ = full
    assert {n: setting(app, s, n) for n in ("carbonPrice", "discountRate", "loadSheddingCost", "queuePollSeconds", "currencyCode", "rolling", "rollingWindowHours")} == {
        "carbonPrice": 30, "discountRate": 0.07, "loadSheddingCost": 4000, "queuePollSeconds": 0, "currencyCode": "KRW", "rolling": False, "rollingWindowHours": 6}
    coal, gas, oil = model["generators"]
    assert (coal["forced_outage_rate"], gas["forced_outage_rate"], oil["retirement_fixed_cost"]) == (0.06, 0.0, 1234.5)
    held = app.api("GET", "/api/session/app-state", params={"session_id": s})["state"]
    assert {k: held[k] for k in STATE} == STATE  # the route of the screen and the tool give the same store
    assert app.tool(s, "get_app_state")["state"] == held


@pytest.mark.parametrize("door", ["project file, tools", "project file, routes", "built from sheets", "workbook", "project zip"])
def test_every_setting_goes_through_the_door(app: App, full: tuple[str, dict[str, Rows], dict[str, Any]], door: str) -> None:
    """Writer: each function's own setter. Hand-over: the file. Reader: each function's own reader, in a new session."""
    s, model, read = full
    n = app.empty()
    if door == "project file, routes":
        data = app.api("GET", "/api/project-file", params={"session_id": s})
        app.api("POST", "/api/project-file", files={"file": ("p.db", data)}, params={"session_id": n})
    else:
        if door == "project file, tools":
            name = app.tool(s, "export_project_file", dest="full.db")["path"]
        elif door == "built from sheets":
            state = app.api("GET", "/api/session/app-state", params={"session_id": s})["state"]
            name = app.tool(s, "build_project_file", model=model, app_state=state, dest="built.db")["path"]
        elif door == "workbook":
            name = app.tool(s, "export_workbook", dest="full.xlsx")["path"]
        else:
            name = app.tool(s, "export_model", format="project", dest="full.zip")["path"]
        app.tool(n, "import_project", path=Path(name).name)
    assert differences(model, app.model(n)) == []
    assert differences(read, read_all(app, n)) == []


def test_export_import_export_is_the_same_content_and_solves_the_same(app: App, full: tuple[str, dict[str, Rows], dict[str, Any]]) -> None:
    """The run of the second generation of the file uses every price once.

    gas: 7 / 0.5 fuel + 0.4 t * 30 carbon; coal 10 + 0.75 * 30 = 32.5; oil 50 + 0.6 * 30 = 68. The run is asked for 17 MW of reserve, met by idle units.
    """
    s, _, _ = full
    first = Path(app.tool(s, "export_project_file", dest="first.db")["path"])
    n = app.empty()
    app.tool(n, "import_project", path="first.db")
    second = Path(app.tool(n, "export_project_file", dest="second.db")["path"])
    assert contents(first) == contents(second)
    run = app.solve(n)
    offers = {"coal": 10 + 0.75 * 30, "gas": 7 / 0.5 + 0.4 * 30, "oil": 50 + 0.6 * 30}  # the fuel price stands in place of the 20 of gas
    mw, _ = dispatch({name: (SIZE[name], price) for name, price in offers.items()})
    same_dispatch(run, mw)
    near(run.series("buses-marginal_price")["grid"], [32.5, 32.5, 68, 32.5])
    near([cost(run), cost(run, "Carbon cost")], [500 * 10 + 480 * 14 + 20 * 50, (500 * 0.75 + 480 * 0.4 + 20 * 0.6) * 30])
    balanced(run, list(LOAD))


def test_the_route_and_the_tool_write_the_same_setting(app: App) -> None:
    by_tool, by_route = app.new(), app.new()
    app.tool(by_tool, "set_run_settings", values={"carbonPrice": 30, "discountRate": 0.07})
    app.api("PUT", "/api/session/run-settings", {"values": {"carbonPrice": 30, "discountRate": 0.07}, "sessionId": by_route})
    first, second = (app.tool(s, "get_run_settings")["settings"] for s in (by_tool, by_route))
    assert first == second and setting(app, by_route, "discountRate") == 0.07


def test_a_file_replaces_the_settings_and_leaves_no_old_key(app: App) -> None:
    s, n = app.new(), app.new()
    app.tool(s, "set_app_state", state={"ui:check:mine": "2"})
    app.tool(s, "export_project_file", dest="mine.db")
    app.tool(n, "set_app_state", state={"ui:check:stale": "9"})
    app.tool(n, "import_project", path="mine.db")
    assert app.tool(n, "get_app_state")["state"] == {"ui:check:mine": "2"}
    undo(app, n)
    assert app.tool(n, "get_app_state")["state"] == {"ui:check:stale": "9"}  # the import is one edit: its undo brings the settings before it back


def test_rolling_without_a_length_takes_the_default_of_the_table(app: App) -> None:
    s = app.new()
    table = {r["setting"]: r["default"] for r in app.tool(s, "get_run_settings")["settings"]}
    app.tool(s, "set_run_settings", values={"rolling": True})
    assert (table["rollingWindowHours"], table["rollingOverlapHours"]) == (168, 24)
    near([setting(app, s, "rollingWindowHours"), setting(app, s, "rollingOverlapHours")], [168, 24])


def test_blank_rolling_settings_stay_blank_in_the_workbook(app: App) -> None:
    s, n = app.new(), app.empty()
    app.tool(s, "set_run_settings", values={"carbonPrice": 5})
    app.tool(s, "export_workbook", dest="blank.xlsx")
    app.tool(n, "import_project", path="blank.xlsx")
    assert setting(app, n, "carbonPrice") == 5
    assert setting(app, s, "rollingWindowHours") is None
    assert setting(app, n, "rollingWindowHours") is None


# ── project: the files of PyPSA ──────────────────────────────────────────────

NATIVE = {
    "excel": ("export_pypsa_native", {"kind": "excel"}, "import_pypsa_native", "xlsx"), "csv": ("export_pypsa_native", {"kind": "csv"}, "import_pypsa_native", "zip"),
    "netcdf": ("export_model", {"format": "netcdf"}, "import_network", "nc"), "hdf5": ("export_model", {"format": "hdf5"}, "import_network", "h5")}


@pytest.mark.parametrize("kind", NATIVE)
def test_a_pypsa_file_carries_the_model(app: App, kind: str) -> None:
    """Every column that PyPSA knows comes back. ``owner`` is Ragnarok's own and does not: seen and reported, the docs name only the run settings as left out."""
    write, arguments, read, ending = NATIVE[kind]
    n = app.empty()
    app.tool("base", write, dest=f"native.{ending}", **arguments)
    app.tool(n, read, path=f"native.{ending}")
    before, after = app.model("base"), app.model(n)
    lines = [line for line in differences(before, {name: after.get(name) for name in before}) if ": None -> " not in line]  # new columns are PyPSA's defaults
    assert [line.split(": ")[0] for line in lines] == [f".generators[{i}].owner" for i in range(3)]
    if kind == "csv":
        run = app.solve(n)
        same_dispatch(run, dispatch(units())[0])
        near([*run.series("buses-marginal_price")["grid"], cost(run)], [*PRICE, TOTAL])


# ── project: the journal ─────────────────────────────────────────────────────

EDITS: dict[str, tuple[str, dict[str, Any]]] = {
    "cells and rows": ("edit_sheet", {"name": "generators", "ops": [
        {"op": "set", "row": 0, "column": "p_nom", "value": 123.5}, {"op": "set", "row": 1, "column": "newcol", "value": 7},
        {"op": "addRow", "values": {"name": "extra", "bus": "grid"}}, {"op": "deleteRows", "rows": [2]}]}),
    "series": ("edit_sheet", {"name": "loads-p_set", "ops": [{"op": "set", "row": 2, "column": "town", "value": 13.5}]}),
    "adjust": ("adjust_values", {"adjustments": [{"sheet": "generators", "attribute": "p_nom", "action": "multiply", "amount": 130, "filters": [{"column": "carrier", "value": "gas"}]}]}),
}


def test_undo_takes_back_each_edit_and_revert_all_of_them(app: App) -> None:
    s, model = app.new(), app.model("base")
    start_version = journal(app, s)["version"]
    for name, (tool, arguments) in EDITS.items():
        app.tool(s, tool, **arguments)
        assert differences(model, app.model(s)) != [], name
        undo(app, s)
        assert differences(model, app.model(s)) == [], name
    for tool, arguments in EDITS.values():
        app.tool(s, tool, **arguments)
    for _ in range(2):  # a second revert changes nothing
        app.tool(s, "revert_session", to_version=start_version)
        assert differences(model, app.model(s)) == []


@pytest.mark.parametrize("tool, arguments", [("cluster_network", {"method": "single", "n_clusters": 1}), ("apply_seasonal_rating", {"ratings": {"wire0": {"summer": 7, "winter": 8}}})])
def test_undo_of_a_model_edit_keeps_settings_made_after_it(app: App, tool: str, arguments: dict[str, Any]) -> None:
    s = app.new()
    second_bus(app, s, load=28, limit=17)
    app.tool(s, "set_run_settings", values={"carbonPrice": 5})
    app.tool(s, tool, **arguments)
    app.tool(s, "set_run_settings", values={"carbonPrice": 30})
    undo(app, s)
    assert setting(app, s, "carbonPrice") == 30
    assert len(app.rows(s, "buses")) == 2 and not app.model(s).get("lines-s_max_pu")
    app.tool(s, "set_app_state", state={"ui:check:late": "4"})
    undo(app, s)  # the undo of the undo: the edit is back, and the settings are still those of now
    assert len(app.rows(s, "buses")) == 1 or app.model(s)["lines-s_max_pu"]
    assert setting(app, s, "carbonPrice") == 30 and app.tool(s, "get_app_state")["state"]["ui:check:late"] == "4"


# ── network ──────────────────────────────────────────────────────────────────

def second_bus(app: App, session: str, load: float, limit: float, lines: int = 1) -> None:
    """The change of the base for the network: a bus ``far`` with a village, a 45 MW diesel at 90 per MWh, and equal lines from ``grid``."""
    add = lambda kind, name, **values: app.tool(session, "add_component", component=kind, name=name, attributes=values)
    add("Bus", "far", carrier="AC", v_nom=380, x=128, y=36)
    add("Load", "village", bus="far", p_set=load)
    add("Generator", "diesel", bus="far", carrier="oil", p_nom=45.0, marginal_cost=90.0)
    for i in range(lines):
        add("Line", f"wire{i}", bus0="grid", bus1="far", s_nom=limit, x=0.2, r=0.01, carrier="AC")


def check_transfer(run: Run, flow: float, village: float, lines: int = 1) -> None:
    """``flow`` MW leave the grid at every snapshot, shared by equal lines; diesel gives the rest of the village."""
    mw, money = dispatch(units(), tuple(x + flow for x in LOAD))
    same_dispatch(run, mw | {"diesel": [village - flow] * 4})
    for i in range(lines):
        near(run.series("lines-p0")[f"wire{i}"], [flow / lines] * 4)
    near(cost(run), money + WEIGHT * 4 * (village - flow) * 90)
    balanced(run, [x + village for x in LOAD])


def test_a_line_limit_parts_the_prices(app: App) -> None:
    """The village wants 28 MW and the line gives 17: diesel sets the price behind it, the grid keeps its own (170 + 17 is still met by oil)."""
    s = app.new()
    second_bus(app, s, load=28, limit=17)
    run = app.solve(s)
    check_transfer(run, flow=17, village=28)
    prices = run.series("buses-marginal_price")
    near(prices["grid"], [20, 20, 50, 20])
    near(prices["far"], [90] * 4)
    # the other readers of the run say what the stored series say
    assert run.result["lineLoading"] == [{"label": "wire0", "value": 100.0}]  # 17 of 17 MW
    derived = app.api("GET", f"/api/runs/{run.name}/derived")
    near([u["energyMwh"] for u in derived["generators"].values()], [WEIGHT * sum(run.series("generators-p")[name]) for name in derived["generators"]])
    near(sum(u["operatingCost"] for u in derived["generators"].values()), cost(run))
    near([derived["buses"][b]["loadMwh"] for b in ("grid", "far")], [WEIGHT * sum(LOAD), WEIGHT * 4 * 28])
    near(derived["buses"]["grid"]["generationMwh"] - derived["buses"]["grid"]["loadMwh"], WEIGHT * 4 * 17)  # what leaves over the line


def test_a_line_exactly_at_the_wanted_flow(app: App) -> None:
    s = app.new()
    second_bus(app, s, load=28, limit=28)
    check_transfer(app.solve(s), flow=28, village=28)


def test_seasonal_rating_scales_the_limit_once(app: App) -> None:
    """June: 13.6 MW on a line of 17 is 0.8 of it. The same rating again: with ``compose=False`` the same; by default it multiplies, as its text says."""
    s = app.new()
    second_bus(app, s, load=28, limit=17)
    rating = {"ratings": {"wire0": {"summer": 13.6, "winter": 15.3}}}
    app.tool(s, "apply_seasonal_rating", **rating)
    app.tool(s, "apply_seasonal_rating", **rating, compose=False)
    near([r["wire0"] for r in app.rows(s, "lines-s_max_pu")], [0.8] * 4)
    check_transfer(app.solve(s), flow=13.6, village=28)
    app.tool(s, "apply_seasonal_rating", **rating)
    near([r["wire0"] for r in app.rows(s, "lines-s_max_pu")], [0.8 * 0.8] * 4)
    app.tool(s, "apply_seasonal_rating", **rating, compose=False, summer_months=[12])  # June is winter now
    near([r["wire0"] for r in app.rows(s, "lines-s_max_pu")], [15.3 / 17] * 4)


def test_n_minus_1_uses_the_seasonal_limit_and_halves_the_transfer(app: App) -> None:
    """Two lines of 20 MW at 0.8: each alone must carry the whole flow, so 16 MW go over both, not 32; the village wants 28."""
    s = app.new()
    second_bus(app, s, load=28, limit=20, lines=2)
    app.tool(s, "apply_seasonal_rating", ratings={f"wire{i}": {"summer": 16, "winter": 18} for i in range(2)})
    app.tool(s, "set_run_settings", values={"securityConstrainedConfig": {"enabled": True}})
    check_transfer(app.solve(s), flow=16, village=28, lines=2)


def test_n_minus_1_check_reads_the_line_limits(app: App) -> None:
    """14 MW go over each line of 20 (70 %); with one out the other has 28 (140 %). This run is a load flow in place of a solve, so it has no dispatch of its own."""
    s = app.new()
    second_bus(app, s, load=28, limit=20, lines=2)
    app.tool(s, "set_run_settings", values={"contingencyConfig": {"enabled": True}})
    found = app.solve(s).result["contingency"]
    near([row["worstLoadingPct"] for row in found["contingencies"]], [140, 140])
    assert (found["baseMaxLoadingPct"], found["insecureCount"]) == (70, 2)


def test_two_buses_in_one_give_the_base_again(app: App) -> None:
    """The base cut in two: 20 MW of the town and the oil unit behind a line of 9 MW. On one bus the cut is gone, so every answer is the base's.

    What the reduction hands on: loads, units, their hourly series, the settings and the time units.
    """
    s = app.new()
    second_bus(app, s, load=20, limit=9)
    app.tool(s, "remove_component", component="Generator", names=["diesel"])
    app.tool(s, "set_component", component="Generator", name="oil", attributes={"bus": "far"})
    app.tool(s, "edit_sheet", name="loads-p_set", ops=[{"op": "set", "row": i, "column": "town", "value": mw - 20} for i, mw in enumerate(LOAD)])
    app.tool(s, "set_time_units", rows=[{"component": "generators", "name": "coal", "attribute": "ramp_limit_up", "value": 0.005, "unit": "per_minute"}])
    app.tool(s, "set_app_state", state={"ui:check:kept": "3"})
    before = app.model(s)
    app.tool(s, "cluster_network", method="single", n_clusters=1)
    undo(app, s)
    assert differences(before, app.model(s)) == []
    app.tool(s, "cluster_network", method="single", n_clusters=1)
    after = app.model(s)
    assert len(after["buses"]) == 1 and not after.get("lines")
    near([g["p_nom"] for g in after["generators"]], list(SIZE.values()))
    near([r["town"] for r in after["loads-p_set"]], [mw - 20 for mw in LOAD])
    assert after["RAGNAROK_TimeUnits"] == before["RAGNAROK_TimeUnits"]
    assert app.tool(s, "get_app_state")["state"]["ui:check:kept"] == "3"
    run = app.solve(s)
    same_dispatch(run, dispatch(units())[0])
    near([*next(iter(run.series("buses-marginal_price").values())), cost(run)], [*PRICE, TOTAL])


@pytest.mark.parametrize("tool, arguments", [("cluster_network", {"method": "single", "n_clusters": 1}), ("slice_model", {"start": 0, "end": 3})])
def test_a_smaller_model_keeps_what_ragnarok_knows_of_a_unit(app: App, tool: str, arguments: dict[str, Any]) -> None:
    s = app.new()
    second_bus(app, s, load=20, limit=9)
    app.tool(s, "set_component", component="Generator", name="coal", attributes={"forced_outage_rate": 0.06, "retirement_fixed_cost": 1234.5})
    app.tool(s, "set_component", component="Carrier", name="coal", attributes={"fuel_cost_thermal": 7.5})
    app.tool(s, "edit_sheet", name="buses", ops=[{"op": "set", "row": i, "column": c, "value": v} for i in range(2) for c, v in (("zone", "west"), ("place", f"p{i}"))])
    app.tool(s, tool, **arguments)
    assert next(c for c in app.rows(s, "carriers") if c["name"] == "coal").get("fuel_cost_thermal") == 7.5
    merged = tool == "cluster_network"  # two buses in one: what both state alike stays, what differs has no single value
    assert [(b.get("zone"), b.get("place")) for b in app.rows(s, "buses")] == ([("west", None)] if merged else [("west", "p0"), ("west", "p1")])
    coal = app.rows(s, "generators")[0]
    assert (coal.get("owner"), coal.get("forced_outage_rate"), coal.get("retirement_fixed_cost")) == ("North", 0.06, 1234.5)


def test_parallel_lines_of_merged_buses_add_up(app: App) -> None:
    """Buses ``far`` and ``mid`` become one: their lines of 9 and 7 MW are one way of 16 MW, and the village of 28 takes 12 of diesel."""
    s = app.new()
    second_bus(app, s, load=28, limit=9)
    app.tool(s, "add_component", component="Bus", name="mid", attributes={"carrier": "AC", "v_nom": 380, "x": 128, "y": 36.5})
    for name, a, b, limit in (("wire1", "grid", "mid", 7), ("inner", "mid", "far", 33)):
        app.tool(s, "add_component", component="Line", name=name, attributes={"bus0": a, "bus1": b, "s_nom": limit, "x": 0.2, "r": 0.01, "carrier": "AC"})
    app.tool(s, "edit_sheet", name="buses", ops=[{"op": "set", "row": i, "column": "area", "value": v} for i, v in enumerate(("west", "east", "east"))])
    app.tool(s, "cluster_network", n_clusters=2, group_by_column="area")
    lines = app.rows(s, "lines")
    near([line["s_nom"] for line in lines], [9 + 7])
    run = app.solve(s)
    mw, money = dispatch(units(), tuple(x + 16 for x in LOAD))
    same_dispatch(run, mw | {"diesel": [12.0] * 4})
    near(np.abs(next(iter(run.series("lines-p0").values()))), [16] * 4)
    near(cost(run), money + WEIGHT * 4 * 12 * 90)


def test_ramp_per_minute_on_two_hour_snapshots(app: App) -> None:
    """0.00025 of 100 MW a minute is 3 MW in 120 minutes: coal 90, 93, 96, 99 in place of 90, 100, 100, 100.

    One MW more at the first hour lets coal have one more in every later one: 10 - (20 - 10) - (50 - 10) - (20 - 10) = -50.
    """
    s = app.new()
    app.tool(s, "set_time_units", rows=[{"component": "generators", "name": "coal", "attribute": "ramp_limit_up", "value": 0.00025, "unit": "per_minute"}])
    app.tool(s, "set_time_units", rows=[{"component": "generators", "name": "coal", "attribute": "ramp_limit_up", "value": 0.00025, "unit": "per_minute"}])
    app.tool(s, "export_project_file", dest="ramp.db")
    n = app.empty()
    app.tool(n, "import_project", path="ramp.db")
    run = app.solve(n)  # said twice and carried by the file: still converted once
    same_dispatch(run, {"coal": [90, 93, 96, 99], "gas": [0, 37, 60, 11], "oil": [0, 0, 14, 0]})
    near(cost(run), WEIGHT * (378 * 10 + 108 * 20 + 14 * 50))
    near(run.series("buses-marginal_price")["grid"], [-50, 20, 50, 20])


# ── siting ───────────────────────────────────────────────────────────────────

SHARE = (0.2, 0.4, 0.6, 0.5)  # availability at the four snapshots
SITES = [{"name": "hill", "lat": 37.1, "lon": 127.1, "technology": "solar", "capacity_mw": 33}]


def table(times: Any = TIMES, values: Any = SHARE) -> str:
    return "timestamp,hill\n" + "".join(f"{t},{v}\n" for t, v in zip(times, values, strict=True))


def potential(app: App, session: str, way: str, size: float = 25, mw: float | None = 70, series: str = "") -> str:
    """Dataset, choice of the site and the plan, up to the step before the model is changed."""
    series = series or table()
    assert app.tool(session, "validate_siting_dataset", series_csv=series, sites=SITES)["ok"]
    data = app.tool(session, "upload_siting_dataset", series_csv=series, sites=SITES, name="sun")["id"]
    made = app.tool(session, "promote_siting_sites", dataset_id=data, sites=["hill"], **({"mw": {"hill": mw}} if mw else {}))["id"]
    app.tool(session, "set_siting_plan", potential_id=made, changes={
        "sharing": {"method": "nearest"}, "standing": {"mode": "none"}, "cut": {"sizeMw": {"solar": size}},
        "entry": {"way": way, "discountRate": 0.07, "terms": {"solar": {"overnightCost": 8000, "lifetime": 20, "fixedCost": 300, "marginalCost": 3}}}})
    return str(made)


def plants(app: App, session: str) -> Rows:
    return [g for g in app.rows(session, "generators") if g["carrier"] == "solar"]


def check_solar(run: Run) -> None:
    """70 MW at 3 per MWh go first; the units of the base serve what is left."""
    sun = [70 * a for a in SHARE]
    mw, money = dispatch(units(), tuple(x - y for x, y in zip(LOAD, sun, strict=True)))
    same_dispatch(run, mw)
    series = run.series("generators-p")
    near(np.sum([v for k, v in series.items() if k not in SIZE], axis=0), sun)
    near(cost(run), money + WEIGHT * sum(sun) * 3)


def test_promoted_site_becomes_plants_of_the_chosen_size_to_be_built(app: App) -> None:
    """70 MW in plants of 25: 25, 25, 20, each from 0 to its size, with the room shown under renewables. Every MW saves more than it costs, so all is built."""
    s = app.new()
    made = potential(app, s, "expansion")
    app.tool(s, "apply_siting_potential", potential_id=made)
    new = plants(app, s)
    assert {g["bus"] for g in new} == {"grid"} and all(g["p_nom_extendable"] for g in new)
    near([[g["p_nom"], g["p_nom_max"]] for g in new], [[0, 25], [0, 25], [0, 20]])
    room = app.tool(s, "list_expansion_room")["candidates"]
    assert [(c["part"], c["name"], c["room"]) for c in room] == [("renewables", g["name"], g["p_nom_max"]) for g in new]
    run = app.solve(s)
    near(sum(r["p_nom_opt_mw"] for r in run.result["expansionResults"]), 70)
    check_solar(run)
    yearly = 8000 * 0.07 / (1 - 1.07**-20)
    np.testing.assert_allclose(cost(run, "Capital cost (periodised, modelled horizon)"), 70 * yearly * YEARS, atol=0.5)  # shown in whole units
    np.testing.assert_allclose(cost(run, "Fixed O&M (fom_cost)"), 70 * 300 * YEARS, atol=0.5)


def test_the_same_site_twice_is_not_twice_the_plants(app: App) -> None:
    """The same potential again, the same dataset promoted again and, after the project file, uploaded again: refused each time. ``replace`` keeps 70 MW."""
    s = app.new()
    made = potential(app, s, "existing")
    app.tool(s, "apply_siting_potential", potential_id=made)
    near([g["p_nom"] for g in plants(app, s)], [25, 25, 20])
    app.tool(s, "export_project_file", dest="sited.db")
    n = app.empty()
    app.tool(n, "import_project", path="sited.db")
    for session, again in ((s, made), (s, potential(app, s, "existing")), (n, potential(app, n, "existing"))):
        with pytest.raises(Exception, match="in the model already"):
            app.tool(session, "apply_siting_potential", potential_id=again)
        near(sum(g["p_nom"] for g in plants(app, session)), 70)
    app.tool(n, "apply_siting_potential", potential_id=again, if_applied="replace")
    near([g["p_nom"] for g in plants(app, n)], [25, 25, 20])
    check_solar(app.solve(n))
    undo(app, n)
    undo(app, s)
    assert plants(app, s) == []
    assert differences(app.model("base"), {k: v for k, v in app.model(s).items() if k in app.model("base")}) == []


@pytest.mark.parametrize("size, wanted", [(25, [25, 8]), (33, [33]), (70, [33])])
def test_the_size_of_a_plant_at_its_edges(app: App, size: float, wanted: list[float]) -> None:
    """No MW is said, so the 33 of the site table count: above, at and below the size of one plant."""
    s = app.new()
    app.tool(s, "apply_siting_potential", potential_id=potential(app, s, "existing", size=size, mw=None))
    near([g["p_nom"] for g in plants(app, s)], wanted)


def test_plants_that_stand_are_taken_off_the_potential(app: App) -> None:
    """33 MW stand at the bus from an earlier potential; of 70 MW, 37 are left when the user takes off what the model has, and 70 when not."""
    s = app.new()
    app.tool(s, "apply_siting_potential", potential_id=potential(app, s, "existing", size=70, mw=33))
    made = potential(app, s, "existing", size=100, mw=70)
    for standing, left in (({"mode": "none"}, 70), ({"mode": "model", "take": "share"}, 70 - 33), ({"mode": "model", "take": "best"}, 70 - 33)):
        near(app.tool(s, "set_siting_plan", potential_id=made, changes={"standing": standing})["totals"]["attachedMw"], left)
    app.tool(s, "apply_siting_potential", potential_id=made)
    near(sum(g["p_nom"] for g in plants(app, s)), 33 + 37)


def test_hourly_availability_on_two_hour_snapshots(app: App) -> None:
    """A snapshot takes the value of its own time (``backend/renewables/siting/availability.py``, module text), not the mean of the hours it stands for."""
    s = app.new()
    hours = [f"2030-06-01 {h:02d}:00" for h in range(8)]
    series = table(hours, (0.1, 0.3, 0.35, 0.45, 0.7, 0.5, 0.4, 0.6))
    app.tool(s, "apply_siting_potential", potential_id=potential(app, s, "existing", size=70, series=series))
    name = plants(app, s)[0]["name"]
    near([r[name] for r in app.rows(s, "generators-p_max_pu")], [0.1, 0.35, 0.7, 0.4])
