"""From the run settings and scenarios through the queue to a stored run, and from there to everything that reads it.

One upload (:mod:`backend.tests._base_model`), then every run is that model plus one change. All runs are submitted at once and solved beside each
other by the workers of the queue; the tests only read them. The hand-overs, one row each, are in ``handovers/run_results.tsv``, and
``test_run_results_NN`` is the test of the row NN: that the value of the writer arrives at the reader, that the parts add up, that route, tool and
project file say the same, and the edges, as far as the row says ``yes``. ``handovers/run_results-repeat.tsv`` has the actions that write something
and what happens when they are done twice: ``test_repeat_<action>``.

A test marked ``xfail`` is a bug of the app that waits for its fix; the reason names it.
"""
from __future__ import annotations

import csv
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

import pytest

from backend.tests import _base_model as base
from backend.tests import _function_check as check
from backend.tests._base_model import (
    COST,
    ENERGY,
    LOAD,
    OWNER,
    SIZE,
    TIMES,
    TONNES,
    TOTAL,
    WEIGHT,
    YEARS,
)

RTOL, ATOL = 1e-6, 1e-6
GAS_DEAR = 30.0  # currency per MWh in the scenario; the base has 20
CARBON = 8.0  # currency per t: the order of the units stays coal, gas, oil
SHED, SHED_COST = "grid load shedding", 300.0  # the unit that stands for load that is not served, currency per MWh
AT_ONCE = 4  # runs beside each other
PERIODS = {2030: (3.0, 5.0), 2035: (2.0, 7.0)}  # investment period: (weight of its money, its years)
FACTOR = {name: TONNES[name] / ENERGY[name] for name in ENERGY}  # t per MWh of electricity
#: Folders of the working data of the app: their addresses are fixed when a module is imported.
WORKING = ("runs", "exports", "queue", "session")


# ── the answers by hand ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class Answer:
    """What every reader of a run must say, from the hand rule of the base."""

    load: tuple[float, ...] = LOAD
    cost: dict[str, float] = field(default_factory=lambda: dict(COST))
    carbon: float = 0.0

    @property
    def offers(self) -> dict[str, tuple[float, float]]:
        return {n: (SIZE[n], self.cost[n] + self.carbon * FACTOR[n]) for n in SIZE}

    @property
    def mw(self) -> dict[str, list[float]]:
        return base.dispatch(self.offers, self.load)[0]

    @property
    def energy(self) -> dict[str, float]:
        return {n: WEIGHT * sum(v) for n, v in self.mw.items()}

    @property
    def fuel(self) -> dict[str, float]:
        return {n: e * self.cost[n] for n, e in self.energy.items()}

    @property
    def tonnes(self) -> dict[str, float]:
        return {n: e * FACTOR[n] for n, e in self.energy.items()}

    @property
    def total(self) -> float:
        return sum(self.fuel.values()) + self.carbon * sum(self.tonnes.values())

    @property
    def price(self) -> list[float]:
        """The dearest unit that runs sets the price."""
        return [max(self.offers[n][1] for n in SIZE if self.mw[n][i] > 0) for i in range(len(self.load))]

    @property
    def paid(self) -> float:
        return sum(WEIGHT * p * mw for p, mw in zip(self.price, self.load, strict=True))


BASE = Answer()
#: Each run with its answer. The pathway, the run with too little power and the one with whole numbers have their own tests.
RUNS = {
    "base": BASE, "again": BASE, "staged": BASE, "rolling": BASE, "euro": BASE, "relaxed": BASE,
    "first two": Answer(load=LOAD[:2]),
    "one": Answer(load=LOAD[2:3]),
    "gas dear": Answer(cost=COST | {"gas": GAS_DEAR}),
    "carbon": Answer(carbon=CARBON), "active": Answer(carbon=CARBON),
}


#: The runs that every reader is asked for: each has another answer or is solved another way. The others have the answer of one of these and are read
#: where their own row is tested.
READ = ("base", "first two", "one", "rolling", "gas dear", "carbon")


def differs(found: Any, hand: Any) -> bool:
    """Whether two numbers, lists or dicts of numbers differ; a name that is missing counts as 0."""
    if isinstance(hand, dict):
        return any(differs(found.get(k, 0.0), hand.get(k, 0.0)) for k in {*hand, *found})
    if isinstance(hand, (list, tuple)):
        return len(found) != len(hand) or any(differs(f, h) for f, h in zip(found, hand, strict=True))
    return found is None or found != pytest.approx(hand, rel=RTOL, abs=ATOL)


def same(found: Any, hand: Any) -> None:
    assert not differs(found, hand), f"found {found}, by hand {hand}"


# ── the server and the runs ──────────────────────────────────────────────────

class Lab:
    """The app with its data in a folder of its own, the sessions and the stored runs of this file."""

    def __init__(self, part: check.Part) -> None:
        self.part = part
        self.session = base.load_once(part)
        self.sessions: dict[str, str] = {}
        self.jobs: dict[str, str] = {}
        self.names: dict[str, str] = {}
        self.queue: dict[str, dict[str, Any]] = {}
        self.reruns: list[dict[str, Any]] = []
        self.files: set[str] = set()
        self.answers: dict[str, Any] = {}

    def tool(self, tool: str, session: str | None = None, /, **arguments: Any) -> Any:
        return self.part.call_tool(session or self.session, tool, arguments)[0]

    def copy(self, label: str) -> str:
        self.sessions[label] = base.copy(self.part, self.session, label)
        return self.sessions[label]

    def submit(self, run: str, session: str | None = None, tool: str = "submit_solve", **arguments: Any) -> None:
        out = self.tool(tool, session, wait=False, confirm=True, **arguments)
        self.jobs[run] = out["jobs"][0]["jobId"] if "jobs" in out else out["jobId"]

    def settle(self) -> None:
        """Waits for every submitted run."""
        until = time.monotonic() + 240
        while time.monotonic() < until:
            state = {j["id"]: j for j in self.part.api("GET", "/api/queue")["jobs"]}
            self.queue = {run: state[job] for run, job in self.jobs.items()}
            if all(j["status"] not in ("queued", "running") for j in self.queue.values()):
                break
            time.sleep(0.2)
        failed = {run: (j["status"], j["error"]) for run, j in self.queue.items() if j["status"] != "done"}
        assert not failed, failed
        self.names = {run: j["runName"] for run, j in self.queue.items()}

    def ask(self, tool: str, **arguments: Any) -> Any:
        """A question about stored runs, which do not change: asked once, then the answer is kept."""
        key = f"{tool} {arguments}"
        if key not in self.answers:
            self.answers[key] = self.tool(tool, **arguments)
        return self.answers[key]

    def read(self, tool: str, run: str, **arguments: Any) -> Any:
        return self.ask(tool, run_name=self.names.get(run, run), **arguments)

    def result(self, run: str, key: str) -> Any:
        return self.read("get_analytics", run, fields=[key])["result"][key]


def submit_all(lab: Lab) -> None:
    lab.part.api("POST", "/api/queue/concurrency", {"value": AT_ONCE})
    lab.submit("base")
    lab.submit("again")

    later = lab.copy("later")  # parked, then the project is edited, then started
    lab.submit("staged", later, staged=True)
    lab.tool("set_component", later, component="generators", name="gas", attributes={"marginal_cost": 35}, confirm=True)
    lab.reruns = [lab.tool("rerun_queue_item", later, item_id=lab.jobs["staged"], confirm=True) for _ in range(2)]

    for run, settings in {
        "first two": {"windowStart": TIMES[0], "windowEnd": TIMES[1]},
        "one": {"windowStart": TIMES[2], "windowEnd": TIMES[2]},
        "rolling": {"rolling": True, "rollingWindowHours": 2 * WEIGHT, "rollingOverlapHours": 0},
        "euro": {"currencySymbol": "€", "currencyCode": "EUR"},
    }.items():
        session = lab.copy(run.replace(" ", "-"))
        lab.sessions[run] = session
        lab.tool("set_run_settings", session, values=settings, confirm=True)
        lab.submit(run, session)

    short = lab.copy("short")  # 130 MW for a load of 170
    for unit, mw in {"gas": 20, "oil": 10}.items():
        lab.tool("set_component", short, component="generators", name=unit, attributes={"p_nom": mw}, confirm=True)
    lab.tool("set_run_settings", short, confirm=True, values={"loadShedding": True, "loadSheddingCost": SHED_COST, "solverType": "ipm", "solverThreads": 2})
    lab.submit("short", short)

    lab.sessions["relaxed"] = whole = lab.copy("whole")  # gas runs at 30 MW at least, or not
    lab.tool("set_component", whole, component="generators", name="gas", attributes={"committable": True, "p_min_pu": 0.5}, confirm=True)
    lab.submit("integer", whole, options={"ownerColumn": "carrier"})
    lab.tool("set_run_settings", whole, values={"forceLp": True}, confirm=True)
    lab.submit("relaxed", whole)

    lab.sessions["active"] = plans = lab.copy("plans")
    lab.tool("save_scenario", plans, scenario_id="gas30", confirm=True, fields={
        "label": "Gas dear", "modelOverrides": [{"sheet": "generators", "name": "gas", "column": "marginal_cost", "value": GAS_DEAR}]})
    lab.tool("save_scenario", plans, scenario_id="carbon8", confirm=True, fields={"label": "Carbon at 8", "carbonPrice": CARBON})
    lab.submit("gas dear", plans, "submit_scenario", scenario_id="gas30")
    lab.submit("carbon", plans, "submit_scenarios", scenario_ids=["carbon8"])
    lab.tool("set_active_scenario", plans, scenario_id="carbon8", load=True, confirm=True)
    lab.submit("active", plans)
    lab.tool("delete_scenario", plans, scenario_id="gas30", confirm=True)  # while its run is on the way

    lab.submit("pathway", options={"pathwayConfig": {
        "enabled": True, "planningMode": "pathway", "snapshotMappingMode": "repeat_all_snapshots",
        "periods": [{"period": y, "objectiveWeight": money, "yearsWeight": years} for y, (money, years) in PERIODS.items()]}})


