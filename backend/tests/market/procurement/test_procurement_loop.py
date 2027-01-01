"""The grid and the site in turns, by hand. Two or three buses, one hour unless a battery needs a day, at most four passes.

The price of the grid: "low" makes at 30 up to its size, "high" at 60. The price loop is run as the app does, through the routes of Flow."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.session import model_store
from backend.market.procurement import grid, resolve, site
from backend.market.procurement.tables import OFFERS, SITES, TARIFFS
from backend.results.results.history import run_store
from backend.tests._function_checks import SID
from backend.tests.market.procurement.test_procurement_run import H, close, one_hour
from backend.tests.mcp.test_mcp_results_function_checks import Agent
from backend.tests.run.test_flow_function_checks import Flow

LOW, HIGH = ({"name": n, "bus": "g", "carrier": "gas", "p_nom": mw, "marginal_cost": p} for n, mw, p in (("low", 10, 30), ("high", 100, 60)))
SPOT = {"offer": "spot", "structure": "index", "margin": 0, "max_mw": 50}
LINE = {"name": "feeder", "bus0": "g", "bus1": "b", "s_nom": 100, "x": 0.1, "r": 0.01}


def own(mw: float, cost: float, name: str = "own") -> dict[str, Any]:
    return {"name": name, "bus": "b", "carrier": "gas", "p_nom": mw, "marginal_cost": cost}


def town(*generators: dict[str, Any], load: float = 12, offers: tuple[dict[str, Any], ...] = (SPOT,), **sheets: Any) -> dict[str, Any]:
    """The bus g of the grid with low and high, and the site b with its load behind a line. Nothing else draws."""
    model = one_hour(*offers, buses=[{"name": "g"}, {"name": "b"}], carriers=[{"name": "gas"}, {"name": "solar"}], lines=[LINE], generators=[LOW, HIGH, *generators])
    return {**model, "loads": [{"name": "L", "bus": "b", "p_set": load}], **sheets}


class Loop(Flow):
    def begin(self, model: dict[str, Any], **rule: Any) -> Any:
        self.open(model, loadShedding=False)
        return self.client.post("/api/procurement/loop", json={"sessionId": SID, "tolerance": 0.01, "maxIterations": 4, **rule})

    def solved(self, model: dict[str, Any], **rule: Any) -> dict[str, Any]:
        assert (begun := self.begin(model, **rule)).status_code == 200, begun.text
        self.run()
        return self.read()

    def read(self) -> dict[str, Any]:
        found = self.client.get("/api/procurement/loop", params={"session_id": SID})
        assert found.status_code == 200, found.text
        return found.json()


@pytest.fixture()
def loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Loop:
    return Loop(tmp_path, monkeypatch)


def of(found: dict[str, Any], key: str) -> list[Any]:
    return [p["sites"][0][key] for p in found["passes"]]


def block(run: str, key: str) -> dict[str, Any]:
    return run_store.get_run_analytics(run)["result"][key]


def test_a_draw_that_jumps_is_not_called_settled(loop: Loop) -> None:
    """Own 12 MW at 45, and 1 MW of the town beside it. 12 MW drawn make the price 60, at which own runs and nothing is drawn; then 30, and all is drawn again. Nothing of the user's model changes."""
    model = town(own(12, 45))
    model["loads"].append({"name": "town", "bus": "g", "p_set": 1})
    jumps = loop.solved(model, maxIterations=3)
    close([of(jumps, "loadMwh"), of(jumps, "meanPrice"), of(jumps, "answerMwh")], [[12 * H, 0, 12 * H], [60, 30, 60], [0, 12 * H, 0]])
    close(of(jumps, "drawChange"), [1, 1, 1])
    assert of(jumps, "priceChange") == [None, 0.5, 0.5] and [p["change"] for p in jumps["passes"]] == [None, 1, 1]
    close([p["cost"] for p in jumps["passes"]], [12 * 45 * H, 12 * 30 * H, 12 * 45 * H])
    assert jumps["state"] == "not settled" and "Not converged after 3 pass(es), the highest number allowed" in jumps["message"] and "damping" in jumps["notes"][0]
    assert [p["start"] for p in jumps["passes"]] == [True, False, False]
    after = model_store.load_full_model(SID)
    assert all(after[s] == model[s] for s in ("generators", "loads", "buses", "lines", SITES, OFFERS)) and "RAGNAROK_BuySeries" not in after


