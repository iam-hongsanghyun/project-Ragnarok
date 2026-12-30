"""Function check 6 (docs/plan-values-cleanup.md) reached by an agent: the combinations of
:mod:`backend.tests.interaction.test_function_checks_together`, sent through the MCP tools to the app in this process.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from numpy.testing import assert_allclose

from backend.app import main
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.experimental import CONTROLS_KEY, SETTINGS_KEY
from backend.run.engine.results import run_pypsa
from backend.tests._component_checks import ENERGY, SID, Desk, Rows, cost, open_desk, reason
from backend.tests.interaction import test_function_checks_together as together
from backend.tests.mcp.test_mcp_function_checks import call, refusal

PAIRS, ALL_ON = together.PAIRS, together.PAIRS["all on"]
CLIENT = Config(api_base="http://test", session_id=SID, timeout=60.0)


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    """A desk with the MCP server wired to the same app and project."""
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    monkeypatch.setattr(server, "_client", RagnarokClient(CLIENT, transport=httpx.ASGITransport(app=main.app)))
    return open_desk(tmp_path, monkeypatch)


def store(desk: Desk, model: Rows, experimental: bool = True, **settings: Any) -> None:
    """The project, with the switch of the experimental functions where the person left it."""
    desk.store(model, settings, {SETTINGS_KEY: json.dumps({"showExperimental": experimental})})


def submit(options: dict[str, Any], scenario: dict[str, Any], dry: bool = False) -> dict[str, Any]:
    return call("submit_solve", options={**options, **({"dryRun": True} if dry else {})}, scenario=scenario, wait=False, confirm=True)


def solve_sent(desk: Desk) -> dict[str, Any]:
    sent = desk.sent[-1]
    return run_pypsa(sent.model, sent.scenario or {}, sent.options or {})


# ── 1 and 2: the relations ───────────────────────────────────────────────────


@pytest.mark.parametrize("name", PAIRS)
def test_a_combination_sent_by_the_tool_keeps_its_relations(desk: Desk, name: str) -> None:
    model, options, scenario = PAIRS[name].run()
    store(desk, model)
    checked = submit(options, scenario, dry=True)
    assert checked["status"] == "checked" and not desk.sent, checked
    assert submit(options, scenario)["status"] == "submitted"
    PAIRS[name].formula(solve_sent(desk))


def test_the_tool_builds_a_model_whose_only_cost_is_the_carbon_price(desk: Desk) -> None:
    """cost = carbon price * t per MWh of power * E."""
    model, options, scenario = PAIRS["fuel, efficiency and carbon price"].run({"options.fuelCosts": {"enabled": False}})
    store(desk, model)
    submit(options, scenario)
    assert_allclose(cost(solve_sent(desk)), together.CARBON * together.RATIO * ENERGY, rtol=1e-6)


# ── 3: errors in combination ─────────────────────────────────────────────────


@pytest.mark.parametrize("name", PAIRS)
def test_every_missing_value_is_said_at_once_with_the_text_of_the_app(desk: Desk, name: str) -> None:
    """The run, the dry run and the check before it."""
    pair = PAIRS[name]
    model, options, scenario = pair.run(dict.fromkeys(pair.required))
    store(desk, model)
    of_the_app = reason(desk.submit(options, scenario))
    for dry in (False, True):
        said = refusal("submit_solve", options={**options, "dryRun": dry}, scenario=scenario, wait=False, confirm=True)
        assert of_the_app in said or json.dumps(of_the_app)[1:-1] in said, said
    checked = call("validate_model", options=options, scenario=scenario)
    for path, lack in pair.required.items():
        assert not together.named(lack, of_the_app), (path, of_the_app)
        assert not together.named(lack, " ".join(checked["errors"])), (path, checked["errors"])
    assert not checked["valid"] and not desk.sent


@pytest.mark.parametrize(("name", "path"), together.LACKING)
def test_one_missing_value_is_named_and_not_asked_for_while_its_module_is_off(desk: Desk, name: str, path: str) -> None:
    lack = PAIRS[name].required[path]
    model, options, scenario = PAIRS[name].run({path: None})
    store(desk, model)
    said = refusal("submit_solve", options=options, scenario=scenario, wait=False, confirm=True)
    assert not together.named(lack, said), said
    model, options, scenario = PAIRS[name].run({path: None, **lack.off})
    store(desk, model)
    assert submit(options, scenario, dry=True)["status"] == "checked"


# ── 4: entered with the tools ────────────────────────────────────────────────


def test_all_on_entered_with_the_tools(desk: Desk) -> None:
    """The model of ``all on``, each input by the tool that carries it. The plant takes the discount rate of the Settings."""
    bare = together._everything()
    bare["generators"] = bare["generators"][:2]
    bare["carriers"] = [{k: v for k, v in c.items() if k != "fuel_cost_thermal"} for c in bare["carriers"] if c["name"] != "new"]
    store(desk, {k: v for k, v in bare.items() if k != together.OML}, discountRate=together.RATE)
    for tool, arguments in (
        ("set_run_settings", {"values": {"loadShedding": True, "loadSheddingCost": together.VOLL, "transmissionLosses": True, "carbonPrice": together.CARBON,
                                         "reserveConfig": together.ALL["reserveConfig"], "constraints": together.LEAST["constraints"]}}),
        ("apply_demand_response", {"config": together.ALL["demandResponseConfig"]}),
        ("set_vom", {"component": "Generator", "name": "g", "vom": together.VOM}),
        ("set_fuel_price", {"carrier": "gas", "price": together.FUEL, "unit": "MWh_th"}),
        ("add_plant", {"type": "generator", "spec": {"plantId": "new", "bus": "b", "carrier": "new", "extendable": True, "pNomMax": 100, "capitalCost": together.PRICE,
                                                     "marginalCost": together.PEAK, "lifetime": together.LIFE}}),
    ):
        said = call(tool, **arguments, confirm=True)
        assert said.get("status") not in ("disabled", "preview") and "error" not in said, said
    assert submit({}, {})["status"] == "submitted"
    together._all_of_it(solve_sent(desk))


def test_a_flow_box_of_the_tool_edits_the_price_that_the_fuel_module_reads(desk: Desk) -> None:
    store(desk, together._fuelled(), carbonPrice=together.CARBON)
    call("save_flow", flow=together._flow(20), confirm=True)
    call("run_flow", confirm=True)
    price = (20 + together.CARBON * together.CO2) / together.ETA + together.VOM
    assert_allclose(cost(solve_sent(desk)), price * ENERGY, rtol=1e-6)


# ── 5: the switch of the experimental functions ──────────────────────────────


def test_a_combined_run_with_an_experimental_function_is_refused_by_name_while_the_switch_is_off(desk: Desk) -> None:
    """``all on`` uses one: the shiftable demand. Stated by the run or saved in the project, sent as a run or as a dry run."""
    model, options, scenario = ALL_ON.run()
    store(desk, model, experimental=False)
    for dry in (False, True):
        said = submit(options, scenario, dry)
        assert said["status"] == "disabled" and "demandResponseConfig" in said["detail"] and said["howToEnable"], said
        assert said["features"] == ["Flexible demand"], said
    saved = {"scenario": {"demandResponseConfig": options.pop("demandResponseConfig")}}
    desk.store(model, None, {SETTINGS_KEY: json.dumps({"showExperimental": False}), CONTROLS_KEY: json.dumps(saved)})
    for dry in (False, True):
        said = submit(options, scenario, dry)
        assert said["status"] == "disabled" and said["savedOptions"] == ["demandResponseConfig"], said
    assert not desk.sent


def test_with_the_switch_on_it_runs_and_says_that_it_is_experimental(desk: Desk) -> None:
    model, options, scenario = ALL_ON.run()
    store(desk, model)
    said = submit(options, scenario)
    assert said["status"] == "submitted" and "Flexible demand" in said["experimentalWarning"], said
    together._all_of_it(solve_sent(desk))


def test_the_rest_of_the_combination_runs_while_the_switch_is_off(desk: Desk) -> None:
    model, options, scenario = ALL_ON.run({"options.demandResponseConfig": {"enabled": False}})
    store(desk, model, experimental=False)
    said = submit(options, scenario)
    assert said["status"] == "submitted" and "experimental" not in said, said


def test_a_saved_project_with_an_experimental_function_still_runs_from_the_screen(desk: Desk) -> None:
    """docs/plan-experimental.md: the switch hides on the screen and stops agents; a project that uses the function already keeps running."""
    model, options, scenario = ALL_ON.run()
    store(desk, model, experimental=False)
    assert desk.dry_run(options, scenario).status_code == 200
    together._all_of_it(desk.solve(options, scenario))
