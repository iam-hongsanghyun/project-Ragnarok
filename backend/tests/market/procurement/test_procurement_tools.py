"""Procurement through the tools of an agent, and the app without its folder."""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from backend.market.procurement import figures
from backend.paths import REPO_ROOT
from backend.results.results.history import run_store
from backend.tests.market.procurement.test_procurement_programs import everything
from backend.tests.market.procurement.test_procurement_run import H, a_day, close, one_hour, site_of, solve
from backend.tests.market.procurement.test_procurement_tariff import combined
from backend.tests.market.procurement.test_procurement_years import RATE, check_combined, over_years
from backend.tests.market.procurement.test_procurement_years import combined as of_two_years
from backend.tests.mcp.test_mcp_results_function_checks import Agent

ON = {"procurementConfig": {"enabled": True}, "enableLoadShedding": False}


@pytest.fixture()
def agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    return Agent(tmp_path, monkeypatch)


def rows(agent: Agent, table: str, *changes: dict[str, Any], **how: Any) -> dict[str, Any]:
    return agent.call("set_procurement_rows", table=table, rows=list(changes), confirm=True, **how)


def test_an_agent_makes_a_site_and_reads_its_plan(agent: Agent) -> None:
    """A site of its own bus beside the model: 8 MW, an index offer of 20 + 3 up to 5 MW, a tariff of 50."""
    agent.open({k: v for k, v in one_hour().items() if not k.startswith("RAGNAROK_Buy")})
    assert agent.call("get_procurement")["sites"] == []
    made = agent.call("make_procurement_site", site="Plant", load_mw=8, market_price="spot", confirm=True)
    assert made["written"]["buses"] == 2 and any("spot" in p for p in agent.call("get_procurement", check=True)["check"]["problems"])
    agent.call("set_procurement_series", name="spot", values=[20], confirm=True)
    assert "max_mw is missing" in " ".join(rows(agent, "offers", {"offer": "A", "kind": "delivered", "structure": "index", "margin": 3})["problems"])
    assert "max_mw is missing" in agent.refuses(**ON)
    rows(agent, "offers", {"offer": "A", "max_mw": 5})
    rows(agent, "tariffs", {"tariff": "T", "part": "energy", "price": 50}, {"tariff": "T", "part": "fixed", "price": 100})
    read = agent.call("get_procurement", check=True)
    assert read["problems"] == [] and read["check"]["ready"] and read["offers"] == [{"offer": "A", "kind": "delivered", "structure": "index", "margin": 3, "max_mw": 5}]
    assert read["tariffByHour"]["T"][0]["hours"] == [50] * 24 and [r["line"] for r in read["tariffs"]] == ["energy 1", "fixed 1"]
    found = agent.result("procurement", **ON)
    close(found["result"]["procurement"]["total"], (5 * 23 + 3 * 50) * H + 1200)


def test_what_a_tool_refuses_writes_nothing(agent: Agent) -> None:
    agent.open(a_day())
    before = agent.call("get_procurement")
    for table, row, said in (
        ("offers", {"offer": "dear", "structure": "dutch"}, "dutch"), ("offers", {"offer": "dear", "term_years": -5}, "term_years"), ("offers", {"offer": "dear", "prise": 1}, "prise"),
        ("tariffs", {"tariff": "T", "line": "day", "hours": "25"}, "hours"), ("sites", {"buses": "b"}, "needs a name"),
    ):
        assert said in agent.fails("set_procurement_rows", table=table, rows=[row], confirm=True)
    assert "24" not in agent.fails("set_procurement_series", name="spot", values=[1], confirm=True) and agent.call("get_procurement") == before
    left = rows(agent, "offers", {"offer": "dear", "remove": True})["rows"]
    assert [r["offer"] for r in left] == ["base"] and rows(agent, "offers", replace=True)["rows"] == []


def test_the_same_day_through_the_tools(agent: Agent) -> None:
    """The case of test_solar_battery_two_offers_and_a_tariff from a stored project: the same plan."""
    agent.open(a_day())
    site = agent.result("procurement", **ON)["result"]["procurement"]["sites"][0]
    close([x["mw"] for x in site["offers"]], [3, 0])
    w = H / 4
    close(site["total"], (3 * 45 * 4 + 9 * 30 + 14 * 70 + 50) * w + 6000)