def test_a_damped_loop_ends_where_the_price_and_the_draw_agree(loop: Loop) -> None:
    """Grid: 30 up to 4 MW, 45 up to 9, 60 above. The site of 12 MW has 6 MW at 40 and 6 at 50. 12 drawn -> 60 -> answer 0; half of the way: 6 -> 45 -> answer 6, the load of that pass."""
    model = town(own(6, 40, "a"), own(6, 50, "c"))
    model["generators"][:2] = [{**LOW, "p_nom": 4}, {**LOW, "name": "mid", "p_nom": 5, "marginal_cost": 45}, HIGH]
    found = loop.solved(model, damping=0.5)
    close([of(found, "loadMwh"), of(found, "answerMwh"), of(found, "meanPrice")], [[12 * H, 6 * H, 6 * H], [0, 6 * H, 6 * H], [60, 45, 45]])
    assert found["state"] == "settled" and "Converged after 3 passes" in found["message"]
    end = found["end"]
    close([end["cost"], end["firstCost"], end["sites"][0]["meanPriceChange"]], [(6 * 40 + 6 * 45) * H, (6 * 40 + 6 * 50) * H, -15])
    assert end["plan"][0]["offers"][0]["offer"] == "spot" and any("no proof that the buyer" in n for n in found["notes"])
    last = block(end["siteRun"], "procurement")
    assert any("the site draws what it did in the pass before" in n for n in last["notes"]) and not any("Prices are taken as given: the purchases" in n for n in last["notes"])
    loop.client.post("/api/procurement/loop", json={"sessionId": SID, "tolerance": 0.01, "maxIterations": 4})
    assert loop.read()["state"] == "changed"  # another damping is another loop
    assert loop.read()["inputs"] == {"tolerance": 0.01, "maxIterations": 4, "damping": None}


def test_a_small_buyer_ends_after_the_second_pass_with_the_plan_of_a_single_run(loop: Loop) -> None:
    """2 of 10 MW: the price stays at 30, as if it had been entered."""
    found = loop.solved(town(load=2))
    assert (found["state"], len(found["passes"])) == ("settled", 2) and found["passes"][1]["change"] == 0
    single = loop.client.post("/api/flow/run", json={"sessionId": SID, "targetNodeIds": ["procurement-loop-site"]}).json()
    assert single["submittedJobs"] == []  # nothing is left to solve
    close([found["end"]["cost"], found["end"]["plan"][0]["offers"][0]["mw"], found["end"]["costChange"]], [2 * 30 * H, 2, 0])


def test_own_solar_and_battery_count_once_in_the_grid(loop: Loop) -> None:
    """Two hours of a day of two: the site uses 6 and 6 MW and has 4 MW of sun in the first. The grid run makes what the site draws, and has no sun and no battery of its own."""
    hours = ["2030-01-01T00:00:00", "2030-01-01T01:00:00"]
    model = town({**own(4, 0, "roof"), "carrier": "solar", "p_max_pu": 1}, load=6)
    model |= {"snapshots": [{"snapshot": h, "objective": H / 2, "generators": H / 2, "stores": 1} for h in hours], "generators-p_max_pu": [{"snapshot": h, "roof": v} for h, v in zip(hours, (1, 0), strict=True)],
              "storage_units": [{"name": "pack", "bus": "b", "carrier": "gas", "p_nom": 1, "max_hours": 1, "cyclic_state_of_charge": True}], "loads": [{"name": "L", "bus": "b", "p_set": 6}, {"name": "town", "bus": "g", "p_set": 5}]}
    found = loop.solved(model)
    first, second = (found["passes"][i] for i in (0, 1))
    close([first["sites"][0]["loadMwh"], second["sites"][0]["loadMwh"]], [12 * H / 2, 8 * H / 2])
    made = run_store.run_series_sheets(second["gridRun"], lambda s: s == "generators-p")["generators-p"]
    assert "roof" not in made[0]
    drawn = run_store.run_series_sheets(second["gridRun"], lambda s: s == "loads-p")["loads-p"]
    close([r["low"] + r.get("high", 0) for r in made], [5 + r["Site draw: Plant"] for r in drawn])
    close(sum(r["Site draw: Plant"] for r in drawn), 6 + 6 - 4)
    assert any("left out, so they count once" in n for n in block(second["gridRun"], "procurementGrid")["notes"])


def test_an_offer_of_the_grid_adds_only_the_draw_and_one_from_outside_its_energy(loop: Loop) -> None:
    """12 MW: "here" follows a generator of the grid (3 MW), "there" comes from outside (4 MW), nothing is said of "which" (1 MW), the rest is spot. The grid makes all but the 4."""
    deal = {"structure": "fixed", "price": 10}
    model = town(offers=(SPOT, {"offer": "here", "profile": "low", "max_mw": 3, **deal}, {"offer": "there", "max_mw": 4, "in_grid": "no", **deal}, {"offer": "which", "max_mw": 1, **deal}))
    found = loop.solved(model)
    assert found["state"] == "settled"
    close([of(found, "loadMwh"), of(found, "drawMwh"), of(found, "outsideMwh"), of(found, "answerMwh")], [[12 * H, 8 * H, 8 * H], [12 * H] * 3, [4 * H] * 3, [8 * H] * 3])
    assert {o["offer"]: (o["inGrid"], o["said"]) for o in found["passes"][-1]["sites"][0]["offers"]} == {"spot": (True, "not stated"), "here": (True, "profile"), "there": (False, "stated"), "which": (True, "not stated")}
    notes = " ".join(block(found["end"]["siteRun"], "procurement")["notes"])
    assert "Nothing says whether the energy of spot, which is in the grid" in notes and "The energy of there comes from outside" in notes


