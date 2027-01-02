"""An agent's run uses the project's settings as the screen's run does, and can read and set every one of them."""
from __future__ import annotations

import json
import re

import pytest
from fastapi import HTTPException

from backend.app.project_settings import module_configs
from backend.mcp.tools.analysis import studies as study_tools
from backend.paths import REPO_ROOT
from backend.run.queue.options import reference as ref
from backend.run.scenarios import presets as sp
from backend.run.scenarios import run_settings as rs

ROOT = REPO_ROOT
SRC = ROOT / "frontend" / "Ragnarok_default" / "src"
needs_frontend = pytest.mark.skipif(not SRC.is_dir(), reason="frontend sources not in this checkout")

VALUES = {
    "solverName": "highs", "crossover": "off", "fixedLimitsAsBounds": True, "transmissionLosses": True, "linearizedUnitCommitment": True, "committableBigM": 5000,
    "cycleBasisMethod": "paton", "computeInfeasibilities": True, "twoStage": True, "adequacyReadout": False, "flexDemandFixed": True,
    "riskPreference": {"alpha": 0.9, "omega": 0.25},
    "iterativeExpansion": {"enabled": True, "maxIterations": 4, "links": [{"link": "dc", "unitSize": 500, "threshold": 0.3}]},
    "cofiringConfig": {"enabled": True, "maxShare": 0.3},
    "piecewiseOptions": [{"component": "Generator", "attribute": "marginal_cost", "method": "lp"}],
}


def _interface(rel: str, name: str) -> set[str]:
    body = re.search(rf"export interface {name}\b[^{{]*\{{(.*?)\n\}}", (SRC / rel).read_text(encoding="utf-8"), re.DOTALL)
    assert body, name
    return set(re.findall(r"^  (\w+)\??:", body.group(1), re.MULTILINE))


@needs_frontend
def test_every_screen_setting_can_be_read_and_set_by_an_agent() -> None:
    # showExperimental is a user-only Settings approval gate that agents must not toggle themselves.
    screen = _interface("app/project_settings/logic/types.ts", "AppSettings") - {"advancedSolve", "limits", "thresholds", "showExperimental"}
    assert screen <= set(rs._SETTINGS_FIELDS.values()) | set(module_configs.every())
    assert _interface("app/project_settings/logic/advancedSolve.ts", "AdvancedSolveOptions") == set(rs.advanced_fields())
    assert set(rs.advanced_fields()) | set(rs._SETTINGS_FIELDS) <= set(rs.by_key())


def test_settings_tool_text_names_every_setting() -> None:
    text = next(line for line in (ROOT / "backend/mcp/tools/run/run_settings.py").read_text(encoding="utf-8").splitlines()
                if "run settings as one table" in line)
    missing = [k for k in rs.by_key() if not re.search(rf"\b{k}\b", text.replace("windowStart/windowEnd", "windowStart windowEnd"))]
    assert not missing


def test_advanced_settings_round_trip_and_reach_a_run() -> None:
    state = rs.apply({}, VALUES)
    read = rs.read(state)
    assert all(read[k] == v for k, v in VALUES.items() if not isinstance(v, dict))
    options = rs.payload_defaults(state)[1]
    assert "solverName" not in options and "advancedSolve" not in options  # highs is the default, as the screen sends it
    assert options["crossover"] == "off" and options["fixedLimitsAsBounds"] is True
    assert "fixedLimitsAsBounds" not in rs.payload_defaults(rs.apply(state, {"fixedLimitsAsBounds": False}))[1]
    assert options["twoStage"] == {"enabled": True}
    assert options["riskPreference"] == {"alpha": 0.9, "omega": 0.25}
    assert options["iterativeExpansion"]["maxIterations"] == 4 and options["iterativeExpansion"]["msqThreshold"] == 0.05
    assert options["iterativeExpansion"]["linkUnitSize"] == {"dc": 500} and options["iterativeExpansion"]["linkThreshold"] == {"dc": 0.3}
    assert options["cofiringConfig"]["maxShare"] == 0.3
    assert set(options) >= set(rs.advanced_fields()) - {"solverName"}
    # the workbook sheet carries them too
    again = rs.read(rs.apply({}, rs.from_rows(rs.sheet_rows(state))))
    assert {k: again[k] for k in VALUES} == {k: read[k] for k in VALUES}


