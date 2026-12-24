"""One outage calculation, and the parts that register with it (docs/structure-map.md, section 4.4): one draw for chain and studies, each part sees only its own assets."""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.outages import (
    maintenance_schedule,
    parts,
    sampler,
    samples,
    units,
    view,
)
from backend.app.outages.outage_rates import PartialOutages
from backend.app.session import model_store
from backend.market.structure.stages.chain import adequacy_loop, settings
from backend.paths import BACKEND_DIR, PART_FOLDERS
from backend.tests import _import_graph as graph
from backend.tests import _outages_case as case
from backend.tests.market.structure.test_chain_run import store  # noqa: F401 - a fixture

client = TestClient(app)
OWN = {
    "network": {("lines", "ac"), ("links", "dc")},
    "generation": {("generators", "gas"), ("generators", "coal")},
    "renewables": {("generators", "sun")},
    "storage": {("storage_units", "battery"), ("stores", "h2"), ("links", "make"), ("links", "use")},
}


def test_every_figure_is_the_one_of_before() -> None:
    """But for ``case.CHANGED``: there the figures are those of the one sampler and of an outage rate that acts once."""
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


def test_the_same_seed_gives_the_same_draw_in_the_chain_in_pasa_and_in_a_study() -> None:
    """Rows of one and of three units, with a partial state, and a link: member k of a draw is sample k of the chain."""
    chosen = settings.to_settings(settings.clean({**case.CHAIN, "loleSeed": 5, "loleSamples": 4}))
    found = {(u.component, u.name): u for u in units.units(case.model(), chosen) if u.fails}
    chain = [samples.shares_out(list(found.values()), case.TIMES, seed=5, sample=k) for k in range(1, 5)]
    pasa = adequacy_loop.System(case.model(), case.OPTIONS, chosen)
    assert {u.count for u in found.values()} == {1, 3} and any(u.partial_rate for u in found.values()) and any(u.component == "links" for u in found.values())
    for key, unit in found.items():
        np.testing.assert_allclose(1.0 - pasa._up(unit), [one[key] for one in chain], rtol=0, atol=1e-12)
    fleet = [found["generators", "gas"], found["generators", "coal"]]
    partial = PartialOutages(*(np.array([getattr(u, k) for u in fleet]) for k in ("partial_rate", "partial_capacity", "partial_repair_hours")))
    study = sampler.sample_outage_masks([u.name for u in fleet], np.array([u.rate for u in fleet]), np.array([u.repair_hours for u in fleet]), np.ones(case.HOURS),
                                        n_members=4, seed=5, partial=partial, counts=np.array([u.count for u in fleet]))
    np.testing.assert_allclose(1.0 - study, [[one[u.component, u.name] for u in fleet] for one in chain], rtol=0, atol=1e-12)


def test_the_studies_ask_for_the_draw_of_the_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Through a run: the names, the units of a row, the clock for a snapshot weight of 3 h, and sample numbers that run on over the batches."""
    from backend.results.analysis.reliability import convergence, elcc, outage_mc
    from backend.run.engine.results import run_pypsa

    seen: list[np.ndarray] = []

    def kept(*args: Any, **more: Any) -> np.ndarray:
        seen.append(sampler.sample_outage_masks(*args, **more))
        return seen[-1]

    for study in (outage_mc, elcc, convergence):
        monkeypatch.setattr(study, "sample_outage_masks", kept)
    options = {**case.OPTIONS, "outageMcConfig": {**case.STUDY, "nMembers": 4}, "elccConfig": {**case.STUDY, "nMembers": 4, "carriers": ["gas"]},
               "convergenceConfig": {**case.STUDY, "tolerance": 1e-9, "batchSize": 2, "maxMembers": 4}}
    model = case.model()
    model["generators"] = [{k: v for k, v in g.items() if not k.startswith("maint")} for g in model["generators"]]
    model["snapshots"] = [{**r, "generators": 3.0, "objective": 3.0, "stores": 1.0} for r in model["snapshots"]]
    assert run_pypsa(model, {"discountRate": 0.0, "carbonPrice": 0.0}, options)["elcc"]
    own = {"defaultOutageRate": case.STUDY["forcedOutageRate"], "defaultRepairHours": case.STUDY["mttrHours"]}
    found = [u for u in units.units(model, settings.to_settings(settings.clean({**case.CHAIN, **own}))) if u.component == "generators" and u.fails]
    chain = [samples.shares_out(found, case.TIMES, seed=7, sample=k) for k in range(1, 5)]
    want = [[one["generators", name] for name in ("gas", "coal")] for one in chain]
    assert len(seen) == 4
    for masks in (seen[0], seen[1], np.concatenate(seen[2:])):
        np.testing.assert_allclose(1.0 - masks, want, rtol=0, atol=1e-12)


def test_another_unit_or_another_batch_changes_no_draw() -> None:
    names, rates, repair, hours = ["a", "b", "c"], np.array([0.2, 0.1, 0.3]), np.array([5.0, 9.0, 4.0]), np.ones(100)
    every = sampler.sample_outage_masks(names, rates, repair, hours, n_members=6, seed=3)
    assert np.array_equal(every[:, 1:2], sampler.sample_outage_masks(["b"], rates[1:2], repair[1:2], hours, n_members=6, seed=3))
    assert np.array_equal(every[4:], sampler.sample_outage_masks(names, rates, repair, hours, n_members=2, seed=3, first=5))


def test_a_step_is_as_long_as_the_clock_says() -> None:
    weights = np.full(3, 52.0)
    days = pd.DatetimeIndex(["2030-01-01T00", "2030-01-01T03", "2030-01-01T06"])
    assert maintenance_schedule.step_hours(days, weights).tolist() == [3.0] * 3
    assert maintenance_schedule.step_hours(pd.MultiIndex.from_product([[2030, 2040], days]), np.ones(6)).tolist() == [3.0] * 6
    assert maintenance_schedule.step_hours(pd.Index(["now", "later", "last"]), weights).tolist() == [52.0] * 3


def test_the_one_calculation_imports_no_part() -> None:
    others = tuple(f"backend.{p.replace('/', '.')}" for p in PART_FOLDERS if p not in ("app", "run"))
    found = []
    for path in sorted((BACKEND_DIR / "app" / "outages").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found += [(path.name, n) for n in graph.table_places(tree) if n.startswith(others)]
        for node in ast.walk(tree):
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
