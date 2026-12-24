"""One outage calculation, and the parts that register with it (docs/structure-map.md, section 4.4): no figure moved, each part sees only its own assets."""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.outages import parts, sampler, samples, units, view
from backend.app.session import model_store
from backend.paths import BACKEND_DIR, PART_FOLDERS
from backend.structure.stages.chain import settings
from backend.tests import _outages_case as case
from backend.tests.structure.test_chain_run import store  # noqa: F401 - a fixture

client = TestClient(app)
OWN = {
    "network": {("lines", "ac"), ("links", "dc")},
    "generation": {("generators", "gas"), ("generators", "coal")},
    "renewables": {("generators", "sun")},
    "storage": {("storage_units", "battery"), ("stores", "h2"), ("links", "make"), ("links", "use")},
}


def test_every_figure_is_the_one_of_before() -> None:
    before = json.loads((BACKEND_DIR / "tests" / "fixtures" / "outages_baseline.json").read_text(encoding="utf-8"))
    now = case.figures()
    assert now.keys() == before.keys()
    for name in before:
        assert now[name] == before[name], name


def test_each_part_has_only_its_own_assets() -> None:
    model = case.model()
    assert {p.key: set(parts.members(model, p.key)) for p in parts.registered()} == OWN


def test_an_electrolyser_and_load_shedding_have_no_part_and_a_fuel_link_is_generation() -> None:
    model = case.model()
    model["buses"] += [{"name": "h2 use", "carrier": "H2"}, {"name": "fuel", "carrier": "gas"}]
    model["loads"] += [{"name": "H", "bus": "h2 use", "p_set": 1.0}]
    model["generators"] += [{"name": "shed", "bus": "b1", "carrier": "LoadShedding", "p_nom": 1.0}, {"name": "supply", "bus": "fuel", "carrier": "gas", "p_nom": 1.0}]
    model["links"] += [
        {"name": "electrolyser", "bus0": "b1", "bus1": "h2 use", "carrier": "H2", "p_nom": 1.0},
        {"name": "ccgt", "bus0": "fuel", "bus1": "b1", "carrier": "gas", "p_nom": 1.0},
    ]
    assert ("links", "ccgt") in parts.members(model, "generation")
    seen = view.seen(model, [])
    assert [(a["component"], a["name"]) for a in seen["withoutPart"]] == [("links", "electrolyser")]
    listed = [(a["component"], a["name"]) for p in seen["parts"] for a in p["assets"]]
    assert len(listed) == len(set(listed))
    assert ("generators", "shed") not in listed


