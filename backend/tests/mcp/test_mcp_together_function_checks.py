"""Function check 6 (docs/plan-values-cleanup.md) reached by an agent: the combinations of
:mod:`backend.tests.interaction.test_function_checks_together`, sent through the MCP tools to the app in this process.
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from backend.app import main
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.experimental import CONTROLS_KEY, SETTINGS_KEY
from backend.run.engine.results import run_pypsa
from backend.tests._component_checks import SID, Desk, Rows, open_desk, reason
from backend.tests.interaction import test_function_checks_together as together
from backend.tests.mcp.test_mcp_function_checks import call, refusal

PAIRS, ALL_ON = together.PAIRS, together.PAIRS["all on"]
CLIENT = Config(api_base="http://test", session_id=SID, timeout=60.0)


@pytest.fixture(scope="module")
def _one_desk(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Desk]:
    """A desk with the MCP server wired to the same app and project."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
        patch.setattr(server, "_client", RagnarokClient(CLIENT, transport=httpx.ASGITransport(app=main.app)))
        yield open_desk(tmp_path_factory.mktemp("together"), patch)


@pytest.fixture()
def desk(_one_desk: Desk) -> Desk:
    _one_desk.sent.clear()
    return _one_desk


def store(desk: Desk, model: Rows, experimental: bool = True, **settings: Any) -> None:
    """The project, with the switch of the experimental functions where the person left it."""
    desk.store(model, settings, {SETTINGS_KEY: json.dumps({"showExperimental": experimental})})


def submit(options: dict[str, Any], scenario: dict[str, Any], dry: bool = False) -> dict[str, Any]:
    return call("submit_solve", options={**options, **({"dryRun": True} if dry else {})}, scenario=scenario, wait=False, confirm=True)


# ── 3: errors in combination ─────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["all on", "two years and a limit in one of them"])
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


# ── 4: entered with the tools ────────────────────────────────────────────────


def test_all_on_entered_with_the_tools(desk: Desk) -> None:
    """The model of ``all on``, each input by the tool that carries it. The plant takes the discount rate of the Settings."""
    store(desk, together.bare(), discountRate=together.RATE)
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
    assert submit({}, {}, dry=True)["status"] == "checked" and not desk.sent
    said = submit({}, {})
    assert said["status"] == "submitted", said
    sent = desk.sent[-1]
    together._all_of_it(run_pypsa(sent.model, sent.scenario or {}, sent.options or {}))


def test_a_flow_box_of_the_tool_edits_the_price_that_the_fuel_module_reads(desk: Desk) -> None:
    store(desk, together._fuelled(), carbonPrice=together.CARBON)
    call("save_flow", flow=together._flow(20), confirm=True)
    call("run_flow", confirm=True)
    assert [c["fuel_cost_thermal"] for c in desk.sent[-1].model["carriers"] if c["name"] == "gas"] == [20]


# ── 5: the switch of the experimental functions ──────────────────────────────


def test_a_combined_run_with_an_experimental_function_is_refused_by_name_while_the_switch_is_off(desk: Desk) -> None:
    """``all on`` uses two: the shiftable demand, and the variable O&M of a sheet. Stated by the run or saved in the project, sent as a run or as a dry run. Without it the rest runs;
    with the switch on all of it does, and the answer says what is experimental."""
    model, options, scenario = ALL_ON.run()
    store(desk, model, experimental=False)
    of_the_app = reason(desk.submit(options, scenario))
    assert not together.named(together.BY_NAME, of_the_app), of_the_app
    for dry in (False, True):
        said = submit(options, scenario, dry)
        assert said["status"] == "disabled" and said["detail"] == of_the_app and sorted(said["features"]) == ["Flexible demand", "Fuel costs and fuel contracts"], said
    checked = call("validate_model", options=options, scenario=scenario)
    assert not checked["valid"] and of_the_app in checked["errors"]
    saved = {"scenario": {"demandResponseConfig": options.pop("demandResponseConfig")}}
    desk.store(model, None, {SETTINGS_KEY: json.dumps({"showExperimental": False}), CONTROLS_KEY: json.dumps(saved)})
    said = submit(options, scenario)
    assert said["status"] == "disabled" and said["detail"] == of_the_app and said["savedOptions"] == ["demandResponseConfig"], said
    assert not desk.sent
    store(desk, {k: v for k, v in model.items() if k != "RAGNAROK_VariableOM"}, experimental=False)
    said = submit({**options, "demandResponseConfig": {"enabled": False}}, scenario)
    assert said["status"] == "submitted" and "experimental" not in said, said
    store(desk, model)
    said = submit({**options, **saved["scenario"]}, scenario)
    assert said["status"] == "submitted" and "Flexible demand" in said["experimentalWarning"], said
