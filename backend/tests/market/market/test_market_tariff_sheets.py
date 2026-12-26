"""The sheets of grid finance, tariffs that follow cost and refunds: what is said of their rows, edits of them, the address and the tools."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.session.session_store import _apply_ops
from backend.app.main import app
from backend.app.exchange import ExchangeError, Row, Tables, definitions
from backend.market.market.contracts import refund_rules, tariff_rules
from backend.market.market.contracts.market_contracts import edit
from backend.market.market.contracts.market_tariffs import view
from backend.app.finance.formulas import registry
from backend.paths import REPO_ROOT
from backend.tests.market.market.test_market_grid_finance import BANK, OWN, grid


def project() -> Tables:
    """A line owner that borrows half, a seller whose tariff follows cost, and a refund that lacks when it is paid."""
    tables = {k: v for k, v in grid([OWN | {"share": 0.5}, BANK | {"share": 0.5}]).items() if not k.startswith("state_") and v}
    tables["RAGNAROK_SimActors"] = [*tables["RAGNAROK_SimActors"], {"actor": "Retail", "type": "retailer"}, {"actor": "Mill", "type": "industry"}]
    tables["RAGNAROK_SimSites"] = [{"site": "mill", "actor": "Mill", "bus": "N"}]
    tables["RAGNAROK_SimDemands"] = [{"demand": "steel", "site": "mill", "use": "steel"}]
    tables["RAGNAROK_SimContracts"] = [{"contract": "t", "kind": "tariff", "seller": "Retail", "buyer": "Mill", "price": 80, "price_unit": "currency/MWh"}]
    tables["RAGNAROK_SimTariffRules"] = [{"seller": "Retail", "costs": "purchases, grid", "line_owners": "Grid", "margin": 0, "energy_share": 1, "follow": 0.5}]
    tables["RAGNAROK_SimRefunds"] = [{"refund": "back", "payer": "State", "incomes": "carbon", "share": 0.5, "by": "all", "way": "mwh"}]
    return tables


def wrong(tables: Tables, sheet: str) -> list[list[str]]:
    return [r["wrong"] for s in view.tariffs(tables, 2030)["sheets"] if s["id"] == sheet for r in s["rows"]]


def apply(tables: Tables, kind: str, **choice: Any) -> tuple[Tables, list[str]]:
    plan = {"state": edit.state, "remove": edit.remove}[kind](tables, choice, view.FORMS)
    return tables | {plan["sheet"]: _apply_ops(tables.get(plan["sheet"], []), plan["ops"])}, plan["notes"]


def ready() -> Tables:
    return apply(project(), "state", sheet="refunds", row=1, values={"pay": "next_year"})[0]


def test_every_column_has_a_field_and_every_word_a_choice() -> None:
    sheets = view.sheets()
    for s in sheets.values():
        assert {f["name"] for f in s["fields"]} == {c["name"] for c in definitions()[s["sheet"]]["columns"]}

    def words(sheet: str, column: str) -> list[str]:
        return [c["value"] for f in sheets[sheet]["fields"] if f["name"] == column for c in f["choices"]]

    assert set(words("tariff_groups", "by")) == set(words("refunds", "by")) == set(tariff_rules.BY)
    assert set(words("refunds", "way")) == set(refund_rules.WAYS) and set(words("refunds", "pay")) == set(refund_rules.WHEN)
    assert {f["id"] for f in registry()["formulas"]} >= set(view.FORMULAS)


def test_a_row_says_what_is_missing_or_wrong() -> None:
    assert [w[0].split(" ")[0] for w in wrong(project(), "refunds")] == ["pay"] and not any(wrong(project(), "grid_finance"))
    said = view.tariffs(ready(), 2030)
    assert said["problems"] == [] and not any(r["wrong"] for s in said["sheets"] for r in s["rows"])
    assert wrong(ready() | {"RAGNAROK_SimGridFinance": [{k: v for k, v in BANK.items() if k not in ("years", "provider")}]}, "grid_finance") == [["years is blank (it is a loan)", "provider is blank (it is a loan)"]]
    assert "line_owners" in wrong(ready() | {"RAGNAROK_SimTariffRules": [ready()["RAGNAROK_SimTariffRules"][0] | {"line_owners": None}]}, "tariff_rules")[0][0]


def test_what_a_run_would_miss_is_a_problem() -> None:
    def problems(**more: list[Row]) -> str:
        return " ".join(view.tariffs(ready() | more, 2030)["problems"])

    assert "RAGNAROK_SimGridFinance" in problems(RAGNAROK_SimGridFinance=[])
    assert "0.5" in problems(RAGNAROK_SimGridFinance=[OWN | {"share": 0.5}])
    by_customer = ready() | {"RAGNAROK_SimRefunds": [ready()["RAGNAROK_SimRefunds"][0] | {"way": "customer"}]}
    assert "customers" in str((view.tariffs(by_customer, 2030)["problems"], wrong(by_customer, "refunds")))
    assert view.tariffs({}, None)["problems"] == []


def test_a_row_is_stated_and_removed() -> None:
    tables, notes = apply(project(), "state", sheet="debt_limits", values={"actor": "Grid", "debt_limit": "800"})
    assert tables["RAGNAROK_SimDebtLimits"] == [{"actor": "Grid", "debt_limit": 800}] and not notes
    tables, _ = apply(tables, "state", sheet="debt_limits", values={"actor": "Grid", "debt_limit": 900})
    assert tables["RAGNAROK_SimDebtLimits"] == [{"actor": "Grid", "debt_limit": 900}]
    assert apply(tables, "remove", sheet="debt_limits", row=1)[0]["RAGNAROK_SimDebtLimits"] == []
    tables, _ = apply(ready() | {"RAGNAROK_SimPolicies": [{"policy": "K7", "instrument": "x"}]}, "state", sheet="tariff_rules", values={"seller": "Retail", "policy": "K7", "follow": 1})
    assert [(r.get("policy"), r["follow"]) for r in tables["RAGNAROK_SimTariffRules"]] == [(None, 0.5), ("K7", 1)]


@pytest.mark.parametrize(("choice", "said"), [
    ({"sheet": "tariff_rules", "values": {"seller": "Nobody"}}, "there is no Nobody"),
    ({"sheet": "tariff_rules", "row": 1, "values": {"follow": 2}}, "2 must be 0 or more and 1 or less"),
    ({"sheet": "refunds", "row": 1, "values": {"way": "sometimes"}}, "sometimes"),
    ({"sheet": "contracts", "values": {}}, "not one of lines"),
])
def test_what_does_not_fit_is_refused(choice: dict[str, Any], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        edit.state(project(), choice, view.FORMS)


def test_the_address() -> None:
    api, tables = TestClient(app), ready()
    body = {"sessionId": "none", "sheets": tables}
    assert api.post("/api/market/tariffs", json=body | {"year": 2030}).json() == json.loads(json.dumps(view.tariffs(tables, 2030)))
    plan = api.post("/api/market/tariffs/plan", json=body | {"kind": "state", "choice": {"sheet": "refunds", "row": 1, "values": {"share": 1}}}).json()
    assert plan["sheet"] == "RAGNAROK_SimRefunds" and _apply_ops(tables[plan["sheet"]], plan["ops"])[0]["share"] == 1
    refused = api.post("/api/market/tariffs/plan", json=body | {"kind": "remove", "choice": {"sheet": "refunds", "row": 3}})
    assert refused.status_code == 422 and "no row 3" in refused.json()["detail"]


class _Client:
    """The API of a project held here, by the backend's own code."""

    def __init__(self, tables: Tables) -> None:
        self.tables = tables

    async def get_market_tariffs(self, year: int | None, policy: str | None) -> Any:
        return view.tariffs(self.tables, year, policy or "")

    async def plan_market_tariff(self, kind: str, choice: dict[str, Any]) -> Any:
        return {"state": edit.state, "remove": edit.remove}[kind](self.tables, choice, view.FORMS)

    async def patch_sheet(self, name: str, ops: list[dict[str, Any]]) -> Any:
        self.tables = self.tables | {name: _apply_ops(self.tables.get(name, []), ops)}


