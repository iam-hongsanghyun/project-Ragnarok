"""MCP coverage: every HTTP operation, run option, module and study is reachable by an agent, or excluded here with a reason.

Four maps, each failing when a feature is added without a way for an agent to reach it:

1. **Operations.** Every ``/api`` operation in ``app.openapi()`` is reached by at least one MCP tool (static resolution in
   ``_mcp_reach.py``: client methods, helper functions, f-string paths) or listed in ``EXCLUDED`` with a one-line reason. A
   path built from a tool parameter (``/api/export/{fmt}``) is pinned in ``PARAMETERISED`` and re-checked by really calling the
   tools through a recording transport.
2. **Run options.** Every key registered in ``run_options_reference`` is served by ``describe_run_options`` (the tool reads
   ``GET /api/run-options``): the index lists its top-level key and a key lookup returns every field.
3. **Modules.** Every module with a ``hooks.py`` is in ``MODULES`` with the tools that write its inputs and read its
   preview / results; every study hook's payload key is stated by a ``study_index`` hook, which ``STUDIES`` is read from.
4. **Server-side input checks of the fuel-costs write tools** live in ``test_fuel_costs_edit.py``.

``-s`` prints the coverage numbers.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.app.hook_registry import module_hooks as mh
from backend.app.main import app
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.server import mcp
from backend.mcp.tools.analysis import studies as study_tools
from backend.mcp.tools.model import project_file as project_file_tools
from backend.mcp.tools.model import pypsa_io as pypsa_io_tools
from backend.paths import BACKEND_DIR
from backend.run.queue.options import reference as ref
from backend.tests import _mcp_reach as reach

Op = tuple[str, str]

#: Operations no tool wraps, each with the reason. Keep it short and honest: a reason is "the agent cannot use this", never
#: "not done yet". docs/bifrost-agent.md names the same set (one fact, linked from there).
EXCLUDED: dict[Op, str] = {
    ("POST", "/api/data-folder/pick"): "opens the system folder picker on the user's screen; an agent passes the folder to open_data_folder",
    ("GET", "/api/events"): "server-sent event stream for the browser's live updates; an MCP call is request / response (poll get_queue)",
    ("GET", "/api/exports/{job_id}"): "status poll of the browser's async export job; export_run returns the same bytes synchronously",
    ("POST", "/api/exports"): "starts the browser's async export job; export_run covers xlsx and package",
    ("GET", "/api/exports/{job_id}/download"): "download leg of the async export job (bytes to a browser tab); export_run writes the file",
    ("GET", "/api/import/boundaries/countries.geojson"): "country outline asset for the map tab; an agent reads countries with list_import_countries",
    ("GET", "/api/optimise/export-lp/file"): "the browser's Download of a file export_lp already wrote (its result gives the path)",
    ("GET", "/api/runs/{name}"): "the whole stored bundle (model + every output series), unbounded; get_analytics, get_run_series, get_study_result and export_run read it in parts",
    ("DELETE", "/api/log"): "empties the server's log buffer shown in the UI; get_server_log reads it and nothing needs it cleared",
    ("DELETE", "/api/session/journal"): "purges the journal that records the agent's own edits; an agent must not erase its audit trail (undo_journal_entry, revert_session cover recovery)",
    ("POST", "/api/flow/cases/place/open"): "makes the working copy behind the window in which the screen edits a case; change_flow_case changes the case itself",
    ("POST", "/api/flow/cases/place/begin"): "the screen says that the pages of that window are open; an agent has none",
    ("POST", "/api/flow/cases/place/collect"): "takes over what was edited in that window; change_flow_case",
    ("POST", "/api/flow/cases/place/close"): "removes the working copy of that window; an agent has none",
    ("POST", "/api/session/migration/ack"): "dismisses the cost-basis migration banner for the human; the notice itself is in get_world_state",
}

#: Operations reached through a path built from a tool parameter. The static map cannot name them, so they are listed with
#: the tool that takes the parameter, and ``test_parameterised_paths_are_really_hit`` calls those tools.
PARAMETERISED: dict[Op, str] = {
    ("POST", "/api/export/netcdf"): "export_model(format='netcdf')",
    ("POST", "/api/export/hdf5"): "export_model(format='hdf5')",
    ("POST", "/api/export/pypsa-excel"): "export_pypsa_native(kind='excel')",
    ("POST", "/api/export/pypsa-csv"): "export_pypsa_native(kind='csv')",
    ("POST", "/api/import/netcdf"): "import_network(path='x.nc')",
    ("POST", "/api/import/hdf5"): "import_network(path='x.h5')",
    ("POST", "/api/import/pypsa-excel"): "import_pypsa_native(kind='pypsa-excel')",
    ("POST", "/api/import/pypsa-csv"): "import_pypsa_native(kind='pypsa-csv')",
    ("POST", "/api/import/matpower"): "import_pypsa_native(kind='matpower')",
    ("POST", "/api/import/pandapower"): "import_pypsa_native(kind='pandapower')",
}

#: backend module package -> tools that write its inputs, and tools that read its preview / results.
MODULES: dict[str, dict[str, tuple[str, ...]]] = {
    "reliability": {"inputs": ("submit_solve",), "reads": ("get_study_result", "describe_studies", "describe_analytics")},
    "openmeteo_renewable": {"inputs": ("attach_renewable_profiles", "attach_hydro_inflow"), "reads": ("get_function_log",)},
    "forge": {"inputs": ("adjust_values", "adjust_carrier_capacity", "round_values", "fill_discount_rate"), "reads": ("get_function_log",)},
    "annual_budgets": {"inputs": ("set_annual_budget", "apply_annual_budgets"), "reads": ("get_annual_budgets",)},
    "carbon_pricing": {"inputs": ("set_carbon_price", "set_carbon_schedule", "delete_carbon_schedule", "save_scenario"), "reads": ("get_carbon_price",)},
    "build_limits": {"inputs": ("set_capacity_limit",), "reads": ("get_capacity_limits", "list_expansion_room")},
    "capacity": {"inputs": ("set_run_settings", "edit_sheet", "submit_solve"), "reads": ("get_run_settings", "get_study_result", "get_world_state")},
    "flow": {"inputs": ("save_flow", "run_flow", "submit_solve"), "reads": ("list_run_choices", "get_flow", "plan_flow")},
    "market_clock": {"inputs": ("set_market_settings", "start_market_run"), "reads": ("list_run_choices", "get_market_run")},
    "chain": {"inputs": ("set_chain_path", "delete_chain_path", "set_chain_settings", "build_chain_paths", "apply_chain_paths", "set_chain_definition", "submit_chain", "rerun_chain_st", "place_maintenance", "set_maintenance_schedule", "set_partial_outages", "apply_chain_capacities", "submit_solve"), "reads": ("get_maintenance_plan", "get_partial_outages", "get_chain_paths", "list_chain_runs", "get_chain_run", "get_built_chain_paths", "get_chain_definition", "preview_chain", "get_analytics")},
    "company": {"inputs": ("submit_solve", "edit_sheet"), "reads": ("compare_companies", "get_study_result", "get_run_analysis")},
    "control_panel": {"inputs": ("set_control_switches", "submit_solve"), "reads": ("get_control_switches", "preview_control_switches", "get_column_values")},
    "constraints": {"inputs": ("set_custom_dsl", "save_scenario", "edit_sheet"), "reads": ("list_scenarios", "describe_scenario")},
    "limits": {"inputs": ("edit_sheet", "submit_solve"), "reads": ("get_sheet_page", "get_study_result")},
    "day_ahead": {"inputs": ("set_run_settings", "edit_sheet", "submit_solve"), "reads": ("get_run_settings", "get_study_result")},
    "flexible": {"inputs": ("apply_demand_response", "set_flex_demand", "remove_flex_demand"),
                        "reads": ("get_demand_response", "list_flex_demand", "preview_flex_demand", "get_study_result")},
    "retirement": {"inputs": ("set_run_settings", "edit_sheet", "submit_solve"), "reads": ("list_retirement_units", "get_run_settings", "get_study_result", "get_world_state")},
    "emissions": {"inputs": ("set_pollutants", "submit_solve"), "reads": ("get_pollutants", "get_study_result", "get_kpis")},
    "ev": {"inputs": ("apply_ev_fleets",), "reads": ("get_ev_fleets", "get_study_result")},
    "procurement": {"inputs": ("make_procurement_site", "set_procurement_rows", "set_procurement_series", "submit_solve"), "reads": ("get_procurement", "get_study_result")},
    "fuel": {"inputs": ("set_fuel_price", "set_vom", "set_fuel_price_scenario", "set_fuel_contracts"), "reads": ("get_fuel_inputs", "get_fuel_costs", "get_fuel_contracts", "get_study_result")},
    "expansion": {"inputs": ("set_run_settings", "submit_solve"), "reads": ("list_expansion_room", "get_run_settings", "describe_optimise_options", "get_analytics")},
    **{key: {"inputs": ("submit_solve", "set_auction_inputs"), "reads": ("get_auction_inputs", "get_study_result", "describe_studies")} for key in ("bidding", "analysis/contracts", "prices", "rules")},
    "check": {"inputs": ("fill_discount_rate", "clean_placeholder_bounds"), "reads": ("check_model", "validate_model")},
    "security": {"inputs": ("set_run_settings", "submit_solve"), "reads": ("get_run_settings", "describe_optimise_options", "get_study_result")},
    "p2x": {"inputs": ("build_p2x_chain", "set_rfnbo_config"), "reads": ("preview_p2x_chain", "check_rfnbo", "get_p2x_results")},
    "climate_risk": {"inputs": ("physical_risk_seed", "physical_risk_edit_assets", "physical_risk_set_scenario", "physical_risk_run"), "reads": ("physical_risk_report",)},
    "plants": {"inputs": ("add_plant", "edit_plant", "remove_plant"), "reads": ("list_plants", "get_plant_results")},
    "log": {"inputs": ("adjust_values", "forge_query", "remove_log_entry", "go_back_in_log", "take_back_typed_value", "go_to_log_point", "name_log_branch"), "reads": ("get_function_log", "get_log_tree", "get_log_point")},
    "outages": {"inputs": ("set_outages", "set_maintenance", "set_maintenance_schedule", "set_partial_outages", "set_chain_settings"), "reads": ("get_outages", "get_maintenance_plan", "get_partial_outages")},
    "queue": {"inputs": ("submit_solve", "cancel_solve", "set_queue_concurrency"), "reads": ("get_queue", "get_server_info")},
    "history": {"inputs": ("rename_run", "delete_run", "promote_run"), "reads": ("list_runs", "get_server_info")},
    "master": {"inputs": ("import_master", "derive_from_master", "clear_master"), "reads": ("get_master_meta",)},
    "reporting": {"inputs": ("submit_solve",), "reads": ("list_report_perspectives", "get_report")},
    "plugins": {"inputs": ("install_plugin", "uninstall_plugin"), "reads": ("list_plugins", "get_plugin", "get_server_info")},
    "reserves": {"inputs": ("submit_solve",), "reads": ("get_study_result",)},
    "scenarios": {"inputs": ("save_scenario", "submit_scenario"), "reads": ("describe_scenario",)},
    "siting": {"inputs": ("upload_siting_potential", "set_siting_plan", "apply_siting_potential", "remove_siting_plants"), "reads": ("list_siting_potentials", "preview_siting_potential")},
    "editor": {"inputs": ("edit_sheet", "set_component", "set_piecewise_curve"), "reads": ("get_sheet_page", "describe_component", "get_piecewise_curve")},
    "time": {"inputs": ("retarget_snapshots", "set_time_units"), "reads": ("get_time_units", "preview_time_units")},
    "files": {"inputs": ("import_project", "export_project_file"), "reads": ("describe_project_file",)},
    "data": {"inputs": ("import_dataset", "import_demand_db"), "reads": ("list_importers", "get_import_provenance")},
    "settings": {"inputs": ("set_run_settings",), "reads": ("get_run_settings",)},
    "composites": {"inputs": ("place_composite", "save_composite_template"), "reads": ("list_plants", "list_composite_templates")},
    "reduction": {"inputs": ("cluster_network", "slice_model"), "reads": ("get_function_log",)},
    "line_rating": {"inputs": ("apply_seasonal_rating",), "reads": ("get_function_log",)},
    "forecast": {"inputs": ("forecast_demand", "driver_forecast"), "reads": ("get_function_log",)},
    "companies": {"inputs": ("set_company_rule", "set_company_rule_values"), "reads": ("list_company_rules", "get_project_finance")},
    "market/contracts": {"inputs": ("set_market_contract", "set_market_tariff"), "reads": ("list_market_contracts", "list_market_tariffs")},
    "support": {"inputs": ("change_policy_set", "set_policy_rules"), "reads": ("list_policy_sets", "get_policy_results")},
    "stochastic": {"inputs": ("submit_solve", "set_fuel_price_scenario"), "reads": ("get_study_result",)},
}


def _tool_names() -> set[str]:
    return {t.name for t in mcp._tool_manager.list_tools()}


def _operations() -> set[Op]:
    out: set[Op] = set()
    for path, item in app.openapi()["paths"].items():
        if path.startswith("/api"):
            out |= {(m.upper(), path) for m in item if m in ("get", "post", "put", "patch", "delete")}
    return out


# ── 1. operations ──────────────────────────────────────────────────────────────────────────────────
def test_every_api_operation_is_reached_by_a_tool_or_excluded_with_a_reason(capsys: pytest.CaptureFixture[str]) -> None:
    ops = _operations()
    reach_map, _templates, unresolved = reach.analyse()
    assert not unresolved, f"request paths the analysis cannot resolve (use a literal or an f-string): {unresolved}"
    exact, loose = reach.match(reach_map, ops)
    uncovered = sorted(ops - set(exact) - set(loose) - set(EXCLUDED))
    assert not uncovered, (
        "HTTP operations no MCP tool reaches. Add a tool (or a parameter on an existing one) in backend/mcp, "
        f"or an EXCLUDED entry with the reason an agent cannot use it: {uncovered}"
    )
    with capsys.disabled():
        print(
            f"\nMCP coverage: {len(ops)} /api operations; {len(exact)} reached by a literal path, {len(PARAMETERISED)} through a "
            f"parameterised path, {len(EXCLUDED)} excluded with a reason, {len(uncovered)} uncovered; "
            f"{len({t for v in reach_map.values() for t in v})} of {len(_tool_names())} tools make HTTP calls"
        )


def test_exclusions_are_honest() -> None:
    ops = _operations()
    reach_map, _t, _u = reach.analyse()
    exact, loose = reach.match(reach_map, ops)
    stale = sorted(set(EXCLUDED) - ops)
    assert not stale, f"EXCLUDED names operations that no longer exist: {stale}"
    reached = sorted(set(EXCLUDED) & (set(exact) | set(loose)))
    assert not reached, f"EXCLUDED operations that a tool now reaches (delete the exclusion): {reached}"
    assert all(len(reason) > 25 for reason in EXCLUDED.values())


def test_parameterised_table_matches_the_static_map() -> None:
    ops = _operations()
    reach_map, _t, _u = reach.analyse()
    exact, loose = reach.match(reach_map, ops)
    only_loose = {op for op in loose if op not in exact}
    assert only_loose == set(PARAMETERISED), (
        f"operations reached only through a parameterised path must be pinned in PARAMETERISED and exercised below: "
        f"missing {sorted(only_loose - set(PARAMETERISED))}, stale {sorted(set(PARAMETERISED) - only_loose)}"
    )


def _recording_client(calls: list[Op]) -> RagnarokClient:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"model": {}, "status": "ok", "sheets": {}}, headers={"content-disposition": 'attachment; filename="x.bin"'})

    return RagnarokClient(Config("http://test", "t", 5.0), transport=httpx.MockTransport(handler))


def test_parameterised_paths_are_really_hit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Instrumented run: call the real tools with every allowed value and record the HTTP paths they send."""
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    calls: list[Op] = []
    monkeypatch.setattr(server, "_client", _recording_client(calls))

    async def go() -> None:
        for fmt in ("netcdf", "hdf5"):
            await project_file_tools.export_model(format=fmt, dest=str(tmp_path / f"m.{fmt}"))
        for kind in ("excel", "csv"):
            await pypsa_io_tools.export_pypsa_native(kind=kind, dest=str(tmp_path / f"p.{kind}"))
        for suffix in (".nc", ".h5"):
            f = tmp_path / f"in{suffix}"
            f.write_bytes(b"x")
            await pypsa_io_tools.import_network(path=str(f), confirm=True)
        for kind, suffix in (("pypsa-excel", ".xlsx"), ("pypsa-csv", ".zip"), ("matpower", ".m"), ("pandapower", ".json")):
            f = tmp_path / f"in{suffix}"
            f.write_bytes(b"x")
            await pypsa_io_tools.import_pypsa_native(path=str(f), kind=kind, confirm=True)

    asyncio.run(go())
    hit = set(calls)
    missing = sorted(set(PARAMETERISED) - hit)
    assert not missing, f"tools did not send {missing}; sent {sorted(hit)}"
    asyncio.run(server._client.aclose())  # type: ignore[union-attr]


