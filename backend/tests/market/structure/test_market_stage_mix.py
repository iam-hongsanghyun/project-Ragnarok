"""All 81 ways to set off / optimise / simulate over LT, PASA, MT and ST, on the two-region example of two days: each finishes and leaves what its stages give.

Split by the way of LT and PASA, so ``-k "off-off"`` or ``-k "simulate-"`` runs a part. What the stages give is checked by value in ``test_market_stage_mix_values.py``.
"""

from __future__ import annotations

from itertools import product
from pathlib import Path

import pytest

from backend.app.exchange import Tables
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.settings import (
    STAGES,
    deciding,
    missing,
    optimised,
    running,
)
from backend.market.structure.stages.market_clock.store import RunStore
from backend.tests._market_example import sheets

WAYS = ("off", "optimise", "simulate")


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")


def model() -> Tables:
    """The example with a plant that needs a day of maintenance, a yearly limit on coal, and what the solves ask for."""
    tables = sheets("zonal")
    tables["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    chosen = {"time": "all", "demand": "uses", "retirement": "none", "project_cost": "policy", "discount_rate": 0.05, "last_year": 2033}
    tables["RAGNAROK_SimBaseline"] = [{"name": k, "value": v} for k, v in chosen.items()]
    next(g for g in tables["generators"] if g["name"] == "gas2").update(maintainable=True, maintenance_duration=24, maintenance_events=1, maintenance_pu=1.0)
    tables["RAGNAROK_PeriodBudgets"] = [{"name": f"coal {y}", "measure": "energy", "carrier": "coal", "sense": "<=", "value": 1e7, "period": str(y)} for y in range(2030, 2034)]
    return tables


@pytest.mark.parametrize("rest", list(product(WAYS, repeat=2)), ids="-".join)
@pytest.mark.parametrize("first", list(product(WAYS, repeat=2)), ids="-".join)
def test_any_mix_finishes_and_leaves_what_its_stages_give(first: tuple[str, str], rest: tuple[str, str]) -> None:
    ways = dict(zip(STAGES, first + rest, strict=True))
    chosen = {"fromYear": 2030, "toYear": 2030, "seriesYear": 2030, "stages": ways}
    if set(ways.values()) == {"off"}:
        assert "every stage is off" in missing(chosen)[0]
        return
    # A run is asked only for what its stages need: no company rules, seed or actors where all is optimised.
    chosen |= {"days": "all"} if ways["ST"] != "off" else {}
    chosen |= {"seed": 7, "actors": "mago"} if deciding(chosen) else {}
    assert missing(chosen) == []
    tables = model()
    found = check_inputs(tables, chosen)
    assert found["problems"] == []
    store = RunStore.create("mix", tables, {"title": "mix", "session": "t", "settings": chosen, "steps": 0})
    sim, done = Simulation(tables, chosen, resolve(tables, chosen.get("actors"), running(chosen), optimised(chosen)), "mix", history=store.history), []
    while not sim.finished:
        before = sim.state
        done.append(sim.advance())
        store.save(done[-1], before, sim.state, 0.0)
    got = {k for d in done for k, rows in d.results.items() if rows}
    for tables_of, stage in ((("fleet", "project_finance"), "LT"), (("pasa",), "PASA"), (("dispatch", "prices", "ledger", "demand"), "ST")):
        assert set(tables_of) <= got if ways[stage] != "off" else not set(tables_of) & got, stage
    decided = [r for d in done for r in d.results.get("decisions", [])]
    placed = [r for r in decided if r["kind"] == "outage" and r["subject"] == "gas2" and "for the whole system" in str(r["reason"])]
    assert bool(placed) == (ways["PASA"] == "optimise")
    assert bool(sim.state.get("paths")) == (ways["MT"] == "optimise")
    assert ("demand" in {r["kind"] for r in decided}) == (ways["ST"] == "simulate")  # companies place their use
    said = " ".join(n for d in done for n in d.notes)
    for stage, way in ways.items():
        assert way == "optimise" or f"{stage} optimised: " not in said, stage