def test_an_empty_object_switches_a_setting_off_and_bad_ones_are_refused() -> None:
    state = rs.apply(rs.apply({}, VALUES), {"riskPreference": {}, "piecewiseOptions": [], "twoStage": False, "committableBigM": 0})
    options = rs.payload_defaults(state)[1]
    assert not {"riskPreference", "piecewiseOptions", "twoStage", "committableBigM"} & set(options)
    for bad in ({"riskPreference": {"beta": 1}}, {"riskPreference": {"alpha": 7}}, {"riskPreference": "{"},
                {"solverName": "nonsense"}, {"iterativeExpansion": {"maxIterations": 4}}, {"riskPreference": {"alpha": 0.9}}, {"piecewiseOptions": {"component": "Generator"}}):
        with pytest.raises(HTTPException) as err:
            rs.apply({}, bad)
        assert err.value.status_code == 400, bad


def test_a_saved_scenario_resolves_with_the_projects_solver_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.session import model_store
    from backend.run.scenarios import routes as scenario_routes

    state = rs.apply({}, {"solverType": "hipo", "solverThreads": 8, "transmissionLosses": True})
    model = {"snapshots": [{"name": "2030-01-01 00:00"}], "RAGNAROK_Scenarios": sp.upsert_scenario({}, "s", {"label": "S"}, activate=True)[0]}
    monkeypatch.setattr(model_store, "load_full_model", lambda sid: model)
    monkeypatch.setattr(model_store, "get_app_state", lambda sid: state)
    options = scenario_routes.resolve(scenario_routes.ResolveBody(scenarioId="s"))["options"]
    assert (options["solverType"], options["solverThreads"], options["transmissionLosses"]) == ("hipo", 8, True)
    stated = scenario_routes.resolve(scenario_routes.ResolveBody(scenarioId="s", uiOptions={"solverType": "ipm"}))["options"]
    assert stated["solverType"] == "ipm" and stated["solverThreads"] == 8
    monkeypatch.setattr(model_store, "get_app_state", lambda sid: None)
    assert scenario_routes.resolve(scenario_routes.ResolveBody(scenarioId="s"))["options"]["solverType"] == "auto"


def test_every_registered_backend_and_its_settings_are_documented() -> None:
    from backend.run.engine.engines import available_backends

    names = [b["name"] for b in available_backends()]
    allowed = next(e for e in ref.all_entries() if e.path == "options.backend").allowed
    assert set(names) <= set(allowed)


#: Result keys read with another tool than get_study_result.
_OTHER_TOOLS = {
    "summary", "narrative", "runMeta", "outputs", "rawSheets", "assetDetails", "metricDefinitions", "statistics", "pluginAnalytics",
    "dispatchSeries", "curtailmentSeries", "storageSocSeries", "generatorDispatchSeries", "systemPriceSeries", "systemEmissionsSeries",
    "storageSeries", "nodalPriceSeries", "carrierMix", "generatorEnergy", "dispatchByUnit", "costBreakdown", "nodalBalance", "lineLoading", "meritOrder",
    "co2Shadow", "generatorEconomics", "appliedConstraints", "energyBalance",
}


@needs_frontend
def test_every_result_the_screen_shows_is_readable_by_an_agent() -> None:
    shown = _interface("app/types/index.ts", "RunResults")
    listed = {k for s in study_tools.STUDIES for k in s["resultKeys"]}
    assert not shown - listed - _OTHER_TOOLS


def test_every_run_mode_block_and_table_can_be_set_directly() -> None:
    """The screen keeps a block per mode and study in the live scenario; an agent sets each of them by name."""
    assert set(rs.run_modes.mode_keys()) | {"rollingConfig"} == set(sp.config_blocks())
    assert set(rs.run_modes.mode_keys()) <= set(rs.by_key())
    controls = {"window": {"snapshotStart", "snapshotEnd", "snapshotWeight"}, "rolling": {"rollingConfig"}}
    from backend.mcp.tools.run import live

    settable = set(rs.by_key()) | {"enableLoadShedding"} | set().union(*controls.values())  # window: windowStart / windowEnd; weight is always 1
    assert set(live.FIELDS) <= settable


