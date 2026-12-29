"""The sheets of contracts, offers and the RPS: what is said of their rows, edits of them, the address and the tools."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.exchange import ExchangeError, Row, Tables, definitions
from backend.app.main import app
from backend.app.session.session_store import _apply_ops
from backend.market.market.contracts.market_contracts import edit, match, view
from backend.market.structure.stages.market_clock.state import opening
from backend.paths import REPO_ROOT
from backend.tests._contract_example import match_tables, offer


def project() -> Tables:
    """The factory and the project of ``_contract_example``, with an offer, an obligation, a certificate row and a row that is not complete."""
    tables = match_tables([offer(grid_charge=5, grid_charge_to="Grid")])
    tables = {k: v for k, v in tables.items() if not k.startswith("state_") and v}
    tables["RAGNAROK_SimContracts"] += [{"contract": "old", "kind": "ppa", "seller": "Sun", "buyer": "Factory", "price": 60, "price_unit": "currency/MWh", "quantity_form": "as_produced", "take_or_pay": 0.8}]
    tables["generators"] = [tables["generators"][0] | {"owner": "Sun"}]
    tables["RAGNAROK_SimObligations"] = [{"obligation": "rps", "applies_to": "Retail", "share": 0.1, "base": "sales", "penalty_price": 40, "penalty_to": "outside"}]
    tables["RAGNAROK_SimCertificates"] = [{"applies_to": "solar", "weight": 1.2, "under_ppa": "nobody"}]
    return tables


def rows_of(tables: Tables, sheet: str) -> list[Row]:
    return next(s for s in view.contracts(tables, 2030)["sheets"] if s["id"] == sheet)["rows"]


def apply(tables: Tables, kind: str, **choice: Any) -> tuple[Tables, list[str]]:
    plan = edit.KIND[kind](tables, choice)
    return tables | {plan["sheet"]: _apply_ops(tables.get(plan["sheet"], []), plan["ops"])}, plan["notes"]


def test_every_column_of_the_sheets_has_a_field() -> None:
    for s in view.sheets().values():
        assert {f["name"] for f in s["fields"]} == {c["name"] for c in definitions()[s["sheet"]]["columns"]}


def test_a_row_says_what_is_missing_or_wrong() -> None:
    said = view.contracts(project(), 2030)
    assert [r["wrong"] for r in rows_of(project(), "contracts")] == [[], ["settlement is blank (take_or_pay is settled over a period): hour, month, year"]]
    assert rows_of(project(), "certificates")[0]["wrong"] == ["under_ppa: nobody is not one of none, seller, buyer"]
    assert rows_of(project(), "offers")[0]["wrong"] == []
    assert any("certificate_price_rule" in p for p in said["problems"])
    assert [r["name"] for r in said["rules"] if r["stated"]] == ["ppa_price_rule"]


def test_a_row_is_stated_by_its_name_or_number_and_the_rest_stays() -> None:
    tables, notes = apply(project(), "state", sheet="contracts", values={"contract": "old", "settlement": "month"})
    assert tables["RAGNAROK_SimContracts"][1] == project()["RAGNAROK_SimContracts"][1] | {"settlement": "month"} and notes == ["Row 2: untaken is blank (take_or_pay is stated): seller, buyer, carry_over"]
    tables, notes = apply(tables, "state", sheet="contracts", row=2, values={"untaken": "seller", "take_or_pay": "0.9"})
    assert not notes and tables["RAGNAROK_SimContracts"][1]["take_or_pay"] == 0.9
    tables, notes = apply(tables, "state", sheet="obligations", values={"obligation": "next", "from_year": "2031"})
    assert tables["RAGNAROK_SimObligations"][1] == {"obligation": "next", "from_year": 2031} and len(notes) == 5
    tables, _ = apply(tables, "remove", sheet="obligations", row=1)
    assert [r["obligation"] for r in tables["RAGNAROK_SimObligations"]] == ["next"]


def test_a_renamed_contract_says_who_still_names_it() -> None:
    tables = project() | {"RAGNAROK_SimTariffs": [{"contract": "t", "price": 80}]}
    assert apply(tables, "state", sheet="contracts", row=1, values={"contract": "t2"})[1] == ["RAGNAROK_SimTariffs, row 1 still names the contract t"]


@pytest.mark.parametrize(("choice", "said"), [
    ({"sheet": "contracts", "values": {"contract": "x", "seller": "Nobody"}}, "seller: there is no Nobody"),
    ({"sheet": "contracts", "values": {"contract": "x", "take_or_pay": 2}}, "2 must be 0 or more and 1 or less"),
    ({"sheet": "contracts", "values": {"contract": "x", "colour": 2}}, "no column colour"),
    ({"sheet": "contracts", "row": 1, "values": {"contract": "old"}}, "row 2 has the same contract"),
    ({"sheet": "contracts", "row": 9, "values": {"price": 1}}, "no row 9"),
    ({"sheet": "contracts", "values": {"price": 1}}, "contract is blank"),
    ({"sheet": "tariffs", "values": {"contract": "t", "hours": "0-25"}}, "hours"),
    ({"sheet": "offers", "values": {"offer": "o", "years": 1.5}}, "not a whole number"),
    ({"sheet": "sun", "values": {}}, "not one of contracts"),
])
def test_what_does_not_fit_is_refused(choice: dict[str, Any], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        edit.state(project(), choice)


def ready() -> Tables:
    """The project with every row complete."""
    tables = project()
    del tables["RAGNAROK_SimObligations"], tables["RAGNAROK_SimCertificates"]
    tables["RAGNAROK_SimContracts"] = tables["RAGNAROK_SimContracts"][:1]
    return tables


def test_the_address_finds_partners_and_adds_them() -> None:
    api, tables = TestClient(app), ready()
    body = {"sessionId": "none", "sheets": tables}
    assert api.post("/api/market/contracts", json=body | {"year": 2030}).json() == json.loads(json.dumps(view.contracts(tables, 2030)))
    found = api.post("/api/market/contracts/partners", json=body | {"year": 2030}).json()
    want = match(tables | opening(tables)["tables"], 2030)
    assert [s["contract"] for s in found["signed"]] == [s.contract for s in want.signed] and found["pairs"][0]["fits"] and found["why_none"] is None
    plan = api.post("/api/market/contracts/plan", json=body | {"kind": "sign", "choice": {"contracts": [found["signed"][0]["contract"]]}}).json()
    after = tables | {plan["sheet"]: _apply_ops(tables[plan["sheet"]], plan["ops"])}
    assert [r["wrong"] for r in rows_of(after, "contracts")] == [[], []]
    again = api.post("/api/market/contracts/plan", json={"sessionId": "none", "sheets": after, "kind": "sign", "choice": {"contracts": [found["signed"][0]["contract"]]}})
    assert again.status_code == 422 and "already" in again.json()["detail"]
    tables["RAGNAROK_SimMarket"] = [r for r in tables["RAGNAROK_SimMarket"] if r["name"] != "ppa_price_rule"]
    without = api.post("/api/market/contracts/partners", json=body | {"year": 2030}).json()
    assert without["signed"] == [] and "ppa_price_rule" in without["why_none"] and without["pairs"][0]["lowest"]["price"] == pytest.approx(found["pairs"][0]["lowest"]["price"])
    for lacking, said in (({"sheets": tables}, "year is blank"), ({"sheets": {}, "year": 2030}, "RAGNAROK_SimPpaOffers has no rows")):
        answer = api.post("/api/market/contracts/partners", json={"sessionId": "none"} | lacking)
        assert answer.status_code == 422 and said in answer.json()["detail"]


class _Client:
    """The API of a project held here, by the backend's own code."""

    def __init__(self, tables: Tables) -> None:
        self.tables, self.api = tables, TestClient(app)

    async def get_market_contracts(self, year: int | None) -> Any:
        return view.contracts(self.tables, year)

    async def plan_market_contract(self, kind: str, choice: dict[str, Any]) -> Any:
        return edit.KIND[kind](self.tables, choice)

    async def find_ppa_partners(self, req: dict[str, Any]) -> Any:
        return self.api.post("/api/market/contracts/partners", json={"sessionId": "none", "sheets": self.tables} | req).json()

    async def patch_sheet(self, name: str, ops: list[dict[str, Any]]) -> Any:
        self.tables = self.tables | {name: _apply_ops(self.tables.get(name, []), ops)}


