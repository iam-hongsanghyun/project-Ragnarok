"""What the calls of :mod:`backend.tests._function_check` need as input. Everything else about a route or a tool is read from the app.

A required input is filled in by its name (:data:`VALUES`); :data:`ROUTES` and :data:`TOOLS` state more where a name is not enough. A new route or
tool needs no line here: without one it is called with what its names give, and an answer that an input is missing is recorded as that.

The model is the one of ``docs/reference-model.md``, put in the server once, in the first part. What the functions need beside it is a change of a copy, made once and
stated here: a second bus with two lines, wind and a battery (:data:`NEIGHBOUR`), and the companies and demands of a market (:func:`market_sheets`, :data:`GAME_SHEETS`).
Every item works on a copy of one of these stored sessions, with at most one change (:func:`backend.tests._base_model.copy`).
"""
from __future__ import annotations

import io
import json
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from backend.paths import REPO_ROOT
from backend.tests import _base_model as base

if TYPE_CHECKING:
    from backend.tests._function_check import Part

EXAMPLE, RUN, RUN_2, MARKET_RUN = "company_view", "first", "other", "market"

#: Hooks whose file is cut in two by the map: the function each of them ends in.
HOOKS_OF_A_SPLIT_FILE = {h: "policy/limits" for h in (
    "carrier-output-cap", "carrier-output-cap-guard", "period-budgets", "period-budgets-guard", "period-budgets-rolling")}


# ── sessions ─────────────────────────────────────────────────────────────────

#: What functions of flows, weather and storage need beside the base: a second bus with a load, two lines that stand in for each other, wind and a battery.
NEIGHBOUR: dict[str, list[dict[str, Any]]] = {
    "buses": [{"name": "coast", "carrier": "AC", "v_nom": 380, "x": 129, "y": 35}],
    "carriers": [{"name": "wind", "co2_emissions": 0}, {"name": "battery", "co2_emissions": 0}],
    "lines": [{"name": "tie", "bus0": "grid", "bus1": "coast", "x": 0.1, "r": 0.01, "s_nom": 25}, {"name": "loop", "bus0": "grid", "bus1": "coast", "x": 0.2, "r": 0.02, "s_nom": 35}],
    "generators": [{"name": "park", "bus": "coast", "carrier": "wind", "p_nom": 30, "marginal_cost": 5, "owner": "South"}],
    "generators-p_max_pu": [{"snapshot": t, "park": pu} for t, pu in zip(base.TIMES, (0.35, 0.6, 0.2, 0.45), strict=True)],
    "storage_units": [{"name": "cell", "bus": "coast", "carrier": "battery", "p_nom": 12, "max_hours": 3, "efficiency_store": 0.8, "efficiency_dispatch": 0.9, "cyclic_state_of_charge": True, "owner": "North"}],
    "loads": [{"name": "port", "bus": "coast"}],
    "loads-p_set": [{"snapshot": t, "port": mw} for t, mw in zip(base.TIMES, (15, 18, 22, 16), strict=True)],
}


def merged(part: Part, session: str, sheets: dict[str, Any]) -> None:
    part.api("POST", "/api/session/merge-fragment", {"sessionId": session, "fragment": {"sheets": sheets, "snapshots": list(base.TIMES)}, "apply": True})


def put_in(part: Part) -> None:
    """The base model, put in once, and the three changes of it that the items start from. The parts that start later have them in their data folder."""
    base.load_once(part)
    made = {name: base.copy(part, "base", f"base-{name}") for name in ("grid", "market", "game")}
    merged(part, made["grid"], NEIGHBOUR)
    for name, sheets, settings in (("market", market_sheets(), MARKET_SETTINGS), ("game", GAME_SHEETS, GAME_SETTINGS)):
        part.tool_with(made[name], "remove_component", component="Load", names=["town"])  # the market states its demands itself
        merged(part, made[name], sheets)
        part.api("POST", "/api/market/settings", {"sessionId": made[name], "settings": settings})
    (part.folder / "sessions.json").write_text(json.dumps(made), encoding="utf-8")


def copy_of(part: Part, name: str, label: str) -> str:
    return base.copy(part, json.loads((part.folder / "sessions.json").read_text(encoding="utf-8"))[name], label)


def grid(part: Part, label: str = "grid") -> str:
    """A session with the base and its neighbour."""
    return copy_of(part, "grid", label)


SHAPES = [{"snapshot": t, "day": mw, "flat": 1} for t, mw in zip(base.TIMES, base.LOAD, strict=True)]
RULES = {"price_rule": "uniform", "offer_rule": "cost", "price_setting": "units", "payment_rule": "market_price", "missing_offer": "full", "offer_covers": "all", "shortage_sets_price": "yes", "buyer": "Wires", "constrained_on": "cost", "constrained_off": "lost_margin"}


def named_values(values: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"name": k, "value": v} for k, v in values.items()]


def market_sheets() -> dict[str, list[dict[str, Any]]]:
    """A market on the base and its second bus: companies, demands, projects, contracts, a policy, the opening state and the prices the year before the run had."""
    project = {"actor": "Entrant", "carrier": "wind", "max_mw": 12, "capex": 2000, "connection_cost": 0, "fixed_cost": 20, "variable_cost": 0, "lead_years": 2, "life_years": 20, "finance": "plain", "co2": 0}
    margins = {"coal": (10, 40), "gas": (9, 3), "oil": (8, 2)}
    return {
        **{k: NEIGHBOUR[k] for k in ("buses", "lines", "carriers")},
        "RAGNAROK_SimActors": [{"actor": "North", "type": "generator", "parent": "Wires"}, {"actor": "South", "type": "generator"}, {"actor": "Entrant", "type": "entrant"},
                               {"actor": "Compute", "type": "demand"}, {"actor": "Wires", "type": "grid_and_retail"}, {"actor": "Homes", "type": "consumer"}],
        "RAGNAROK_SimRules": [{"applies_to": "Compute", "stage": "ST", "decision": "demand", "rule": "go_where_it_was_cheaper"},
                              {"applies_to": "generator", "stage": "MT", "decision": "outage", "rule": "month_of_lowest_margin"},
                              {"applies_to": "entrant", "stage": "LT", "decision": "build", "rule": "best_margin_over_needed_price"}],
        "RAGNAROK_SimRuleValues": [{"applies_to": a, "decision": d, "name": n, "value": v, "unit": u, "source": "assumption"} for a, d, n, v, u in (
            ("Compute", "demand", "least_saving", 0, "currency/MWh"), ("generator", "outage", "months", 1, "month"), ("entrant", "build", "projects_a_year", 1, "-"))],
        "RAGNAROK_SimSites": [{"site": "homes", "actor": "Homes", "bus": "grid"}, {"site": "dc_grid", "actor": "Compute", "bus": "grid", "connection_mw": 20},
                              {"site": "dc_coast", "actor": "Compute", "bus": "coast", "connection_mw": 20}],
        "RAGNAROK_SimDemands": [{"demand": "use", "site": "homes", "use": "homes", "annual_mwh": 1000 / base.YEARS, "shape": "day"},
                                {"demand": "service", "site": "dc_coast", "use": "service", "annual_mwh": 7 * 8760, "shape": "flat"},
                                {"demand": "training", "site": "dc_coast", "use": "training", "annual_mwh": 5 * 8760, "shape": "flat", "move_share": 1}],
        "RAGNAROK_SimMoves": [{"demand": "training", "to_site": "dc_grid", "max_mw": 5, "cost": 3, "factor": 1}],
        "RAGNAROK_SimShapes": SHAPES,
        "RAGNAROK_SimProjects": [{"project": f"wind_{bus}", "bus": bus, "availability": a, **project} for bus, a in (("grid", 0.45), ("coast", 0.4))],
        "RAGNAROK_SimFinance": [{"finance": "plain", "base_rate": 0.05, "spread": 0, "max_debt_share": 0, "dscr": 1.3, "tenor_years": 10, "equity_return": 0.05, "tax_rate": 0, "terms": "real"}],
        "RAGNAROK_SimOutlooks": [{"applies_to": "all", "price": "last_year", "sells": "available", "curtailment": "ignored", "building": "ignored", "source": "assumption"}],
        "RAGNAROK_SimOutlookValues": [{"applies_to": f"wind_{bus}", "year": 2029, "price": 60} for bus in ("grid", "coast")],
        "RAGNAROK_SimOutlookDays": [{"weight": 365}],
        "RAGNAROK_SimContracts": [{"contract": "homes_tariff", "kind": "tariff", "seller": "Wires", "buyer": "Homes", "price": 70, "price_unit": "currency/MWh"}],
        "RAGNAROK_SimMarket": named_values(RULES),
        "RAGNAROK_SimPolicies": [{"policy": "p", "applies_to": "wind_grid", "instrument": "carbon_price", "value": 10, "unit": "currency/tCO2"}],
        "RAGNAROK_SimPpaOffers": [{"offer": "o", "seller": "North", "buyer": "Compute", "years": 5}],
        "RAGNAROK_SimBaseline": named_values({"time": "all", "series_year": 2030, "demand": "uses", "retirement": "none", "project_cost": "policy", "discount_rate": 0.05, "last_year": 2030}),
        "RAGNAROK_SimDebtLimits": [{"actor": "Wires", "debt_limit": 500}],
        "RAGNAROK_Sim_state_assets": [{"asset": g, "component": "generators", "actor": base.OWNER[g], "status": "running", "mw": base.SIZE[g]} for g in base.SIZE],
        "RAGNAROK_Sim_state_accounts": [{"actor": "Wires", "account": "cash", "value": 0}, {"actor": "Wires", "account": "debt", "value": 100000, "rate": 0.1}],
        "RAGNAROK_Sim_seen": [{"actor": base.OWNER[g], "name": "margin", "item": g, "time": month, "value": v, "unit": "currency/MWh"}
                              for g, both in margins.items() for month, v in zip(("2029-04", "2029-07"), both, strict=True)],
    }


