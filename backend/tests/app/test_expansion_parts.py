"""Generation, renewables, storage and the network register with the one expansion calculation; each sees its own assets, projects and limits."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.expansion import parts
from backend.app.expansion_view import listing, routes
from backend.market.market.companies.build_limits import view
from backend.market.market.companies.build_limits.total_limits import Totals

GRID = {"N", "S"}
FREE = {"p_nom": 10.0, "p_nom_extendable": True}


def _model() -> dict[str, Any]:
    return {
        "buses": [{"name": "N", "carrier": "AC"}, {"name": "S", "carrier": "AC"}, {"name": "fuel", "carrier": "gas"}],
        "carriers": [{"name": "gas", "max_growth": 5.0}, {"name": "solar", "max_relative_growth": 2.0}, {"name": "battery"}, {"name": "tidal"}],
        "generators": [{"name": "gt", "bus": "N", "carrier": "gas", **FREE, "p_nom_max": 30.0}, {"name": "sun", "bus": "N", "carrier": "solar", **FREE, "p_nom_max": 1e12},
                       {"name": "old", "bus": "N", "carrier": "gas", "p_nom": 7.0}],
        "links": [{"name": "chp", "bus0": "fuel", "bus1": "N", "carrier": "gas", "efficiency": 0.5, **FREE}, {"name": "el", "bus0": "N", "bus1": "fuel", "carrier": "gas", **FREE},
                  {"name": "dc", "bus0": "N", "bus1": "S", "carrier": "DC", **FREE}],
        "processes": [{"name": "mill", "bus0": "N", "bus1": "fuel", "carrier": "gas", **FREE}],
        "storage_units": [{"name": "cell", "bus": "N", "carrier": "battery", **FREE}],
        "stores": [{"name": "tank", "bus": "fuel", "carrier": "gas", "e_nom": 4.0, "e_nom_extendable": True, "e_nom_max": 9.0}],
        "lines": [{"name": "ac", "bus0": "N", "bus1": "S", "s_nom": 100.0, "s_nom_extendable": True, "s_nom_max": 150.0}],
        "transformers": [{"name": "tr", "bus0": "N", "bus1": "S", "s_nom": 50.0, "s_nom_extendable": True}],
    }


def _market() -> dict[str, Any]:
    """``gas new`` runs with 20 of its 100 MW."""
    project = {"max_mw": 100.0, "lead_years": 1}
    model = _model()
    del model["stores"]  # the market asks for the MW of a store in its state
    model["generators"].append({"name": "gas new", "bus": "N", "carrier": "gas", "p_nom": 20.0})
    for sheet in ("generators", "links", "storage_units"):
        model[sheet] = [{**r, "owner": "A"} for r in model[sheet]]
    return model | {
        "RAGNAROK_SimActors": [{"actor": "A", "type": "generator"}],
        "RAGNAROK_SimProjects": [{"project": "gas new", "carrier": "gas", "bus": "N", **project}, {"project": "pv", "carrier": "solar", "bus": "S", **project}],
        "RAGNAROK_SimLines": [{"line": "ac", "actor": "A", "max_mw": 40.0, "lead_years": 1}],
        "RAGNAROK_SimBuildLimits": [{"kind": "building", "applies_to": "gas", "mw": 5.0}, {"kind": "building", "applies_to": "solar", "mw": 6.0},
                                    {"kind": "connection", "applies_to": "N", "mw": 7.0}, {"kind": "total", "applies_to": "all", "mw": 1000.0}],
    }


OWN = {  # part -> {asset: (column, MW of electric output per unit)}
    "generation": {"gt": ("p_nom", 1.0), "chp": ("p_nom", 0.5), "el": ("p_nom", None), "mill": ("p_nom", None)},
    "renewables": {"sun": ("p_nom", 1.0)},
    "storage": {"cell": ("p_nom", 1.0), "tank": ("e_nom", 1.0)},
    "network": {"ac": ("s_nom", None), "tr": ("s_nom", None), "dc": ("p_nom", None)},
}


def test_the_parts_in_order() -> None:
    assert [p.id for p in parts.parts()] == list(OWN)
    with pytest.raises(ValueError, match="part must be one of generation, renewables, storage, network"):
        parts.get("demand")
    with pytest.raises(ValueError, match="belongs to no part"):
        parts.part_of("loads", {"name": "x"}, GRID)


@pytest.mark.parametrize("part", OWN)
def test_a_part_registers_its_own_assets(part: str) -> None:
    out = listing.room_by_part(_model(), part)
    assert {r["name"]: (r["column"], r["electricPerUnit"]) for r in out["candidates"]} == OWN[part]
    assert {r["part"] for r in out["candidates"]} == {part} == {p["id"] for p in out["parts"]}


def test_the_bounds_of_a_candidate() -> None:
    rows = {r["name"]: r for r in listing.room_by_part(_model())["candidates"]}
    assert len(rows) == sum(len(v) for v in OWN.values()) and "old" not in rows
    assert (rows["gt"]["size"], rows["gt"]["most"], rows["gt"]["room"]) == (10.0, 30.0, 20.0)
    assert rows["sun"]["most"] is None and rows["sun"]["room"] is None  # 1e12 stands for no limit
    assert (rows["tank"]["unit"], rows["tank"]["room"]) == ("MWh", 5.0) and (rows["ac"]["unit"], rows["ac"]["room"]) == ("MVA", 50.0)


def test_the_totals_count_with_the_factor_of_the_part() -> None:
    """MW of output: a plant 1, a link that makes power its efficiency; a line, a link between electric buses and a consumer none."""
    totals = Totals(_market())
    held = [totals._held({"asset": a, "component": c, "status": "running", "mw": 10.0}, 2030) for a, c in (("gt", "generators"), ("cell", "storage_units"), ("chp", "links"), ("dc", "links"), ("el", "links"), ("ac", "lines"))]
    assert [None if h is None else (h.spot.bus, h.mw) for h in held] == [("N", 10.0), ("N", 10.0), ("N", 5.0), None, None, None]


def _names(out: dict[str, Any]) -> dict[str, Any]:
    return {"projects": [r["project"] for r in out["projects"]], "lines": [r["line"] for r in out["lines"]], "limits": [r["row"] for r in out["limits"]],
            "growth": [r["carrier"] for r in out["growth"]]}


@pytest.mark.parametrize(("part", "want"), [
    ("generation", {"projects": ["gas new"], "lines": [], "limits": [1, 3, 4], "growth": ["gas", "tidal"]}),
    ("renewables", {"projects": ["pv"], "lines": [], "limits": [2, 3, 4], "growth": ["solar", "tidal"]}),
    ("storage", {"projects": [], "lines": [], "limits": [3, 4], "growth": ["battery", "tidal"]}),
    ("network", {"projects": [], "lines": ["ac"], "limits": [], "growth": ["tidal"]}),
])
def test_projects_limits_and_growth_by_part(part: str, want: dict[str, Any]) -> None:
    """``tidal`` has no asset, so every part shows it: a limit is never out of sight."""
    out = listing.room_by_part(_market(), part, 2030)
    assert _names(out) == want, out["notes"]


def test_every_limit_and_carrier_has_a_part_that_shows_it() -> None:
    """The parts together show all rows and all carriers a limit can name: one only the network has (DC), one missing in ``carriers`` (hydro), a wrong name and a blank one."""
    model = _market()
    model["generators"].append({"name": "dam", "bus": "N", "carrier": "hydro", "p_nom": 1.0, "owner": "A"})
    model["RAGNAROK_SimBuildLimits"] += [{"kind": kind, "applies_to": whom, "mw": 1.0} for kind, whom in (("total", "DC"), ("building", "nowhere"), ("total", None), ("total", "hydro"))]
    seen = {p: listing.room_by_part(model, p, 2030) for p in OWN}
    stated = view.limits(model, 2030)
    assert {r["row"] for out in seen.values() for r in out["limits"]} == {r["row"] for r in stated["rows"]}
    assert {c for out in seen.values() for c in out["limitCarriers"]} == set(stated["carriers"])
    assert {r["row"] for out in seen.values() for r in out["growth"]} == set(range(len(model["carriers"])))
    assert not seen["network"]["limits"] and not seen["network"]["limitCarriers"]  # its screen has no limits on plants
    assert "hydro" in seen["generation"]["limitCarriers"] and "hydro" not in seen["storage"]["limitCarriers"]


def test_what_is_left_of_a_project_and_a_line() -> None:
    out = listing.room_by_part(_market(), year=2030)
    assert {r["project"]: (r["used"], r["left"], r["room"]) for r in out["projects"]} == {"gas new": (20.0, 80.0, 80.0), "pv": (0, 100.0, 100.0)}
    assert [(r["added"], r["left"]) for r in out["lines"]] == [(0.0, 40.0)]
    assert any("max_relative_growth only where max_growth" in n for n in out["notes"])


WITHOUT_MARKET = """
import json, sys
from importlib.machinery import PathFinder

