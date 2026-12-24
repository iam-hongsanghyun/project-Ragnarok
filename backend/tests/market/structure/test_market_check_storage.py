"""What is told before a market run: cyclic storage, loads that stand beside the demands of the actors, and limits that no simulated day holds."""

from __future__ import annotations

from typing import Any

import pytest

from backend.market.market.companies import market_ledger
from backend.market.structure.stages.market_clock import routes
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import Parts
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_optimise.sheets import chain_values
from backend.market.structure.stages.chain import settings as chain_settings
from backend.tests._market_example import actors, dispatch, sheets

SETTINGS = {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "table"}


def _cyclic(**settings: Any) -> list[str]:
    tables = sheets("uniform")
    tables["storage_units"] = [{"name": n, "bus": tables["buses"][0]["name"], "p_nom": 10, "owner": "Kepco", "cyclic_state_of_charge": flag} for n, flag in (("a", True), ("b", "TRUE"), ("c", False))]
    return [p for p in check_inputs(tables, SETTINGS | settings)["problems"] if "cyclic_state_of_charge" in p]


def test_cyclic_storage_is_found_before_a_run_with_days() -> None:
    said, = _cyclic()
    assert said.startswith("storage_units, column cyclic_state_of_charge: true in 2 row(s), but ST")


@pytest.mark.parametrize(("stages", "found"), [({"ST": "off"}, 0), ({"ST": "off", "MT": "optimise"}, 1), ({"ST": "optimise"}, 1)])
def test_only_a_stage_that_carries_storage_on_asks_for_it(stages: dict[str, str], found: int) -> None:
    assert len(_cyclic(stages=stages)) == found


def test_loads_beside_demands_are_told() -> None:
    tables = sheets("uniform")
    tables["loads"] = []
    assert not any(n.startswith("loads has") for n in check_inputs(tables, SETTINGS)["notes"])
    tables["loads"] = [{"name": "town", "bus": tables["buses"][0]["name"], "p_set": 5}]
    out = check_inputs(tables, SETTINGS)
    assert any(n.startswith("loads has 1 row(s) and RAGNAROK_SimDemands") for n in out["notes"]) and not any("loads" in p for p in out["problems"])


def _long(**settings: Any) -> list[str]:
    tables = sheets("uniform")
    unit = tables["generators"][0]["name"]
    tables["RAGNAROK_PeriodBudgets"] = [{"name": f"b{k}", "measure": "energy", "generator": unit, "sense": "<=", "value": 1e9} for k in range(2)]
    tables["RAGNAROK_CarrierOutputCap"] = [{"snapshot": s["snapshot"], "coal": 1} for s in tables["snapshots"]]
    return [n for n in check_inputs(tables, SETTINGS | settings)["notes"] if n.startswith("no simulated day holds")]


def test_limits_that_no_day_holds_are_told_before_the_run() -> None:
    limits, sheet = _long()
    assert "2 limit(s)" in limits and "RAGNAROK_PeriodBudgets" in limits and sheet.endswith("RAGNAROK_CarrierOutputCap")
    assert _long(stages={"MT": "optimise"}) == [sheet]
    assert _long(stages={"ST": "off"}) == []


def test_the_run_tells_it_once() -> None:
    tables = sheets("uniform")
    tables["RAGNAROK_PeriodBudgets"] = [{"name": "b", "measure": "energy", "generator": tables["generators"][0]["name"], "sense": "<=", "value": 1e9}]
    run = Simulation(tables, SETTINGS, Parts(actors, dispatch, market_ledger.run), "t")
    said = []
    while not run.finished:
        said += [n for n in run.advance().notes if n.startswith("no simulated day holds")]
    assert len(said) == 1


def test_a_run_gets_the_chain_settings_of_the_project(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = {chain_settings.STATE_KEY: '{"method": "hard"}', "another": "x"}
    monkeypatch.setattr(routes.model_store, "load_full_model", lambda session: sheets("uniform"))
    monkeypatch.setattr(routes.model_store, "get_app_state", lambda session: stored)
    tables = routes._sheets("s")
    assert chain_values(tables, None)["method"] == "hard" and len(tables["RAGNAROK_AppState"]) == 1
    del stored[chain_settings.STATE_KEY]
    assert "RAGNAROK_AppState" not in routes._sheets("s")