@pytest.fixture(scope="module")
def lab(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Lab]:
    """The app of this process on a data folder of its own; everything changed for it is put back afterwards.

    :class:`check.Part` is made without its guard, which would stay in the process for the tests of other files.
    """
    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.app.project_settings.data_root import data_root

    folder = tmp_path_factory.mktemp("run-results")
    patch = pytest.MonkeyPatch()
    root = data_root().resolve()
    for name, module in list(sys.modules.items()):
        if name.split(".")[0] == "backend":
            for key, value in list(vars(module).items()):
                if isinstance(value, Path) and value.name in WORKING and value.resolve().parent == root:
                    patch.setattr(module, key, folder / "data" / value.name)
                elif isinstance(value, Path) and key in ("SECRETS_PATH", "ENV_FILE"):
                    patch.setattr(module, key, value)  # ``keep_apart`` changes it; this puts it back
    for name, value in (check.own(folder) | {"RAGNAROK_MCP_AUTONOMY": "auto"}).items():
        patch.setenv(name, value)
    patch.setattr(check.Guard, "install", lambda *_: None)
    middleware = list(app.user_middleware)
    app.middleware_stack = None  # an app that has answered before takes no middleware until it is built anew
    try:
        part = check.Part("run-results", folder)
        with TestClient(app) as client:
            part.client = client
            made = Lab(part)
            submit_all(made)
            made.settle()
            yield made
    finally:
        app.user_middleware[:] = middleware
        app.middleware_stack = None
        patch.undo()


# ── the readers ──────────────────────────────────────────────────────────────

def by(rows: list[dict[str, Any]], name: str, value: str) -> dict[str, float]:
    """``{row[name]: row[value]}``; a name that comes twice is added up, so a double count shows."""
    out: dict[str, float] = {}
    for r in rows:
        out[str(r[name])] = out.get(str(r[name]), 0.0) + float(r[value])
    return out


def totals(lab: Lab, run: str, value: str) -> dict[str, float]:
    return {n: v[value] for n, v in lab.read("get_run_totals", run)["items"].items()}


def statistic(lab: Lab, run: str, metric: str, **more: Any) -> dict[str, float]:
    rows = lab.read("get_statistics", run, metric=metric, **more)["rows"]
    return {r["key"].get("carrier") or "load": r["values"][metric] for r in rows}


def analysis(lab: Lab, run: str, topic: str, **more: Any) -> dict[str, Any]:
    return lab.read("get_run_analysis", run, topic=topic, **more)


def beside(lab: Lab, run: str) -> list[str]:
    """The runs of a comparison: all that are read, or the base and this one."""
    return [lab.names[r] for r in READ] if run in READ else [lab.names["base"], lab.names.get(run, run)]


def compared(lab: Lab, run: str, topic: str, key: str) -> Any:
    items = lab.ask("compare_runs", run_names=beside(lab, run), topics=[topic])["items"]
    return next(i for i in items if i["name"] == lab.names.get(run, run))[key]


def compared_statistic(lab: Lab, run: str, metric: str) -> dict[str, float]:
    items = lab.ask("compare_run_statistics", run_names=beside(lab, run), metrics=["supply", "opex", "capacity_factor"])["items"]
    rows = next(i for i in items if i["name"] == lab.names.get(run, run))["statistics"][metric]
    return {k: v for k, v in by(rows, "carrier", "value").items() if k in SIZE}


def series(lab: Lab, run: str, sheet: str) -> dict[str, list[float]]:
    rows = lab.read("get_run_series", run, sheet=sheet)["rows"]
    return {c: [r[c] for r in rows] for c in rows[0] if c != "snapshot"}


def pivot(lab: Lab, run: str) -> dict[str, float]:
    return by(lab.read("get_run_pivot", run, sheet="generators", values=["p"], group_by=["carrier"], chart_type="donut")["items"], "label", "value")


def report(lab: Lab, run: str, perspective: str, title: str) -> Any:
    """The block with this title of a report."""
    blocks = [b for s in lab.read("get_report", run, perspective=perspective)["sections"] for b in s["blocks"]]
    return next(b.get("chart") or b for b in blocks if title in (b.get("title"), (b.get("chart") or {}).get("title")))


def money(text: str) -> float:
    return float(re.sub(r"[^\d.-]", "", text))


def study(lab: Lab, run: str, name: str) -> Any:
    out = lab.read("get_study_result", run, study=name)
    return out["result"][out["resultKeys"][0]]


def owners(per_unit: dict[str, float]) -> dict[str, float]:
    return by([{"owner": OWNER[n], "value": v} for n, v in per_unit.items()], "owner", "value")


#: ``{reader: (what it says of a run, the answer by hand)}``.
READERS: dict[str, tuple[Callable[[Lab, str], Any], Callable[[Answer], Any]]] = {
    # MWh of each unit: the weight of a snapshot counts once
    "totals: energy": (lambda lab, r: totals(lab, r, "energyMwh"), lambda a: a.energy),
    "statistics: supply": (lambda lab, r: statistic(lab, r, "supply"), lambda a: a.energy),
    "statistics: balance, generation = load": (lambda lab, r: statistic(lab, r, "energy_balance"), lambda a: a.energy | {"load": -WEIGHT * sum(a.load)}),
    "compared statistics: supply": (lambda lab, r: compared_statistic(lab, r, "supply"), lambda a: a.energy),
    "compared runs: mix": (lambda lab, r: by(compared(lab, r, "generation-mix", "carrierMix"), "label", "value"), lambda a: a.energy),
    "analytics: mix": (lambda lab, r: by(lab.result(r, "carrierMix"), "label", "value"), lambda a: a.energy),
    "analytics: units": (lambda lab, r: by(lab.result(r, "dispatchByUnit"), "name", "value"), lambda a: a.energy),
    "pivot: energy": (pivot, lambda a: a.energy),
    "analysis: carriers": (lambda lab, r: by(analysis(lab, r, "carrier-performance")["rows"], "carrier", "energyMwh"), lambda a: a.energy),
    "report: mix": (lambda lab, r: by(report(lab, r, "policy-maker", "Energy by carrier")["data"], "label", "value"), lambda a: a.energy),
    # MW: the weight does not count
    "series: dispatch": (lambda lab, r: series(lab, r, "generators-p"), lambda a: a.mw),
    # the load
    "kpis: dispatch": (lambda lab, r: lab.read("get_kpis", r)["kpis"]["dispatchMwh"], lambda a: WEIGHT * sum(a.load)),
    "analysis: load": (lambda lab, r: [analysis(lab, r, "load-analysis")[k] for k in ("systemEnergyMwh", "systemPeakMw", "systemLoadFactor")],
                       lambda a: [WEIGHT * sum(a.load), max(a.load), sum(a.load) / len(a.load) / max(a.load)]),
    "totals: bus": (lambda lab, r: [lab.read("get_run_totals", r, group="buses")["items"]["grid"][k] for k in ("loadMwh", "generationMwh", "averagePrice")],
                    lambda a: [WEIGHT * sum(a.load)] * 2 + [a.paid / WEIGHT / sum(a.load)]),
    "analytics: hours": (lambda lab, r: [lab.result(r, "runMeta")[k] for k in ("snapshotCount", "modeledHours")], lambda a: [len(a.load), WEIGHT * len(a.load)]),
    # the price
    "series: price": (lambda lab, r: series(lab, r, "buses-marginal_price")["grid"], lambda a: a.price),
    "derived: price": (lambda lab, r: lab.read("get_derived", r, metric="system_price")["series"][0]["values"], lambda a: a.price),
    "analysis: price duration": (lambda lab, r: analysis(lab, r, "duration-curve", source="price")["values"], lambda a: sorted(a.price, reverse=True)),
    "study: price formation": (lambda lab, r: [s["price"] for s in study(lab, r, "price-formation")["series"]], lambda a: a.price),
    "kpis: price": (lambda lab, r: [lab.read("get_kpis", r)["kpis"][k] for k in ("avgPrice", "minPrice", "maxPrice")],
                    lambda a: [a.paid / WEIGHT / sum(a.load), min(a.price), max(a.price)]),
    # money: with the carbon price, except n.statistics.opex, which is the fuel cost alone by its definition
    "kpis: cost": (lambda lab, r: money(lab.read("get_kpis", r)["kpis"]["totalCost"]), lambda a: a.total),
    "analytics: cost": (lambda lab, r: by(lab.result(r, "costBreakdown"), "label", "value"),
                        lambda a: {"Fuel cost": sum(a.fuel.values()), "Carbon cost": a.carbon * sum(a.tonnes.values())}),
    "compared runs: cost": (lambda lab, r: sum(by(compared(lab, r, "cost", "costBreakdown"), "label", "value").values()), lambda a: a.total),
    "report: cost": (lambda lab, r: sum(report(lab, r, "policy-maker", "System cost breakdown")["series"][0]["values"]), lambda a: a.total),
    "totals: cost": (lambda lab, r: totals(lab, r, "operatingCost"), lambda a: {n: a.energy[n] * a.offers[n][1] for n in SIZE}),
    "statistics: opex": (lambda lab, r: statistic(lab, r, "opex"), lambda a: a.fuel),
    "compared statistics: opex": (lambda lab, r: compared_statistic(lab, r, "opex"), lambda a: a.fuel),
    "statistics: paid = received": (lambda lab, r: sum(statistic(lab, r, "revenue").values()), lambda _a: 0.0),
    "statistics: paid": (lambda lab, r: -statistic(lab, r, "revenue")["load"], lambda a: a.paid),
    # tonnes
    "totals: tonnes": (lambda lab, r: totals(lab, r, "emissionsTco2"), lambda a: a.tonnes),
    "study: emissions": (lambda lab, r: by(study(lab, r, "emissions-breakdown")["byCarrier"], "carrier", "emissions_tco2"), lambda a: a.tonnes),
    "compared runs: tonnes": (lambda lab, r: by(compared(lab, r, "emissions", "emissionsByCarrier"), "label", "value"), lambda a: a.tonnes),
    "report: tonnes": (lambda lab, r: by(report(lab, r, "policy-maker", "Emissions by carrier")["rows"], "carrier", "emissions_tco2"), lambda a: a.tonnes),
    # the companies: of the run, and of a year
    "study: companies": (lambda lab, r: by(study(lab, r, "company-breakdown")["companies"], "company", "energyMWh"), lambda a: owners(a.energy)),
    "study: company tonnes": (lambda lab, r: by(study(lab, r, "company-breakdown")["companies"], "company", "emissionsTonnes"), lambda a: owners(a.tonnes)),
    "companies: energy of a year": (lambda lab, r: by(lab.read("compare_companies", r)["items"], "company", "energyMWh"),
                                    lambda a: {o: e * 8760 / (WEIGHT * len(a.load)) for o, e in owners(a.energy).items()}),
}