MARKET_SETTINGS = {"fromYear": 2030, "toYear": 2030, "days": "all", "seriesYear": 2030, "seed": 7, "actors": "table"}


def market(part: Part, label: str = "market") -> str:
    return copy_of(part, "market", label)


#: The base as a market where its two companies choose their offers.
GAME_SHEETS: dict[str, Any] = {
    "RAGNAROK_SimActors": [{"actor": a, "type": t} for a, t in (("North", "firm"), ("South", "firm"), ("Users", "user"), ("Pool", "pool"))],
    "RAGNAROK_SimSites": [{"site": "homes", "actor": "Users", "bus": "grid"}],
    "RAGNAROK_SimDemands": [{"demand": "use", "site": "homes", "use": "all", "annual_mwh": 1000 / base.YEARS, "shape": "day"}],
    "RAGNAROK_SimShapes": SHAPES,
    "RAGNAROK_SimMarket": named_values(RULES | {"offer_rule": "offer", "buyer": "Pool", "constrained_off": "none"}),
    "RAGNAROK_SimRules": [{"applies_to": "firm", "stage": "ST", "decision": "offer", "rule": "offer_against_rivals"}],
    "RAGNAROK_SimRuleValues": [{"applies_to": "firm", "decision": "offer", "name": n, "value": v, "unit": u} for n, v, u in
                                 (("markup/1", 0, "currency/MWh"), ("markup/2", 10, "currency/MWh"), ("price_cap", 200, "currency/MWh"), ("looking", 1, "0-1"))],
}
GAME_SETTINGS = {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "mago"}


def game_market(part: Part) -> str:
    return copy_of(part, "game", "game")


def chain_grid(part: Part) -> str:
    """The grid without the storage rules that a rolling run refuses."""
    session = grid(part, "chain")
    part.api("POST", "/api/model/make-noncyclic", {"sessionId": session})
    part.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": {"rollingWindowHours": 24, "rollingOverlapHours": 0}})  # a chain needs its window
    return session


def a_store(part: Part, label: str = "store") -> str:
    """The grid and a store behind a link that fills it and one that empties it."""
    session = grid(part, label)
    sheets = {
        "buses": [{"name": "tank", "carrier": "battery"}],
        "stores": [{"name": "cells", "bus": "tank", "carrier": "battery", "e_nom": 80}],
        "links": [{"name": "charge", "bus0": "grid", "bus1": "tank", "carrier": "battery", "p_nom": 50, "efficiency": 0.9},
                  {"name": "discharge", "bus0": "tank", "bus1": "grid", "carrier": "battery", "p_nom": 40, "efficiency": 0.9}],
    }
    merged(part, session, sheets)
    return session


# ── files ────────────────────────────────────────────────────────────────────