def test_the_chain_and_the_studies_walk_through_the_same_function(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.analysis.reliability import convergence, elcc, outage_mc

    calls: list[tuple[int, ...]] = []
    walk = sampler.walk

    def counted(numbers: Any, *args: Any) -> Any:
        calls.append(np.shape(numbers))
        return walk(numbers, *args)

    monkeypatch.setattr(sampler, "walk", counted)
    monkeypatch.setattr(samples, "walk", counted)
    found = units.units(case.model(), settings.to_settings(settings.clean(case.CHAIN)))
    samples.draw(found, case.TIMES, seed=1, sample=1)
    chain = len(calls)
    assert chain
    for study in (outage_mc, elcc, convergence):
        assert study.sample_outage_masks is sampler.sample_outage_masks
    outage_mc.sample_outage_masks(np.array([0.1]), np.array([5.0]), np.ones(4), n_members=2, seed=1)
    assert len(calls) == chain + 1


def test_the_one_calculation_imports_no_part() -> None:
    others = tuple(f"backend.{p}" for p in PART_FOLDERS if p not in ("app", "run"))
    found = []
    for path in sorted((BACKEND_DIR / "app" / "outages").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            found += [(path.name, n) for n in names if n.startswith(others)]
    assert found == []


@pytest.fixture
def session(store: Path) -> None:  # noqa: F811
    model_store.save_model("default", case.model(), filename="case.xlsx", scenario_name="")


@pytest.fixture
def tools(session: None, monkeypatch: pytest.MonkeyPatch) -> Any:
    from backend.mcp import server
    from backend.mcp.tools.app import outages

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            res = client.get(path, params=params)
            assert res.status_code == 200, res.text
            return res.json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    monkeypatch.setattr(server, "_client", Direct())
    return outages


def _saved(sheet: str) -> dict[str, dict[str, Any]]:
    return {str(r["name"]): r for r in model_store.load_full_model("default")[sheet]}


def test_a_part_is_read_and_set_through_mcp(tools: Any) -> None:
    every = asyncio.run(tools.get_outages())
    assert {p["part"]: {(a["component"], a["name"]) for a in p["assets"]} for p in every["parts"]} == OWN
    (network,) = asyncio.run(tools.get_outages("network"))["parts"]
    assert {a["name"]: bool(a["columns"]) for a in network["assets"]} == {"ac": False, "dc": True}
    (wind,) = asyncio.run(tools.get_outages("renewables"))["parts"]
    assert wind["assets"][0]["fails"] == "never" and "forced_outage_rate" not in wind["assets"][0]["columns"]

    row = {"component": "generators", "name": "coal", "forced_outage_rate": "0.2", "maintenance_events": None}
    asyncio.run(tools.set_outages("generation", [row]))  # a preview, or written at once: the setting of the server says
    asyncio.run(tools.set_outages("generation", [row], confirm=True))
    coal = _saved("generators")["coal"]
    assert coal["forced_outage_rate"] == 0.2 and coal["outage_unit_mw"] == 100.0 and not coal.get("maintenance_events")
    assert _saved("generators")["gas"]["forced_outage_rate"] == 0.1


@pytest.mark.parametrize(("part", "row", "words"), [
    ("network", {"component": "generators", "name": "gas", "forced_outage_rate": 0.1}, "not an asset of network"),
    ("network", {"component": "lines", "name": "ac", "forced_outage_rate": 0.1}, "no outages and no maintenance"),
    ("renewables", {"component": "generators", "name": "sun", "forced_outage_rate": 0.1}, "cannot be set here"),
    ("generation", {"component": "generators", "name": "gas", "forced_outage_rate": 1.5}, "gas"),
    ("generation", {"component": "generators", "name": "gas", "maintenance_pu": 2}, "share from 0 to 1"),
    ("generation", {"component": "generators", "name": "gas", "maintenance_source": "x"}, "one of"),
    ("roads", {"component": "generators", "name": "gas"}, "no part 'roads'"),
])
def test_what_cannot_be_set_changes_nothing(session: None, part: str, row: dict[str, Any], words: str) -> None:
    before = _saved("generators"), _saved("lines")
    res = client.post("/api/outages", json={"sessionId": "default", "part": part, "rows": [row]})
    assert res.status_code == 400 and words in res.json()["detail"], res.text
    assert (_saved("generators"), _saved("lines")) == before


def test_the_dates_of_one_part_leave_the_others(tools: Any) -> None:
    def row(component: str, name: str) -> dict[str, Any]:
        return {"component": component, "name": name, "start": "2030-01-02", "end": "2030-01-03"}

    asyncio.run(tools.set_maintenance_schedule([row("generators", "gas"), row("links", "dc")], confirm=True))  # the call of before: the whole sheet
    asyncio.run(tools.set_maintenance_schedule([row("generators", "sun")], confirm=True, part="renewables"))
    asyncio.run(tools.set_maintenance_schedule([], confirm=True, part="network"))
    names = [r["name"] for r in client.get("/api/chain/maintenance").json()["schedule"]]
    assert sorted(names) == ["gas", "sun"]
    plan = asyncio.run(tools.get_maintenance_plan(part="generation"))
    assert {u["name"] for u in plan["units"]} == {"gas", "coal"} and {r["name"] for r in plan["schedule"]} == {"gas"} and plan["applied"] is False
    whole = asyncio.run(tools.get_maintenance_plan())
    assert plan["peakAfter"] == whole["peakAfter"]  # placed with every unit, whatever is shown
    wrong = client.post("/api/chain/maintenance", json={"sessionId": "default", "part": "network", "schedule": [row("generators", "gas")]})
    assert wrong.status_code == 400 and "not an asset of network" in wrong.json()["detail"]
    for path, body in (("/api/chain/maintenance", {"rules": []}), ("/api/chain/maintenance/place", {})):  # these are about all units together
        assert client.post(path, json={"sessionId": "default", "part": "network", **body}).status_code == 400


def test_the_partial_outages_of_one_part_leave_the_others(tools: Any) -> None:
    third = {"partial_outage_rate": 0.1, "partial_outage_capacity_pu": 0.5, "partial_outage_repair_hours": None}
    asyncio.run(tools.set_partial_outages([{"component": "links", "name": "dc", **third}], confirm=True, part="network"))
    assert [r["name"] for r in asyncio.run(tools.get_partial_outages())["rows"]] == ["gas", "dc"]
    assert [r["name"] for r in asyncio.run(tools.get_partial_outages("network"))["rows"]] == ["dc"]
    asyncio.run(tools.set_partial_outages([], confirm=True, part="generation"))
    assert [r["name"] for r in asyncio.run(tools.get_partial_outages())["rows"]] == ["dc"]


def test_a_part_shows_the_settings_that_act_on_it_with_their_values(session: None) -> None:
    seen = {p["part"]: {s["key"]: s["value"] for s in p["settings"]} for p in client.get("/api/outages").json()["parts"]}
    table = {s["key"]: s["value"] for s in settings.table({})}
    for part in parts.registered():
        assert seen[part.key] == {k: table[k] for k in part.settings}
    assert "defaultOutageRate" in seen["generation"] and "defaultOutageRate" not in seen["renewables"]