def check_readers(lab: Lab, run: str, answer: Answer, readers: Any = READERS) -> None:
    wrong = {}
    for name in readers:
        say, hand = READERS[name]
        if differs(found := say(lab, run), hand(answer)):
            wrong[name] = {"found": found, "by hand": hand(answer)}
    assert not wrong, wrong


# ── the three questions of a row ─────────────────────────────────────────────

def arrives(lab: Lab, *readers: str) -> None:
    """The base run and the runs with one change say what the hand rule says."""
    wrong = {}
    for run in READ:
        answer = RUNS[run]
        for name in readers:
            say, hand = READERS[name]
            if differs(found := say(lab, run), hand(answer)):
                wrong[run, name] = {"found": found, "by hand": hand(answer)}
    assert not wrong, wrong


def adds_up(lab: Lab, reader: str, whole: Callable[[Answer], float]) -> None:
    """The parts of a reader make the whole, which is counted from the load and the prices and not from the parts."""
    for run in READ:
        same(sum(READERS[reader][0](lab, run).values()), whole(RUNS[run]))


def doors(lab: Lab, tool: str, path: str, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None, run: str = "base", **arguments: Any) -> None:
    """Route and tool give the same."""
    name = lab.names[run]
    found, said = lab.part.api("POST" if body else "GET", path.format(run=name), body, params), lab.read(tool, run, **arguments)
    assert found | {"generatedAt": 0} == said | {"generatedAt": 0}


def settings_doors(lab: Lab, run: str, **hand: Any) -> None:
    """The settings of a session by the tool, by the route and after the way through a project file."""
    session = lab.sessions[run]
    back = f"file-{session}"
    if back not in lab.files:
        saved = lab.tool("export_project_file", session, dest=f"{back}.db")
        lab.tool("import_project", back, path=saved["path"], confirm=True)
        lab.files.add(back)
    for table in (lab.tool("get_run_settings", session), lab.part.api("GET", "/api/session/run-settings", None, {"session_id": session}), lab.tool("get_run_settings", back)):
        values = {r["setting"]: r["value"] for r in table["settings"]}
        assert {k: values[k] for k in hand} == hand


def load_of(answer: Answer) -> float:
    return WEIGHT * sum(answer.load)


def tonnes_of(answer: Answer) -> float:
    return sum(answer.tonnes.values())


def listed(lab: Lab) -> dict[str, dict[str, Any]]:
    """``{name: entry}`` of the stored runs; the route and the tool must agree."""
    runs = lab.tool("list_runs")["runs"]
    assert runs == lab.part.api("GET", "/api/runs")["runs"]
    return {r["name"]: r for r in runs}


def gas_cost(rows: list[dict[str, Any]]) -> float:
    return next(r["marginal_cost"] for r in rows if r["name"] == "gas")


def by_carrier(lab: Lab, run: str) -> dict[str, float]:
    return by(lab.result(run, "carrierMix"), "label", "value")


def cost_of(lab: Lab, run: str) -> float:
    return sum(by(lab.result(run, "costBreakdown"), "label", "value").values())


def resolved(lab: Lab, session: str, scenario: str) -> dict[str, Any]:
    """The body of a scenario's run; the route and the tool must agree."""
    said = lab.tool("describe_scenario", session, scenario_id=scenario)["runBody"]
    found = lab.part.api("POST", "/api/scenarios/resolve", {"sessionId": session, "scenarioId": scenario})
    assert {k: found[k] for k in ("scenario", "options")} == {k: said[k] for k in ("scenario", "options")}
    return said


# ── 01 to 16: from the run settings to the run ───────────────────────────────

def test_run_results_01(lab: Lab) -> None:
    # arrives: only the first two snapshots; 2 h of 90 and 130 MW
    same(by_carrier(lab, "first two"), {"coal": 2 * (90 + 100), "gas": 2 * 30})
    # adds up: the first two, the third and the fourth (2 h of 100 MW coal and 10 MW gas) are the whole run
    last = WEIGHT * (100 * COST["coal"] + 10 * COST["gas"])
    same(cost_of(lab, "first two") + cost_of(lab, "one") + last, cost_of(lab, "base"))
    settings_doors(lab, "first two", windowStart=TIMES[0], windowEnd=TIMES[1])
    # edges: from the snapshot 0, blank, a window of one snapshot
    same([lab.result(r, "runMeta")["snapshotCount"] for r in ("first two", "base", "one")], [2, 4, 1])


def test_run_results_02(lab: Lab) -> None:
    assert lab.queue["one"]["snapshots"] == 1
    tool = {j["id"]: j["snapshots"] for j in lab.tool("get_queue")["jobs"]}
    assert tool[lab.jobs["one"]] == lab.queue["one"]["snapshots"]
    # edges: from the snapshot 0, blank stays blank, all snapshots stated
    assert [lab.queue[r]["snapshots"] for r in ("first two", "base", "relaxed")] == [2, None, 4]


def test_run_results_03(lab: Lab) -> None:
    session = lab.sessions["window back"] = "window-back"
    lab.tool("promote_run", session, run_name=lab.names["first two"], confirm=True, restore_controls=True)
    settings_doors(lab, "window back", windowStart=TIMES[0], windowEnd=TIMES[1])


@pytest.mark.xfail(strict=True, reason="the report leaves the window out when it starts at the snapshot 0: '0 – 2' is missing, '2 – 3' is there")
def test_run_results_04(lab: Lab) -> None:
    text = {r: lab.read("get_report", r, perspective="investor")["subtitle"] for r in ("one", "first two", "base")}
    assert "2 – 3" in text["one"]
    # edges: from the snapshot 0, blank, one snapshot (above)
    assert "0 – 2" in text["first two"]
    assert "–" not in text["base"]


def test_run_results_05(lab: Lab) -> None:
    windows = lab.result("rolling", "runMeta")["rolling"]["windows"]
    assert [(w["solvedCount"], w["acceptedCount"]) for w in windows] == [(2, 2), (2, 2)]
    # adds up: nothing links the snapshots, so two windows give the single run
    same([cost_of(lab, "rolling"), *by_carrier(lab, "rolling").values()], [TOTAL, *ENERGY.values()])
    settings_doors(lab, "rolling", rolling=True, rollingWindowHours=2 * WEIGHT, rollingOverlapHours=0)


def test_run_results_06(lab: Lab) -> None:
    same(series(lab, "active", "buses-marginal_price")["grid"], [10 + 8 * 0.75, 20 + 8 * 0.4, 50 + 8 * 0.6, 20 + 8 * 0.4])
    same(by(lab.result("active", "costBreakdown"), "label", "value"), {"Fuel cost": TOTAL, "Carbon cost": CARBON * 677})
    settings_doors(lab, "active", carbonPrice=CARBON)