def test_reach_map_names_the_new_tools() -> None:
    reach_map, _t, _u = reach.analyse()
    wants = {
        ("POST", "/api/fuel-costs/price/set"): "set_fuel_price", ("POST", "/api/fuel-costs/price/remove"): "set_fuel_price",
        ("POST", "/api/fuel-costs/vom/set"): "set_vom", ("POST", "/api/fuel-costs/vom/remove"): "set_vom",
        ("POST", "/api/fuel-costs/scenario-price/set"): "set_fuel_price_scenario",
        ("POST", "/api/fuel-costs/scenario-price/remove"): "set_fuel_price_scenario",
        ("GET", "/api/fuel-costs/inputs"): "get_fuel_inputs", ("GET", "/api/build/plants"): "list_plants",
        ("GET", "/api/runs/{}/annual-budgets"): "get_annual_budgets", ("GET", "/api/runs/{}/derived"): "get_run_totals",
        ("PUT", "/api/p2x/rfnbo/config"): "set_rfnbo_config", ("POST", "/api/p2x/rfnbo/checks"): "check_rfnbo",
        ("POST", "/api/forge/fill-discount-rate"): "fill_discount_rate",
        ("POST", "/api/session/model"): "slice_model",  # through a helper that its module takes by an absolute import
    }
    for op, tool in wants.items():
        assert tool in reach_map.get(op, set()), (op, sorted(reach_map.get(op, set())))


