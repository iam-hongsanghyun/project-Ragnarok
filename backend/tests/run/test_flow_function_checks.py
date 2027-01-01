"""The function checks of Flow (docs/plan-values-cleanup.md): edit, policy, run, loop, carry, extract, evaluate and the assumptions.

A Flow is saved and run through its own routes. Its solves are real: the queue is replaced by one that solves at once and stores the result as the
worker does. The model is that of ``_function_checks``. A new function of a box is one more row of ``BOXES``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.app.session import model_store
from backend.results.results.history import run_store
from backend.run.engine.results import run_pypsa
from backend.run.queue import queue as run_queue
from backend.run.scenarios import run_choices, run_settings
from backend.tests._function_checks import COST, HOURS, LOAD, LOST, OUTPUT, SHORT, SID, SIZE, Project, small

Q, L = np.array(OUTPUT), np.array(LOAD)
TOTAL = float(Q.sum() * COST + (L - Q).sum() * LOST)
FACTOR = 0.5  # t/MWh of gas
YEAR = 365.0  # weight that makes the 24 snapshots the year
Model = dict[str, list[dict[str, Any]]]


def emitting() -> Model:
    return {**small(), "carriers": [{"name": "gas", "co2_emissions": FACTOR}]}


def building() -> Model:
    """The unit is built at 1000 per MW with a life of 10 years; it pays to serve all of the demand, 50 MW."""
    return small(YEAR, p_nom=0.0, p_nom_extendable=True, overnight_cost=1000.0, lifetime=10, discount_rate=0.05)


def crf(rate: float, years: float = 10) -> float:
    """r / (1 - (1 + r)^-n)"""
    return rate / (1 - (1 + rate) ** -years)


def built(rate: float) -> float:
    """Cost of the year of :func:`building`: 50 MW at the annuity, and all of the energy."""
    return 50 * 1000 * crf(rate) + L.sum() * COST * YEAR


class Flow(Project):
    """A project whose runs are solved as soon as they are queued."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(folder, monkeypatch)
        self.found: dict[str, Any] = {}
        monkeypatch.setattr(run_store, "RUNS_DIR", folder / "runs")
        monkeypatch.setattr(run_queue, "enqueue_payload", self._solved)
        monkeypatch.setattr(run_queue, "find_queue_item", self.found.get)

    def _solved(self, payload: Any) -> Any:
        self.sent.append(payload)
        result = run_pypsa(payload.model, payload.scenario, payload.options)
        stored = run_store.store_run(payload.model, payload.scenario, payload.options, result, solved=run_choices.solved(payload.options))
        assert stored is not None
        item = SimpleNamespace(id=f"job{len(self.sent)}", status="done", run_name=stored["name"], error=None)
        self.found[item.id] = item
        return item, 1

    def save(self, *boxes: dict[str, Any], loop: dict[str, Any] | None = None) -> None:
        groups = [{"id": "one", "name": "One", "kind": "group"}, *([{"id": "loop", "name": "Loop", "kind": "loop", "loop": loop}] if loop else [])]
        answer = self.client.put("/api/flow", json={"sessionId": SID, "flow": {"id": "f", "name": "F", "groups": groups, "nodes": list(boxes)}})
        assert answer.status_code == 200, answer.text

    def ask(self, **body: Any) -> Any:
        return self.client.post("/api/flow/run", json={"sessionId": SID, **body})

    def run(self) -> dict[str, dict[str, Any]]:
        """Run until no box waits for a result, as a user presses Run again: the cache of every box, by its id."""
        for _ in range(10):
            answer = self.ask()
            assert answer.status_code == 200, answer.text
            if not answer.json()["waiting"] and not answer.json()["submittedJobs"]:
                break
        else:
            pytest.fail(f"it still waits: {answer.json()['waiting']}")
        return {n["id"]: n["cache"] for n in self.client.get("/api/flow", params={"session_id": SID}).json()["flow"]["nodes"]}

    def refused(self) -> str:
        """The message that refuses the Flow, the same for a dry run, with nothing queued."""
        run, dry = self.ask(), self.ask(dryRun=True)
        assert (run.status_code, dry.status_code) == (400, 400), (run.text, dry.text)
        assert run.json()["detail"] == dry.json()["detail"] and self.sent == []
        return str(run.json()["detail"])


@pytest.fixture()
def flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Flow:
    return Flow(tmp_path, monkeypatch)