def test_run_results_07(lab: Lab) -> None:
    mw = series(lab, "short", "generators-p")[SHED]
    same(mw[2], 170 - 100 - 20 - 10)
    # adds up: the energy to the load, the costs to 780 MWh coal, 100 gas, 40 oil and 80 not served
    same(sum(totals(lab, "short", "energyMwh").values()), WEIGHT * sum(LOAD))
    same(cost_of(lab, "short"), 780 * 10 + 100 * 20 + 40 * 50 + 80 * SHED_COST)
    settings_doors(lab, "short", loadShedding=True, loadSheddingCost=SHED_COST)
    # edges: power left over, blank (no shedding unit), the load equal to the power there is
    same(mw[0], 0)
    assert SHED not in totals(lab, "base", "energyMwh")
    same(mw[1], 130 - 100 - 20 - 10)


def test_run_results_08(lab: Lab) -> None:
    assert (lab.queue["short"]["solver"], lab.queue["short"]["cores"]) == ("ipm", 2)
    settings_doors(lab, "short", solverType="ipm", solverThreads=2)
    assert next(j for j in lab.tool("get_queue")["jobs"] if j["id"] == lab.jobs["short"])["solver"] == "ipm"


def test_run_results_09(lab: Lab) -> None:
    # gas runs at 30 MW or not at all; at 110 MW it takes 20 MW from the coal: 2 h x 20 MW x (20 - 10). Force-LP lets it run at 10 MW.
    same([cost_of(lab, r) for r in ("integer", "relaxed")], [TOTAL + 2 * 20 * 10, TOTAL])
    same([sum(by_carrier(lab, r).values()) for r in ("integer", "relaxed")], [1000, 1000])
    settings_doors(lab, "relaxed", forceLp=True)
    # edges: gas off, blank (the run in whole numbers), gas exactly at its least load of 30 MW
    gas = {r: series(lab, r, "generators-p")["gas"] for r in ("integer", "relaxed")}
    same([gas[r][0] for r in gas], [0, 0])
    same([gas["integer"][3], gas["relaxed"][3]], [30, 10])
    same([gas[r][1] for r in gas], [30, 30])


def test_run_results_10(lab: Lab) -> None:
    # the companies of this run are its carriers
    found = study(lab, "integer", "company-breakdown")
    same(by(found["companies"], "company", "energyMWh"), {"coal": 740, "gas": 240, "oil": 20})
    same(sum(by(found["companies"], "company", "emissionsTonnes").values()), 740 * 0.75 + 240 * 0.4 + 20 * 0.6)


def test_run_results_11(lab: Lab) -> None:
    assert [lab.result(r, "companyStatement")["currency"] for r in ("euro", "base")] == ["€", "$"]
    settings_doors(lab, "euro", currencySymbol="€", currencyCode="EUR")


def test_run_results_12(lab: Lab) -> None:
    assert [lab.read("get_report", r, perspective="investor")["currency"] for r in ("euro", "base")] == ["€", "$"]
    doors(lab, "get_report", "/api/reports/{run}/investor", run="euro", perspective="investor")


@pytest.mark.xfail(strict=True, reason="get_kpis writes $ when no currency is given, though the project and its run say €")
def test_run_results_13(lab: Lab) -> None:
    assert lab.read("get_kpis", "euro")["kpis"]["currencySymbol"] == "€"
    doors(lab, "get_kpis", "/api/runs/{run}/kpis", run="euro")


def of_period(lab: Lab, year: int) -> tuple[float, float, float]:
    """``(MWh, money, t)`` of a period."""
    out = lab.read("get_period_results", "pathway", period=year)["result"]
    return (sum(by(out["carrierMix"], "label", "value").values()), sum(by(out["costBreakdown"], "label", "value").values()),
            out["emissionsBreakdown"]["totalTco2"])


def test_run_results_14(lab: Lab) -> None:
    # both periods have the same dispatch, so only their weights differ: 3 and 2 for the money, 5 and 7 years for the tonnes
    (e1, m1, t1), (e2, m2, t2) = (of_period(lab, y) for y in PERIODS)
    same([e2 / e1, m2 / m1, t2 / t1], [1.0, 2 / 3, 7 / 5])
    same([e1 + e2, m1 + m2, t1 + t2], [sum(by_carrier(lab, "pathway").values()), cost_of(lab, "pathway"), study(lab, "pathway", "emissions-breakdown")["totalTco2"]])
    doors(lab, "get_period_results", "/api/runs/{run}/period/2035", {"fields": "pathway"}, run="pathway", period=2035, fields=["pathway"])


@pytest.mark.xfail(strict=True, reason="periods that repeat the snapshots lose the weights of the snapshots sheet: 500 MWh in a period instead of 1000")
def test_run_results_15(lab: Lab) -> None:
    for year, (weight, years) in PERIODS.items():
        same(of_period(lab, year), [1000, weight * TOTAL, years * 677])
    same(cost_of(lab, "pathway"), (3 + 2) * TOTAL)


# ── 16 to 25: scenarios ──────────────────────────────────────────────────────

def test_run_results_16(lab: Lab) -> None:
    rows = lab.read("get_run_model_sheet", "gas dear", sheet="generators")
    same(gas_cost(rows["rows"]), GAS_DEAR)
    same(gas_cost(lab.tool("get_sheet_page", lab.sessions["plans"], name="generators")["rows"]), COST["gas"])  # the project keeps its own
    # adds up: 200 MWh at 30 instead of 20, and nothing else
    same(cost_of(lab, "gas dear") - cost_of(lab, "base"), 200 * (30 - 20))
    same(by_carrier(lab, "gas dear"), by_carrier(lab, "base"))
    assert lab.part.api("GET", f"/api/runs/{lab.names['gas dear']}/model/sheet/generators") == rows


def test_run_results_17(lab: Lab) -> None:
    same(series(lab, "carbon", "buses-marginal_price")["grid"], [16, 23.2, 54.8, 23.2])
    same(cost_of(lab, "carbon"), TOTAL + CARBON * 677)
    assert resolved(lab, lab.sessions["plans"], "carbon8")["scenario"]["carbonPrice"] == CARBON
    check_readers(lab, "active", RUNS["carbon"], ["totals: cost", "kpis: price"])  # the third door: loaded into the controls


@pytest.mark.xfail(strict=True, reason="a scenario without a window runs the snapshots 0 to 24, not the window of the project (get_run_settings says it does)")
def test_run_results_18(lab: Lab) -> None:
    session = lab.sessions["first two"]
    lab.tool("save_scenario", session, scenario_id="plain", fields={"label": "Plain"}, confirm=True)
    options = resolved(lab, session, "plain")["options"]
    assert (options["snapshotStart"], options["snapshotEnd"]) == (0, 2)


@pytest.mark.xfail(strict=True, reason="a scenario that states no load shedding runs without it, at 1000 per MWh; the project says on, at 300")
def test_run_results_19(lab: Lab) -> None:
    session = lab.sessions["short"]
    lab.tool("save_scenario", session, scenario_id="plain", fields={"label": "Plain"}, confirm=True)
    options = resolved(lab, session, "plain")["options"]
    assert (options["enableLoadShedding"], options["loadSheddingCost"]) == (True, SHED_COST)


def test_run_results_20(lab: Lab) -> None:
    for run, hand in {"euro": {"currencySymbol": "€"}, "short": {"solverType": "ipm", "solverThreads": 2}}.items():
        lab.tool("save_scenario", lab.sessions[run], scenario_id="solver", fields={"label": "Solver"}, confirm=True)
        options = resolved(lab, lab.sessions[run], "solver")["options"]
        assert {k: options[k] for k in hand} == hand


@pytest.mark.xfail(strict=True, reason="a run of submit_scenario is stored as 'bifrost-model'; only submit_scenarios hands its label on")
def test_run_results_21(lab: Lab) -> None:
    assert listed(lab)[lab.names["gas dear"]]["label"] == "Gas dear"


def test_run_results_22(lab: Lab) -> None:
    assert listed(lab)[lab.names["carbon"]]["label"] == "Carbon at 8"  # listed() compares route and tool
    assert lab.queue["carbon"]["label"] == "Carbon at 8"


def test_run_results_23(lab: Lab) -> None:
    session = lab.copy("differences")
    lab.tool("save_scenario", session, scenario_id="a", fields={"carbonPrice": 8}, confirm=True)
    lab.tool("save_scenario", session, scenario_id="b", confirm=True, fields={
        "carbonPrice": 9, "snapshotStart": 1, "snapshotEnd": 3, "modelOverrides": [{"sheet": "generators", "name": "gas", "column": "marginal_cost", "value": 30}]})
    found = {d["setting"]: d["values"] for d in lab.tool("compare_scenarios", session)["differences"]}
    assert set(found) == {"carbonPrice", "snapshotStart", "snapshotEnd", "model.generators.gas.marginal_cost"}
    assert found["carbonPrice"] == {"a": 8, "b": 9}
    assert found["model.generators.gas.marginal_cost"] == {"a": None, "b": 30}
    assert (found["snapshotStart"]["b"], found["snapshotEnd"]["b"]) == (1, 3)