# ── 2. run options ─────────────────────────────────────────────────────────────────────────────────
def test_every_registered_run_option_is_served_by_describe_run_options() -> None:
    index = ref.build_reference(None)["index"]
    keys = {row["key"] for row in index}
    entries = ref.all_entries()
    assert len(entries) > 250
    missing = []
    for e in entries:
        top = re.match(r"((?:scenario|options)\.[A-Za-z0-9_]+)", e.path)
        assert top, e.path
        if top.group(1) not in keys:
            missing.append(e.path)
        assert e.meaning.strip(), f"{e.path} has no meaning text"
    assert not missing, f"options absent from the describe_run_options index: {missing[:10]}"
    # a key lookup returns the option's own fields (the second call an agent makes)
    for key in sorted(keys):
        got = ref.build_reference(key)
        assert got["fields"] and got["fields"][0]["meaning"], key
    with pytest.raises(KeyError, match="unknown run-option key"):
        ref.build_reference("options.nope")


def test_module_run_options_are_documented_in_the_reference() -> None:
    known = ref.top_level_keys()["options"]
    for study in study_tools.STUDIES:
        key = study["optionKey"]
        if key:
            assert key in known, f"study {study['id']} names options.{key}, which describe_run_options does not document"


def test_describe_run_options_tool_serves_the_reference() -> None:
    tool = next(t for t in mcp._tool_manager.list_tools() if t.name == "describe_run_options")
    assert tool.annotations.readOnlyHint is True and "key" in tool.parameters["properties"]