def box(name: str, kind: str, parent: str | None = None, *, group: str = "one", feeds: list[dict[str, Any]] | None = None, **params: Any) -> dict[str, Any]:
    return {"id": name, "name": name, "kind": kind, "groupId": group, "parentId": parent, "params": params, "sideFeeds": feeds or []}


def edits(**change: Any) -> dict[str, Any]:
    return {"adjustments": [{"sheet": "generators", "op": "set", **change}]}


@dataclass(frozen=True)
class Box:
    """One thing a box can do. ``params`` of a box of ``kind`` above a solve; ``cost`` of that solve."""

    kind: str
    params: dict[str, Any]
    cost: float
    model: Model = field(default_factory=small)


BOXES: dict[str, Box] = {
    "base alone": Box("base", {}, TOTAL),
    "base with a window": Box("base", {"snapshotStart": 0, "snapshotEnd": 12}, 12 * 30 * COST),
    "edit sets": Box("edit", edits(column="marginal_cost", value=20), TOTAL + 10 * Q.sum()),
    "edit adds": Box("edit", edits(column="marginal_cost", op="add", value=2), TOTAL + 2 * Q.sum()),
    "edit multiplies": Box("edit", edits(column="p_nom", op="multiply", value=1.25), L.sum() * COST),
    "edit of a carrier": Box("edit", edits(column="p_nom", carrier="gas", value=50), L.sum() * COST),
    "carbon price": Box("policy", {"carbonPrice": 20}, TOTAL + Q.sum() * FACTOR * 20, emitting()),
    "carbon price by year": Box("policy", {"carbonPriceSchedule": [{"year": 2030, "price": 20}]}, TOTAL + Q.sum() * FACTOR * 20, emitting()),
    # 210 t leave 420 MWh to gas, the rest is lost load
    "CO2 cap": Box("policy", {"co2Cap": 210}, 420 * COST + (L.sum() - 420) * LOST, emitting()),
    "constraint": Box("policy", {"customDsl": "gen(gas) <= 420"}, 420 * COST + (L.sum() - 420) * LOST),
    "run options": Box("solve", {"options": {"loadSheddingCost": 200}}, TOTAL + (L - Q).sum() * 100),
}


def boxes_of(row: Box) -> list[dict[str, Any]]:
    if row.kind == "solve":
        return [box("base", "base"), box("solve", "solve", "base", **row.params)]
    if row.kind == "base":
        return [box("base", "base", **row.params), box("solve", "solve", "base")]
    return [box("base", "base"), box("top", row.kind, "base", **row.params), box("solve", "solve", "top")]


# ── 1: without a Flow ────────────────────────────────────────────────────────


def test_a_project_without_a_flow_runs_and_none_is_asked_for(flow: Flow) -> None:
    assert_allclose(flow.solve(small(), {})["runMeta"]["totalCost"], TOTAL, rtol=1e-9)
    assert flow.client.get("/api/flow", params={"session_id": SID}).json()["saved"] is False
    with mh.isolated(empty=True):
        assert_allclose(run_pypsa(small(), {}, {"enableLoadShedding": True, "loadSheddingCost": LOST})["runMeta"]["totalCost"], TOTAL, rtol=1e-9)


# ── 2: what a box needs ──────────────────────────────────────────────────────

NEEDS: dict[str, tuple[list[dict[str, Any]], str, str]] = {
    "edit, sheet": ([box("it", "edit", "base", adjustments=[{"column": "p_nom", "value": 1}])], "sheet", "Box editor > override 1"),
    "edit, column": ([box("it", "edit", "base", **edits(value=1))], "column", "Box editor > override 1"),
    "edit, value": ([box("it", "edit", "base", **edits(column="p_nom"))], "value", "Box editor > override 1"),
    "assumption": ([box("it", "edit", "base", **edits(column="p_nom", value="@assumption:size"))], "size", "Flow > Assumptions"),
    "extract, metric": ([box("run", "solve", "base"), box("it", "extract", "run", targetVar="x")], "the source metric", "Box editor > Extract"),
    "extract, name": ([box("run", "solve", "base"), box("it", "extract", "run", source="total_cost")], "the variable name", "Box editor > Extract"),
    "extract, KPI": ([box("run", "solve", "base"), box("it", "extract", "run", source="kpi", targetVar="x")], "the KPI name", "Box editor > Extract"),
    "carry, from": ([box("run", "solve", "base"), box("it", "feedback", "run", rules=[{"to": "p_nom"}])], "from", "Box editor > carry rule 1"),
    "carry, to": ([box("run", "solve", "base"), box("it", "feedback", "run", rules=[{"from": "p_nom_opt"}])], "to", "Box editor > carry rule 1"),
    "evaluate, limit": ([box("it", "evaluate", checks=[{"kind": "max_emissions"}])], "the limit in t", "Box editor > Automated checks"),
    # an input of a study that the run would ask for
    "run options": ([box("it", "solve", "base", options={"merchantConfig": {"enabled": True, "owner": "me"}})], "Where the price comes from", "merchantConfig.priceSource"),
}