def test_what_is_missing_or_does_not_fit_is_named(loop: Loop) -> None:
    said = loop.begin(town(), tolerance=None, maxIterations=None).json()["detail"]
    assert "tolerance is missing" in said and "maxIterations is missing" in said
    assert "damping is 1.5" in loop.begin(town(), damping=1.5).json()["detail"]
    alone = {**town(), "lines": []}
    loop.begin(alone)
    assert "no line, transformer or link joins its bus 'b'" in loop.refused() and "price_bus" in loop.refused()
    loop.begin({**alone, SITES: [{"site": "Plant", "buses": "b", "price_bus": "x"}]})
    assert "price_bus 'x' is not a bus of the model" in loop.refused()
    loop.begin({**town(), TARIFFS: [{"tariff": "T", "part": "energy"}]})
    assert "price is missing" in loop.refused()


def test_hours_that_do_not_fit_are_named(loop: Loop) -> None:
    found = loop.solved(town(load=2), maxIterations=1)
    assert found["state"] == "not settled" and "one pass has none before it" in found["message"]
    later = {**town(load=2), "snapshots": [{"snapshot": "2031-01-01T00:00:00", "objective": H, "generators": H}]}
    with pytest.raises(ValueError, match=r"has no price at 2031-01-01.*solve it again"):
        grid.priced(later, {}, found["passes"][0]["gridRun"])
    with pytest.raises(ValueError, match="there is no stored run 'gone'"):
        grid.priced(later, {}, "gone")
    with pytest.raises(ValueError, match="is no run of the grid"):
        grid.priced(later, {}, found["passes"][0]["siteRun"])


def test_the_same_through_the_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The small buyer: the loop is written into a Flow that has a box of the user, run step by step and read."""
    agent = Agent(tmp_path, monkeypatch)
    agent.open(town(load=2), loadShedding=False)
    agent.draw({"id": "mine", "name": "mine", "kind": "base", "groupId": "one", "parentId": None, "params": {}, "sideFeeds": []})
    assert "maxIterations is 0" in agent.fails("set_procurement_loop", tolerance=0.01, max_iterations=0, confirm=True)
    begun = agent.call("set_procurement_loop", tolerance=0.01, max_iterations=3, confirm=True)
    assert begun["state"] == "ready" and {"mine", "procurement-loop-site"} <= {n["id"] for n in agent.call("get_flow")["flow"]["nodes"]}
    for _ in range(4):
        agent.call("run_flow", target_node_ids=begun["targets"], confirm=True)
        if (found := agent.call("get_procurement_loop"))["state"] != "next":
            break
    assert found["state"] == "settled"
    close([found["end"]["cost"], found["end"]["sites"][0]["meanPrice"]], [2 * 30 * H, 30])
    side = agent.call("get_study_result", run_name=found["passes"][1]["gridRun"], study="procurement-grid")
    assert side["result"]["procurementGrid"]["sites"][0]["priceChange"] == 0


def test_two_sites_over_two_years(loop: Loop, monkeypatch: pytest.MonkeyPatch) -> None:
    """Site b (12 MW, own at 45) and site c, an island of its own that draws 1 MW at g. Both years are alike and have their own price."""
    model = town(load=3)
    model |= {"buses": [*model["buses"], {"name": "c"}], "loads": [*model["loads"], {"name": "M", "bus": "c", "p_set": 1}],
              SITES: [{"site": "Plant", "buses": "b"}, {"site": "Shop", "buses": "c", "price_bus": "g"}], OFFERS: [{**SPOT, "kind": "delivered", "site": "Plant"}, {**SPOT, "kind": "delivered", "offer": "other", "site": "Shop"}]}
    years = [{"period": y, "yearsWeight": 1, "objectiveWeight": 1} for y in (2030, 2035)]
    loop.open(model, loadShedding=False, pathwayConfig={"enabled": True, "periods": years, "snapshotMappingMode": "repeat_all_snapshots"})
    loop.client.post("/api/procurement/loop", json={"sessionId": SID, "tolerance": 0.01, "maxIterations": 3})
    loop.run()
    found = loop.read()
    assert (found["state"], len(found["passes"])) == ("settled", 2), found["message"]
    close([[s["loadMwh"], s["answerMwh"], s["cost"]] for s in found["passes"][-1]["sites"]], [[6 * H, 6 * H, 180 * H], [2 * H, 2 * H, 60 * H]])
    # The price of a stored run keeps the value of each year; a run without years cannot tell which one is meant.
    monkeypatch.setattr(site, "price_of_run", lambda run, bus: (site.Times(pd.Index([pd.Timestamp("2030-01-01")] * 2), [2030, 2035]), np.array([30.0, 60.0])))
    at = {**model, SITES: [{"site": "Plant", "buses": "b", "price_run": "r", "price_bus": "g"}], OFFERS: [SPOT], "loads": [{"name": "L", "bus": "b", "p_set": 3}]}
    cut, _ = site.take_out(at)
    assert [[r["period"], r["price of g in r"]] for r in cut["RAGNAROK_BuySeries"]] == [[2030, 30], [2035, 60]]
    with pytest.raises(ValueError, match="a value for each investment period"):
        resolve.for_run(cut, {})


