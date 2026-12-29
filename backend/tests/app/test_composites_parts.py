"""One composite builder; generation, storage and demand register their types with it (docs/structure-map.md, section 4.1)."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.composites import catalog, types
from backend.app.composites.results import PlantResultsError, plant_results
from backend.app.session import session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.app import composites as tools
from backend.paths import BACKEND_DIR, REPO_ROOT
from backend.tests import _composites_case as case
from backend.tests._plants_fixtures import build, stated

BEFORE = json.loads((BACKEND_DIR / "tests" / "fixtures" / case.BASELINE).read_text(encoding="utf-8"))
PARTS = {
    "generation": ["generator", "ccgt", "ocgt", "cofiring_simple", "cofiring_network", "hydro_cascade"],
    "storage": ["bess", "pumped_hydro"],
    "demand": ["p2x"],
}
SID = "parts-t"


@pytest.fixture()
def client(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    return TestClient(main.app)


def _close(got: Any, want: Any, at: str = "") -> None:
    """The same tree: numbers to 1e-6 of their size (a solver's last digits), everything else exactly."""
    if isinstance(want, dict):
        assert got.keys() == want.keys(), at
        for k in want:
            _close(got[k], want[k], f"{at}.{k}")
    elif isinstance(want, list):
        assert len(got) == len(want), at
        for i, (g, w) in enumerate(zip(got, want)):
            _close(g, w, f"{at}[{i}]")
    elif isinstance(want, float) and not isinstance(got, bool):
        assert got == pytest.approx(want, rel=1e-6, abs=1e-6), at
    else:
        assert got == want, at


def _component_rows(answer: dict[str, Any]) -> dict[str, Any]:
    """``{action: {sheet: rows}}`` of the PyPSA components an answer writes. The registry and the instance sheet hold the inputs, which are stated now and were filled in before."""
    out: dict[str, Any] = {}
    for action, body in answer.items():
        fragment = body.get("fragment") or (body.get("change") or {}).get("fragment") or {}
        out[action] = {sheet: rows for sheet, rows in (fragment.get("sheets") or {}).items() if sheet not in ("RAGNAROK_PLANTS", "RAGNAROK_Composites", "RAGNAROK_P2X", "RAGNAROK_CompositeTemplates")}
    return out


def test_the_types_fill_in_no_number(client: TestClient) -> None:
    got = client.get("/api/build/plant/types").json()
    assert {t["id"] for t in got["types"]} == {t["id"] for t in BEFORE["types"]} | {"pumped_hydro"}
    for t in got["types"]:
        numbers = {f["key"]: f["default"] for f in t["fields"] if f["kind"] == "number" and f["default"] is not None}
        assert numbers == {} and not {"technology", "verified"} & set(t), t["id"]
    assert got["turbines"] == ["ccgt", "ocgt"] and got["parts"] == list(PARTS)


@pytest.mark.parametrize("part", PARTS)
def test_a_part_lists_only_its_types(client: TestClient, part: str) -> None:
    assert [t["id"] for t in client.get("/api/build/plant/types", params={"part": part}).json()["types"]] == PARTS[part]


@pytest.mark.parametrize("name", case.CASES)
def test_a_plant_through_its_part_gives_the_sheets_of_before(client: TestClient, name: str) -> None:
    got = case.sheets(client, name, part=case.CASES[name][0])
    _close(_component_rows(got), _component_rows(BEFORE["sheets"][name]))


@pytest.mark.parametrize("name", case.CASES)
def test_results_by_plant_are_those_of_before(client: TestClient, name: str) -> None:
    part = case.CASES[name][0]
    before = json.loads(json.dumps(BEFORE["results"][name]))
    for plant in before["plants"]:
        (plant.get("cofiring") or {}).get("derate", {}).pop("basis", None)  # a label of the value, gone since 2026-12-30
    _close(case.results(client, name, lambda bundle: plant_results(bundle, part=part)), before)


def _model_of_all() -> dict[str, Any]:
    from backend.app.session import fragment_merge

    model = case.model()
    for type_id, spec in (("ocgt", {"pNom": 10}), ("bess", {"pNom": 10}), ("p2x", {"pNom": 10, "offtakeMw": 2})):
        model = fragment_merge.merge_fragment(model, build(type_id, spec, model)["fragment"])
        model = fragment_merge.merge_fragment(model, catalog.save_template_change(model, type_id)["fragment"])
    model["generators"].append({"name": "from_file", "bus": "grid", "p_nom": 1, "plant": "imported"})
    return model


def test_the_lists_of_a_part_and_what_it_refuses(client: TestClient) -> None:
    assert client.post("/api/session/model", json={"model": _model_of_all(), "sessionId": SID}).status_code == 200

    def ids(path: str, key: str, field: str, **query: str) -> set[str]:
        return {x[field] for x in client.get(path, params={"session_id": SID, **query}).json()[key]}

    assert ids("/api/build/plants", "plants", "plantId") == {"ocgt", "bess", "p2x", "imported"}
    assert ids("/api/build/plant/templates", "templates", "name") == {"ocgt_template", "bess_template", "p2x_template"}
    for part, own in (("generation", "ocgt"), ("storage", "bess"), ("demand", "p2x")):
        assert ids("/api/build/plants", "plants", "plantId", part=part) == {own}
        assert ids("/api/build/plant/templates", "templates", "name", part=part) == {f"{own}_template"}

    named = "['generation', 'storage', 'demand']"
    for path in ("/api/build/plant/types", "/api/build/plants", "/api/build/plant/templates"):
        r = client.get(path, params={"session_id": SID, "part": "network"})
        assert r.status_code == 400 and "network" in r.json()["detail"] and named in r.json()["detail"], path
    r = client.post("/api/build/plant", json={"sessionId": SID, "type": "bess", "spec": {}, "part": "network"})
    assert r.status_code == 400 and named in r.json()["detail"]
    r = client.post("/api/build/plant", json={"sessionId": SID, "type": "bess", "spec": {}, "part": "generation", "apply": True})
    assert r.status_code == 400 and "'storage'" in r.json()["detail"]
    for source in ({"type": "bess"}, {"fromPlant": "bess"}, {"template": "bess_template"}):
        body = {"sessionId": SID, **source, "buses": ["town"], "prefix": "x"}
        assert client.post("/api/build/plant/place", json={**body, "part": "demand"}).status_code == 400, source
        assert client.post("/api/build/plant/place", json={**body, "spec": stated("bess") if "type" in source else {}, "part": "storage"}).json()["plantIds"] == ["x_town"], source


def test_results_of_a_part_without_plants_are_refused(client: TestClient) -> None:
    from backend.app.session import fragment_merge
    from backend.run.engine.results import run_pypsa
    from backend.tests._plants_fixtures import SCENARIO, bundle

    model = case.model()
    model = fragment_merge.merge_fragment(model, build("bess", {"pNom": 10}, model)["fragment"])
    run = bundle(model, run_pypsa(model, SCENARIO, {}))
    assert [p["plantId"] for p in plant_results(run, part="storage")["plants"]] == ["bess"]
    with pytest.raises(PlantResultsError, match="no plant of 'demand'"):
        plant_results(run, part="demand")
    with pytest.raises(types.PlantError, match="Unknown part"):
        plant_results(run, part="network")


_PUMPED = {"pNom": 40, "pumpPower": 0.8, "maxHours": 4, "pumpEfficiency": 0.9, "turbineEfficiency": 0.8, "cyclicSoc": True}


def test_pumped_hydro_takes_every_number_from_the_user() -> None:
    model = case.model()
    fields = {f["key"]: f["default"] for t in catalog.list_types("storage") if t["id"] == "pumped_hydro" for f in t["fields"]}
    assert {k for k, v in fields.items() if v not in (None, "")} == {"extendable"}  # a tick, no number
    for key in ("pNom", "pumpPower", "maxHours", "cyclicSoc"):
        with pytest.raises(types.PlantError, match=f"State.*{key}"):
            catalog.build_plant("pumped_hydro", {k: v for k, v in _PUMPED.items() if k != key}, model)
    with pytest.raises(types.PlantError, match="overnightCost"):
        catalog.build_plant("pumped_hydro", {**_PUMPED, "extendable": True}, model)
    with pytest.raises(types.PlantError, match="discount rate"):
        catalog.build_plant("pumped_hydro", {**_PUMPED, "extendable": True, "overnightCost": 1000}, model)
    row = build("pumped_hydro", _PUMPED, model)["fragment"]["sheets"]["storage_units"][0]
    assert (row["p_nom"], row["p_min_pu"], row["max_hours"]) == (40, -0.8, 5.0)  # 4 h of output need 5 h x 40 MW in store
    assert not {"overnight_cost", "fom_cost", "marginal_cost", "lifetime"} & row.keys()
    lossless = catalog.build_plant("pumped_hydro", {k: v for k, v in _PUMPED.items() if "Efficiency" not in k}, model)
    row = lossless["fragment"]["sheets"]["storage_units"][0]
    assert (row["efficiency_store"], row["efficiency_dispatch"]) == (1, 1) and any("no loss" in w for w in lossless["warnings"])


def test_pumped_hydro_runs_and_is_read_back() -> None:
    """Cheap power for twelve hours, dear power after: the energy balance of the plant holds in its results."""
    from backend.app.session import fragment_merge
    from backend.run.engine.results import run_pypsa
    from backend.tests._plants_fixtures import SCENARIO, bundle

    model = case.model()
    model["generators"].append({"name": "cheap", "bus": "grid", "p_nom": 200, "marginal_cost": 10})
    model["generators-p_max_pu"] = [{"snapshot": s["snapshot"], "cheap": 1.0 if i < 12 else 0.0} for i, s in enumerate(model["snapshots"])]
    sized = {**_PUMPED, "extendable": True, "pNomMax": 40, "overnightCost": 1000, "fixedCost": 10, "lifetime": 50, "discountRate": 0.05}
    for spec in (_PUMPED, sized):
        built = fragment_merge.merge_fragment(model, build("pumped_hydro", spec, model)["fragment"])
        found = plant_results(bundle(built, run_pypsa(built, SCENARIO, {})), part="storage")["plants"][0]
        store = found["storage"]
        assert store["dischargeMwh"] == pytest.approx(store["chargeMwh"] * 0.9 * 0.8, rel=1e-6) and store["dischargeMwh"] > 0


def test_mcp_passes_the_part(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://test", session_id=SID, timeout=60.0), transport=httpx.ASGITransport(app=main.app)))
    assert client.post("/api/session/model", json={"model": _model_of_all(), "sessionId": SID}).status_code == 200

    def call(answer: Any) -> Any:
        return asyncio.run(answer)

    assert [t["id"] for t in call(tools.list_plant_types(part="storage"))["types"]] == PARTS["storage"]
    assert len(call(tools.list_plant_types())["types"]) == sum(map(len, PARTS.values()))
    assert [p["plantId"] for p in call(tools.list_plants(part="demand"))["plants"]] == ["p2x"]
    assert [t["name"] for t in call(tools.list_composite_templates(part="generation"))["templates"]] == ["ocgt_template"]
    with pytest.raises(Exception, match="belongs to 'storage'"):
        call(tools.add_plant("bess", stated("bess", {"plantId": "b2"}), part="generation", confirm=True))
    assert call(tools.add_plant("bess", stated("bess", {"plantId": "b2"}), part="storage", confirm=True))["applied"] is True
    assert call(tools.place_composite(["town"], from_plant="b2", part="storage", confirm=True))["plantIds"] == ["b2_town"]


def test_the_builder_imports_and_answers_without_any_part() -> None:
    """In a process of its own where no part can be imported."""
    code = """
import sys
class NoParts:
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[:3] in (['backend', 'component', 'generation'], ['backend', 'component', 'storage'], ['backend', 'component', 'demand']):
            raise ModuleNotFoundError(name)
sys.meta_path.insert(0, NoParts())
import backend.paths
backend.paths.PART_FOLDERS = ()
from backend.app.composites import catalog, fields, registry, registry_rows, results, technologies, types
model = {'buses': [{'name': 'grid'}], 'generators': [{'name': 'g', 'bus': 'grid', 'plant': 'old'}]}
assert catalog.list_types() == [] and types.parts() == []
assert [p['plantId'] for p in registry.list_plants(model)] == ['old'] and registry.delete_change(model, 'old')['remove'] == {'generators': ['g']}
try:
    catalog.build_plant('ccgt', {}, model)
except registry.PlantError as exc:
    print(exc)
"""
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=REPO_ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "Unknown plant type 'ccgt'" in done.stdout


def test_the_builder_names_no_part() -> None:
    from backend.tests import _import_graph as graph

    edges, _ = graph.read()
    parts = {"generation", "storage", "demand"}
    assert not {b for a, b in edges if a == "app/composites" and b.split("/")[0] in parts}