# ── 3. modules and studies ─────────────────────────────────────────────────────────────────────────
def test_every_module_with_hooks_has_tools_for_its_inputs_and_results() -> None:
    # MODULES is keyed by the name of the folder that holds the hooks.py. A function that several parts have (rule 4 of docs/structure-map.md) has one
    # calculation in app/<name>; the folders by which the parts register with it count as that one, also where the calculation has no hooks.py of its own (expansion).
    # generation/plants and storage/plants both register plant types with app/composites and share their tools: "plants" once.
    keys = [key for key, _ in mh.hook_modules() if key != "storage/plants"]
    keys += sorted({name for key in keys if (name := key.rsplit("/", 1)[-1]) not in keys and (BACKEND_DIR / "app" / name / "parts.py").is_file()})
    last = [key.rsplit("/", 1)[-1] for key in keys]
    # Two functions may end in the same word (market/contracts, analysis/contracts): then each is keyed with its part.
    features = [name if last.count(name) == 1 or name in keys or (BACKEND_DIR / "app" / name / "parts.py").is_file() else key
                for key, name in zip(keys, last, strict=True) if "/" not in key or name not in keys]  # below app/ the key has no part
    assert len(features) == len(set(features)), f"two modules share a feature folder name: {sorted(features)}"
    packages = set(features)
    assert packages == set(MODULES), f"MODULES out of step with the hooks.py files: missing {sorted(packages - set(MODULES))}, stale {sorted(set(MODULES) - packages)}"
    names = _tool_names()
    for module, tools in MODULES.items():
        assert tools["inputs"] and tools["reads"], module
        for t in tools["inputs"] + tools["reads"]:
            assert t in names, f"{module}: tool {t} is not registered"