def zipped(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


PLUGIN = zipped({
    "check/manifest.json": json.dumps({"id": "check", "name": "check", "version": "1.0.0", "hooks": ["transform", "contribute", "analyze", "options"]}),
    "check/plugin.py": "def transform(model, config):\n    return model\n\n\ndef contribute(model, config):\n    return {'carriers': [{'name': config.get('carrier', 'x')}]}\n\n\n"
                       "def analyze(result, config):\n    return {'echo': config.get('value')}\n\n\ndef options(name, config, model=None):\n    return ['a', 'b']\n\n\ndef fill(config):\n    return {'ok': True, 'message': 'filled', 'config': {**config, 'value': 8}}\n",
})
TAB_MODULE = zipped({"tabmodule.json": json.dumps({"id": "check_tab", "label": "Check", "version": "1.0.0", "entry": "index.js", "area": "setup"}), "index.js": "export default {};\n"})
SCREEN_PLUGIN = zipped({"module.json": json.dumps({"id": "check-screen", "name": "check", "version": "1.0.0", "entry": "index.js"}), "index.js": "export default {};\n"})
MATPOWER = """function mpc = case2
mpc.version = '2';
mpc.baseMVA = 100;
mpc.bus = [1 3 0 0 0 0 1 1 0 230 1 1.1 0.9; 2 1 50 10 0 0 1 1 0 230 1 1.1 0.9];
mpc.gen = [1 50 0 50 -50 1 100 1 100 0 0 0 0 0 0 0 0 0 0 0 0];
mpc.branch = [1 2 0.01 0.1 0 100 100 100 0 0 1 -360 360];
mpc.gencost = [2 0 0 3 0 20 0];
"""
HOURS = [f"2030-06-01 {h:02d}:00" for h in range(24)]
SCREENING = "timestamp,W1,W2,S1\n" + "".join(f"{t},{0.3 + 0.02 * (i % 7)},{0.5 - 0.03 * (i % 5)},{max(0.0, 0.8 - abs(12 - i) / 8)}\n" for i, t in enumerate(HOURS))
SCREENING_SITES = [
    {"name": "W1", "lat": 37.5, "lon": 127.0, "technology": "wind", "region": "grid"},
    {"name": "W2", "lat": 35.2, "lon": 128.6, "technology": "wind", "region": "coast"},
    {"name": "S1", "lat": 36.6, "lon": 127.3, "technology": "solar", "region": "coast"},
]
POTENTIAL = "name,lat,lon,carrier,mw\nhill,37.7,127.1,wind,121.7\nfield,35.3,128.5,solar,80\n"


def file_of(part: Part, name: str) -> Path:
    """A file made with the first run."""
    return part.folder / "files" / name


def make_files(part: Part, session: str) -> None:
    folder = part.folder / "files"
    folder.mkdir(parents=True, exist_ok=True)

    def keep(name: str, content: bytes) -> None:
        (folder / name).write_bytes(content)

    keep("plugin.zip", PLUGIN)
    keep("tab.zip", TAB_MODULE)
    keep("screen.zip", SCREEN_PLUGIN)
    keep("case.m", MATPOWER.encode())
    keep("sites.csv", POTENTIAL.encode())
    keep("availability.csv", ("snapshot,hill,field\n" + "".join(f"{t},0.4,0.2\n" for t in base.TIMES)).encode())
    keep("series.csv", ("snapshot,town\n" + "".join(f"{t},{100 + i}\n" for i, t in enumerate(base.TIMES))).encode())
    keep("series_sites.csv", SCREENING.encode())
    keep("note.txt", b"note\n")
    with zipfile.ZipFile(io.BytesIO(TAB_MODULE)) as z:
        z.extractall(folder / "tab")
    body = {"sessionId": session, "scenario": {"discountRate": 0.05}}
    for name, address in (("model.xlsx", "/api/export/workbook"), ("project.zip", "/api/export/project"), ("model.nc", "/api/export/netcdf"),
                          ("model.h5", "/api/export/hdf5"), ("pypsa.xlsx", "/api/export/pypsa-excel"), ("pypsa.zip", "/api/export/pypsa-csv")):
        keep(name, part.api("POST", address, body))
    keep("project.db", part.api("GET", "/api/project-file", params={"session_id": session}))
    keep("run.xlsx", part.api("GET", f"/api/runs/{RUN}/xlsx"))
    keep("pandapower.json", (REPO_ROOT / "backend/tests/fixtures/pandapower_example_simple.json").read_bytes())


#: What the reliability studies ask for: the outages of the units, and how the drivers move together.
OUTAGES = {"forcedOutageRate": 0.05, "mttrHours": 48}
FACTORS = {"loadSensitivity": 0.15, "renewableSensitivity": 0.3, "inflowSensitivity": 0.2, "loadStd": 0.05, "renewableStd": 0.1, "inflowStd": 0.1}

#: The settings of the first run: studies with few samples, so that every result function has a number to show.
FIRST_RUN = {
    "carbonPrice": 10, "loadShedding": True,
    "reserveConfig": {"enabled": True, "fraction": 0.05},
    "outageMcConfig": {"enabled": True, "nMembers": 5} | OUTAGES, "elccConfig": {"enabled": True, "nMembers": 5} | OUTAGES, "correlatedSamplingConfig": {"enabled": True, "nMembers": 5} | FACTORS,
    "convergenceConfig": {"enabled": True, "batchSize": 5, "maxMembers": 10} | OUTAGES, "lmpDecompositionConfig": {"enabled": True},
}


def make_first_run(part: Part) -> None:
    """One run the whole way: the project's settings, the queue, a worker, the store. All parts read it."""
    from fastapi.testclient import TestClient

    put_in(part)
    session = grid(part, "first")
    part.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": FIRST_RUN})
    part.call_tool(session, "set_flex_demand", SHIFT | {"confirm": True})
    a_plant(part, session)
    began = part.api("GET", "/api/session/run-settings", params={"session_id": session})
    part.answer("first settings", began)
    with TestClient(part.app) as client:  # with its start-up, so the queue is worked on
        part.client = client
        other = market(part)  # the market run works beside it, in a program of its own
        run = part.api("POST", "/api/market/runs", {"sessionId": other, "title": MARKET_RUN})["run"]
        job = part.tool(session, "submit_solve", options={"runLabel": RUN}, wait=False, confirm=True)
        game = part.api("POST", "/api/market/games", {"sessionId": game_market(part), "day": "2030-06-01"})["game"]
        second = part.api("POST", "/api/queue", {"sessionId": session, "scenario": {"carbonPrice": 20}, "options": {"runLabel": RUN_2}})
        part.api("POST", "/api/queue/concurrency", {"value": 3})
        chain = part.call_tool(chain_grid(part), "submit_chain", {"wait": False, "confirm": True, "options": {"runLabel": "chain"}})[0]
        until = time.time() + 240

        def ended(ident: str) -> dict[str, Any]:
            while (state := next(j for j in part.api("GET", "/api/queue")["jobs"] if j["id"] == ident))["status"] in ("queued", "running") and time.time() < until:
                time.sleep(0.3)
            return state

        state, other_state, chain_state = ended(job["jobId"]), ended(second["id"]), ended(chain["jobId"])
        while (played := part.api("GET", f"/api/market/games/{game}"))["status"] in ("starting", "running") and time.time() < until:
            time.sleep(0.3)
        while (at := part.api("GET", f"/api/market/runs/{run}"))["status"] in ("starting", "running") and time.time() < until:
            time.sleep(0.3)
        part.guard.take()
    part.client = TestClient(part.app)
    ok = state["status"] == "done"
    part.add("run/queue", "numbers", "check", "a run goes through the queue, a worker and the store", "ok" if ok else "bug", "" if ok else str(state))
    done = at["status"] == "done"
    part.add("structure/stages", "numbers", "check", "a market run works through its steps in a program of its own", "ok" if done else "bug",
             f"{at['done']} of {at['steps']} steps" if done else str(at.get("error") or at["status"]))
    done = played["status"] == "done"
    part.add("structure/stages", "numbers", "check", "a game of offers is played in a program of its own", "ok" if done else "bug",
             f"{played['done']} dispatches" if done else str(played.get("error") or played["status"]))
    part.add("run/scenarios", "numbers", "check", "a chain of runs works through its stages", "ok" if chain_state["status"] == "done" else "bug",
             "" if chain_state["status"] == "done" else str(chain_state["error"]))
    if not ok or other_state["status"] != "done":
        raise RuntimeError(f"the first runs failed: {state} {other_state}")
    part.api("POST", f"/api/runs/{other_state['runName']}/rename", {"newName": RUN_2})
    part.api("POST", f"/api/runs/{state['runName']}/rename", {"newName": RUN})
    make_files(part, session)


# ── what a name stands for ───────────────────────────────────────────────────

def the_market_run(part: Part) -> str:
    return next(r["run"] for r in part.api("GET", "/api/market/runs")["runs"] if r["title"] == MARKET_RUN)


def the_game(part: Part, _session: str = "") -> str:
    return str(part.api("GET", "/api/market/games")["games"][0]["game"])


def chain_run(start: str) -> Callable[[Part, str], str]:
    """The stored run of a stage of the chain; its name ends in the time it was made."""
    return lambda part, _session: next(r["name"] for r in part.api("GET", "/api/runs")["runs"] if r["name"].startswith(start))


def a_queued_item(part: Part) -> str:
    return part.api("POST", "/api/queue", {"sessionId": grid(part), "scenario": {"discountRate": 0.05}, "options": {"runLabel": "waits"}}, params={"staged": True})["id"]


def an_edit(part: Part, session: str) -> int:
    part.api("PATCH", "/api/session/sheet/loads", {"sessionId": session, "ops": [{"op": "set", "row": 0, "column": "p_set", "value": 5}]})
    return part.api("GET", "/api/session/journal", params={"session_id": session})["entries"][0]["id"]


def a_scenario(part: Part, session: str) -> str:
    part.api("PUT", "/api/scenarios/high", {"sessionId": session, "fields": {"label": "High", "carbonPrice": 40}})
    return "high"


def a_potential(part: Part, session: str) -> str:
    found = part.api("POST", "/api/siting/potentials", files={"file": ("sites.csv", POTENTIAL.encode())}, data={"sessionId": session, "name": "check"})
    return str(found.get("id") or found["potential"]["id"])


def a_dataset(part: Part, session: str) -> str:
    found = part.api("POST", "/api/screening/datasets", files={"file": ("series.csv", SCREENING.encode())},
                     data={"sessionId": session, "name": "check", "sitesJson": json.dumps(SCREENING_SITES), "kind": "sites", "timezone": "UTC", "defaultUnit": "cf"})
    return str(found.get("id") or found["dataset"]["id"])


def a_portfolio(part: Part, session: str) -> str:
    found = part.api("POST", "/api/physical-risk/seed-from-model", {"sessionId": session, "defaultValuePerMw": 1000000})
    return str(found["sessionId"])


def a_plant(part: Part, session: str) -> str:
    return part.api("POST", "/api/build/plant", {"sessionId": session, "type": "bess", "spec": {"plantId": "check_battery", "bus": "grid", "pNom": 20, "maxHours": 2, "cyclicSoc": True}, "apply": True})["plantId"]


def a_plugin(part: Part, _session: str) -> str:
    part.api("POST", "/api/plugins/install", files={"file": ("check.zip", PLUGIN)})
    return "check"


def a_screen_plugin(part: Part, session: str) -> str:
    part.api("POST", "/api/session/frontend-plugins", files={"file": ("screen.zip", SCREEN_PLUGIN)}, params={"session_id": session})
    return "check-screen"


def an_export(part: Part, _session: str) -> str:
    from anyio.from_thread import start_blocking_portal

    with start_blocking_portal() as portal:  # the file is made after the answer, so the loop of the app goes on until it is done
        part.client.portal = portal
        try:
            job = part.api("POST", "/api/exports", {"name": RUN})["jobId"]
            while part.api("GET", f"/api/exports/{job}")["status"] not in ("ready", "error"):
                time.sleep(0.05)
        finally:
            part.client.portal = None
    return str(job)


def an_lp(part: Part, session: str) -> str:
    part.api("POST", "/api/optimise/export-lp", {"sessionId": session, "fileName": "check.lp"})
    return "check.lp"


def a_plugin_file(part: Part, session: str) -> str:
    part.api("POST", f"/api/plugins/{a_plugin(part, session)}/files", files={"file": ("note.txt", b"note")})
    return "note.txt"


def a_tab_module(part: Part, _session: str) -> str:
    part.api("POST", "/api/modules/install", files={"file": ("check_tab.zip", TAB_MODULE)})
    return "check_tab"


#: What a required input is by its name: a value, or a function ``(part, session)`` that makes it.
VALUES: dict[str, Any] = {
    "session_id": lambda part, session: session, "sessionId": lambda part, session: session,
    "run_name": RUN, "runName": RUN, "run_names": [RUN, RUN_2], "run": lambda part, session: the_market_run(part), "runs": lambda part, session: [the_market_run(part)],
    "item_id": lambda part, session: a_queued_item(part), "entry_id": an_edit, "scenario_id": a_scenario, "scenarioId": a_scenario,
    "potential_id": a_potential, "potentialId": a_potential, "dataset_id": a_dataset, "datasetId": a_dataset, "sid": a_portfolio, "game": the_game, "job_id": "none", "plant_id": a_plant, "plantId": a_plant,
    "plugin_id": a_plugin, "filename": a_plugin_file, "module_id": a_tab_module, "example_id": EXAMPLE,
    "bus": "grid", "bus0": "grid", "bus1": "coast", "buses": ["grid", "coast"], "carrier": "gas", "component": "Generator", "sheet": "generators",
    "year": 2030, "from_year": 2030, "fromYear": 2030, "to_year": 2031, "toYear": 2031, "period": 2030, "day": "2030-06-01", "iso3": "KOR", "country_iso": "KOR", "countryIso": "KOR",
    "project": "wind_grid", "policy": "p", "perspective": "policy-maker", "metric": "system_price", "topic": "duration-curve",
    "start": "2030-06-01 00:00", "end": "2030-06-01 06:00", "port": 9, "path": lambda part, session: str(part.folder / "elsewhere"),
}


def value_of(name: str, part: Part, session: str) -> Any:
    found = VALUES.get(name)
    return found(part, session) if callable(found) else found


def resolved(value: Any, part: Part, session: str) -> Any:
    """``value`` with every function in it called."""
    if callable(value):
        return resolved(value(part, session), part, session)
    if isinstance(value, dict):
        return {k: resolved(v, part, session) for k, v in value.items()}
    if isinstance(value, list):
        return [resolved(v, part, session) for v in value]
    return value


def upload(name: str) -> Callable[[Part, str], tuple[str, bytes]]:
    return lambda part, _session: (name, file_of(part, name).read_bytes())


def path_of(name: str) -> Callable[[Part, str], str]:
    return lambda part, _session: str(file_of(part, name))


#: Answers that go on for ever: the first event is read.
STREAMS = ("GET /api/events",)

def a_template(part: Part, session: str) -> str:
    part.api("POST", "/api/build/plant/template/save", {"sessionId": session, "plantId": a_plant(part, session), "name": "two hours", "apply": True})
    return "two hours"


def a_master(part: Part, session: str) -> dict[str, Any]:
    """A larger model kept beside the working one; the call that asked for it then works on it."""
    part.api("POST", "/api/session/master/import", files={"file": ("model.xlsx", file_of(part, "model.xlsx").read_bytes())}, params={"session_id": session})
    return {"mode": "deactivate"}


def a_limit(part: Part, session: str) -> str:
    """A yearly CO2 limit, which a chain path may follow."""
    part.api("PATCH", "/api/session/sheet/global_constraints", {"sessionId": session, "ops": [
        {"op": "addRow", "values": {"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 100000}}]})
    return "co2"


def a_path(part: Part, session: str) -> str:
    part.api("POST", "/api/chain/paths/set", {"sessionId": session, "kind": "yearly_limits", "name": a_limit(part, session), "rows": PATH})
    return "co2"


def an_edit_to_go_back(part: Part, session: str) -> int:
    an_edit(part, session)
    return part.api("GET", "/api/session/journal", params={"session_id": session})["entries"][-1]["id"]


def after(make: Callable[[Part, str], Any], value: Any) -> Callable[[Part, str], Any]:
    """``value``, once ``make`` has prepared the session."""
    def made(part: Part, session: str) -> Any:
        make(part, session)
        return value
    return made


def a_fragment(part: Part, session: str) -> dict[str, Any]:
    return part.api("POST", "/api/build/plant", {"sessionId": session, "type": "bess", "spec": {"plantId": "check_battery", "bus": "grid", "pNom": 20, "maxHours": 2, "cyclicSoc": True}, "apply": False})["fragment"]


def an_adjustment(part: Part, session: str) -> dict[str, Any]:
    return part.api("POST", "/api/forge/adjust", {"sessionId": session, "adjustments": [ADJUST], "apply": True})["baseline"]


def a_log_entry(part: Part, session: str) -> int:
    """An entry in the log of generation; ``gas`` is a plant."""
    return part.api("POST", "/api/forge/adjust", {"sessionId": session, "adjustments": [ADJUST], "apply": True})["log"][0]["id"]


def a_log_tree(part: Part, session: str) -> dict[str, Any]:
    """The tree of the log of generation, with one entry in it."""
    a_log_entry(part, session)
    return part.api("GET", "/api/function-log/tree", params={"session_id": session, "function": "generation"})["parts"][0]


def a_log_point(part: Part, session: str) -> int:
    return a_log_tree(part, session)["points"][-1]["id"]


def a_log_branch(part: Part, session: str) -> int:
    return a_log_tree(part, session)["branches"][-1]["id"]


def a_typed_value(part: Part, session: str) -> str:
    """``gas`` with a value typed over its original."""
    a_log_entry(part, session)
    row = next(i for i, r in enumerate(part.api("GET", "/api/session/sheet/generators", params={"session_id": session})["rows"]) if r["name"] == "gas")
    part.api("PATCH", "/api/session/sheet/generators", {"sessionId": session, "ops": [{"op": "set", "row": row, "column": "p_nom", "value": 77}]})
    return "gas"


def a_risk_run(part: Part, session: str) -> str:
    return next(iter(part.api("GET", f"/api/physical-risk/session/{session}")["runs"]), "none")


def an_application(part: Part, session: str) -> list[str]:
    return [part.api("POST", "/api/siting/apply", {"sessionId": session, "potentialId": a_planned_potential(part, session)})["applied"]]


def a_planned_potential(part: Part, session: str, more: dict[str, Any] | None = None) -> str:
    """Places with hourly availability and a rule that shares them among the buses."""
    ident = a_potential(part, session)
    part.api("POST", f"/api/siting/potentials/{ident}/availability", files={"file": ("availability.csv", file_of(part, "availability.csv").read_bytes())}, data={"sessionId": session, "timezone": "UTC"})
    part.api("PUT", f"/api/siting/potentials/{ident}/plan", PLAN | (more or {}), params={"session_id": session})
    return ident


ADJUST = {"sheet": "generators", "attribute": "p_nom", "action": "multiply", "amount": 110, "filters": [{"column": "name", "value": "gas"}]}
QUERY = {"target": "generators", "attribute": "p_nom", "filters": [{"column": "carrier", "op": "eq", "value": "gas"}], "edit": {"op": "multiply", "amount": 1.1}}
OUTAGE = {"part": "generation", "rows": [{"component": "generators", "name": "gas", "forced_outage_rate": 0.1}]}
PATH = [{"time": "2030-06-01 00:00", "value": 0, "price": 0}, {"time": "2030-06-01 06:00", "value": 100000, "price": 0}]
PLAN = {"mapping": {"name": "name", "lat": "lat", "lon": "lon", "carrier": "carrier", "mw": "mw"}, "sharing": {"method": "nearest"}, "standing": {"mode": "none"}, "entry": {"way": "existing"}}
WEATHER = {"weather": {"source": "open-meteo", "dateFrom": "2020-06-01", "dateTo": "2020-06-01", "kinds": {"wind": "wind", "solar": "solar"}}}
BATTERY = {"plantId": "check_battery", "bus": "grid", "pNom": 20, "maxHours": 2, "cyclicSoc": True}
FLEET = {"name": "cars", "bus": "grid", "vehicles": 1000}
SHIFT = {"name": "heat", "kind": "shift", "load": "town", "p_max_mw": 300, "energy_mwh": 20}
CONTRACT = {"name": "pipe", "carrier": "gas", "price": 9}
POLLUTANT = {"name": "NOx", "unit": "t", "price": 100}
FACTOR = {"pollutant": "NOx", "carrier": "gas", "factor": 0.5, "unit": "kg/MWh_electric"}
UNIT = {"component": "generators", "name": "gas", "attribute": "ramp_limit_up", "value": 0.005, "unit": "per_minute"}
SWITCH = {"component": "generators", "attributes": ["ramps"], "column": "carrier", "values": ["gas"], "on": False}
OFFER = {"generator": "gas", "price": 55, "quantity": 100}
SITES_FORM = {"sitesJson": json.dumps(SCREENING_SITES), "kind": "sites", "name": "check", "timezone": "UTC", "defaultUnit": "cf"}
CHOSEN = {"policy": {"kind": "values", "choice": {"policy": "p", "applies_to": "wind_grid", "values": {"carbon_price": 12}}},
          "contract": {"kind": "state", "choice": {"sheet": "contracts", "values": {"contract": "deal", "seller": "North", "price": 70}}},
          "tariff": {"kind": "state", "choice": {"sheet": "debt_limits", "values": {"actor": "Wires", "debt_limit": 800}}},
          "rule": {"kind": "market", "choice": {"name": "price_rule", "value": "zonal"}}}


def of_file(name: str) -> dict[str, Any]:
    return {"files": {"file": upload(name)}, "data": {}}


#: More than the names give: ``path`` / ``params`` / ``json`` / ``data`` / ``files`` of a route.
ROUTES: dict[str, dict[str, Any]] = {
    "GET /api/demand-db/slice": {"params": {"country": "KOR", "year_from": 2020}},
    "GET /api/runs/{name}/series/{sheet}": {"path": {"sheet": "generators-p"}},
    "GET /api/runs/{name}/metrics": {"params": {"focus": "generator"}},
    "GET /api/runs/{name}/model/sheet/{sheet}": {"path": {"sheet": "generators"}},
    "GET /api/session/series/{name}": {"path": {"name": "loads-p_set"}},
    "GET /api/session/sheet/{name}": {"path": {"name": "generators"}},
    "GET /api/session/sheet/{name}/stats": {"path": {"name": "generators"}},
    "GET /api/session/sheet/{name}/distinct": {"path": {"name": "generators"}, "params": {"column": "carrier"}},
    "GET /api/session/sheet/{name}/derive": {"path": {"name": "loads-p_set"}, "params": {"mode": "duration", "column": "town"}},
    "GET /api/session/master/distinct": {"params": lambda part, session: (a_master(part, session) and {}) | {"sheet": "generators", "column": "carrier"}},
    "GET /api/results/compare": {"params": {"runs": f"{RUN},{RUN_2}"}},
    "GET /api/build/plant/results/{run}": {"path": {"run": RUN}},
    "GET /api/p2x/results/{run}": {"path": {"run": RUN}},
    "GET /api/market/runs/{run}/table": {"params": {"table": "prices"}},
    "GET /api/exports/{job_id}": {"path": {"job_id": an_export}}, "GET /api/exports/{job_id}/download": {"path": {"job_id": an_export}},
    "GET /api/optimise/export-lp/file": {"params": {"fileName": an_lp}}, "DELETE /api/session/frontend-plugins/{plugin_id}": {"path": {"plugin_id": a_screen_plugin}},
    "PATCH /api/session/sheet/{name}": {"path": {"name": "generators"}, "json": {"ops": [{"op": "set", "row": 0, "column": "p_nom", "value": 510}]}},
    "POST /api/session/series/{name}/transform": {"path": {"name": "loads-p_set"}, "json": {"op": "scale", "factor": 1.1}},
    "POST /api/session/snapshots/ev-demand": {"json": {"fleetSize": 1000, "kwhPerVehicleDay": 7, "homeChargingShare": 1, "homeProfile": [1] * 24}},
    "POST /api/session/model": {"json": {"model": base.SHEETS}},
    "POST /api/session/model/static": {"json": {"model": {"buses": [{"name": "grid"}]}}},
    "POST /api/session/merge-fragment": {"json": {"fragment": a_fragment, "apply": True}},
    "POST /api/session/journal/revert": {"json": {"toVersion": an_edit_to_go_back}},
    "POST /api/session/master/derive": {"json": a_master},
    "PUT /api/session/app-state": {"json": {"state": {"ragnarok:check": "7"}}},
    "PUT /api/session/run-settings": {"json": {"values": {"discountRate": 0.07}}},
    "POST /api/annual-budgets/set": {"json": {"component": "generators", "name": "gas", "attribute": "e_sum_max", "annual": 1000}},
    "POST /api/build/conversion": {"json": {"templateId": "electrolyser", "anchorBus": "grid", "apply": True}},
    "POST /api/build/plant": {"json": {"type": "bess", "spec": BATTERY, "apply": True}},
    "POST /api/build/plant/edit": {"json": {"spec": {"pNom": 25}, "apply": True}},
    "POST /api/build/plant/place": {"json": {"type": "bess", "spec": {"pNom": 20, "maxHours": 2, "cyclicSoc": True}, "buses": ["grid", "coast"], "apply": True}},
    "POST /api/build/plant/template/delete": {"json": {"name": a_template, "apply": True}},
    "POST /api/build/plant/template/save": {"json": {"name": "two hours", "apply": True}},
    "POST /api/build/composite/sync": {"json": {"apply": True}},
    "POST /api/chain/partial-outages": {"json": {"rows": [{"component": "generators", "name": "gas", "partial_outage_rate": 0.1, "partial_outage_capacity_pu": 0.5}]}},
    "POST /api/chain/inflow-scenarios": {"json": {"rows": [{"name": "dry", "probability": 1, "source": "model", "factor": 0.8}]}},
    "POST /api/chain/maintenance": {"json": {"rules": [{"rule": "crew", "max_units": 1}]}},
    "POST /api/chain/paths/set": {"json": {"kind": "yearly_limits", "name": a_limit, "rows": PATH}},
    "POST /api/chain/paths/delete": {"json": {"kind": "yearly_limits", "name": a_path}},
    "POST /api/chain/plan/apply": {"json": {"run": chain_run("MT")}},
    "POST /api/chain/runs/st-again": {"json": {"run": chain_run("chain")}},
    "POST /api/chain/capacities/apply": {"json": {"run": RUN}},
    "POST /api/chain/settings": {"json": {"values": {"band": 0.2}}},
    "POST /api/control-panel/set": {"json": {"rules": [SWITCH]}},
    "POST /api/control-panel/preview": {"json": {"rules": [SWITCH]}},
    "POST /api/control-panel/values": {"json": {"component": "generators", "column": "carrier"}},
    "POST /api/exports": {"json": {"name": RUN}},
    "POST /api/flex-demand/set": {"json": {"resource": SHIFT}},
    "POST /api/flex-demand/remove": {"json": {"name": after(lambda part, session: part.api("POST", "/api/flex-demand/set", {"sessionId": session, "resource": SHIFT}), "heat")}},
    "POST /api/forge/adjust": {"json": {"adjustments": [ADJUST], "apply": True}},
    "POST /api/forge/adjust/revert": {"json": {"adjustments": [ADJUST], "baseline": an_adjustment, "apply": True}},
    "POST /api/function-log/remove": {"json": {"function": "generation", "entry": a_log_entry}},
    "POST /api/function-log/typed/remove": {"json": {"function": "generation", "sheet": "generators", "column": "p_nom", "name": a_typed_value}},
    "POST /api/function-log/back": {"json": {"function": "generation", "entry": a_log_entry}},
    "POST /api/forge/fill-discount-rate": {"json": {"discountRate": 0.07, "apply": True}},
    "POST /api/forge/query/preview": {"json": QUERY},
    "POST /api/forge/query/apply": {"json": QUERY},
    "POST /api/forge/snap": {"json": {"sheet": "generators", "bufferKm": 50}},
    "POST /api/fuel-costs/contracts/set": {"json": {"contracts": [CONTRACT]}},
    "POST /api/procurement/site": {"json": {"site": "Plant", "load_mw": 10}},
    "POST /api/procurement/rows": {"json": {"table": "offers", "rows": [{"offer": "A", "price": 50, "max_mw": 5}]}},
    "POST /api/procurement/series": {"json": {"name": "spot", "points": [{"snapshot": t, "value": 50} for t in base.TIMES]}},
    "POST /api/fuel-costs/price/set": {"json": {"unit": "MWh_th", "carrier": "gas", "price": 20}},
    "POST /api/fuel-costs/price/remove": {"json": {"carrier": after(lambda part, session: part.api("POST", "/api/fuel-costs/price/set", {"sessionId": session, "unit": "MWh_th", "carrier": "gas", "price": 20}), "gas")}},
    "POST /api/fuel-costs/scenario-price/set": {"json": {"unit": "MWh_th", "scenario": "high", "carrier": "gas", "price": 30}},
    "POST /api/fuel-costs/scenario-price/remove": {"json": {"carrier": "gas", "scenario": after(
        lambda part, session: part.api("POST", "/api/fuel-costs/scenario-price/set", {"sessionId": session, "unit": "MWh_th", "scenario": "high", "carrier": "gas", "price": 30}), "high")}},
    "POST /api/fuel-costs/vom/set": {"json": {"component": "Generator", "name": "gas", "vom": 3}},
    "POST /api/fuel-costs/vom/remove": {"json": {"component": "Generator", "name": after(
        lambda part, session: part.api("POST", "/api/fuel-costs/vom/set", {"sessionId": session, "component": "Generator", "name": "gas", "vom": 3}), "gas")}},
    "POST /api/import/hdf5": of_file("model.h5"), "POST /api/import/netcdf": of_file("model.nc"), "POST /api/import/matpower": of_file("case.m"),
    "POST /api/import/pandapower": of_file("pandapower.json"), "POST /api/import/project": of_file("project.zip"), "POST /api/import/project/load": of_file("project.zip"),
    "POST /api/import/pypsa-csv": of_file("pypsa.zip"), "POST /api/import/pypsa-excel": of_file("pypsa.xlsx"), "POST /api/import/result": of_file("run.xlsx"),
    "POST /api/project-file": of_file("project.db"), "POST /api/session/master/import": of_file("model.xlsx"),
    "POST /api/modules/install": of_file("tab.zip"), "POST /api/plugins/install": of_file("plugin.zip"), "POST /api/session/frontend-plugins": of_file("screen.zip"),
    "POST /api/plugins/{plugin_id}/files": of_file("note.txt"),
    "POST /api/modules/install-path": {"json": {"path": path_of("tab")}},
    "POST /api/modules/{module_id}/enabled": {"json": {"enabled": False}},
    "POST /api/import/run": {"json": {"dataset_ids": ["worldbank_demand"], "filters": {"year": 2020}}},
    "POST /api/market/baseline/decide": {"json": {"way": "whole", "year": 2030}},
    "POST /api/market/capacity-limits/plan": {"json": {"choice": {"mw": 50}}},
    "POST /api/market/contracts/plan": {"json": CHOSEN["contract"]}, "POST /api/market/policies/plan": {"json": CHOSEN["policy"]},
    "POST /api/market/rules/plan": {"json": CHOSEN["rule"]}, "POST /api/market/tariffs/plan": {"json": CHOSEN["tariff"]},
    "POST /api/market/games/settings": {"json": {"settings": {"ask": "least"}}},
    "POST /api/market/settings": {"json": {"settings": MARKET_SETTINGS}},
    "POST /api/market/runs": {"json": {"settings": {"actors": "nobody"}}},  # refused before a program starts: the run of the first part shows the way it works
    "POST /api/market/auction-inputs/set": {"json": {"offers": [OFFER]}},
    "POST /api/physical-risk/session/{sid}/run": {"json": {"perils": ["river_flood"], "scenario": {"rcp": "rcp45", "horizon": 2050}}},
    "POST /api/physical-risk/session/{sid}/finance": {"json": {"runId": "none"}},
    "POST /api/piecewise/check": {"json": {"listName": "generators", "attribute": "marginal_cost", "rows": [{"name": "gas", "p_pu": 0, "value": 40}, {"name": "gas", "p_pu": 1, "value": 60}]}},
    "POST /api/piecewise/quadratic-fit": {"json": {"points": [[0, 0], [0.5, 20], [1, 60]]}},
    "POST /api/plugins/{plugin_id}/action": {"json": {"hook": "fill"}},
    "POST /api/plugins/{plugin_id}/analyze": {"json": {"config": {"value": 7}, "runs": [RUN]}},
    "POST /api/outages": {"json": OUTAGE},
    "POST /api/pollutants/set": {"json": {"pollutants": [POLLUTANT], "factors": [FACTOR]}},
    "POST /api/procurement/flexibility": {"json": {"run": RUN}},
    "POST /api/procurement/optimize": {"json": {"prices": [50, 60, 40, 80], "loadMw": 10, "retail": {"enabled": True, "price": 70}}},
    "POST /api/project-file/build": {"json": {"model": {"buses": [{"name": "grid"}]}}},
    "POST /api/queue": {"params": {"staged": True}, "json": {"scenario": {"discountRate": 0.05}}},
    "POST /api/queue/concurrency": {"json": {"value": 1}},
    "POST /api/runs/{name}/pivot": {"json": {"sheet": "generators", "valueAttributes": ["p"], "groupBy": ["carrier"]}},
    "POST /api/runs/{name}/rename": {"json": {"newName": "second"}},
    "DELETE /api/runs/{name}": {"path": {"name": "second"}},
    "POST /api/screening/datasets": {"files": {"file": upload("series_sites.csv")}, "data": SITES_FORM},
    "POST /api/screening/validate": {"files": {"file": upload("series_sites.csv")}, "data": SITES_FORM},
    "POST /api/screening/lagged": {"json": {"site": "W1"}},
    "POST /api/screening/cluster": {"json": {"k": 2}},
    "POST /api/screening/metrics": {"json": {"weights": {"W1": 0.5, "S1": 0.5}}},
    "POST /api/siting/potentials": {"files": {"file": upload("sites.csv")}, "data": {"name": "check"}},
    "POST /api/siting/potentials/{potential_id}/files": {"files": {"file": upload("sites.csv")}, "data": {}},
    "POST /api/siting/potentials/{potential_id}/availability": {"files": {"file": upload("availability.csv")}, "data": {"timezone": "UTC"}},
    "POST /api/siting/potentials/from-screening": {"json": {"sites": ["W1", "S1"]}},
    "POST /api/siting/preview": {"json": {"potentialId": a_planned_potential}}, "POST /api/siting/apply": {"json": {"potentialId": a_planned_potential}},
    "POST /api/siting/weather": {"json": {"potentialId": lambda part, session: a_planned_potential(part, session, WEATHER)}},
    "POST /api/siting/remove": {"json": {"applications": an_application}},
    "PUT /api/siting/potentials/{potential_id}/plan": {"json": PLAN},
    "POST /api/statistics/query": {"json": {"metric": "supply"}},
    "POST /api/time-units/set": {"json": {"rows": [UNIT]}},
    "POST /api/transform/cluster": {"json": {"nClusters": 1}},
    "POST /api/transform/merge": {"json": {"otherSessionId": lambda part, _session: market(part)}},
    "POST /api/transform/sample": {"json": {"options": {"samplingConfig": {"enabled": True, "mode": "count", "blockSize": 1, "blockCount": 2, "gapSnapshots": 1}}}},
    "POST /api/forge/round": {"json": {"sheet": "generators", "decimals": 1}},
    "POST /api/transform/scale-carrier-capacity": {"json": {"targetMw": 400, "component": "generators", "method": "proportional", "mode": "cap"}},
    "POST /api/transform/seasonal-rating": {"json": {"ratings": {"tie": {"summer": 0.9, "winter": 1.0}}, "summerMonths": [6]}},
    "POST /api/transform/slice": {"json": {"start": 0, "end": 3}},
    "POST /api/transform/temporal": {"json": {"method": "resample", "offset": "4h"}},
    "POST /api/market/games": {"json": {"settings": {"ask": "nobody"}}},  # refused before a program starts: the game of the first part shows the way it works
    "PUT /api/p2x/rfnbo/config": {"json": {"config": {"enabled": True, "temporal": "monthly"}}},
    "PUT /api/scenarios/{scenario_id}": {"json": {"fields": {"label": "High", "carbonPrice": 40}}},
    "PUT /api/scenarios/dsl": {"json": {"text": ""}},
    "PUT /api/import/secrets/{name}": {"path": {"name": "eia_key"}, "json": {"value": "test"}},
}

#: More than the names give: the arguments of a tool. ``session`` picks the session it works in.
TOOLS: dict[str, dict[str, Any]] = {
    "get_metric_options": {"focus": "generator"}, "get_run_pivot": {"sheet": "generators", "values": ["p"], "group_by": ["carrier"]},
    "get_run_series": {"sheet": "generators-p"}, "get_study_result": {"study": "adequacy"}, "derive_series": {"name": "loads-p_set", "mode": "duration", "column": "town"},
    "get_sheet_page": {"name": "generators"}, "get_sheet_stats": {"name": "generators"}, "get_series_window": {"name": "loads-p_set"},
    "get_distinct_values": {"sheet": "generators", "column": "carrier"}, "get_report": {"perspective": "policy-maker"},
    "get_plugin_options": {"name": "carriers"}, "run_plugin_action": {"hook": "fill"}, "run_plugin_analysis": {"config": {"value": 7}},
    "edit_sheet": {"name": "generators", "ops": [{"op": "set", "row": 0, "column": "p_nom", "value": 510}]}, "edit_columns": {"sheet": "generators", "add": {"note": "x"}},
    "get_assumptions": {}, "set_assumptions": {"rows": [{"key": "discount_rate", "value": 0.06, "unit": "fraction", "status": "verified"}]},
    "clear_sheet": {"sheet": "loads"}, "round_values": {"sheet": "generators", "decimals": 1}, "import_series_file": {"sheet": "loads-p_set", "path": path_of("series.csv")},
    "seed_series_sheet": {"sheet": "generators-p_max_pu", "value": 0.5, "replace": True}, "transform_series": {"sheet": "loads-p_set", "op": "scale", "factor": 1.1},
    "ev_reshape_demand": {"fleet_size": 1000, "kwh_per_vehicle_day": 7, "home_charging_share": 1, "home_profile": [1] * 24}, "cluster_network": {"n_clusters": 1}, "cluster_network_hac": {"n_clusters": 1}, "adjust_carrier_capacity": {"target_mw": 400, "component": "generators", "method": "proportional", "mode": "cap"},
    "add_bus": {"name": "west"}, "add_generator": {"name": "g_new", "p_nom": 10}, "add_load": {"name": "l_new", "p_set": 5}, "add_line": {"name": "tie_new", "s_nom": 100},
    "add_storage": {"name": "s_new", "p_nom": 10}, "set_snapshots": {"start": "2030-06-01 00:00", "count": 3, "step_hours": 2}, "add_component": {"name": "g_new", "attributes": {"bus": "grid"}},
    "set_component": {"name": "gas", "attributes": {"p_nom": 210}}, "remove_component": {"names": ["gas"]}, "snap_to_buses": {"sheet": "generators", "buffer_km": 50},
    "set_app_state": {"state": {"ragnarok:check": "7"}}, "set_run_settings": {"values": {"discountRate": 0.07}}, "build_project_file": {"model": {"buses": [{"name": "grid"}]}},
    "submit_solve": {"staged": True}, "submit_scenario": {"staged": True}, "submit_scenarios": {"scenario_ids": lambda part, session: [a_scenario(part, session)], "staged": True},
    "submit_chain": {"staged": True}, "revert_session": {"to_version": an_edit_to_go_back}, "set_queue_concurrency": {"value": 1},
    "rename_run": {"name": RUN, "new_name": "second"}, "delete_run": {"name": "second"}, "get_demand_db_slice": {"country": "KOR", "year_from": 2020}, "import_demand_db": {"country_iso": "KOR", "year_from": 2020}, "import_dataset": {"dataset_ids": ["worldbank_demand"], "filters": {"year": 2020}},
    "import_network": {"path": path_of("model.nc")}, "import_project": {"path": path_of("project.db")}, "import_result": {"path": path_of("run.xlsx")}, "import_master": {"path": path_of("model.xlsx")},
    "derive_from_master": a_master, "import_pypsa_native": {"path": path_of("pypsa.xlsx"), "kind": "pypsa-excel"},  # type: ignore[dict-item]
    "install_plugin": {"path": path_of("plugin.zip")}, "install_frontend_plugin": {"path": path_of("screen.zip")}, "uninstall_frontend_plugin": {"plugin_id": a_screen_plugin},
    "install_tab_module": {"path": path_of("tab")}, "install_tab_module_zip": {"path": path_of("tab.zip")}, "set_tab_module_enabled": {"enabled": False}, "upload_plugin_file": {"path": path_of("note.txt")},
    "set_import_secret": {"name": "eia_key", "value": "test"}, "delete_import_secret": {"name": "eia_key"},
    "export_run": {"dest": lambda part, _s: str(part.folder / "out-run.xlsx")}, "export_model": {"dest": lambda part, _s: str(part.folder / "out.nc")},
    "export_workbook": {"dest": lambda part, _s: str(part.folder / "out.xlsx")}, "export_project_file": {"dest": lambda part, _s: str(part.folder / "out.db")},
    "export_pypsa_native": {"dest": lambda part, _s: str(part.folder / "out-pypsa.xlsx")},
    "upload_siting_potential": {"paths": lambda part, _s: [str(file_of(part, "sites.csv"))], "name": "check"}, "add_siting_files": {"paths": lambda part, _s: [str(file_of(part, "sites.csv"))]},
    "set_siting_availability": {"path": path_of("availability.csv"), "timezone": "UTC"}, "set_siting_plan": {"changes": PLAN}, "preview_siting_potential": {"potential_id": a_planned_potential},
    "apply_siting_potential": {"potential_id": a_planned_potential}, "remove_siting_plants": {"applications": an_application}, "promote_siting_sites": {"sites": ["W1", "S1"]},
    "siting_cluster_sites": {"k": 2}, "upload_siting_dataset": {"timezone": "UTC", "default_unit": "cf", "series_path": path_of("series_sites.csv"), "sites": SCREENING_SITES}, "validate_siting_dataset": {"timezone": "UTC", "default_unit": "cf", "series_path": path_of("series_sites.csv"), "sites": SCREENING_SITES},
    "siting_lagged_correlation": {"site": "W1"}, "siting_portfolio_metrics": {"weights": {"W1": 0.5, "S1": 0.5}},
    "physical_risk_run": {"perils": ["river_flood"], "session_id": a_portfolio}, "physical_risk_get_run": {"run_id": "none", "session_id": a_portfolio},
    "physical_risk_finance": {"run_id": "none", "session_id": a_portfolio}, "physical_risk_set_scenario": {"session_id": a_portfolio, "horizon_year": 2040},
    "physical_risk_transition": {"session_id": a_portfolio}, "physical_risk_edit_assets": {"session_id": a_portfolio, "assets": []}, "physical_risk_get_portfolio": {"session_id": a_portfolio},
    "physical_risk_report": {"session_id": a_portfolio}, "physical_risk_seed": {"default_value_per_mw": 1000000},
    "save_scenario": {"scenario_id": "high", "fields": {"label": "High", "carbonPrice": 40}}, "set_custom_dsl": {"text": ""},
    "set_carbon_price": {"price": 40}, "set_carbon_schedule": {"schedule_id": "path", "schedule": [{"year": 2030, "price": 40}], "name": "Path"},
    "delete_carbon_schedule": {"schedule_id": after(lambda part, session: part.tool(session, "set_carbon_schedule", schedule_id="path", schedule=[{"year": 2030, "price": 40}], confirm=True), "path")},
    "take_back_typed_value": {"function": "generation", "sheet": "generators", "column": "p_nom", "name": a_typed_value},
    "remove_log_entry": {"function": "generation", "entry_id": a_log_entry}, "go_back_in_log": {"function": "generation", "entry_id": a_log_entry},
    "get_log_point": {"function": "generation", "point_id": a_log_point},
    "go_to_log_point": {"places": lambda part, session: [{"function": "generation", "point": a_log_point(part, session)}]},
    "name_log_branch": {"function": "generation", "branch_id": a_log_branch, "name": "check"},
    "adjust_values": {"adjustments": [ADJUST]}, "revert_adjustments": {"adjustments": [ADJUST], "baseline": an_adjustment}, "add_conversion": {"template_id": "electrolyser", "anchor_bus": "grid"},
    "merge_fragment": {"fragment": a_fragment}, "fill_discount_rate": {"discount_rate": 0.07}, "apply_seasonal_rating": {"ratings": {"tie": {"summer": 0.9, "winter": 1.0}}, "summer_months": [6]},
    "set_maintenance": {"name": "gas", "maintainable": True, "maintenance_duration": 4}, "forge_query": QUERY, "merge_models": {"other_session_id": lambda part, _s: market(part)},
    "set_piecewise_curve": {"component": "generators", "name": "gas", "attribute": "marginal_cost", "breakpoints": [[0, 40], [1, 60]]},
    "get_piecewise_curve": {"component": "generators", "name": "gas", "attribute": "marginal_cost"}, "clear_piecewise_curve": {"component": "generators", "name": "gas", "attribute": "marginal_cost"},
    "check_piecewise_options": {"piecewise_options": [{"component": "Generator", "attribute": "marginal_cost", "names": ["gas"]}]},
    "retarget_snapshots": {"step_hours": 2}, "temporal_cluster": {"method": "resample", "offset": "4h"}, "slice_model": {"start": 0, "end": 3}, "set_carrier_growth_limit": {"max_growth": 100},
    "sample_workbook": {"options": {"samplingConfig": {"enabled": True, "mode": "count", "blockSize": 1, "blockCount": 2, "gapSnapshots": 1}}},
    "set_rfnbo_config": {"config": {"enabled": True, "temporal": "monthly"}}, "add_plant": {"type": "bess", "spec": BATTERY, "part": "storage"}, "edit_plant": {"spec": {"pNom": 25}},
    "place_composite": {"type": "bess", "spec": {"pNom": 20, "maxHours": 2, "cyclicSoc": True}, "part": "storage"}, **{tool: {"part": "storage"} for tool in ("list_plant_types", "list_plants", "get_plant_results", "list_composite_templates")}, "save_composite_template": {"name": "two hours"}, "delete_composite_template": {"name": a_template},
    "set_fuel_price": {"price": 20, "unit": "MWh_th"}, "set_vom": {"component": "Generator", "name": "gas", "vom": 3}, "set_fuel_price_scenario": {"scenario": "high", "price": 30, "unit": "MWh_th"}, "set_fuel_contracts": {"contracts": [CONTRACT]},
    "make_procurement_site": {"site": "Plant", "load_mw": 10}, "set_procurement_rows": {"table": "offers", "rows": [{"offer": "A", "price": 50, "max_mw": 5}]}, "set_procurement_series": {"name": "spot", "points": [{"snapshot": t, "value": 50 + i} for i, t in enumerate(base.TIMES)]},
    "set_annual_budget": {"component": "generators", "name": "gas", "attribute": "e_sum_max", "annual": 1000}, "set_pollutants": {"pollutants": [POLLUTANT], "factors": [FACTOR]},
    "set_time_units": {"rows": [UNIT]}, "set_flex_demand": SHIFT, "remove_flex_demand": {"name": after(lambda part, session: part.call_tool(session, "set_flex_demand", SHIFT | {"confirm": True}), "heat")},
    "set_control_switches": {"rules": [SWITCH]}, "preview_control_switches": {"rules": [SWITCH]}, "get_column_values": {"component": "generators", "column": "carrier"},
    "set_chain_path": {"kind": "yearly_limits", "name": a_limit, "rows": PATH}, "delete_chain_path": {"kind": "yearly_limits", "name": a_path}, "set_chain_settings": {"values": {"band": 0.2}},
    "apply_chain_paths": {"run": chain_run("MT")}, "rerun_chain_st": {"run": chain_run("chain")}, "apply_chain_capacities": {"run": RUN}, "set_maintenance_schedule": {"rules": [{"rule": "crew", "max_units": 1}]},
    "set_outages": OUTAGE, **{tool: {"part": "generation"} for tool in ("get_outages", "get_partial_outages", "get_maintenance_plan", "list_retirement_units", "list_expansion_room")},
    "set_partial_outages": {"rows": [{"component": "generators", "name": "gas", "partial_outage_rate": 0.1, "partial_outage_capacity_pu": 0.5}]},
    "set_inflow_scenarios": {"rows": [{"name": "dry", "probability": 1, "source": "model", "factor": 0.8}]}, "set_auction_inputs": {"offers": [OFFER]},
    "optimize_procurement": {"prices": [50, 60, 40, 80], "load_mw": 10, "retail": {"enabled": True, "price": 70}}, "decide_market_baseline": {"way": "whole"}, "set_market_game_settings": {"settings": {"ask": "least"}},
    "set_market_settings": {"settings": MARKET_SETTINGS}, "start_market_game": {"settings": {"ask": "nobody"}}, "start_market_run": {"settings": {"actors": "nobody"}}, "get_market_table": {"table": "prices"},
    "set_market_contract": CHOSEN["contract"]["choice"], "remove_market_contract": {"sheet": "contracts", "row": 1}, "set_market_tariff": CHOSEN["tariff"]["choice"],
    "remove_market_tariff": {"sheet": "debt_limits", "row": 1}, "set_market_rule": {"name": "price_rule", "value": "zonal"}, "set_policy_values": CHOSEN["policy"]["choice"],
    "switch_policy_instrument": {"instrument": "carbon_price", "active": False}, "move_policy_instrument": {"instrument": "carbon_price", "to_from_year": 2031},
    "change_policy_set": {"action": "copy", "new_name": "p2"}, "set_policy_rules": {"block": "carbon_price", "allocation": "priority"}, "order_policies": {"order": ["carbon_price"]}, "set_policy_pair": {"first": "carbon_price", "second": "ppa", "together": False},
    "set_policy_limit": {"block": "carbon_price", "mw": 100}, "set_company_rule": {"applies_to": "generator", "stage": "MT", "decision": "outage", "rule": "month_of_lowest_margin"},
    "set_company_rule_values": {"applies_to": "generator", "decision": "outage", "values": {"months": 2}}, "set_capacity_limit": {"mw": 50, "kind": "total"}, "stop_backend": {"port": 9},
    "pypsa_earth_configure": {"directory": lambda part, _s: str(part.folder)}, "fill_siting_availability": {"potential_id": lambda part, session: a_planned_potential(part, session, WEATHER)},
    "build_starter_pack": {"year": "2030"},
    "save_flow": {"flow": {
        "version": 1, "id": "flow-check", "name": "Check Flow",
        "groups": [{"id": "grp-base", "name": "Base", "kind": "group"}],
        "nodes": [{"id": "n-base", "groupId": "grp-base", "parentId": None, "order": 0, "name": "Base", "kind": "base"}],
    }},
}

#: These take away what the others read, so they come last, in this order.
LAST_ROUTES = ("POST /api/runs/{name}/rename", "DELETE /api/runs/{name}", "DELETE /api/market/games/{game}", "DELETE /api/market/runs/{run}", "POST /api/config/reload", "PUT /api/session-folders", "PUT /api/data-folder",
               "DELETE /api/log")
LAST_TOOLS = ("rename_run", "delete_run", "delete_market_game", "delete_market_run", "reload_config", "open_data_folder", "set_default_data_folder")


def order_of_routes(name: str) -> tuple[int, str]:
    return (LAST_ROUTES.index(name) + 1 if name in LAST_ROUTES else 0), name


def order_of_tools(name: str) -> tuple[int, str]:
    return (LAST_TOOLS.index(name) + 1 if name in LAST_TOOLS else 0), name


def session_of(part: Part, item: str) -> Callable[[Part], str]:
    """What a route or a tool works in: a market of offers, the two regions or the grid."""
    if item.startswith("/api/market/games") or "market_game" in item:
        return game_market
    if (item.startswith("/api/market/") and "auction" not in item) or item in MARKET_TOOLS or ("market" in item and not item.startswith("/")):
        return market
    return chain_grid if item in ("submit_chain", "/api/chain/runs/st-again", "rerun_chain_st") else grid


def shared_session(part: Part, make: Callable[[Part], str] = grid) -> str:
    """One session of each kind for all calls that only read."""
    if make not in part.shared:
        part.shared[make] = make(part)
    return str(part.shared[make])


def request_for(part: Part, name: str, route: Any) -> dict[str, Any]:
    """The request of a route: its path, query and body with every required input that a name or :data:`ROUTES` gives."""
    method, path = name.split(" ", 1)
    more = ROUTES.get(name, {})
    make = session_of(part, path)
    session = shared_session(part, make) if method == "GET" else make(part)
    out: dict[str, Any] = {}
    given = resolved(more.get("path", {}), part, session)
    operation = part.app.openapi()["paths"][path][method.lower()]
    params = {}
    for p in operation.get("parameters", []):
        key = p["name"]
        if p["in"] == "path":
            chosen = given.get(key) if key in given else RUN if key == "name" and path.startswith("/api/runs/") else value_of(key, part, session)
            path = path.replace("{" + key + "}", str(chosen if chosen is not None else "x"))
        elif p["in"] == "query" and (p.get("required") or key in ("session_id", "sessionId")) and (chosen := value_of(key, part, session)) is not None:
            params[key] = chosen
    out["path"], out["params"] = path, params | resolved(more.get("params", {}), part, session)
    content = operation.get("requestBody", {}).get("content", {})
    if "files" in more or "data" in more:
        out["files"], out["data"] = resolved(more.get("files"), part, session), {"sessionId": session} | resolved(more.get("data", {}), part, session)
    elif "application/json" in content:
        schema = content["application/json"]["schema"]
        schema = next((one for one in schema.get("anyOf", []) if "$ref" in one), schema)  # a body that may be left out
        if "$ref" in schema:
            schema = part.app.openapi()["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
        stated = resolved(more["json"], part, session) if "json" in more else {}
        body = {}
        if isinstance(stated, dict):
            for key in schema.get("properties", {}):
                if key not in stated and (key in schema.get("required", []) or key in ("sessionId", "session_id")) and (chosen := value_of(key, part, session)) is not None:
                    body[key] = chosen
        out["json"] = body | stated if isinstance(stated, dict) else stated
    return out


def arguments_for(part: Part, name: str) -> tuple[str, dict[str, Any]]:
    """The session a tool works in and its arguments."""
    from backend.mcp.server import mcp

    tool = mcp._tool_manager.get_tool(name)
    more = TOOLS.get(name, {})
    make = session_of(part, name)
    reads = bool(tool.annotations and tool.annotations.readOnlyHint)
    session = shared_session(part, make) if reads else make(part)
    given = {k: v for k, v in {"wait": False, "poll_seconds": 0, "confirm": True}.items() if k in tool.parameters["properties"]}  # nothing is solved here, so nothing is waited for
    given |= resolved(more, part, session)
    for key in tool.parameters.get("required", []):
        if key not in given and (chosen := value_of(key, part, session)) is not None:
            given[key] = chosen
    return session, given


MARKET_TOOLS = ("get_project_finance", "compare_project_policies", "find_ppa_partners", "add_ppa_contracts", "list_policy_sets", "set_policy_values", "switch_policy_instrument",
                "move_policy_instrument", "change_policy_set", "set_policy_rules", "order_policies", "set_policy_pair", "set_policy_limit", "list_policy_options", "get_policy_results",
                "list_company_rules", "set_company_rule", "set_company_rule_values", "get_capacity_limits", "set_capacity_limit", "get_price_outlook")


def first_event(part: Part, path: str) -> dict[str, Any]:
    """The first message of an endless answer; then the caller goes away."""
    import asyncio

    async def ask() -> dict[str, Any]:
        gone = asyncio.Event()
        got: list[dict[str, Any]] = []
        first = True

        async def receive() -> dict[str, Any]:
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": b"", "more_body": False}
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            got.append(message)
            if message["type"] == "http.response.start" or message.get("body"):
                gone.set()

        scope = {"type": "http", "http_version": "1.1", "method": "GET", "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "scheme": "http",
                 "headers": [], "client": ("test", 1), "server": ("test", 80), "asgi": {"version": "3.0"}}
        task = asyncio.ensure_future(part.app(scope, receive, send))
        await asyncio.wait_for(gone.wait(), 20)
        await asyncio.wait({task}, timeout=2)
        task.cancel()
        return {"status": got[0]["status"], "type": dict(got[0]["headers"]).get(b"content-type", b"").decode()}

    return asyncio.run(ask())