class NoMarket(PathFinder):
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        return None if name == "backend.market.market" else super().find_spec(name, path, target)

sys.meta_path[sys.meta_path.index(PathFinder)] = NoMarket
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.app.expansion_view import routes

sheets = json.load(sys.stdin)
routes.model_store.load_full_model = lambda _session, static_only: sheets
routes.model_store.get_app_state = lambda _session: {"ragnarok:market:settings": json.dumps({"fromYear": 2030})}
app = FastAPI()
app.include_router(routes.router)
said = TestClient(app).post("/api/expansion/room", json={})
assert not [m for m in sys.modules if m.startswith("backend.market.market")]
print(json.dumps([said.status_code, said.json()]))
"""


def test_the_core_answers_without_the_market() -> None:
    """As if the folder ``backend/market/market`` were not there: the assets and growth limits are still there, and what the market would say is empty."""
    done = subprocess.run([sys.executable, "-c", WITHOUT_MARKET], input=json.dumps(_market()), capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    status, out = json.loads(done.stdout.splitlines()[-1])
    assert status == 200
    assert (out["year"], out["projects"], out["lines"], out["limits"], out["limitCarriers"]) == (None, [], [], [], [])
    whole = listing.room_by_part(_market())
    assert out["candidates"] == whole["candidates"] != []
    assert [r["carrier"] for r in out["growth"]] == [r["carrier"] for r in whole["growth"]] and out["parts"] == whole["parts"]


def test_the_route_and_the_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp.tools.app import expansion

    monkeypatch.setattr(routes.model_store, "load_full_model", lambda _session, static_only: _market())
    monkeypatch.setattr(routes.model_store, "get_app_state", lambda _session: {})
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        assert client.post("/api/expansion/room", json={"part": "network"}).json()["candidates"][0]["name"] == "ac"
        assert client.post("/api/expansion/room", json={"part": "demand"}).status_code == 422
    sent: list[Any] = []

    class Client:
        session_id = "s"

        async def _post(self, path: str, body: dict[str, Any]) -> None:
            sent.append((path, body))

    monkeypatch.setattr(expansion, "get_client", Client)
    asyncio.run(expansion.list_expansion_room())
    asyncio.run(expansion.list_expansion_room(part="storage", year=2030))
    assert sent == [("/api/expansion/room", {"sessionId": "s", "part": p, "year": y}) for p, y in ((None, None), ("storage", 2030))]