def test_run_results_24(lab: Lab) -> None:
    session = lab.sessions["plans"]
    settings_doors(lab, "plans", carbonPrice=CARBON)  # makes the project file
    back = lab.tool("describe_scenario", f"file-{session}", scenario_id="carbon8")
    assert back["runBody"]["scenario"]["carbonPrice"] == CARBON
    assert back == lab.tool("describe_scenario", session, scenario_id="carbon8")
    assert lab.part.api("GET", "/api/scenarios", None, {"session_id": f"file-{session}"}) == lab.part.api("GET", "/api/scenarios", None, {"session_id": session})


def test_run_results_25(lab: Lab) -> None:
    assert [s["id"] for s in lab.tool("list_scenarios", lab.sessions["plans"])["scenarios"]] == ["carbon8"]
    assert lab.names["gas dear"] in listed(lab)
    same(lab.read("get_kpis", "gas dear")["kpis"]["dispatchMwh"], 1000)


# ── 26 to 31: the queue ──────────────────────────────────────────────────────

def test_run_results_26(lab: Lab) -> None:
    # the project says 35 since before the run was started; the run was put in the queue at 20
    same(gas_cost(lab.tool("get_sheet_page", lab.sessions["later"], name="generators")["rows"]), 35)
    same(gas_cost(lab.read("get_run_model_sheet", "staged", sheet="generators")["rows"]), COST["gas"])
    same(cost_of(lab, "staged"), TOTAL)


def test_run_results_27(lab: Lab) -> None:
    times = [(datetime.fromisoformat(j["startedAt"]), datetime.fromisoformat(j["finishedAt"])) for j in lab.queue.values()]
    together = max(sum(a <= start < b for a, b in times) for start, _ in times)
    assert 2 <= together <= AT_ONCE  # more at once than one, never more than allowed
    said = lab.part.api("GET", "/api/queue")
    assert said["concurrency"] == lab.tool("get_queue")["concurrency"] == AT_ONCE
    # edges: 0 becomes 1, blank is refused, more than the machine has becomes what it has
    put = "/api/queue/concurrency"
    assert lab.part.api("POST", put, {"value": 0})["concurrency"] == 1
    assert lab.part.client.post(put, json={"value": ""}).status_code == 400
    assert lab.tool("set_queue_concurrency", value=said["cpuCount"] + 1, confirm=True)["concurrency"] == said["cpuCount"]
    lab.part.api("POST", put, {"value": AT_ONCE})


def test_run_results_28(lab: Lab) -> None:
    session = lab.sessions["from the queue"] = "from-the-queue"
    lab.tool("load_queue_item", session, item_id=lab.jobs["gas dear"], confirm=True)
    same(gas_cost(lab.tool("get_sheet_page", session, name="generators")["rows"]), GAS_DEAR)
    lab.tool("load_queue_item", session, item_id=lab.jobs["first two"], confirm=True, restore_controls=True)
    same(gas_cost(lab.tool("get_sheet_page", session, name="generators")["rows"]), COST["gas"])
    settings_doors(lab, "from the queue", windowStart=TIMES[0], windowEnd=TIMES[1])
    found = lab.part.api("POST", f"/api/queue/{lab.jobs['first two']}/import", None, {"session_id": session})
    assert (found["snapshotStart"], found["snapshotEnd"]) == (0, 2)


def test_run_results_29(lab: Lab) -> None:
    job = lab.tool("submit_solve", staged=True, confirm=True)["jobId"]
    waiting, said = (next(j for j in q["jobs"] if j["id"] == job) for q in (lab.part.api("GET", "/api/queue"), lab.tool("get_queue")))
    lab.tool("delete_queue_item", item_id=job, confirm=True)
    alike = [r["durationSeconds"] for r in listed(lab).values() if r.get("solveProfile") == waiting["solveProfile"] and r.get("durationSeconds")]
    assert len(alike) >= 5
    assert waiting["estimate"]["seconds"] == pytest.approx(median(alike[:5]), abs=0.051)  # the newest five; seconds have one place
    assert waiting["estimate"] == said["estimate"]


def test_run_results_30(lab: Lab) -> None:
    runs = listed(lab)
    assert set(lab.names.values()) <= set(runs)
    # adds up: each job has made one run, also the same run asked for twice
    solved = [r for r in runs.values() if r["origin"] == "solve"]
    assert len(solved) == len(lab.jobs) == len(set(lab.names.values()))
    assert lab.names["base"] != lab.names["again"]


def test_run_results_31(lab: Lab) -> None:
    assert lab.part.api("GET", "/api/health")["checks"]["runs"]["count"] == len(listed(lab))


# ── 32 to 36: the KPIs ───────────────────────────────────────────────────────

def test_run_results_32(lab: Lab) -> None:
    arrives(lab, "kpis: dispatch")
    same(lab.read("get_kpis", "base")["kpis"]["dispatchMwh"], 780 + 200 + 20)
    doors(lab, "get_kpis", "/api/runs/{run}/kpis")


@pytest.mark.xfail(strict=True, reason="kpis.loadFactor divides the served energy by the peak of the load: 0.676 with load shed, load-analysis says 0.735")
def test_run_results_33(lab: Lab) -> None:
    factor = sum(LOAD) / 4 / 170
    same(analysis(lab, "short", "load-analysis")["systemLoadFactor"], factor)
    same(lab.read("get_kpis", "short")["kpis"]["loadFactor"], factor)
    doors(lab, "get_kpis", "/api/runs/{run}/kpis", run="short")


def test_run_results_34(lab: Lab) -> None:
    arrives(lab, "kpis: price")
    same(lab.read("get_kpis", "base")["kpis"]["avgPrice"] * 1000, 2 * (90 * 10 + 130 * 20 + 170 * 50 + 110 * 20))  # what the load pays
    doors(lab, "get_kpis", "/api/runs/{run}/kpis", run="gas dear")


def test_run_results_35(lab: Lab) -> None:
    arrives(lab, "kpis: cost")
    same(money(lab.read("get_kpis", "carbon")["kpis"]["totalCost"]), TOTAL + CARBON * 677)
    doors(lab, "get_kpis", "/api/runs/{run}/kpis", run="carbon")


@pytest.mark.xfail(strict=True, reason="the summary rounds the tonnes to whole kilotonnes: 677 t read as 1 kt, 309 t as 0 kt")
def test_run_results_36(lab: Lab) -> None:
    for run in ("base", "first two"):
        kilotonnes = money(lab.read("get_kpis", run)["kpis"]["emissions"].split()[0])
        assert 1000 * kilotonnes == pytest.approx(tonnes_of(RUNS[run]), rel=0.01)
    doors(lab, "get_kpis", "/api/runs/{run}/kpis")


# ── 37 to 41: the statistics of PyPSA ────────────────────────────────────────

def statistic_doors(lab: Lab, metric: str, **more: Any) -> None:
    body = {"runName": lab.names["base"], "metric": metric, **({"aggregateTime": more["aggregate_time"]} if more else {})}
    doors(lab, "get_statistics", "/api/statistics/query", None, body, metric=metric, **more)


def test_run_results_37(lab: Lab) -> None:
    arrives(lab, "statistics: supply", "statistics: balance, generation = load")
    adds_up(lab, "statistics: balance, generation = load", lambda _a: 0.0)
    adds_up(lab, "statistics: supply", load_of)
    statistic_doors(lab, "supply")


def test_run_results_38(lab: Lab) -> None:
    arrives(lab, "statistics: opex")
    adds_up(lab, "statistics: opex", lambda a: a.total - a.carbon * tonnes_of(a))  # the fuel alone, by its definition
    statistic_doors(lab, "opex")


def test_run_results_39(lab: Lab) -> None:
    arrives(lab, "statistics: paid", "statistics: paid = received")
    same(sum(v for k, v in statistic(lab, "base", "revenue").items() if k != "load"), 28400)  # the units receive what the load pays
    statistic_doors(lab, "revenue")


def test_run_results_40(lab: Lab) -> None:
    hand = {"coal": 780 / (100 * 8), "gas": 200 / (60 * 8), "oil": 20 / (40 * 8)}
    found = statistic(lab, "base", "capacity_factor", aggregate_time="mean")
    assert {n: found[n] for n in SIZE} == pytest.approx(hand, rel=1e-3)  # it is rounded to 4 places
    statistic_doors(lab, "capacity_factor", aggregate_time="mean")


@pytest.mark.xfail(strict=True, reason="get_statistics adds the capacity factor up over the hours unless told otherwise: coal 7.8 instead of 0.975")
def test_run_results_41(lab: Lab) -> None:
    found = statistic(lab, "base", "capacity_factor")
    assert {n: found[n] for n in SIZE} == pytest.approx({"coal": 780 / 800, "gas": 200 / 480, "oil": 20 / 320}, rel=1e-3)
    statistic_doors(lab, "capacity_factor")


# ── 42 to 51: totals, assets, series, pivot ──────────────────────────────────

def totals_doors(lab: Lab, run: str, group: str = "generators") -> None:
    found = lab.part.api("GET", f"/api/runs/{lab.names[run]}/derived")[group]
    assert found == lab.read("get_run_totals", run, group=group)["items"]


def test_run_results_42(lab: Lab) -> None:
    arrives(lab, "totals: energy")
    adds_up(lab, "totals: energy", load_of)
    totals_doors(lab, "base")