def test_the_tools_ask_first_and_make_the_same_edits(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp.tools.market import market_tariffs as tools

    client, run = _Client(ready()), asyncio.run
    monkeypatch.setattr(tools, "get_client", lambda: client)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
    assert run(tools.set_market_tariff("refunds", {"refund": "back", "share": 1}))["status"] == "preview" and client.tables == ready()
    assert run(tools.set_market_tariff("refunds", {"refund": "back", "share": 1}, confirm=True))["status"] == "applied"
    assert client.tables["RAGNAROK_SimRefunds"][0]["share"] == 1
    assert run(tools.set_market_tariff("refunds", {"refund": "back", "share": 1}, confirm=True))["status"] == "unchanged"
    assert run(tools.remove_market_tariff("refunds", 1, confirm=True))["status"] == "applied" and client.tables["RAGNAROK_SimRefunds"] == []
    assert [s["id"] for s in run(tools.list_market_tariffs("refunds", 2030))["sheets"]] == ["refunds"]


# ── what the tests of the card are given ──────────────────────────────────────

CARD = REPO_ROOT / "frontend/Ragnarok_default/src/market/market/contracts/market_tariffs/tariffs.fixture.json"


def card_example() -> dict[str, Any]:
    return {"sheets": project(), "answer": view.tariffs(project(), 2030), "formulas": registry(list(view.FORMULAS))}


def test_the_card_is_tested_with_an_answer_of_the_server() -> None:
    assert json.loads(CARD.read_text(encoding="utf-8")) == json.loads(json.dumps(card_example())), "run `python -m backend.tests.market.market.test_market_tariff_sheets`"


if __name__ == "__main__":
    CARD.write_text(json.dumps(card_example(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