@pytest.mark.parametrize("name", NEEDS)
def test_a_box_names_what_is_missing_before_anything_is_queued(flow: Flow, name: str) -> None:
    boxes, what, where = NEEDS[name]
    flow.open(small())
    flow.save(box("base", "base"), *boxes)
    said = flow.refused()
    assert what in said and where in said and (name == "assumption" or "it: " in said), said


IMPOSSIBLE: dict[str, tuple[dict[str, Any], tuple[str, ...]]] = {
    "sheet": ({"sheet": "turbines", "column": "p_nom", "value": 1}, ("no sheet 'turbines'", "p_nom")),
    "sheet without a row": ({"sheet": "links", "column": "p_nom", "value": 1}, ("links has no row", "p_nom")),
    "row": ({"column": "p_nom", "name": "h", "value": 1}, ("generators has no row 'h'", "p_nom")),
    "carrier": ({"column": "p_nom", "carrier": "gas, wind", "value": 1}, ("generators has no row with the carrier wind", "p_nom")),
    "multiply an empty cell": ({"column": "p_nom_max", "op": "multiply", "value": 2}, ("generators.p_nom_max has no number to multiply", " g.")),
    "add to an empty cell": ({"column": "p_nom_max", "op": "add", "value": 2}, ("generators.p_nom_max has no number to add", " g.")),
    "multiply by a word": ({"column": "p_nom", "op": "multiply", "value": "two"}, ("'two' is no number", "generators.p_nom")),
    "operation": ({"column": "p_nom", "op": "divide", "value": 2}, ("'divide', which is not one of set, multiply, add", "generators.p_nom")),
}


@pytest.mark.parametrize("name", IMPOSSIBLE)
def test_an_edit_that_can_change_nothing_is_refused_by_name(flow: Flow, name: str) -> None:
    change, words = IMPOSSIBLE[name]
    flow.open({**small(), "links": []})
    flow.save(box("base", "base"), box("it", "edit", "base", **edits(**change)), box("run", "solve", "it"))
    said = flow.refused()
    assert said.startswith("it: ") and all(w in said for w in words), said


def test_what_no_box_can_use_is_refused_with_the_box_and_the_field(flow: Flow) -> None:
    """Names that do not exist, words for numbers, boxes that read nothing and boxes that wait for one another: none is passed over."""
    flow.open(small())
    flow.save(box("base", "base"), box("it", "edit", "base", **edits(column="marginal_cost", value=5, carier="gas")), box("price", "policy", "it", carbonPrise=5, co2Cap="low"), box("run", "solve", "price"),
              box("read", "extract", "base", source="total_cost", targetVar="x", multiplier="two"), box("carry", "feedback", "run", rules=[{"from": "p_nom_opt", "to": "p_nim"}]),
              box("eval", "evaluate", sourceNodeIds=["gone"], socialWacc="low", checks=[{"kind": "cheap"}]))
    said = flow.refused()
    for part in ("it: override 1 has no field carier", "price: has no field carbonPrise", "price: co2Cap is 'low', which is no number", "read: multiplier is 'two'", "read: there is no solve box above it",
                 "carry: it carries results to the next pass of a loop, and it is in no loop", "writes into 'p_nim'", "eval: it collects gone", "eval: socialWacc is 'low'", "check 1 is 'cheap'"):
        assert part in said, (part, said)
    for change, words in (({"column": "marginal_kost", "value": 5}, "has no column 'marginal_kost'"), ({"column": "marginal_cost", "value": "cheap"}, "marginal_cost holds numbers, and 'cheap' is no number")):
        flow.save(box("base", "base"), box("it", "edit", "base", **edits(**change)), box("run", "solve", "it"))
        assert words in flow.refused()
    feed = [{"fromNodeId": "read", "varName": "x", "targetParam": "carbonPrice"}]
    flow.save(box("base", "base"), box("price", "policy", "base", feeds=feed), box("run", "solve", "price"), box("read", "extract", "run", source="total_cost", targetVar="x"))
    assert "wait for one another" in flow.refused()
    broken = flow.client.put("/api/flow", json={"sessionId": SID, "flow": {"groups": [{"id": "one"}], "nodes": [{**box("it", "edit"), "params": {"adjustments": ["x"]}}]}})
    assert broken.status_code == 400 and "adjustments must be a list of objects" in broken.json()["detail"]