def test_run_results_43(lab: Lab) -> None:
    arrives(lab, "totals: cost")
    adds_up(lab, "totals: cost", lambda a: a.total)
    totals_doors(lab, "carbon")


def test_run_results_44(lab: Lab) -> None:
    arrives(lab, "totals: tonnes")
    adds_up(lab, "totals: tonnes", tonnes_of)
    totals_doors(lab, "first two")


def test_run_results_45(lab: Lab) -> None:
    arrives(lab, "totals: bus")
    bus = lab.read("get_run_totals", "base", group="buses")["items"]["grid"]
    same(bus["loadMwh"], bus["generationMwh"])
    totals_doors(lab, "base", "buses")


def test_run_results_46(lab: Lab) -> None:
    items = {i["name"]: i["totals"] for i in lab.read("get_asset_details", "carbon", kind="generators")["items"]}
    hand = RUNS["carbon"]
    for key, parts in {"energyMwh": hand.energy, "emissionsTco2": hand.tonnes, "carbonCost": {n: CARBON * t for n, t in hand.tonnes.items()}}.items():
        same({n: v[key] for n, v in items.items()}, parts)
    same([sum(v[k] for v in items.values()) for k in ("energyMwh", "emissionsTco2", "operatingCost")], [1000, 677, TOTAL + CARBON * 677])
    doors(lab, "get_asset_details", "/api/runs/{run}/assets", {"kind": "generators"}, run="carbon", kind="generators")


def test_run_results_47(lab: Lab) -> None:
    def tonnes(run: str) -> dict[str, float]:
        items = lab.read("get_metric_options", run, focus="generator", timeframe="aggregated")["items"]
        row = next(i for i in items if i["key"] == "emissions")["rows"][0]
        return {n: row.get(n, 0.0) for n in SIZE}

    for run in READ:
        same(tonnes(run), RUNS[run].tonnes)
    same(sum(tonnes("base").values()), 677)
    doors(lab, "get_metric_options", "/api/runs/{run}/metrics", {"focus": "generator", "timeframe": "aggregated"}, focus="generator", timeframe="aggregated")


def test_run_results_48(lab: Lab) -> None:
    arrives(lab, "series: dispatch")
    for run in READ:
        same([sum(mw) for mw in zip(*series(lab, run, "generators-p").values(), strict=True)], list(RUNS[run].load))
    doors(lab, "get_run_series", "/api/runs/{run}/series/generators-p", sheet="generators-p")


def test_run_results_49(lab: Lab) -> None:
    arrives(lab, "series: price")
    for run in READ:  # with the load it is what the load pays
        same(sum(WEIGHT * p * mw for p, mw in zip(series(lab, run, "buses-marginal_price")["grid"], RUNS[run].load, strict=True)), -statistic(lab, run, "revenue")["load"])
    doors(lab, "get_run_series", "/api/runs/{run}/series/buses-marginal_price", sheet="buses-marginal_price")


def test_run_results_50(lab: Lab) -> None:
    arrives(lab, "derived: price")
    found = lab.read("get_derived", "base", metric="system_price")["series"][0]["values"]
    same(sum(WEIGHT * p * mw for p, mw in zip(found, LOAD, strict=True)), 28400)
    doors(lab, "get_derived", "/api/runs/{run}/derived/system_price", metric="system_price")


def test_run_results_51(lab: Lab) -> None:
    arrives(lab, "pivot: energy")
    adds_up(lab, "pivot: energy", load_of)
    asked = {"sheet": "generators", "valueAttributes": ["p"], "groupBy": ["carrier"], "chartType": "donut"}
    doors(lab, "get_run_pivot", "/api/runs/{run}/pivot", None, asked, sheet="generators", values=["p"], group_by=["carrier"], chart_type="donut")


# ── 52 to 55: the analysis cards ─────────────────────────────────────────────

def analysis_doors(lab: Lab, topic: str, **more: Any) -> None:
    doors(lab, "get_run_analysis", f"/api/runs/{{run}}/analysis/{topic}", {{"base_year": "baseYear", "base_price": "basePrice"}.get(k, k): v for k, v in more.items()}, topic=topic, **more)


def test_run_results_52(lab: Lab) -> None:
    arrives(lab, "analysis: carriers")
    adds_up_rows = by(analysis(lab, "base", "carrier-performance")["rows"], "carrier", "energyMwh")
    same(sum(adds_up_rows.values()), analysis(lab, "base", "load-analysis")["systemEnergyMwh"])
    analysis_doors(lab, "carrier-performance")


def test_run_results_53(lab: Lab) -> None:
    arrives(lab, "analysis: load")
    whole = analysis(lab, "short", "load-analysis")  # the load, served or not
    same([whole["systemEnergyMwh"], whole["systemPeakMw"]], [1000, 170])
    analysis_doors(lab, "load-analysis")


def test_run_results_54(lab: Lab) -> None:
    arrives(lab, "analysis: price duration")
    same(sum(analysis(lab, "base", "duration-curve", source="price")["values"]), 10 + 20 + 50 + 20)
    analysis_doors(lab, "duration-curve", source="price")


#: What each unit keeps in the run: 2 h x (price - its cost) x MW.
MARGIN = {"coal": 2 * (10 * 100 + 40 * 100 + 10 * 100), "gas": 2 * 30 * 60, "oil": 0.0}


def test_run_results_55(lab: Lab) -> None:
    asked = {"base_year": 2030, "years": 2, "base_price": 40.0}
    found = by(analysis(lab, "base", "transition-risk", **asked)["companies"], "company", "baseNetMargin")
    # a year has 8760 / 8 of the run; at 40 per tonne North loses 585 t, South 80 + 12 t
    same(found, {"North": (12000 - 40 * 585) / YEARS, "South": (3600 - 40 * 92) / YEARS})
    same(sum(found.values()), (15600 - 40 * 677) / YEARS)
    analysis_doors(lab, "transition-risk", **asked)


# ── 56 to 59: comparisons ────────────────────────────────────────────────────

def compare_doors(lab: Lab, topic: str) -> None:
    names = [lab.names["base"], lab.names["gas dear"]]
    found = lab.part.api("GET", "/api/results/compare", None, {"runs": ",".join(names), "topics": topic})
    said = lab.tool("compare_run_statistics", run_names=names) if topic == "statistics" else lab.tool("compare_runs", run_names=names, topics=[topic])
    assert found == said


def test_run_results_56(lab: Lab) -> None:
    arrives(lab, "compared runs: mix")
    adds_up(lab, "compared runs: mix", load_of)
    compare_doors(lab, "generation-mix")


def test_run_results_57(lab: Lab) -> None:
    arrives(lab, "compared runs: cost")
    items = lab.tool("compare_runs", run_names=[lab.names["base"], lab.names["gas dear"]], topics=["cost"])["items"]
    cost = [sum(by(i["costBreakdown"], "label", "value").values()) for i in items]
    same(cost[1] - cost[0], 200 * (30 - 20))
    compare_doors(lab, "cost")


def test_run_results_58(lab: Lab) -> None:
    arrives(lab, "compared runs: tonnes")
    adds_up(lab, "compared runs: tonnes", tonnes_of)
    compare_doors(lab, "emissions")


def test_run_results_59(lab: Lab) -> None:
    arrives(lab, "compared statistics: supply", "compared statistics: opex")
    assert compared_statistic(lab, "base", "capacity_factor") == pytest.approx({"coal": 780 / 800, "gas": 200 / 480, "oil": 20 / 320}, rel=1e-3)
    adds_up(lab, "compared statistics: supply", load_of)
    compare_doors(lab, "statistics")


# ── 60 to 63: reports ────────────────────────────────────────────────────────

def report_doors(lab: Lab) -> None:
    doors(lab, "get_report", "/api/reports/{run}/policy-maker", perspective="policy-maker")


def test_run_results_60(lab: Lab) -> None:
    arrives(lab, "report: mix")
    adds_up(lab, "report: mix", load_of)
    report_doors(lab)


def test_run_results_61(lab: Lab) -> None:
    arrives(lab, "report: cost")
    same(sum(report(lab, "carbon", "policy-maker", "System cost breakdown")["series"][0]["values"]), TOTAL + CARBON * 677)
    report_doors(lab)


def test_run_results_62(lab: Lab) -> None:
    arrives(lab, "report: tonnes")
    adds_up(lab, "report: tonnes", tonnes_of)
    report_doors(lab)


@pytest.mark.xfail(strict=True, reason="the report states t per hour as t of a snapshot: the line adds up to 338.5 t, the run has 677 t")
def test_run_results_63(lab: Lab) -> None:
    line = report(lab, "base", "policy-maker", "System emissions over time")
    assert line["unit"] == "tCO2e"
    same(line["series"][0]["values"], [2 * 90 * 0.75, 2 * (75 + 30 * 0.4), 2 * (75 + 60 * 0.4 + 10 * 0.6), 2 * (75 + 10 * 0.4)])
    same(sum(line["series"][0]["values"]), 677)


# ── 64 to 69: studies that read a run ────────────────────────────────────────

def study_doors(lab: Lab, name: str, key: str, run: str = "base") -> None:
    assert study(lab, run, name) == lab.part.api("GET", f"/api/runs/{lab.names[run]}/analytics")["result"][key]


