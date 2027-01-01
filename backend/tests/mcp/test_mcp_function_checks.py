"""What the function checks of the run core, the model tools and the components hold, reached by an agent: through the MCP tool, as MCP calls it.

A tool goes to the app in this process, so its argument schema, the route and the answer are the real ones. The models are the day of
:mod:`backend.tests._component_checks`: one bus, one generator, one load, 24 hours. A refusal has the words of the app, in the preview and in the write.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from numpy.testing import assert_allclose

from backend.app import main
from backend.app.session import model_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.experimental import SETTINGS_KEY
from backend.run.engine.results import run_pypsa
from backend.tests._component_checks import (
    COST,
    DAY,
    ENERGY,
    SID,
    YEARS,
    Desk,
    Function,
    Rows,
    annuity,
    cost,
    one_day,
    open_desk,
    without,
)
from backend.tests.component.demand import test_function_checks as demand
from backend.tests.component.network import test_function_checks as network
from backend.tests.component.renewables import test_function_checks as renewables
from backend.tests.model import test_function_checks as tools
from backend.tests.run import test_function_checks as core

RATE = 0.08


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    """The desk of the function checks, with the MCP server wired to the same app and project."""
    opened = open_desk(tmp_path, monkeypatch)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://test", session_id=SID, timeout=60.0), transport=httpx.ASGITransport(app=main.app)))
    store = opened.store

    def with_the_users_switch(model: Rows, settings: dict[str, Any] | None = None, state: dict[str, Any] | None = None) -> None:
        """The person of this scratch project shows the experimental functions; an agent may not switch that on."""
        store(model, settings, {**(state or {}), SETTINGS_KEY: json.dumps({"showExperimental": True})})

    monkeypatch.setattr(opened, "store", with_the_users_switch)
    return opened


def call(tool: str, **arguments: Any) -> dict[str, Any]:
    """The answer of the tool, called by name so that MCP reads the arguments by its schema."""
    said = asyncio.run(server.mcp.call_tool(tool, arguments))
    blocks = said[0] if isinstance(said, tuple) else said
    return json.loads(getattr(blocks, "content", blocks)[0].text)


def refusal(tool: str, **arguments: Any) -> str:
    with pytest.raises(Exception) as stopped:
        call(tool, **arguments)
    text = str(stopped.value)
    assert "HTTP 4" in text, text
    return text


def solved(desk: Desk, **options: Any) -> dict[str, Any]:
    """The result of the run that ``submit_solve`` puts in the queue."""
    said = call("submit_solve", options=options, wait=False, confirm=True)
    assert said["status"] == "submitted", said
    sent = desk.sent[-1]
    return run_pypsa(sent.model, sent.scenario or {}, sent.options or {})


# ── a value left out ─────────────────────────────────────────────────────────

WINDOW = {"start": "2031-01-01", "end": "2031-01-01 11:00", "step_hours": 1}
SEASON = {"ratings": {"ab": {"summer": 25, "winter": 50}}, "summer_months": [6]}

#: case -> (tool, arguments, model, words of the refusal)
MISSING: dict[str, tuple[str, dict[str, Any], Callable[[], Rows], tuple[str, ...]]] = {
    "snap distance": ("snap_to_buses", {"sheet": "generators"}, tools._unplaced, ("bufferKm", "Model > Build")),
    "discount rate to fill": ("fill_discount_rate", {}, tools._overnight, ("discountRate", "Settings > Discount rate")),
    **{f"new window without {key}": ("retarget_snapshots", {k: v for k, v in WINDOW.items() if k != key}, one_day, (word, "Model > Time"))
       for key, word in (("start", "(start)"), ("end", "(end)"), ("step_hours", "stepHours"))},
    "number of clusters": ("cluster_network", {}, network.two_buses, ("nClusters", "Network > Reduction")),
    "number of clusters, HAC": ("cluster_network_hac", {}, network.two_buses, ("nClusters", "Network > Reduction")),
    "rating of a season": ("apply_seasonal_rating", {**SEASON, "ratings": {"ab": {"summer": None, "winter": 50}}}, network.two_buses, ("'ab'", "summer", "Network > Line rating")),
    "summer months": ("apply_seasonal_rating", {"ratings": SEASON["ratings"]}, network.two_buses, ("summerMonths", "Network > Line rating")),
    "warm start hours": ("add_plant", {"type": "ccgt", "spec": {
        "plantId": "p", "bus": "b", "pNom": 100, "gasPrice": 20, "committable": True, "startCostHot": 5, "startCostWarm": 9}}, one_day, ("startWarmAfterHours",)),
    "products of a chain": ("build_p2x_chain", {"spec": {**{k: v for k, v in demand.CHAIN.items() if k != "products"}, "bus": "b"}}, one_day, ("products",)),
}


@pytest.mark.parametrize("name", MISSING)
def test_2_a_tool_says_what_is_missing_and_where_it_is_entered(desk: Desk, name: str) -> None:
    tool, arguments, model, words = MISSING[name]
    desk.store(model())
    before = desk.model()
    preview, write = refusal(tool, **arguments), refusal(tool, **arguments, confirm=True)
    assert preview == write
    assert not [w for w in words if w not in write], write
    assert desk.model() == before


def _curve() -> Rows:
    return one_day(**{"generators-marginal_cost-pw": [tools.CURVE[0], {"name": "g", "p_pu": 0.5}, tools.CURVE[2]]})


def _run_cases() -> list[Any]:
    """Every required value of a run in the tables of the function checks, and the refusals that have no row there."""
    rows = [(f"{name}-{key}", *without(f, key), f.required[key]) for table in (core.FUNCTIONS, demand.FUNCTIONS) for name, f in table.items() for key in f.required]
    rows += [("a cost curve with an empty cell", _curve(), {}, ("generators-marginal_cost-pw", "marginal_cost")),
             ("an outage study without a rating", network.ring(None, alone=True), {"contingencyConfig": {"enabled": True}}, ("s_nom", "lines"))]
    return [pytest.param(model, options, words, id=name) for name, model, options, words in rows]


@pytest.mark.parametrize(("model", "options", "words"), _run_cases())
def test_2_a_run_that_cannot_start_is_refused_to_an_agent_too(desk: Desk, model: Rows, options: dict[str, Any], words: tuple[str, ...]) -> None:
    """``validate_model`` says it before, ``submit_solve`` and its dry run refuse with the same words, and nothing is queued."""
    desk.store(model)
    checked = call("validate_model", options=options)
    run, dry = (refusal("submit_solve", options=o, confirm=True) for o in (options, {**options, "dryRun": True}))
    assert not checked["valid"]
    for said in (" ".join(checked["errors"]), run, dry):
        assert not [w for w in words if w.lower() not in said.lower()], said
    assert not desk.sent


def test_5_a_stored_matching_without_its_period_stops_the_run_of_an_agent(desk: Desk) -> None:
    desk.store(demand._green(demand.HALVES[0]), state={"ragnarok:p2x:rfnbo": json.dumps({**demand.GREEN, "temporal": None})})
    assert "temporal" in refusal("submit_solve", confirm=True)


def test_2_a_place_that_is_not_ready_says_where_the_value_is_entered(desk: Desk) -> None:
    desk.store(renewables.on_the_map())
    potential = renewables.upload(desk)
    said = refusal("apply_siting_potential", potential_id=potential["id"], confirm=True)
    assert "Still missing" in said and "Siting" in said, said
    assert not call("apply_siting_potential", potential_id=potential["id"])["canApply"]


# ── what the tools write and answer ──────────────────────────────────────────


def test_4_the_values_an_agent_gives_are_written(desk: Desk) -> None:
    desk.store(tools._unplaced())
    assert call("snap_to_buses", sheet="generators", buffer_km=6, confirm=True)["changedCells"] == 1
    assert desk.model()["generators"][0]["bus"] == "b"
    desk.store(tools._overnight())
    call("fill_discount_rate", discount_rate=RATE, confirm=True)
    assert desk.model()["generators"][0]["discount_rate"] == RATE
    desk.store(one_day())
    assert call("retarget_snapshots", **WINDOW)["status"] == "preview" and len(desk.model()["snapshots"]) == 24
    assert call("retarget_snapshots", **WINDOW, confirm=True)["snapshots"] == 12
    desk.store(network.two_buses())
    assert call("apply_seasonal_rating", **SEASON)["status"] == "preview"
    assert call("apply_seasonal_rating", **SEASON, confirm=True)["lines"] == ["ab"]
    assert call("cluster_network", n_clusters=1, method="kmeans", confirm=True)["after"]["buses"] == 1


def test_4_a_turbine_without_a_lifetime_has_no_end(desk: Desk) -> None:
    """cost = K * r * 80 MW * (24 / 8760) + fuel / eta * E."""
    desk.store(tools._dear())
    call("add_conversion", template_id="ccgt", anchor_bus="b", extendable=True, discount_rate=RATE, values={"capitalCost": 50_000, "fuelCost": 20, "efficiency": 0.5}, confirm=True)
    assert_allclose(cost(solved(desk)), 50_000 * annuity(RATE, float("inf")) * DAY * YEARS + 40 * ENERGY, rtol=1e-6)


def test_4_the_best_lag_has_the_hours_it_rests_on(desk: Desk) -> None:
    """C is A an hour later."""
    desk.store(renewables.on_the_map())
    kept = renewables.dataset(desk).json()["id"]
    best = call("siting_lagged_correlation", dataset_id=kept, site="A", others=["C"], max_lag_hours=21)["best"]["C"]
    assert (best["lagHours"], best["overlapHours"]) == (1, 23)


def test_4_a_carrier_of_both_models_is_merged_once(desk: Desk) -> None:
    second = {**one_day(), "buses": [{"name": "b2", "carrier": "AC"}], "generators": [{"name": "g2", "bus": "b2", "carrier": "gas", "p_nom": 100, "marginal_cost": 30}],
              "loads": [{"name": "l2", "bus": "b2", "p_set": 10}], "loads-p_set": []}
    model_store.save_model("other", second, filename="other")
    desk.store(one_day())
    assert call("merge_models", other_session_id="other")["result"]["after"]["buses"] == 2
    call("merge_models", other_session_id="other", confirm=True)
    assert sorted(c["name"] for c in desk.model()["carriers"]) == ["AC", "gas"]
    assert_allclose(cost(solved(desk)), COST * ENERGY + 30 * 240, rtol=1e-9)
    model_store.save_model("other", {**second, "carriers": [{"name": "AC"}, {"name": "gas", "co2_emissions": 0.2}]}, filename="other")
    desk.store(one_day())
    said = refusal("merge_models", other_session_id="other")
    assert "gas: co2_emissions" in said and "componentsToSkip" in said, said


@pytest.mark.parametrize("name", ["near-optimal", "losses on a line that loses little"])
def test_4_a_run_of_an_agent_has_the_numbers_of_the_formula(desk: Desk, name: str) -> None:
    f: Function = {**core.FUNCTIONS, **network.FUNCTIONS}[name]
    desk.store(f.model())
    f.formula(solved(desk, **f.options))


def test_4_a_model_without_lines_can_be_analysed(desk: Desk) -> None:
    desk.store(one_day())
    assert [s["buses"] for s in call("network_analysis")["subNetworks"]] == [["b"]]


def test_4_the_written_problem_has_the_rating_of_the_run(desk: Desk) -> None:
    """The loss of the line may reach what its secant asks for at 50 MW: 0.02 * 50 = 1 MW, and not the 0.25 MW it is."""
    desk.store(network.two_buses())
    said = call("export_lp", file_name="day.lp", options={"transmissionLosses": True})
    text = Path(said["path"]).read_text(encoding="utf-8")
    bounds = {float(limit) for limit in re.findall(r"^c\d+:\n\+1\.0 x\d+\n<= ([\d.]+)$", text, re.MULTILINE)}
    assert 1.0 in bounds and 0.25 not in bounds, bounds


def test_4_the_build_tools_say_what_they_did_not_do(desk: Desk) -> None:
    desk.store(one_day())
    assert "name is blank" in call("add_bus", name="", confirm=True)["error"]
    assert "marginal_cots" in call("set_component", component="Generator", name="g", attributes={"marginal_cots": 5}, confirm=True)["note"]
    assert call("remove_component", component="Generator", names=["g", "gone"], confirm=True) == {"deleted": 1, "notFound": ["gone"]}


def test_2_a_time_step_listed_twice_is_refused() -> None:
    from backend.mcp.tools.model import temporal

    said = asyncio.run(temporal.set_snapshots(snapshots=["2030-01-01", "2030-01-01"], confirm=True))
    assert "more than once" in said["error"]