def test_the_tools_ask_first_and_make_the_same_edits(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp.tools.market import market_contracts as tools

    client = _Client(ready())
    monkeypatch.setattr(tools, "get_client", lambda: client)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
    run = asyncio.run
    asked = run(tools.set_market_contract("offers", {"offer": "o", "grid_charge": 6}))
    assert asked["status"] == "preview" and client.tables == ready()
    assert run(tools.set_market_contract("offers", {"offer": "o", "grid_charge": 6}, confirm=True))["status"] == "applied"
    assert client.tables["RAGNAROK_SimPpaOffers"][0]["grid_charge"] == 6
    assert run(tools.find_ppa_partners(2030))["pairs"][0]["highest"]["grid_charge"] == 6
    name = run(tools.find_ppa_partners(2030))["signed"][0]["contract"]["contract"]
    assert "not signed" in run(tools.add_ppa_contracts(2030, contracts=["x"]))["error"]
    assert run(tools.add_ppa_contracts(2030))["status"] == "preview"
    assert run(tools.add_ppa_contracts(2030, contracts=[name], confirm=True))["status"] == "applied"
    assert client.tables["RAGNAROK_SimContracts"][-1]["contract"] == name
    assert run(tools.remove_market_contract("contracts", 2, confirm=True))["status"] == "applied"
    assert client.tables["RAGNAROK_SimContracts"] == ready()["RAGNAROK_SimContracts"]
    assert [s["id"] for s in run(tools.list_market_contracts("offers", 2030))["sheets"]] == ["offers"]
    run(tools.set_market_contract("offers", {"offer": "o", "grid_charge": 500}, confirm=True))
    assert run(tools.add_ppa_contracts(2030))["notes"] == ["No pair fits in 2030."]


# ── what the tests of the card are given ──────────────────────────────────────

CARD = REPO_ROOT / "frontend/Ragnarok_default/src/market/market/contracts/market_contracts/contracts.fixture.json"


def card_example() -> dict[str, Any]:
    kept = {k: v for k, v in project().items() if k in ("RAGNAROK_SimMarket", "RAGNAROK_SimActors", "RAGNAROK_SimSites", "RAGNAROK_SimDemands", "RAGNAROK_SimProjects", "generators", *(s["sheet"] for s in view.sheets().values()))}
    partners = TestClient(app).post("/api/market/contracts/partners", json={"sessionId": "none", "sheets": ready(), "year": 2030}).json()
    return {"sheets": kept, "answer": view.contracts(kept, 2030), "partners": partners}


def test_the_card_is_tested_with_an_answer_of_the_server() -> None:
    assert json.loads(CARD.read_text(encoding="utf-8")) == json.loads(json.dumps(card_example())), "run `python -m backend.tests.market.market.test_market_contract_sheets`"


if __name__ == "__main__":
    CARD.parent.mkdir(exist_ok=True)
    CARD.write_text(json.dumps(card_example(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