def test_run_results_64(lab: Lab) -> None:
    arrives(lab, "study: price formation")
    same(sum(WEIGHT * s["price"] * mw for s, mw in zip(study(lab, "base", "price-formation")["series"], LOAD, strict=True)), 28400)
    study_doors(lab, "price-formation", "priceFormation")


def test_run_results_65(lab: Lab) -> None:
    arrives(lab, "study: emissions")
    adds_up(lab, "study: emissions", tonnes_of)
    study_doors(lab, "emissions-breakdown", "emissionsBreakdown")


def test_run_results_66(lab: Lab) -> None:
    arrives(lab, "study: companies", "study: company tonnes")
    adds_up(lab, "study: companies", load_of)
    study_doors(lab, "company-breakdown", "companies")


def test_run_results_67(lab: Lab) -> None:
    arrives(lab, "companies: energy of a year")
    adds_up(lab, "companies: energy of a year", lambda a: 8760 * sum(a.load) / len(a.load))
    doors(lab, "compare_companies", "/api/runs/{run}/companies")


def test_run_results_68(lab: Lab) -> None:
    found = by(study(lab, "base", "company-statement")["companies"], "company", "netMargin")
    same(found, {o: m / YEARS for o, m in owners(MARGIN).items()})
    same(sum(found.values()), (28400 - TOTAL) / YEARS)  # what the load pays less what the units cost
    study_doors(lab, "company-statement", "companyStatement")


@pytest.mark.xfail(strict=True, reason="optimize_procurement takes the prices of a run as hours: the 2 h of a snapshot are lost, the bill is half")
def test_run_results_69(lab: Lab) -> None:
    bill = lab.tool("optimize_procurement", load_mw=50, run_name=lab.names["base"], retail={"enabled": True, "price": 60})
    same(bill["baseline"]["expectedCost"], 2 * 50 * (10 + 20 + 50 + 20))


# ── 70 to 71: one investment period ──────────────────────────────────────────

def test_run_results_70(lab: Lab) -> None:
    shares = {y: by(lab.read("get_period_results", "pathway", period=y, fields=["carrierMix"])["result"]["carrierMix"], "label", "value") for y in PERIODS}
    for mix in shares.values():  # every period has the dispatch of the base; its hours are the matter of row 15
        same({n: v / sum(mix.values()) for n, v in mix.items()}, {n: v / 1000 for n, v in ENERGY.items()})
    same({n: sum(mix[n] for mix in shares.values()) for n in SIZE}, by_carrier(lab, "pathway"))
    doors(lab, "get_period_results", "/api/runs/{run}/period/2030", {"fields": "carrierMix"}, run="pathway", period=2030, fields=["carrierMix"])
    # edges: the year 0, no period (a run without periods), a year after the last
    for run, year in (("pathway", 0), ("base", 2030), ("pathway", 2036)):
        assert lab.part.client.get(f"/api/runs/{lab.names[run]}/period/{year}").status_code == 400


def test_run_results_71(lab: Lab) -> None:
    kpis = {y: lab.read("get_kpis", "pathway", period=y)["kpis"] for y in PERIODS}
    for y, k in kpis.items():
        same([k["dispatchMwh"], money(k["totalCost"])], of_period(lab, y)[:2])
    same(sum(money(k["totalCost"]) for k in kpis.values()), money(lab.read("get_kpis", "pathway")["kpis"]["totalCost"]))
    doors(lab, "get_kpis", "/api/runs/{run}/kpis", {"period": 2035}, run="pathway", period=2035)


# ── 72 to 78: what is stored with a run ──────────────────────────────────────

def stored_doors(lab: Lab, run: str = "base") -> None:
    doors(lab, "get_analytics", "/api/runs/{run}/analytics", run=run)


def test_run_results_72(lab: Lab) -> None:
    arrives(lab, "analytics: mix")
    adds_up(lab, "analytics: mix", load_of)
    stored_doors(lab)


def test_run_results_73(lab: Lab) -> None:
    arrives(lab, "analytics: cost")
    adds_up(lab, "analytics: cost", lambda a: a.total)
    stored_doors(lab, "carbon")


def test_run_results_74(lab: Lab) -> None:
    arrives(lab, "analytics: units")
    adds_up(lab, "analytics: units", load_of)
    stored_doors(lab, "gas dear")


@pytest.mark.xfail(strict=True, reason="get_analytics says dispatchByUnit adds up to carrierMix; the mix leaves the load shed out: 920 MWh, the units have 1000")
def test_run_results_75(lab: Lab) -> None:
    units = sum(by(lab.result("short", "dispatchByUnit"), "name", "value").values())
    same(units, 1000)
    same(sum(by_carrier(lab, "short").values()), units)


def test_run_results_76(lab: Lab) -> None:
    arrives(lab, "analytics: hours")
    same(sum(lab.result("base", "runMeta")["snapshotWeights"]), 8)
    stored_doors(lab, "one")


@pytest.mark.xfail(strict=True, reason="History shows the demand of the whole workbook: 1000 MWh for a run of the first two snapshots, which have 440")
def test_run_results_77(lab: Lab) -> None:
    runs = listed(lab)  # compares route and tool
    same(runs[lab.names["base"]]["totalDemandMwh"], 1000)
    same(runs[lab.names["first two"]]["totalDemandMwh"], 2 * (90 + 130))
    same(runs[lab.names["first two"]]["totalDemandMwh"], sum(by_carrier(lab, "first two").values()))


@pytest.mark.xfail(strict=True, reason="History shows the run option snapshotWeight, always 1, as hours per snapshot: '1h res', the snapshots have 2 h")
def test_run_results_78(lab: Lab) -> None:
    assert listed(lab)[lab.names["carbon"]]["resolutionHours"] == WEIGHT


# ── 79 to 85: the life of a stored run ───────────────────────────────────────

def comes_back(lab: Lab, kind: str) -> None:
    """The run with the carbon price goes out as a file and comes back as a run, by the tools and by the routes."""
    file = lab.tool("export_run", run_name=lab.names["carbon"], kind=kind)
    back = lab.tool("import_result", path=file["path"], confirm=True)["run"]
    assert back != lab.names["carbon"]
    check_readers(lab, back, RUNS["carbon"])
    same(cost_of(lab, back), TOTAL + CARBON * 677)
    data = lab.part.api("GET", f"/api/runs/{lab.names['carbon']}/{kind}")
    sent = lab.part.client.post("/api/import/result", files={"file": (Path(file["path"]).name, data)})
    assert sent.status_code == 200, sent.text
    check_readers(lab, sent.json()["name"], RUNS["carbon"], ["totals: energy", "analytics: cost"])


def test_run_results_79(lab: Lab) -> None:
    comes_back(lab, "package")


def test_run_results_80(lab: Lab) -> None:
    comes_back(lab, "xlsx")


def test_run_results_81(lab: Lab) -> None:
    old = lab.names["again"]
    lab.tool("rename_run", name=old, new_name="Base by hand", confirm=True)
    lab.names["again"] = "Base by hand"
    runs = listed(lab)
    assert old not in runs
    assert runs["Base by hand"]["label"] == "Base by hand"
    check_readers(lab, "again", BASE)
    adds = READERS["totals: energy"][0](lab, "again")
    same(sum(adds.values()), 1000)
    doors(lab, "get_kpis", "/api/runs/{run}/kpis", run="again")
    assert lab.part.client.get(f"/api/runs/{old}/kpis").status_code == 404


@pytest.mark.xfail(strict=True, reason="rename_run changes the label in the list only: comparisons and reports keep the old one")
def test_run_results_82(lab: Lab) -> None:
    lab.tool("rename_run", name=lab.names["one"], new_name="One snapshot", confirm=True)
    lab.names["one"] = "One snapshot"
    assert compared(lab, "one", "cost", "label") == "One snapshot"
    assert lab.read("get_report", "one", perspective="investor")["title"] == "One snapshot"
    doors(lab, "get_report", "/api/reports/{run}/investor", run="one", perspective="investor")


def test_run_results_83(lab: Lab) -> None:
    lab.tool("promote_run", "by-tool", run_name=lab.names["gas dear"], confirm=True)
    lab.part.api("POST", f"/api/runs/{lab.names['gas dear']}/promote", {"sessionId": "by-route"})
    sheets = [lab.tool("get_sheet_page", s, name="generators") for s in ("by-tool", "by-route")]
    same(gas_cost(sheets[0]["rows"]), GAS_DEAR)
    assert sheets[0]["rows"] == sheets[1]["rows"]


def test_run_results_84(lab: Lab) -> None:
    file = lab.tool("export_run", run_name=lab.names["euro"], kind="xlsx")
    name = lab.tool("import_result", path=file["path"], confirm=True)["run"]
    count = len(listed(lab))
    assert lab.tool("delete_run", name=name, confirm=True)["deleted"] is True
    assert name not in listed(lab)
    assert len(listed(lab)) == count - 1
    assert lab.names["euro"] in listed(lab)  # the run it was made from stays
    for path in ("kpis", "analytics", "derived", "assets", "companies", "analysis/load-analysis"):
        assert lab.part.client.get(f"/api/runs/{name}/{path}").status_code == 404
    with pytest.raises(Exception, match="404"):
        lab.read("get_kpis", name)