def test_two_boxes_may_give_a_value_of_one_name(flow: Flow) -> None:
    """Each arrow brings the value of the box it comes from; a cost of lost load bound to a solve box is that of its run."""
    flow.open({**emitting(), "RAGNAROK_Assumptions": [{"key": "lost", "value": 200}]})
    at = lambda name: [{"fromNodeId": name, "varName": "x", "targetParam": "carbonPrice"}]  # noqa: E731
    flow.save(box("base", "base"), box("run", "solve", "base", assumptionBindings={"loadSheddingCost": "lost"}),
              box("low", "extract", "run", source="total_cost", targetVar="x", multiplier=0, offset=10), box("high", "extract", "run", source="total_cost", targetVar="x", multiplier=0, offset=20),
              box("cheap", "policy", "base", feeds=at("low")), box("a", "solve", "cheap"), box("dear", "policy", "base", feeds=at("high")), box("b", "solve", "dear"))
    cache = flow.run()
    assert_allclose([cache[i]["default"]["summary"]["total_cost"] for i in ("run", "a", "b")], [TOTAL + (L - Q).sum() * 100, *(TOTAL + Q.sum() * FACTOR * p for p in (10, 20))], rtol=1e-6)


def test_a_stored_flow_that_cannot_be_read_is_not_replaced(flow: Flow) -> None:
    flow.open(small())
    model_store.set_app_state(SID, {"ragnarok:flow:definition": "{broken"}, replace=False)
    assert "cannot be read" in flow.refused()
    assert model_store.get_app_state(SID)["ragnarok:flow:definition"] == "{broken"


def test_a_flow_is_not_run_while_the_experimental_functions_are_off(flow: Flow) -> None:
    flow.open(small())
    flow.save(box("base", "base"), box("one", "solve", "base"))
    model_store.set_app_state(SID, {"project_ragnarok_settings": '{"showExperimental": false}'}, replace=False)
    assert "Experimental functions" in flow.refused()


def test_a_loop_names_its_years(flow: Flow) -> None:
    flow.open(small())
    flow.save(box("base", "base"), box("it", "solve", "base", group="loop"), loop={"mode": "years", "years": []})
    assert "enter the years of the loop" in flow.refused()


@pytest.mark.parametrize(("key", "words"), [("metric", "the metric that has to settle"), ("tolerance", "the tolerance"), ("maxIterations", "the highest number of passes")])
def test_a_loop_until_a_metric_settles_names_what_it_needs(flow: Flow, key: str, words: str) -> None:
    flow.open(small())
    given = {"metric": "total_cost", "tolerance": 0.1, "maxIterations": 3}
    flow.save(box("base", "base"), box("it", "solve", "base", group="loop"), loop={"mode": "convergence", **{k: v for k, v in given.items() if k != key}})
    said = flow.refused()
    assert "Loop: enter " + words in said and "Loop stop rule" in said, said


# ── 3 and 4: the boxes with only their own values, and what they do ──────────


@pytest.mark.parametrize("name", BOXES)
def test_a_box_does_what_it_states_and_no_more(flow: Flow, name: str) -> None:
    row = BOXES[name]
    flow.open(row.model)
    flow.save(*boxes_of(row))
    planned = flow.client.post("/api/flow/plan", json={"sessionId": SID})
    assert planned.status_code == 200 and planned.json()["cachedCount"] == 0
    ended = flow.run()["solve"]["default"]
    assert ended["status"] == "done", ended
    assert_allclose(ended["summary"]["total_cost"], row.cost, rtol=1e-6)
    assert model_store.load_full_model(SID)["generators"] == row.model["generators"]  # the model of the project stays


def test_a_dry_run_solves_nothing_and_the_run_after_it_does(flow: Flow) -> None:
    flow.open(small())
    flow.save(*boxes_of(BOXES["edit sets"]))
    dry = flow.ask(dryRun=True)
    assert dry.status_code == 200 and dry.json()["submittedJobs"] == [] and flow.sent == []
    assert_allclose(flow.run()["solve"]["default"]["summary"]["total_cost"], BOXES["edit sets"].cost, rtol=1e-6)
    flow.run()
    assert len(flow.sent) == 1  # nothing changed, so nothing is solved again