def test_tariffs_to_choose_from_through_the_tools(agent: Agent) -> None:
    """The case of test_all_of_it, its tariffs and offers entered by an agent: the check names what is missing, and the plan is the same."""
    want, whole = site_of(solve(combined())), combined()
    agent.open({k: v for k, v in whole.items() if k not in ("RAGNAROK_BuyOffers", "RAGNAROK_BuyTariffs")})
    first = [{k: v for k, v in r.items() if k != "choose_one"} for r in whole["RAGNAROK_BuyTariffs"]]
    assert "Enter the same choose_one" in " ".join(rows(agent, "tariffs", *first)["problems"])
    rows(agent, "tariffs", {"tariff": "Steps", "line": "low", "choose_one": "supply"}, {"tariff": "Hours", "line": "day", "choose_one": "supply"})
    rows(agent, "offers", *whole["RAGNAROK_BuyOffers"])
    read = agent.call("get_procurement", check=True)
    assert read["check"]["ready"] and read["tariffByHour"]["Steps"][0]["hours"][0] == 60
    site = agent.result("procurement", **ON)["result"]["procurement"]["sites"][0]
    close([site["total"], *(t["total"] for t in site["tariffs"])], [want["total"], *(t["total"] for t in want["tariffs"])])
    assert [x["mw"] for x in site["offers"]] == pytest.approx([4, 0]) and site["demand"][0]["month"] == "2030-01"


def test_heat_targets_and_programs_through_the_tools(agent: Agent) -> None:
    """The case of test_everything_at_once: the heat, the gas tariff, the offers, the targets and the program entered by an agent. The plan is the same."""
    want, whole = site_of(solve(everything())), everything()
    heat = ("Plant heat", "Plant gas", "Plant boiler", "Plant heat load", "pump", "tank", "gas", "heat", "gas boiler")
    start = {k: ([r for r in v if r.get("name") not in heat] if k in ("buses", "links", "loads", "carriers", "stores") else v) for k, v in whole.items() if k not in ("RAGNAROK_BuyOffers", "RAGNAROK_BuyTargets", "RAGNAROK_BuyPrograms")}
    start["RAGNAROK_BuySites"] = [{k: v for k, v in r.items() if k != "gas_bus"} for r in start["RAGNAROK_BuySites"]]
    agent.open(start)
    assert "gas_bus is missing" in " ".join(agent.call("get_procurement")["problems"])
    assert "boiler_efficiency is missing" in agent.fails("add_procurement_heat", site="Plant", use="gas", mw=10, confirm=True)
    assert agent.call("add_procurement_heat", site="Plant", use="gas", mw=10, boiler_efficiency=0.9, confirm=True)["problems"] == []
    agent.call("add_component", component="links", name="pump", attributes=next(r for r in whole["links"] if r["name"] == "pump"), confirm=True)
    agent.call("add_component", component="stores", name="tank", attributes=whole["stores"][0], confirm=True)
    assert "max_mw" in agent.fails("set_procurement_rows", table="offers", rows=[{"offer": "paper", "kind": "certificate", "price": 4, "max_mw": 1}], confirm=True)
    for table, sheet in (("offers", "RAGNAROK_BuyOffers"), ("targets", "RAGNAROK_BuyTargets"), ("programs", "RAGNAROK_BuyPrograms")):
        assert rows(agent, table, *whole[sheet])["problems"] == []
    assert agent.call("get_procurement", check=True)["check"] == {"ready": True, "problems": [], "notes": []}
    site = agent.result("procurement", **ON)["result"]["procurement"]["sites"][0]
    close([site["total"], site["bills"]["gas"], site["targets"][0]["reached"], site["programs"][0]["income"]], [want["total"], want["bills"]["gas"], 0.3, want["programs"][0]["income"]])


def test_several_years_through_the_tools(agent: Agent) -> None:
    """The case of test_contract_tariff_battery_target_and_program_over_two_periods, its tables entered by an agent. A year without a tariff line is named by the check, the run and the dry run."""
    whole, costs = of_two_years()
    years = over_years(2030, 2035, stands=5, rate=RATE)
    tables = {"offers": "RAGNAROK_BuyOffers", "tariffs": "RAGNAROK_BuyTariffs", "targets": "RAGNAROK_BuyTargets", "programs": "RAGNAROK_BuyPrograms"}
    agent.open({k: v for k, v in whole.items() if k not in tables.values()})
    agent.call("set_run_settings", values=years, confirm=True)
    for table, sheet in tables.items():
        assert rows(agent, table, *whole[sheet])["problems"] == []
    lines = [{"tariff": "T", "line": r["line"]} for r in agent.call("get_procurement")["tariffs"]]
    rows(agent, "tariffs", *({**x, "to_year": 2034} for x in lines))
    said = "no energy line holds in 2035, and the run models 2030, 2035"
    assert said in agent.call("get_procurement", check=True)["check"]["problems"][0] and said in agent.refuses(**ON, **years)
    rows(agent, "tariffs", *({**x, "to_year": None} for x in lines))
    assert agent.call("get_procurement", check=True)["check"]["ready"]
    found = agent.result("procurement", **ON, **years)["result"]["procurement"]
    check_combined(found["sites"][0], found["total"], costs)
    assert [p["weight"] for p in found["periods"]] != [5, 5] and found["sites"][0]["offers"][0]["countedTo"] == 2034


