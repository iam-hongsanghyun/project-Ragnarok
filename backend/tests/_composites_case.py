"""One small model and one plant of every type, for the test that the builder writes the same sheets and results as before it was cut (not collected).

``fixtures/composites_baseline.json`` holds what :func:`sheets` and :func:`results` gave on 2026-12-24 on the builder from before the types
were registered by the parts, with ``fom_cost`` per year. Since 2026-12-30 a case states its inputs (the technology data loaded); the rows are those of before. Changed since: a run that states no currency is in ``$`` (it was ``EUR``), and cost units say ``currency/...``.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from backend.tests._plants_fixtures import Model, grid, stated

BASELINE = "composites_baseline.json"
_DAM = {"turbineMw": 20, "energyPerWaterKwhM3": 1.0}
_TURBINE = {"pNom": 120, "committable": True}
#: ``name of the case: (part, type, spec)``. The part is what registers the type; the numbers are only inputs.
CASES: dict[str, tuple[str, str, dict[str, Any]]] = {
    "generator": ("generation", "generator", {"pNom": 120, "marginalCost": 40.0, "carrier": "AC", "lifetime": 20}),
    "ccgt": ("generation", "ccgt", {**_TURBINE, "minLoadEfficiency": 0.5, "startCostWarm": 90, "startWarmAfterHours": 8, "startCostCold": 130, "startColdAfterHours": 48}),
    "ccgt_sized": ("generation", "ccgt", {"extendable": True, "pNomMax": 300, "buildYear": 2030}),
    "ccgt_configured": ("generation", "ccgt", {
        "configurations": [{"name": "GT", "minMw": 20, "maxMw": 60, "efficiency": 0.36}, {"name": "GT_ST", "minMw": 50, "maxMw": 120, "efficiency": 0.55}],
        "transitions": [{"from": "off", "to": "GT", "cost": 100}, {"from": "GT", "to": "GT_ST", "cost": 50}, {"from": "GT_ST", "to": "GT"}, {"from": "GT", "to": "off"}]}),
    "ocgt": ("generation", "ocgt", {"pNom": 120}),
    "cofiring_simple": ("generation", "cofiring_simple", {"pNom": 120, "turbine": "ccgt", "h2Share": 0.3}),
    "cofiring_network": ("generation", "cofiring_network", {"pNom": 120, "blendMin": 0.1, "blendMax": 0.3}),
    "hydro_cascade": ("generation", "hydro_cascade", {"dams": [
        {**_DAM, "name": "up", "downstream": "low", "travelTimeH": 2, "inflowM3s": 3.0, "reservoirM3": 1e5}, {**_DAM, "name": "low"}]}),
    "bess": ("storage", "bess", {"pNom": 30, "maxHours": 2, "cyclicSoc": False, "initialSoc": 0.5}),
    "p2x": ("demand", "p2x", {"pNom": 40, "offtakeMw": 10}),
}
CASES = {name: (part, type_id, stated(type_id, spec)) for name, (part, type_id, spec) in CASES.items()}
EDITS: dict[str, dict[str, Any]] = {"hydro_cascade": {"dams": {"low": {"turbineMw": 25}}}, "ccgt_configured": {"configurations": {"GT": {"maxMw": 65}}}, "ccgt_sized": {"pNomMax": 250}}


def model() -> Model:
    """Two buses, a load of 50 MW for one day, and a dear supply that serves what a plant does not."""
    out = grid(24, 50.0)
    out["buses"] = [{"name": "grid", "carrier": "AC", "x": 1.0, "y": 2.0}, {"name": "town", "carrier": "AC"}]
    out["lines"] = [{"name": "line", "bus0": "grid", "bus1": "town", "s_nom": 100, "x": 0.1}]
    out["generators"] = [{"name": "dear", "bus": "town", "p_nom": 500, "marginal_cost": 300}]
    return out


def _post(client: TestClient, path: str, body: dict[str, Any]) -> dict[str, Any]:
    r = client.post(path, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def sheets(client: TestClient, name: str, **with_part: str) -> dict[str, Any]:
    """What every action of the builder answers for one case, from the addresses the screen and MCP call. ``with_part``: the part of the two calls that take one."""
    _, type_id, spec = CASES[name]
    base = model()
    out: dict[str, Any] = {"build": _post(client, "/api/build/plant", {"type": type_id, "spec": spec, "model": base, **with_part})}
    pid = out["build"]["plantId"]
    held = _merged(base, out["build"]["fragment"])
    act = {"plantId": pid, "model": held}
    out["edit"] = _post(client, "/api/build/plant/edit", {**act, "spec": EDITS.get(name, {"pNom": 60})})
    out["detach"] = _post(client, "/api/build/plant/detach", act)
    out["delete"] = _post(client, "/api/build/plant/delete", act)
    row = {**held["RAGNAROK_Composites"][0], "build_year": 2031}
    out["sync"] = _post(client, "/api/build/composite/sync", {"model": {**held, "RAGNAROK_Composites": [row]}})
    if type_id != "hydro_cascade":
        out["template"] = _post(client, "/api/build/plant/template/save", act)
        out["place"] = _post(client, "/api/build/plant/place", {"type": type_id, "spec": spec, "buses": ["grid", "town"], "model": base, **with_part})
        out["place_shared"] = _post(client, "/api/build/plant/place", {"fromPlant": pid, "buses": ["town"], "prefix": "copy", "sharePorts": True, "model": held, **with_part})
    return json.loads(json.dumps(out))


def _merged(base: Model, fragment: dict[str, Any]) -> Model:
    from backend.app.session import fragment_merge

    return fragment_merge.merge_fragment(base, fragment)


def results(client: TestClient, name: str, plant_results: Any) -> dict[str, Any]:
    """The results by plant of a solved run of one case. ``plant_results``: the function that reads them."""
    from backend.run.engine.results import run_pypsa
    from backend.tests._plants_fixtures import SCENARIO, bundle

    _, type_id, spec = CASES[name]
    base = model()
    full = _merged(base, _post(client, "/api/build/plant", {"type": type_id, "spec": spec, "model": base})["fragment"])
    solved = run_pypsa(full, SCENARIO, {})
    return json.loads(json.dumps(plant_results(bundle(full, solved))))