@pytest.mark.parametrize(("metric", "expected"), [("total_cost", TOTAL), ("co2_emissions", Q.sum() * FACTOR), ("unserved_mwh", (L - Q).sum()), ("kpi", TOTAL)])
def test_an_extract_reads_the_run(flow: Flow, metric: str, expected: float) -> None:
    """value = raw x multiplier + offset"""
    flow.open(emitting())
    more = {"metric": "totalCost"} if metric == "kpi" else {}
    flow.save(box("base", "base"), box("run", "solve", "base"), box("it", "extract", "run", source=metric, targetVar="x", multiplier=2, offset=1, **more))
    assert_allclose(flow.run()["it"]["default"]["extracted"], 2 * expected + 1, rtol=1e-6)


# ── evaluate, on real results ────────────────────────────────────────────────


def test_an_evaluation_compares_the_runs_at_the_social_rate(flow: Flow) -> None:
    """C_soc = C + K (crf(s)/crf(r) - 1), so two investors with the same plant cost the same; plus the value of the emissions."""
    social = 0.03
    flow.open({**building(), "carriers": [{"name": "gas", "co2_emissions": FACTOR}]})
    flow.save(
        box("base", "base"), box("dear", "edit", "base", **edits(column="discount_rate", value=0.1)), box("cheap", "edit", "base", **edits(column="discount_rate", value=0.05)),
        box("a", "solve", "dear"), box("b", "solve", "cheap"),
        box("eval", "evaluate", sourceNodeIds=["a", "b"], socialWacc=social, carbonValuationPrice=7, checks=[{"kind": "optimal"}, {"kind": "zero_unserved"}, {"kind": "max_emissions", "limit": 1}]),
    )
    rows = {r["nodeId"]: r for r in flow.run()["eval"]["default"]["summary"]["rows"]}
    value = L.sum() * YEAR * FACTOR * 7
    for name, rate in (("a", 0.1), ("b", 0.05)):
        assert_allclose([rows[name][k] for k in ("totalCost", "socialCost", "emissionValue", "socialCostWithEmissions")], [built(rate), built(social), value, built(social) + value], rtol=1e-6)
        assert [c["passed"] for c in rows[name]["checks"]] == [True, True, False]  # solved, all served, above 1 t


def test_an_evaluation_with_nothing_stated_takes_every_solve_as_it_is(flow: Flow) -> None:
    flow.open(small())
    flow.save(box("base", "base"), box("run", "solve", "base"), box("eval", "evaluate"))
    row, = flow.run()["eval"]["default"]["summary"]["rows"]
    assert_allclose([row["totalCost"], row["socialCost"]], [TOTAL, TOTAL], rtol=1e-6)


# ── 5: values that one part hands to another ─────────────────────────────────


def test_the_price_of_a_cap_becomes_the_carbon_price_of_the_next_run(flow: Flow) -> None:
    """The cap binds, so a ton is worth (lost load - cost)/factor; a tenth of it is the price of the next policy."""
    dual = (LOST - COST) / FACTOR
    flow.open(emitting())
    flow.save(
        box("base", "base"), box("cap", "policy", "base", co2Cap=210), box("first", "solve", "cap"),
        box("price", "extract", "first", source="annual_budgets.dual", targetVar="p", multiplier=0.1),
        box("next", "policy", "base", feeds=[{"fromNodeId": "price", "varName": "p", "targetParam": "carbonPrice"}]), box("second", "solve", "next"),
    )
    cache = flow.run()
    assert_allclose(cache["price"]["default"]["extracted"], dual / 10, rtol=1e-6)
    assert_allclose(cache["second"]["default"]["summary"]["total_cost"], TOTAL + Q.sum() * FACTOR * dual / 10, rtol=1e-6)


@pytest.mark.parametrize("loop", [{"mode": "years", "years": [2030, 2035, 2040]}, {"mode": "convergence", "metric": "total_cost", "tolerance": 0, "maxIterations": 3}])
def test_a_loop_starts_each_pass_from_the_result_of_the_one_before(flow: Flow, loop: dict[str, Any]) -> None:
    """Half of the size is carried on: 40, 20, 10 MW."""
    flow.open(small())
    flow.save(box("base", "base"), box("run", "solve", "base", group="loop"), box("carry", "feedback", "run", group="loop", rules=[{"from": "p_nom_opt", "to": "p_nom", "damping": 0.5}]), loop=loop)
    passes = flow.run()["run"].values()
    size = SIZE * 0.5 ** np.arange(3)
    assert_allclose([p["summary"]["total_cost"] for p in passes], [np.minimum(L, s).sum() * COST + np.maximum(L - s, 0).sum() * LOST for s in size], rtol=1e-6)