def test_constraints_schedule_and_owner_reach_a_run_and_go_back() -> None:
    state = rs.apply({}, {
        "constraints": [{"metric": "co2_cap", "value": 0.2}, {"metric": "carrier_max_share", "carrier": "gas", "value": 40, "enabled": False}],
        "carbonPriceSchedule": [{"year": 2035, "price": 60}, {"year": 2030, "price": 30}], "ownerColumn": "company", "rollingTerminalSocPenalty": 12,
        "samplingConfig": {"enabled": True, "mode": "count", "blockSize": 1, "blockCount": 2},
    })
    scenario, options = rs.payload_defaults(state)
    assert [(c["metric"], c["unit"]) for c in scenario["constraints"]] == [("co2_cap", "tCO2/MWh")]  # the row that is off stays in the table only
    assert len(rs.read(state)["constraints"]) == 2
    assert options["carbonPriceSchedule"][0] == {"year": 2030, "price": 30}
    assert options["ownerColumn"] == "company" and options["samplingConfig"]["blockCount"] == 2
    assert options["rollingConfig"]["terminalSocPenalty"] == 12
    back = rs.read(rs.apply(state, {}, reset=["constraints", "carbonPriceSchedule", "ownerColumn", "rollingTerminalSocPenalty", "samplingConfig"]))
    assert (back["constraints"], back["carbonPriceSchedule"], back["ownerColumn"], back["rollingTerminalSocPenalty"]) == ([], [], "owner", None)
    assert back["samplingConfig"]["enabled"] is False


@pytest.mark.parametrize(("values", "reason"), [
    ({"constraints": [{"metric": "carrier_max_share", "value": 40}]}, "needs a carrier"),
    ({"constraints": [{"metric": "co2", "value": 1}]}, "constraints[0].metric is 'co2', which is not one of"),
    ({"carbonPriceSchedule": [{"year": 2030}]}, "row 1 needs price"),
    ({"mgaConfig": {"slak": 0.1}}, "valid: carriers, dimensions, directions, enabled, maxParallel, minMax, slack"),
])
def test_a_wrong_row_or_block_is_refused_with_the_valid_input(values: dict, reason: str) -> None:
    import backend.app.main  # noqa: F401  (each feature adds its run options to the reference when the app loads it)

    with pytest.raises(HTTPException) as err:
        rs.apply({}, values)
    assert reason in err.value.detail


def test_the_defaults_an_agent_reads_are_those_of_the_app() -> None:
    """get_run_settings states a default per setting; it must be the one the screen starts with."""

    from backend.run.scenarios import run_settings

    root = REPO_ROOT
    app = json.loads((root / "frontend/Ragnarok_default/src/app/config/app_config.json").read_text(encoding="utf-8"))["settings"]["defaults"]
    pairs = {"loadShedding": "enableLoadShedding", "loadSheddingCost": "loadSheddingCost", "objectiveAutoScale": "objectiveAutoScale", "discountRate": "discountRate"}
    assert {s: run_settings.by_key()[s].default for s in pairs} == {s: app[a] for s, a in pairs.items()}


def test_the_numbers_of_the_modules_are_settings_with_their_default_in_one_place() -> None:
    from backend.app.project_settings import module_configs as mc

    state = rs.apply({}, {"networkConfig": {"xTol": 1e-4, "slackWeights": "p_set"}, "sitingScreeningConfig": '{"worstN": 7}'})
    assert rs.read(state)["networkConfig"] == {"xTol": 1e-4}  # only what differs from the default is kept
    assert rs.settings_options(state)["networkConfig"] == {"xTol": 1e-4} and "sitingScreeningConfig" not in rs.settings_options(state)
    state = rs.apply(state, {"sitingScreeningConfig": {"lowThreshold": 0.1}})
    assert mc.complete("sitingScreeningConfig", rs.read(state)["sitingScreeningConfig"])["worstN"] == 7
    assert not rs.read(rs.apply(state, {}, reset=["sitingScreeningConfig"])).get("sitingScreeningConfig")
    for bad, said in (({"xTol": 0}, "above 0"), ({"slackWeights": "x"}, "p_nom_opt"), ({"seed": 1}, "kmeansSeed"), ({"kmeansSeed": 1.5}, "whole")):
        with pytest.raises(HTTPException, match=said):
            rs.apply({}, {"networkConfig": bad})
    screen = (REPO_ROOT / "frontend/Ragnarok_default/src/app/project_settings/logic/moduleConfigs.ts").read_text(encoding="utf-8")
    there = {n: d.strip("'") for n, d in re.findall(r"name: '(\w+)'.*?default: ([^,]+),", screen)}
    ours = {n: f.default for numbers in mc.every().values() for n, f in numbers.fields.items()}
    assert set(there) == set(ours) and all(there[n] == d if isinstance(d, str) else float(there[n]) == d for n, d in ours.items())