def test_every_study_hook_payload_key_is_readable_through_get_study_result() -> None:
    declared = set(mh.declared_payload_keys())
    listed = {k for s in study_tools.STUDIES for k in s["resultKeys"]}
    assert declared <= listed, f"study payload keys that no study_index hook states: {sorted(declared - listed)}"
    hook_ids = {h["id"] for h in mh.registered().get("study", [])} | {h["id"] for h in mh.registered().get("post_solve", []) if h["payloadKeys"]}
    for s in study_tools.STUDIES:
        if s["hook"] is not None:
            assert s["hook"] in hook_ids, f"STUDIES entry {s['id']} names hook {s['hook']!r}, which is not registered"
    assert len({s["id"] for s in study_tools.STUDIES}) == len(study_tools.STUDIES)


def test_get_study_result_reads_one_study_and_caps_long_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    class Fake:
        async def get_analytics(self, name: str) -> dict[str, Any]:
            return {"result": {"outageMc": {"lole": 3.2, "members": list(range(500))}, "adequacy": None}}

        async def get_run_period(self, name: str, period: int, **kw: Any) -> dict[str, Any]:
            assert kw["fields"] == "reserve"
            return {"result": {"reserve": {"price": 4.0}}}

    monkeypatch.setattr(server, "_client", Fake())
    got = asyncio.run(study_tools.get_study_result("r", "outage-mc", max_rows=10))
    assert got["ran"] is True and len(got["result"]["outageMc"]["members"]) == 10 and got["result"]["outageMc"]["lole"] == 3.2
    assert "outageMc.members (500 items)" in got["truncated"] and "max_rows" in got["truncated"]
    assert asyncio.run(study_tools.get_study_result("r", "adequacy"))["ran"] is False
    assert asyncio.run(study_tools.get_study_result("r", "reserves", period=2))["result"] == {"reserve": {"price": 4.0}}
    bad = asyncio.run(study_tools.get_study_result("r", "power"))
    assert bad["error"].startswith('unknown study "power"; valid: adequacy, ')
    assert "optionKey" in asyncio.run(study_tools.describe_studies("elcc"))["studies"][0]


def test_the_operation_check_has_teeth() -> None:
    """A route no tool calls, a wrong method on a covered path and a longer path under a wildcard template are all reported."""
    reach_map, _t, _u = reach.analyse()
    fake = {("POST", "/api/nope/never"), ("DELETE", "/api/fuel-costs/inputs"), ("POST", "/api/export/hdf5/extra")}
    exact, loose = reach.match(reach_map, fake)
    assert not exact and not loose