def test_a_year_of_a_loop_is_solved_with_the_model_of_that_year(flow: Flow) -> None:
    """g (40 MW) is there until 2040. "late" is built in 2035 and serves the rest. In 2040 only "late" is left. The price of carbon is that of the year."""
    model = emitting()
    unit = model["generators"][0]
    model["generators"] = [{**unit, "build_year": 2030, "lifetime": 10}, {**unit, "name": "late", "build_year": 2035, "lifetime": 30}]
    flow.open(model)
    flow.save(box("base", "base"), box("price", "policy", "base", carbonPriceSchedule=[{"year": 2030, "price": 0}, {"year": 2035, "price": 10}, {"year": 2040, "price": 20}]),
              box("run", "solve", "price", group="loop"), loop={"mode": "years", "years": [2030, 2035, 2040]})
    cost = [p["summary"]["total_cost"] for p in flow.run()["run"].values()]
    assert_allclose(cost, [TOTAL, L.sum() * (COST + FACTOR * 10), TOTAL + Q.sum() * FACTOR * 20], rtol=1e-6)
    notes = " ".join(loop_of(flow)["notes"])
    assert all(w in notes for w in ("2030: not there by build_year and lifetime: late.", "2040: not there by build_year and lifetime: g.", "2035: the model has no snapshot of that year"))


def test_an_override_with_a_year_holds_in_that_pass_alone_and_the_snapshots_are_those_of_the_year(flow: Flow) -> None:
    """The first 12 hours (30 MW) are in 2030, the last 12 (50 MW) in 2031, where the size is 50 MW."""
    model = small()
    for sheet in ("snapshots", "loads-p_set"):
        model[sheet] = [{**r, "snapshot": r["snapshot"].replace("2030", "2031")} if i >= 12 else r for i, r in enumerate(model[sheet])]
    flow.open(model)
    flow.save(box("base", "base"), box("it", "edit", "base", **edits(column="p_nom", value=50, year=2031)), box("run", "solve", "it", group="loop"), loop={"mode": "years", "years": [2030, 2031]})
    assert_allclose([p["summary"]["total_cost"] for p in flow.run()["run"].values()], [12 * 30 * COST, 12 * 50 * COST], rtol=1e-6)
    assert [p.model["generators"][0]["p_nom"] for p in flow.sent] == [SIZE, 50]


def test_an_override_for_a_year_that_is_not_solved_is_refused(flow: Flow) -> None:
    flow.open(small())
    flow.save(box("base", "base"), box("it", "edit", "base", **edits(column="p_nom", value=50, year=2033)), box("run", "solve", "it", group="loop"), loop={"mode": "years", "years": [2030, 2031]})
    assert "it: override 1 is for 2033, but the years of the loop below it are 2030, 2031" in flow.refused()


def settling(flow: Flow, *, damping: float, offset: float, **stop: Any) -> dict[str, dict[str, Any]]:
    """A loop until the cost settles, which hands on ``damping`` x size + ``offset``. The caches, and what the run says of the loop."""
    flow.open(small())
    flow.save(box("base", "base"), box("run", "solve", "base", group="loop"),
              box("carry", "feedback", "run", group="loop", rules=[{"from": "p_nom_opt", "to": "p_nom", "damping": damping, "offset": offset}]),
              box("read", "extract", "run", source="total_cost", targetVar="x"), box("eval", "evaluate"),
              loop={"mode": "convergence", "metric": "total_cost", "tolerance": 0.01, "maxIterations": 4, **stop})
    return flow.run()


def test_the_boxes_that_wait_are_in_every_answer(flow: Flow) -> None:
    flow.open(small())
    flow.save(box("base", "base"), box("run", "solve", "base"), box("read", "extract", "run", source="total_cost", targetVar="x"))
    expected = [{"nodeId": "read", "name": "read", "iteration": "default", "waitsFor": ["run"]}]
    assert flow.client.post("/api/flow/plan", json={"sessionId": SID}).json()["waiting"] == []  # no run has left it yet
    ran = flow.ask().json()
    assert ran["waiting"] == expected
    flow.found["job1"].status, solved = "running", flow.found["job1"].status
    plans = [flow.client.get("/api/flow", params={"session_id": SID}).json()["plan"], flow.client.post("/api/flow/plan", json={"sessionId": SID}).json()]
    assert [p["waiting"] for p in plans] == [expected] * 2
    assert [{s["nodeId"]: s["waitsFor"] for s in p["steps"]} for p in plans] == [{"base": [], "run": [], "read": ["run"]}] * 2
    flow.found["job1"].status = solved
    flow.run()
    assert flow.client.get("/api/flow", params={"session_id": SID}).json()["plan"]["waiting"] == []