def test_run_results_85(lab: Lab) -> None:
    newest = lab.tool("list_runs")["runs"][0]["name"]
    said = lab.tool("get_report", run_name="latest", perspective="investor")
    assert said["runName"] == newest
    assert lab.part.api("GET", "/api/reports/latest/investor")["runName"] == newest


@pytest.mark.xfail(strict=True, reason="compare_run_statistics gives no opex for any run as soon as one of them has a committable unit; by hand 12800 and 13200")
def test_run_results_86(lab: Lab) -> None:
    names = [lab.names[r] for r in ("base", "integer")]
    items = lab.ask("compare_run_statistics", run_names=names, metrics=["supply", "opex"])["items"]
    found = [by(i["statistics"]["opex"], "carrier", "value") for i in items]
    same([{n: f.get(n) for n in SIZE} for f in found], [{"coal": 7800, "gas": 4000, "oil": 1000}, {"coal": 7400, "gas": 4800, "oil": 1000}])
    same([sum(f.values()) for f in found], [12800, 13200])
    assert items == lab.part.api("GET", "/api/results/compare", None, {"runs": ",".join(names), "topics": "statistics", "metrics": "supply,opex"})["items"]


# ── the same action twice ────────────────────────────────────────────────────
# Doing it again is right and is not stopped. These tests record whether the second call or its preview says what is already there (``warns`` of
# the table), where the present state can be read, and what the second call does.

def twice(lab: Lab, tool: str, session: str | None = None, /, **arguments: Any) -> list[dict[str, Any]]:
    """The answers of the first and the second call. The preview is the same before and after, so it does not say what is already there."""
    def preview() -> Any:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
            out = lab.tool(tool, session, **arguments)
        assert out["status"] == "preview"
        return out

    before = preview()
    out = [lab.tool(tool, session, confirm=True, **arguments)]
    assert preview() == before
    return [*out, lab.tool(tool, session, confirm=True, **arguments)]


def staged_jobs(lab: Lab, tool: str, **arguments: Any) -> None:
    """Put in the queue twice, not started: two items, and the queue shows both."""
    count = len(lab.tool("get_queue")["jobs"])
    first, second = twice(lab, tool, lab.sessions["plans"], staged=True, **arguments)
    ids = [(o["jobs"][0] if "jobs" in o else o)["jobId"] for o in (first, second)]
    assert ids[0] != ids[1]
    assert {k: v for k, v in first.items() if k not in ("jobId", "jobs")} == {k: v for k, v in second.items() if k not in ("jobId", "jobs")}
    shown = {j["id"]: j["status"] for j in lab.tool("get_queue")["jobs"]}
    assert len(shown) == count + 2
    assert [shown[i] for i in ids] == ["staged", "staged"]
    for i in ids:
        lab.tool("delete_queue_item", item_id=i, confirm=True)


def test_repeat_set_run_settings(lab: Lab) -> None:
    session = lab.copy("again-settings")
    first, second = twice(lab, "set_run_settings", session, values={"carbonPrice": 9})
    assert first == second
    assert {r["setting"]: r["value"] for r in lab.tool("get_run_settings", session)["settings"]}["carbonPrice"] == 9


def test_repeat_save_scenario(lab: Lab) -> None:
    session = lab.copy("again-scenario")
    first, second = twice(lab, "save_scenario", session, scenario_id="x", fields={"label": "X", "carbonPrice": 8})
    assert first["scenario"]["carbonPrice"] == second["scenario"]["carbonPrice"] == 8
    assert [s["id"] for s in lab.tool("list_scenarios", session)["scenarios"]] == ["x"]


def test_repeat_set_active_scenario(lab: Lab) -> None:
    session = lab.sessions["plans"]
    first, second = twice(lab, "set_active_scenario", session, scenario_id="carbon8", load=True)
    assert first == second
    assert lab.tool("list_scenarios", session)["activeScenarioId"] == "carbon8"


def test_repeat_delete_scenario(lab: Lab) -> None:
    session = lab.copy("again-delete")
    lab.tool("save_scenario", session, scenario_id="x", fields={"label": "X"}, confirm=True)
    lab.tool("delete_scenario", session, scenario_id="x", confirm=True)
    with pytest.raises(Exception, match="unknown scenario"):
        lab.tool("delete_scenario", session, scenario_id="x", confirm=True)
    assert lab.tool("list_scenarios", session)["scenarios"] == []


def test_repeat_submit_solve(lab: Lab) -> None:
    staged_jobs(lab, "submit_solve")


def test_repeat_submit_scenario(lab: Lab) -> None:
    staged_jobs(lab, "submit_scenario", scenario_id="carbon8")


def test_repeat_submit_scenarios(lab: Lab) -> None:
    staged_jobs(lab, "submit_scenarios", scenario_ids=["carbon8"])


def test_repeat_rerun_queue_item(lab: Lab) -> None:
    # started twice at the start of this file: the second call says that it waits or runs already, and one run came of it
    assert [r["status"] for r in lab.reruns] in (["queued", "queued"], ["queued", "running"])
    assert sum(j["id"] == lab.jobs["staged"] for j in lab.tool("get_queue")["jobs"]) == 1
    assert len([r for r in listed(lab).values() if r["origin"] == "solve"]) == len(lab.jobs)


def test_repeat_set_queue_concurrency(lab: Lab) -> None:
    first, second = twice(lab, "set_queue_concurrency", value=AT_ONCE)
    assert first == second
    assert lab.tool("get_queue")["concurrency"] == AT_ONCE


def test_repeat_load_queue_item(lab: Lab) -> None:
    first, second = twice(lab, "load_queue_item", "again-queue", item_id=lab.jobs["gas dear"])
    assert {k: v for k, v in first.items() if k != "savedAt"} == {k: v for k, v in second.items() if k != "savedAt"}
    assert [len(lab.tool("get_sheet_page", "again-queue", name="generators")["rows"])] == [3]


def test_repeat_cancel_solve(lab: Lab) -> None:
    job = lab.tool("submit_solve", staged=True, confirm=True)["jobId"]
    first, second = (lab.tool("cancel_solve", item_id=job) for _ in range(2))
    assert first == second == {"id": job, "status": "cancelled"}
    assert {j["id"]: j["status"] for j in lab.tool("get_queue")["jobs"]}[job] == "cancelled"
    lab.tool("delete_queue_item", item_id=job, confirm=True)


def test_repeat_delete_queue_item(lab: Lab) -> None:
    job = lab.tool("submit_solve", staged=True, confirm=True)["jobId"]
    first, second = twice(lab, "delete_queue_item", item_id=job)
    assert [first["deleted"], second["deleted"]] == [True, False]
    assert job not in [j["id"] for j in lab.tool("get_queue")["jobs"]]


def test_repeat_rename_run(lab: Lab) -> None:
    old = lab.names["rolling"]
    lab.tool("rename_run", name=old, new_name="Rolling by hand", confirm=True)
    lab.names["rolling"] = "Rolling by hand"
    with pytest.raises(Exception, match="404"):
        lab.tool("rename_run", name=old, new_name="Rolling by hand", confirm=True)
    assert list(listed(lab)).count("Rolling by hand") == 1


def test_repeat_promote_run(lab: Lab) -> None:
    twice(lab, "promote_run", "again-promoted", run_name=lab.names["gas dear"])
    rows = lab.tool("get_sheet_page", "again-promoted", name="generators")["rows"]
    assert len(rows) == 3
    same(gas_cost(rows), GAS_DEAR)


def test_repeat_export_run(lab: Lab) -> None:
    first, second = (lab.tool("export_run", run_name=lab.names["base"], kind="xlsx", dest="twice/") for _ in range(2))
    assert first["path"] == second["path"]
    assert [p.name for p in Path(first["path"]).parent.iterdir()] == [Path(first["path"]).name]


def test_repeat_import_result(lab: Lab) -> None:
    file = lab.tool("export_run", run_name=lab.names["gas dear"], kind="xlsx")
    first, second = twice(lab, "import_result", path=file["path"])
    assert (first["status"], first["run"]) == (second["status"], second["run"])  # the run of the first time; the answer says "stored" again
    assert list(listed(lab)).count(first["run"]) == 1


def test_repeat_delete_run(lab: Lab) -> None:
    file = lab.tool("export_run", run_name=lab.names["base"], kind="package")
    name = lab.tool("import_result", path=file["path"], confirm=True)["run"]
    first, second = twice(lab, "delete_run", name=name)
    assert [first["deleted"], second["deleted"]] == [True, False]
    assert name not in listed(lab)


# ── the tables and this file ─────────────────────────────────────────────────

def test_every_row_has_its_test() -> None:
    def rows(file: str) -> list[dict[str, str]]:
        text = (Path(__file__).parent / "handovers" / file).read_text(encoding="utf-8")
        return list(csv.DictReader(text.splitlines(), delimiter="\t"))

    names = {name.removeprefix("test_") for name in globals() if name.startswith("test_")} - {"every_row_has_its_test"}
    ids, actions = [r["id"].replace("-", "_") for r in rows("run_results.tsv")], [f"repeat_{r['action']}" for r in rows("run_results-repeat.tsv")]
    assert names == {*ids, *actions}
    assert len(names) == len(ids) + len(actions)
