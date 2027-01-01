"""Modules and cases in a Flow (docs/plan-flow-cases.md), by hand: one site of 10 MW in one hour that stands for the year, with one offer, the PPA at 70.

Procurement is the module; a second one with the generators of the model stands in for what hangs above it. Solves are real.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend.app.hook_registry import module_hooks as mh
from backend.app.journal import journal
from backend.app.session import model_store
from backend.market.procurement.tables import OFFERS, SERIES, SITES
from backend.results.results.history import run_store
from backend.tests._function_checks import SID
from backend.tests.market.procurement.test_procurement_run import H, close, one_hour
from backend.tests.mcp.test_mcp_results_function_checks import Agent

PPA = {"offer": "ppa", "price": 70, "max_mw": 10}
ROOF = {"name": "roof", "bus": "b", "carrier": "solar", "p_nom": 4}


class Cases(Agent):
    def begin(self, model: dict[str, Any] | None = None, **settings: Any) -> Any:
        self.open(model or one_hour(PPA, {**PPA, "offer": "other", "price": 90}), loadShedding=False, **settings)
        return self.post("modules", module="procurement")

    def post(self, what: str, *, status: int = 200, **body: Any) -> Any:
        answer = self.client.post(f"/api/flow/{what if what == 'modules' else f'cases/{what}'}", json={"sessionId": SID, **body})
        assert answer.status_code == status, answer.text
        return answer.json() if status == 200 else answer.json()["detail"]

    def price(self, case: str, price: Any) -> Any:
        return self.post("change", caseId=case, changes=[{"sheet": OFFERS, "row": "ppa", "values": {"price": price}}])

    def project(self, row: str = "ppa", **values: Any) -> None:
        """An edit in the page of the module."""
        rows = [{**r, **values} if r["offer"] == row else r for r in model_store.load_full_model(SID)[OFFERS]]
        model_store.merge_static_model(SID, {OFFERS: [r for r in rows if not r.get("gone")]})

    def bills(self) -> dict[str, float]:
        """The total of the site below each case, by the name of its solve box."""
        self.run()
        nodes = {n["id"]: n for n in self.client.get("/api/flow", params={"session_id": SID}).json()["flow"]["nodes"]}
        return {n["name"]: run_store.get_run_analytics(n["cache"]["default"]["runName"])["result"]["procurement"]["total"] for n in nodes.values() if n["kind"] == "solve"}

    def held(self) -> tuple[str | None, dict[str, str]]:
        """What the project holds, without the Flow itself."""
        return model_store.model_fingerprint(SID, ()), {k: v for k, v in (model_store.get_app_state(SID) or {}).items() if k != "ragnarok:flow:definition"}


@pytest.fixture()
def flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cases:
    return Cases(tmp_path, monkeypatch)


def test_two_prices_are_solved_and_the_project_is_untouched(flow: Cases) -> None:
    """Case 1 follows 70, B has 60, C pays nothing for 4 MW more roof: 10 x 70, 10 x 60, 6 x 70. The switch of the project stays off: the box says what it solves."""
    begun = flow.begin()
    assert [n["kind"] for n in begun["flow"]["nodes"]] == ["base", "case", "solve"]
    before = flow.held()
    flow.post("add", name="B")
    flow.price("B", 60)
    flow.post("add", name="C")
    plan = flow.post("change", caseId="C", changes=[{"sheet": "generators", "row": "roof", "values": ROOF}])["plan"]
    assert plan["solves"] == {"total": 3, "toRun": 3} and plan["cases"] == []
    found = flow.bills()
    close([found["Solve Case 1"], found["Solve B"], found["Solve C"]], [700 * H, 600 * H, 420 * H])
    assert flow.held() == before and [p.options["runLabel"] for p in flow.sent] == ["New Flow / Case 1 / Solve Case 1", "New Flow / B / Solve B", "New Flow / C / Solve C"]
    table = flow.post("compare")
    ids = {c["name"]: c["id"] for c in table["cases"]}
    price = next(r for t in table["tables"] if t["sheet"] == OFFERS for r in t["rows"])["cells"]
    assert price == [{"column": "price", "project": 70, "cases": {ids["Case 1"]: 70, ids["B"]: 60, ids["C"]: 70}, "stored": [ids["B"]], "differs": [ids["B"]]}]
    roof = next(t for t in table["tables"] if t["sheet"] == "generators")["rows"][0]
    assert roof["there"] == {"project": False, ids["Case 1"]: False, ids["B"]: False, ids["C"]: True}
    assert "margin" not in json.dumps(table) and any(c["column"] == "max_mw" for t in flow.post("compare", all=True)["tables"] if t["sheet"] == OFFERS for c in t["rows"][0]["cells"])


def test_a_case_follows_the_project_but_where_it_differs_and_is_solved_again_then(flow: Cases) -> None:
    flow.begin()
    flow.post("add", name="B")
    flow.price("B", 60)
    flow.bills()
    flow.project(price=80, max_mw=5)  # the other 5 MW come from the offer at 90
    assert flow.call("plan_flow")["solves"]["toRun"] == 2
    found = flow.bills()
    close([found["Solve Case 1"], found["Solve B"]], [(5 * 80 + 5 * 90) * H, (5 * 60 + 5 * 90) * H])
    flow.project(price=60)  # the project comes to the same value: the case holds it still
    assert flow.post("compare")["tables"][0]["rows"][0]["cells"][0]["stored"]
    flow.post("change", caseId="B", takeBack=[{"sheet": OFFERS, "row": "ppa", "column": "price"}])
    assert flow.post("compare")["tables"] == []
    assert "no difference" in flow.post("change", status=400, caseId="B", takeBack=[{"sheet": OFFERS, "row": "ppa"}])
    flow.price("B", 60)  # an edit to the value of the project is no difference
    assert flow.post("compare")["tables"] == []


def test_a_case_that_keeps_its_values_and_its_release(flow: Cases) -> None:
    flow.begin(one_hour(PPA, {**PPA, "offer": "other", "price": 90}, generators=[ROOF]))
    flow.post("change", caseId="Case 1", keep=True)
    flow.project(price=80)
    model_store.merge_static_model(SID, {"generators": [{**ROOF, "p_nom": 2}, {**ROOF, "name": "new", "p_nom": 3}]})
    close(list(flow.bills().values()), [6 * 70 * H])
    cells = flow.post("compare")["tables"][0]["rows"][0]["cells"][0]
    assert cells["stored"] == [] and len(cells["differs"]) == 1
    flow.price("Case 1", 50)  # on top of what it keeps
    close(list(flow.bills().values()), [6 * 50 * H])
    flow.post("change", caseId="Case 1", keep=False, takeBack="all")
    close(list(flow.bills().values()), [5 * 80 * H])


def test_a_renamed_and_a_removed_row_are_reported(flow: Cases) -> None:
    flow.begin()
    flow.price("Case 1", 60)
    flow.post("change", caseId="Case 1", changes=[{"sheet": OFFERS, "row": "other", "remove": True}])
    flow.project("other", gone=True)
    plan = flow.call("plan_flow")["cases"][0]
    assert plan["problems"] == [] and "'other' of RAGNAROK_BuyOffers, which the project does not have any more" in plan["notes"][0]
    close(list(flow.bills().values()), [600 * H])
    flow.project(offer="PPA 2")
    flow.sent.clear()
    said = flow.refused()
    assert "Case 1: the row 'ppa' of RAGNAROK_BuyOffers, in which the case changes price, is not in the project any more" in said
    assert flow.post("compare")["cases"][0]["problems"][0]["text"] in said and "was not applied" in flow.post("apply", status=400, caseId="Case 1")
    row = next(r for t in flow.post("compare")["tables"] for r in t["rows"] if r["label"] == "ppa")
    assert not any(row["there"].values()) and row["cells"][0]["column"] == "price"


def test_apply_writes_the_case_into_the_project_and_the_log_has_it(flow: Cases) -> None:
    flow.begin()
    flow.price("Case 1", 60)
    flow.post("change", caseId="Case 1", settings={"discountRate": 0.03, "procurementConfig": {"gridRun": "r"}},
              changes=[{"sheet": SERIES, "series": "spot", "values": [33]}, {"sheet": "generators", "row": "roof", "values": ROOF}])
    other, points = flow.held(), len(journal.list_entries(SID))
    written = flow.post("apply", caseId="Case 1")["applied"]
    assert written == {"sheets": [OFFERS, SERIES, "generators"], "settings": ["discountRate", "procurementConfig"], "notes": []} and flow.held() != other
    after = model_store.load_full_model(SID)
    assert after[OFFERS][0]["price"] == 60 and after[OFFERS][1]["price"] == 90 and after["generators"] == [ROOF] and after[SERIES][0]["spot"] == 33
    assert json.loads(model_store.get_app_state(SID)["project_ragnarok_settings"])["discountRate"] == 0.03 and len(journal.list_entries(SID)) > points
    table = flow.post("compare")
    assert table["tables"][0]["rows"][0]["cells"][0] == {**table["tables"][0]["rows"][0]["cells"][0], "differs": [], "project": 60}


def test_two_modules_under_each_other(flow: Cases, monkeypatch: pytest.MonkeyPatch) -> None:
    """A module of generators above, with a roof of 4 MW in its second case; below it procurement with a price of 60, under both by *Under all*. 10 x 60 and 6 x 60."""
    grid = mh.FlowModule("grid", "Equipment", sheets=("generators",))
    monkeypatch.setitem(mh._hooks["flow_module"], "grid", mh.Hook("flow_module", "grid", "test", 1, lambda: grid))
    flow.open(one_hour(PPA))  # the grid alone has no unit: its load is unserved
    flow.post("modules", module="grid", name="No roof")
    flow.post("add", name="Roof")
    top = flow.post("change", caseId="Roof", changes=[{"sheet": "generators", "row": "roof", "values": ROOF}])
    said = flow.post("modules", status=400, module="procurement")
    assert "State what it hangs under" in said and "(Roof)" in said
    under = next(n["id"] for n in top["flow"]["nodes"] if n["name"] == "Roof")
    box = flow.post("modules", module="procurement", under=[under])["groupId"]
    flow.post("change", groupId=box, caseId="Case 1", changes=[{"sheet": OFFERS, "row": "ppa", "values": {"price": 60}}], under="all")
    answer = flow.client.get("/api/flow", params={"session_id": SID}).json()
    nodes = {n["id"]: n for n in answer["flow"]["nodes"]}
    runs = {n["id"]: [nodes[n["parentId"]]["name"], nodes[nodes[n["parentId"]]["parentId"]]["name"]] for n in nodes.values() if n["params"].get("solves")}
    assert sorted(runs.values()) == [["Case 1", "No roof"], ["Case 1", "Roof"]]
    found = {runs[i][1]: run_store.get_run_analytics(c["default"]["runName"])["result"]["procurement"]["total"] for i, c in flow.run().items() if i in runs}
    close([found["No roof"], found["Roof"]], [600 * H, 360 * H])
    removed = flow.post("delete", groupId=next(g["id"] for g in answer["flow"]["groups"] if g.get("module") == "grid"), caseId="Roof")["removed"]
    assert removed.count("Case 1") == 1 and "Roof" in removed


def test_a_case_has_settings_of_its_own_and_a_copy_has_them_too(flow: Cases) -> None:
    flow.begin(discountRate=0.07, loadSheddingCost=50)
    flow.post("change", caseId="Case 1", settings={"discountRate": 0.1})
    flow.post("add", copyOf="Case 1", name="Copy")
    flow.post("change", caseId="Copy", reset=["loadSheddingCost"])
    flow.run()
    assert [(p.scenario["discountRate"], p.options.get("loadSheddingCost")) for p in flow.sent] == [(0.1, 50), (0.1, 2000)]  # blank = the value of the program
    assert json.loads(model_store.get_app_state(SID)["project_ragnarok_settings"])["discountRate"] == 0.07
    assert [r["project"] for r in flow.post("compare")["settings"]] == [0.07, 50]
    assert "one currency" in flow.post("change", status=400, caseId="Copy", settings={"currencyCode": "EUR"})


def test_what_cannot_be_an_input_is_refused_by_name_and_a_draft_is_not_saved(flow: Cases) -> None:
    flow.begin()
    for change, said in [
        ({"sheet": OFFERS, "row": "ppa", "values": {"prise": 1}}, "no column 'prise'"), ({"sheet": OFFERS, "row": "ppa", "values": {"offer": "x"}}, "is the name of the row"),
        ({"sheet": "generatrs", "row": "g", "values": {"p_nom": 1}}, "no sheet 'generatrs'"), ({"sheet": "generators", "row": "g", "values": {"p_nom": "big"}}, "no number"),
        ({"sheet": "RAGNAROK_BuyTariffs", "row": "T", "values": {"price": 1}}, "by tariff and line"), ({"sheet": SERIES, "series": "s", "values": [1, 2]}, "1 snapshots"),
        ({"sheet": OFFERS, "row": "ppa", "values": {"price": -1, "kind": "x"}}, "kind"),
    ]:
        assert said in flow.post("change", status=400, caseId="Case 1", changes=[change])
    saved = flow.client.get("/api/flow", params={"session_id": SID}).json()["flow"]
    draft = flow.post("change", flow=saved, caseId="Case 1", changes=[{"sheet": OFFERS, "row": "ppa", "values": {"price": 1}}])
    assert draft["saved"] is False and draft["flow"] != saved and flow.client.get("/api/flow", params={"session_id": SID}).json()["flow"] == saved


def test_the_pages_edit_a_case_in_a_copy_of_the_project(flow: Cases) -> None:
    """What the page of Offers sends goes to the copy; only the edits come into the case, and a change of the project in the meantime is none."""
    flow.begin()
    flow.price("Case 1", 60)
    before = flow.held()
    saved = flow.client.get("/api/flow", params={"session_id": SID}).json()["flow"]
    opened = flow.post("place/open", flow=saved, caseId="Case 1")
    place = opened["place"]
    assert opened["base"][OFFERS][0]["price"] == 70 and model_store.load_full_model(place)[OFFERS][0]["price"] == 60 and place not in json.dumps(model_store.list_sessions())
    rows = [{**r, **({"max_mw": 8} if r["offer"] == "ppa" else {})} for r in model_store.load_full_model(place)[OFFERS]]
    assert flow.client.post("/api/procurement/rows", json={"sessionId": place, "table": "offers", "rows": rows, "replace": True}).status_code == 200
    assert flow.held() == before
    flow.project("other", price=95)
    draft = flow.post("place/collect", flow=saved, caseId="Case 1", place=place, settings={"procurementConfig": {"gridRun": "r"}})["flow"]
    case = next(g for g in draft["groups"] if g.get("module"))["cases"][0]
    assert [c["values"] for c in case["changes"]] == [{"price": 60, "max_mw": 8}] and case["settings"] == {"procurementConfig": {"gridRun": "r"}}
    again = flow.post("place/collect", flow=draft, caseId="Case 1", place=place)["flow"]
    assert again["groups"] == draft["groups"]
    assert flow.client.post("/api/flow/cases/place/close", json={"place": place}).status_code == 200
    assert not [p for p in model_store.session_root().iterdir() if p.name.startswith(model_store.PLACE_PREFIX)]
    assert "not open on the server" in flow.post("place/collect", status=400, flow=draft, caseId="Case 1", place=SID)


def test_an_experimental_module_needs_the_switch(flow: Cases) -> None:
    model_store.save_model(SID, one_hour(PPA), filename="off")
    assert flow.client.get("/api/flow/modules", params={"session_id": SID}).json() == {"modules": []}
    assert "experimental function" in flow.post("modules", status=400, module="procurement")
    flow.open(one_hour(PPA))
    assert [m["id"] for m in flow.call("list_flow_modules")["modules"]] == ["procurement"]


def test_the_same_through_mcp(flow: Cases) -> None:
    flow.open(one_hour(PPA), loadShedding=False)
    before = flow.held()
    box = flow.call("add_flow_module", module="procurement", name="Offer today")
    flow.call("add_flow_case", name="Better", copy_of="Offer today")
    changed = flow.call("change_flow_case", case="Better", changes=[{"sheet": OFFERS, "row": "ppa", "values": {"price": 60}}], new_name="Best")
    assert changed["solves"] == {"total": 2, "toRun": 2} and [c["name"] for c in changed["module"]["cases"]] == ["Offer today", "Best"] and len(box["places"]) == 1
    assert flow.call("compare_flow_cases")["tables"][0]["sheet"] == OFFERS
    flow.call("run_flow", confirm=True)
    assert flow.held() == before
    runs = [s["runName"] for s in flow.call("get_flow")["plan"]["steps"] if s["kind"] == "solve"]
    assert all(runs)
    assert flow.call("compare_procurement_cases", run_names=runs)
    assert flow.call("apply_flow_case", case="Best", confirm=True)["sheets"] == [OFFERS]
    assert "Solve Best" in flow.call("delete_flow_case", case="Best", confirm=True)["removed"]
    assert SITES in model_store.load_full_model(SID)