def loop_of(flow: Flow) -> dict[str, Any]:
    """What the plan and the run say of the loop: the same."""
    planned, ran = flow.client.post("/api/flow/plan", json={"sessionId": SID}).json()["loops"], flow.ask().json()["loops"]
    assert planned == ran and len(ran) == 1
    return ran[0]


def test_a_loop_stops_in_the_pass_in_which_the_metric_has_settled(flow: Flow) -> None:
    """The size is 40, then 50 and 50 MW: the cost of the third pass is that of the second, so the fourth is not solved."""
    cache = settling(flow, damping=0, offset=50)
    served = L.sum() * COST
    assert_allclose([p["summary"]["total_cost"] for p in cache["run"].values()], [TOTAL, served, served], rtol=1e-6)
    assert len(flow.sent) == 3 and list(cache["run"]) == list(cache["carry"]) == ["iter-1", "iter-2", "iter-3"]
    said = loop_of(flow)
    assert (said["passes"], said["converged"], said["change"]) == (3, True, 0) and "Converged after 3 passes" in said["message"]
    assert_allclose(cache["read"]["default"]["extracted"], served, rtol=1e-6)  # a reader outside the loop sees the last pass
    assert len(cache["eval"]["default"]["summary"]["rows"]) == 3


def test_a_loop_that_does_not_settle_says_so_in_its_result(flow: Flow) -> None:
    """40, 20, 10 MW: the change of the last pass is |C3 - C2| / C3."""
    cache = settling(flow, damping=0.5, offset=0, maxIterations=3)
    cost = [np.minimum(L, s).sum() * COST + np.maximum(L - s, 0).sum() * LOST for s in (20, 10)]
    said = loop_of(flow)
    assert (said["passes"], said["converged"]) == (3, False) and "Not converged after 3 pass(es), the highest number allowed" in said["message"]
    assert_allclose(said["change"], (cost[1] - cost[0]) / cost[1], rtol=1e-6)
    assert cache["eval"]["default"]["summary"]["loops"] == [said]


def test_a_metric_that_the_runs_do_not_have_is_named(flow: Flow) -> None:
    flow.open(small())
    flow.save(box("base", "base"), box("it", "solve", "base", group="loop"), loop={"mode": "convergence", "metric": "colour", "tolerance": 0.1, "maxIterations": 3})
    assert flow.ask().status_code == 200
    answer = flow.ask()
    assert answer.status_code == 400 and "the run of it has no 'colour'" in answer.json()["detail"] and len(flow.sent) == 1


def test_a_loop_carries_a_setting(flow: Flow) -> None:
    """The carbon price doubles from pass to pass, in place of the one of the policy box."""
    flow.open(emitting())
    flow.save(box("base", "base"), box("price", "policy", "base", carbonPrice=10), box("run", "solve", "price", group="loop"),
              box("carry", "feedback", "run", group="loop", rules=[{"from": "carbonPrice", "to": "carbonPrice", "damping": 2}]), loop={"mode": "years", "years": [2030, 2035, 2040]})
    costs = [p["summary"]["total_cost"] for p in flow.run()["run"].values()]
    assert_allclose(costs, [TOTAL + Q.sum() * FACTOR * p for p in (10, 20, 40)], rtol=1e-6)


def test_an_assumption_is_used_and_a_new_value_of_it_is_followed(flow: Flow) -> None:
    flow.open({**small(), "RAGNAROK_Assumptions": [{"key": "fuel", "value": 20}]})
    flow.save(*boxes_of(Box("edit", edits(column="marginal_cost", value="@assumption:fuel"), 0)))
    assert_allclose(flow.run()["solve"]["default"]["summary"]["total_cost"], TOTAL + 10 * Q.sum(), rtol=1e-6)
    model_store.merge_static_model(SID, {"RAGNAROK_Assumptions": [{"key": "fuel", "value": 30}]})
    assert_allclose(flow.run()["solve"]["default"]["summary"]["total_cost"], TOTAL + 20 * Q.sum(), rtol=1e-6)