def test_cases_side_by_side_their_report_and_the_risk_through_the_tools(agent: Agent) -> None:
    """The day of test_the_same_day_through_the_tools as it is, without the contract (3 MW of 30, 70, 70, 70 instead of 45) and without the battery (2 MW from night to day)."""
    agent.open(a_day())
    assert "cvar_level is missing" in " ".join(rows(agent, "scenarios", {"scenario": "dear", "price_factor": 2})["problems"])
    rows(agent, "risk", {"risk": "R", "cvar_level": 0.5})
    without_contract = [{"sheet": "RAGNAROK_BuyOffers", "name": "offer=base", "column": "active", "value": "no"}]
    without_battery = [{"sheet": s, "name": n, "column": "active", "value": False} for s, n in (("links", "charge"), ("links", "discharge"), ("stores", "cells"))]
    names = []
    for label, changes in (("as offered", []), ("no contract", without_contract), ("no battery", without_battery)):
        job = agent.call("submit_solve", scenario={"label": label}, options={**ON, "modelOverrides": changes}, wait=False, confirm=True)
        names.append(agent.found[job["jobId"]].run_name)
    found = agent.call("compare_procurement_cases", run_names=names)
    by = {(r["part"], r["item"]): r for r in found["rows"]}
    w = H / 4
    close(by["total", "Total cost"]["change"], [0, 180 * w, 80 * w])
    close(by["signed", "base"]["values"], [3, 0, 3])
    assert by["equipment", "cells"]["values"] == [12, 12, 0] and by["energy", "Power used"]["change"] == [0, 0, 0]
    close(by["peak", "Highest power through the meter"]["values"], [12, 12, 10])
    close(by["risk", "Plan: CVaR at 0.5"]["change"], [0, 180 * w, 80 * w])
    assert [c["label"] for c in found["cases"]] == ["as offered", "no contract", "no battery"]
    report = agent.call("get_report", run_name=names[0], perspective="procurement", compare=names[1:])
    parts = {s["id"]: s["blocks"] for s in report["sections"]}
    assert {"purchase-plan", "purchase-bill", "purchase-cases", "purchase-risk", "purchase-inputs", "purchase-limits"} <= set(parts)
    total = next(r for r in parts["purchase-cases"][0]["rows"] if r["item"] == "Total cost")
    assert total["d1"] == f"{180 * w:,.0f}" and [c["label"] for c in parts["purchase-cases"][0]["columns"]][2:5] == ["as offered", "no contract", "no battery"]
    assert "There is no stored run 'x'" in agent.fails("compare_procurement_cases", run_names=[names[0], "x"])
    book = pd.read_excel(io.BytesIO(run_store.run_to_xlsx(names[0]) or b""), sheet_name="RAGNAROK_ResultProcurement")
    close(book.loc[book["item"] == "Total cost", "value"], [found["rows"][0]["values"][0]])


def test_the_app_runs_without_the_folder(tmp_path: Path) -> None:
    shutil.copytree(REPO_ROOT / "backend", tmp_path / "backend", ignore=lambda at, names: [
        n for n in names if n in ("tests", "__pycache__") or (Path(at).name == "data" and Path(at).parent.name == "backend" and n not in ("config", "__init__.py"))])
    shutil.rmtree(tmp_path / "backend/market/procurement")
    code = (
        "from backend.app.main import app\nfrom backend.run.engine.results import run_pypsa\n"
        "assert not [r for r in app.openapi()['paths'] if r.startswith(('/api/procurement/tables', '/api/procurement/loop'))]\n"
        "from backend.run.flow import engine, schema\nassert engine.plan_flow(schema.normalize_flow(schema.default_flow()))['totalSteps']==3\n"
        "m={'snapshots':[{'snapshot':'2030-01-01T00:00:00','objective':1,'generators':1,'stores':1}],'buses':[{'name':'b'}],'loads':[{'name':'L','bus':'b','p_set':10}],"
        "'generators':[{'name':'g','bus':'b','p_nom':20,'marginal_cost':7}],'RAGNAROK_Schema':[{'ragnarok_schema_version':4}]}\n"
        "r=run_pypsa(m,{},{'enableLoadShedding':False})\nassert abs(r['runMeta']['totalCost']-70)<1e-6 and 'procurement' not in r\nprint('runs')\n"
    )
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=tmp_path, env={**os.environ, "RAGNAROK_DATA_DIR": str(tmp_path / "data"), "PYTHONPATH": str(tmp_path)},
                          capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    assert "runs" in done.stdout, done.stderr[-2000:]


def test_runs_with_one_label_are_told_apart_and_solver_rounding_is_no_change():
    def case(run: str, bought: float) -> dict:
        return {"run": run, "label": "Base case", "currency": "USD", "procurement": {"sites": [{"site": "Plant"}], "hours": 4.0, "table": [{"part": "energy", "site": "Plant", "year": None, "item": "Power bought", "unit": "MWh", "value": bought}]}}

    found = figures.compare([case("a", 40.0), case("b", 40.0 + 1.2e-9), case("c", 41.0)])
    assert [c["label"] for c in found["cases"]] == ["Base case (a)", "Base case (b)", "Base case (c)"]
    assert found["rows"][0]["change"] == [0.0, 0.0, 1.0]
