"""Generation, renewables and storage register with the one retirement calculation; each sees its own assets and may have settings of its own."""
from __future__ import annotations

import asyncio
from typing import Any

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.app.retirement import config, parts
from backend.app.retirement_view import listing
from backend.run.queue.options import reference
from backend.run.scenarios import run_modes
from backend.tests.app.test_retirement_capacity_market import _run

OWN = {"coal": "generation", "dam": "generation", "chp": "generation", "sun": "renewables", "gale": "renewables", "cell": "storage"}


def _model() -> dict[str, Any]:
    """Nothing is needed: every unit that may retire closes, because each costs money to keep."""
    times = pd.date_range("2030-01-01", periods=4, freq="h")
    more = {"p_nom": 10.0, "fom_cost": 1000.0}
    return {
        "buses": [{"name": "b", "carrier": "AC"}, {"name": "fuel", "carrier": "gas"}], "carriers": [{"name": c} for c in ("AC", "gas", "coal", "hydro", "solar", "offshore wind", "battery")],
        "snapshots": [{"snapshot": t.isoformat()} for t in times], "loads": [{"name": "L", "bus": "b", "p_set": 1.0}],
        "generators": [{"name": "always", "bus": "b", "carrier": "coal", "p_nom": 5.0}, {"name": "coal", "bus": "b", "carrier": "coal", **more},
                       {"name": "dam", "bus": "b", "carrier": "hydro", **more}, {"name": "sun", "bus": "b", "carrier": "solar", **more},
                       {"name": "gale", "bus": "b", "carrier": "offshore wind", **more}],
        "links": [{"name": "chp", "bus0": "fuel", "bus1": "b", "carrier": "gas", **more}],
        "storage_units": [{"name": "cell", "bus": "b", "carrier": "battery", **more}],
    }


def _retired(retire: dict[str, Any]) -> dict[str, str]:
    return {r["name"]: r["part"] for r in _run(_model(), retire=retire)["retirement"]["rows"] if r["retiredMw"] > 1e-6}


ALL = {"enabled": True, "units": "all"}


def test_every_asset_has_one_part() -> None:
    assert [p.id for p in parts.parts()] == ["generation", "renewables", "storage"] == list(reference._RETIREMENT_PARTS)
    out = listing.units(_model(), config.parse(ALL))
    assert {r["name"]: r["part"] for r in out["units"]} == {**OWN, "always": "generation"}
    for part in parts.parts():
        mine = listing.units(_model(), config.parse(ALL), part.id)
        assert {r["part"] for r in mine["units"]} == {part.id} == {p["id"] for p in mine["parts"]}
        assert {r["component"] for r in mine["units"]} <= set(part.components)


@pytest.mark.parametrize(("own", "gone"), [
    (None, {"generation", "renewables", "storage"}),  # the old setting alone: every part reads it
    ({"storage": {"enabled": False}}, {"generation", "renewables"}),
    ({"renewables": {"units": "selected"}}, {"generation", "storage"}),
    ({"generation": {"enabled": None}}, {"generation", "renewables", "storage"}),  # null = the common value
])
def test_a_part_reads_the_common_value_where_it_states_none(own: dict[str, Any] | None, gone: set[str]) -> None:
    assert _retired({**ALL, **({} if own is None else {"parts": own})}) == {k: v for k, v in OWN.items() if v in gone}


def test_one_part_alone_and_its_own_rule() -> None:
    sun = {"component": "generators", "column": "carrier", "values": ["solar"]}
    assert _retired({"enabled": False, "parts": {"renewables": {"enabled": True, "rules": [sun]}}}) == {"sun": "renewables"}
    with pytest.raises(HTTPException, match="belongs to storage|rules\\[0\\].component"):
        _run(_model(), retire={**ALL, "parts": {"storage": {"rules": [sun]}}})
    with pytest.raises(HTTPException, match="that belongs to generation"):
        _run(_model(), retire={**ALL, "parts": {"generation": {"rules": [sun]}}})
    with pytest.raises(ValueError, match="part must be one of generation, renewables, storage"):
        config.parse({**ALL, "parts": {"grid": {"enabled": True}}})


def test_whole_units_of_one_part() -> None:
    made = config.parse({**ALL, "parts": {"storage": {"wholeUnits": True}}})
    assert (made.of("storage").whole, made.of("generation").whole) == (True, False)


def test_the_run_settings_take_a_part_field_by_field() -> None:
    stored = run_modes.merged("retirementConfig", None, run_modes.coerce("retirementConfig", {**ALL, "parts": {"storage": {"enabled": False, "wholeUnits": True}}}))
    more = run_modes.merged("retirementConfig", stored, run_modes.coerce("retirementConfig", {"parts": {"storage": {"enabled": None}, "generation": {"units": "all"}}}))
    assert more["parts"] == {"storage": {"wholeUnits": True}, "generation": {"units": "all"}} and more["units"] == "all"
    assert run_modes.merged("retirementConfig", more, {"parts": {"storage": None}})["parts"] == {"generation": {"units": "all"}}
    with pytest.raises(HTTPException, match="unknown field"):
        run_modes.coerce("retirementConfig", {"parts": {"storage": {"on": True}}})


def test_the_route_lists_one_part_with_the_settings_of_the_project(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.retirement_view import routes

    monkeypatch.setattr(routes, "loaded_model", lambda *_a, **_k: _model())
    monkeypatch.setattr(routes.model_store, "get_app_state", lambda _s: {})
    off = routes.units(routes.UnitsRequest(part="storage"))
    assert [(r["name"], r["mayRetire"], r["reason"]) for r in off["units"]] == [("cell", False, "retirement is off for this part")]
    on = routes.units(routes.UnitsRequest(part="storage", year=2030, retirementConfig=ALL))
    assert on["parts"][0]["mayRetireMw"] == 10.0 and on["units"][0]["thereInYear"] is True and on["units"][0]["fixedCostPerMwYear"] == 1000.0
    with pytest.raises(HTTPException, match="part must be one of"):
        routes.units(routes.UnitsRequest(part="grid"))


def test_the_agent_may_name_a_part_or_none(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp.tools.app import retirement

    sent: list[Any] = []

    class Client:
        session_id = "s"

        async def _post(self, path: str, body: dict[str, Any]) -> None:
            sent.append((path, body))

    monkeypatch.setattr(retirement, "get_client", Client)
    asyncio.run(retirement.list_retirement_units())
    asyncio.run(retirement.list_retirement_units(part="storage", year=2030))
    assert sent == [("/api/retirement/units", {"sessionId": "s", "part": p, "year": y}) for p, y in ((None, None), ("storage", 2030))]