def test_a_change_of_the_model_or_of_the_settings_makes_the_solves_that_use_it_stale(flow: Flow) -> None:
    """The box of "own" states its cost of lost load, so the setting is no input of it; the model is one of both."""
    flow.open(small())
    flow.save(box("base", "base"), box("run", "solve", "base"), box("own", "solve", "base", options={"loadSheddingCost": 300}), box("read", "extract", "run", source="total_cost", targetVar="x"))

    def stale() -> set[str]:
        seen = flow.client.get("/api/flow", params={"session_id": SID}).json()["plan"]["steps"]
        assert seen == flow.client.post("/api/flow/plan", json={"sessionId": SID}).json()["steps"]
        return {s["nodeId"] for s in seen if s["status"] == "stale"}

    flow.run()
    assert stale() == set()
    model_store.merge_static_model(SID, {"RAGNAROK_Assumptions": [{"key": "unused", "value": 1}]})
    assert stale() == set()
    model_store.set_app_state(SID, run_settings.apply(model_store.get_app_state(SID), {"loadSheddingCost": 200}, labels=HOURS), replace=True)
    assert stale() == {"run", "read"}
    lost = (L - Q).sum()
    assert_allclose(flow.run()["read"]["default"]["extracted"], TOTAL + 100 * lost, rtol=1e-6)
    assert len(flow.sent) == 3 and stale() == set()
    model_store.patch_sheet(SID, "generators", [{"op": "set", "row": 0, "column": "marginal_cost", "value": 20}])
    assert stale() == {"run", "own", "read"}
    cache = flow.run()
    assert_allclose([cache[n]["default"]["summary"]["total_cost"] for n in ("run", "own")], [20 * Q.sum() + 200 * lost, 20 * Q.sum() + 300 * lost], rtol=1e-6)


def test_the_discount_rate_of_the_project_is_that_of_a_solve_unless_a_box_states_one(flow: Flow) -> None:
    """Settings give 5 %, a policy box 10 %: the NPV of the owner is (M - a)/crf(r), M the margin of the year and a the capital charge of the sheet."""
    flow.open(small(YEAR, capital_cost=5000.0, lifetime=10), discountRate=0.05)
    flow.save(box("base", "base"), box("a", "solve", "base"), box("policy", "policy", "base", discountRate=0.1), box("b", "solve", "policy"))
    cache = flow.run()
    price = np.where(L > SIZE, LOST, COST)
    margin = (Q * (price - COST)).sum() * YEAR
    for name, rate in (("a", 0.05), ("b", 0.1)):
        stored = run_store.get_run(cache[name]["default"]["runName"])
        assert stored is not None
        assert_allclose(stored["result"]["companyFinance"]["companies"][0]["npv"], (margin - 5000 * SIZE) / crf(rate), rtol=1e-6)
    assert [p.options["loadSheddingCost"] for p in flow.sent] == [SHORT["loadSheddingCost"]] * 2


def test_one_solve_of_a_loop_hands_on_to_another_and_one_of_them_decides(flow: Flow) -> None:
    """a -> cost of lost load of b in the next pass: 200 instead of 100. The metric, a path in the result, is a number that has to be small itself: looked at in b alone and from the second pass on."""
    flow.open(small())
    carry = box("carry", "feedback", "a", group="loop", toNodeId="b", rules=[{"from": "runMeta.totalCost", "to": "options.loadSheddingCost", "damping": 0, "offset": 200}])
    stop = {"mode": "convergence", "measure": "value", "nodeIds": ["b"], "metric": "runMeta.totalCost", "tolerance": 1e9, "maxIterations": 4}
    flow.save(box("base", "base"), box("a", "solve", "base", group="loop"), box("b", "solve", "base", group="loop"), carry, loop=stop)
    cache = flow.run()
    cost = TOTAL + (L - Q).sum() * (200 - LOST)
    assert_allclose([p["summary"]["total_cost"] for p in cache["b"].values()], [TOTAL, cost], rtol=1e-6)
    assert [len(cache["a"]), loop_of(flow)["converged"], loop_of(flow)["change"]] == [2, True, pytest.approx(cost)]


def test_a_hand_over_that_has_no_place_is_refused(flow: Flow) -> None:
    flow.open(small())
    stop = {"mode": "convergence", "nodeIds": ["base"], "metric": "total_cost", "tolerance": 0, "maxIterations": 2}
    flow.save(box("base", "base"), box("run", "solve", "base", group="loop"), box("carry", "feedback", "run", group="loop", toNodeId="base", rules=[{"from": "run", "to": "p_nom"}]), loop=stop)
    said = flow.refused()
    for part in ("carry: it hands on to 'base', which is no solve box of its loop", "carries the name of the run into 'p_nom'", "Loop: its stop rule looks at base"):
        assert part in said, said
