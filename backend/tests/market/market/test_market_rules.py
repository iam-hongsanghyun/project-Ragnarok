"""Choosing the rules of the market and of its companies: one list of names, a choice as edits of the sheets, and the example made that way."""

from __future__ import annotations

import ast
import asyncio
import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.exchange import ExchangeError, Tables
from backend.app.exchange import market_names as names
from backend.app.main import app
from backend.app.project_settings import mago_gate
from backend.app.session.session_store import _apply_ops
from backend.market.market.companies import rules_edit, rules_routes, rules_view
from backend.market.market.reserves.products import DIRECTIONS
from backend.market.market.reserves.reserves import REQUIREMENT_TYPES
from backend.market.market.rules import market_edit, market_view
from backend.market.structure.stages.market_clock import pack
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_dispatch.settings import reserve_items
from backend.paths import REPO_ROOT
from backend.tests._market_dispatch_case import WORDS
from backend.tests._market_example import EXAMPLE, sheets

MARKET = [REPO_ROOT / "backend" / name for name in (
    "app/exchange", "app/expansion", "app/finance", "market/market", "market/policy/carbon", "market/policy/support", "market/structure/stages")]
MONEY = "currency/MWh"
_installed, _install_reason = mago_gate.mago_installed()
needs_pack = pytest.mark.skipif(not _installed, reason=str(_install_reason))


def choose(tables: Tables, kind: str, **given: Any) -> Tables:
    """The sheets after a choice, edited as the session store does it."""
    plan = rules_routes.KIND[kind](tables, given)
    return tables | {plan["sheet"]: _apply_ops(tables.get(plan["sheet"], []), plan["ops"])}


# ── the one list ──────────────────────────────────────────────────────────────


def _names_read() -> dict[str, set[str]]:
    """Every name of the market's rules in the code: what is asked of ``market_value`` and its like, and what the ``name`` of a row is compared with."""
    found: dict[str, set[str]] = {}
    readers = {"market_value": 1, "market_rule": 1, "choices": 0, "limits": 0}
    for path in (p for folder in MARKET for p in folder.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(text)):
            got: list[Any] = []
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                at = readers.get(node.func.id, 0 if path.name == "settings.py" and node.func.id == "get" else 1 if path.parent.name == "market_baseline" and node.func.id == "in_force" else None)
                got = [node.args[at]] if at is not None and len(node.args) > at else []
            elif isinstance(node, ast.Compare) and "SimMarket" in text and ast.unparse(node.left) in ("r.get('name')", "r['name']"):
                near = ast.get_source_segment(text, node) or ""
                got = [c for x in node.comparators for c in (x.elts if isinstance(x, ast.Tuple) else [x])] if "offers_published" in near or "buyer" in near else []
            for a in got:
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    found.setdefault(a.value, set()).add(path.name)
    return found


def test_every_name_that_is_read_is_in_the_list_and_every_listed_one_is_read() -> None:
    from backend.market.structure.stages.market_pasa import NAMES

    read = {*_names_read(), *NAMES, "price_cap", "price_floor"}
    assert len(read) > 20
    assert not read - set(names.entries())
    assert {n for n in names.entries() if not n.startswith(names.RESERVE)} == read


def test_the_reserve_items_are_those_of_the_reserves_module() -> None:
    items = {n[len(names.RESERVE):] for n in market_view.listed() if n.startswith(names.RESERVE)}
    lists = {n[len(names.RESERVE):] for n, e in names.entries().items() if e["kind"] == names.ROWS}
    assert items | (lists & reserve_items()) == reserve_items()
    assert names.choices("reserve.requirementType") == REQUIREMENT_TYPES and names.choices("reserve.direction") == DIRECTIONS


def test_the_list_is_whole_and_a_name_outside_it_cannot_be_read() -> None:
    groups = {g["group"] for g in names.groups()}
    for e in names.entries().values():
        assert e["group"] in groups and e["about"] and e["meaning"] and e["unit"]
        assert (e["kind"] == "choice") == bool(e.get("choices"))
        assert e.get("need") or e.get("when") or e.get("unstated") or e["kind"] == names.ROWS, f"{e['name']}: what holds without it?"
    with pytest.raises(LookupError):
        names.entry("price_role")


def test_the_document_has_the_list() -> None:
    spec = importlib.util.spec_from_file_location("gen_market_exchange_doc", Path(REPO_ROOT) / "scripts/gen_market_exchange_doc.py")
    made = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(made)  # type: ignore[union-attr]
    text = (REPO_ROOT / "docs/market-exchange.md").read_text(encoding="utf-8")
    assert made.text_of(text) == text, "run scripts/gen_market_exchange_doc.py"


# ── the market's rules ────────────────────────────────────────────────────────


def test_a_name_is_stated_changed_from_a_date_and_removed() -> None:
    first = {"RAGNAROK_SimMarket": [{"name": "price_cap", "value": 500, "my note": "kept"}, {"name": "colour", "value": "blue"}]}
    two = choose(first, "market", name="price_cap", value="300", from_date="2031-01-01", source="notice 7")
    assert two["RAGNAROK_SimMarket"][2] == {"name": "price_cap", "value": 300, "unit": MONEY, "from_date": "2031-01-01", "source": "notice 7"}
    two = choose(two, "market", name="price_cap", value=450)
    assert two["RAGNAROK_SimMarket"][:2] == [{"name": "price_cap", "value": 450, "my note": "kept"}, {"name": "colour", "value": "blue"}]
    seen = market_view.market(two)
    assert [(r["row"], r["of"]) for r in seen["rows"]] == [(1, "price_cap"), (2, None), (3, "price_cap")]
    assert seen["missing"] == ["price_rule", "constrained_on", "constrained_off", "buyer"]
    assert choose(two, "market", name="price_cap", from_date="2031-01-01T00:00:00", remove=True)["RAGNAROK_SimMarket"] == two["RAGNAROK_SimMarket"][:2]
    assert market_edit.market(two, {"name": "price_cap", "value": 450})["ops"] == []


@pytest.mark.parametrize(("name", "value", "said"), [
    ("price_rule", "nodal", "not one of uniform, zonal"),
    ("price_rule", None, "the value is blank"),
    ("mip_gap", 2, "must be 0 or more and 1 or less"),
    ("reserve.minStableLoad", 1, "above 0 and below 1"),
    ("pasa_regions", 1.5, "not a whole number"),
    ("shortage_value", "dear", "not a number"),
    ("shortage_sets_price", "maybe", "not yes or no"),
    ("buyer", "Nobody", "is not in RAGNAROK_SimActors"),
    ("price_role", 1, "no part of the market reads"),
    ("reserve.slow.minStableLoad", 0.5, "no part of the market reads"),
    ("reserve.direction", "up", "no part of the market reads"),
])
def test_what_does_not_fit_is_refused(name: str, value: Any, said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        market_edit.market(sheets(), {"name": name, "value": value})


def test_a_reserve_product_has_the_items_of_the_reserve() -> None:
    made = choose(sheets(), "market", name="reserve.slow.direction", value="down")
    row = market_view.market(made)["rows"][-1]
    assert (row["of"], row["wrong"]) == ("reserve.direction", None)


# ── the companies' rules ──────────────────────────────────────────────────────


@needs_pack
@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_the_example_chosen_row_by_row_is_the_example(rule: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    want = sheets(rule)
    made = {k: v for k, v in want.items() if k not in ("RAGNAROK_SimMarket", "RAGNAROK_SimRules", "RAGNAROK_SimRuleValues")}
    for name, value in (("price_rule", rule), *((k, v) for k, v in WORDS.items() if k != "price_rule"), ("constrained_on", "cost"), ("constrained_off", "lost_margin"), ("buyer", "Kepco")):
        made = choose(made, "market", name=name, value=value)
    for whom, stage, decision, chosen, name, value in (
        ("Compute", "ST", "demand", "go_where_it_was_cheaper", "least_saving", 0),
        ("generator", "MT", "outage", "month_of_lowest_margin", "months", 1),
        ("entrant", "LT", "build", "best_margin_over_needed_price", "projects_a_year", 1),
    ):
        made = choose(made, "rule", applies_to=whom, stage=stage, decision=decision, rule=chosen)
        assert any(name in m for m in rules_view.companies(made)["missing"])
        made = choose(made, "values", applies_to=whom, decision=decision, values={name: value}, source="assumption")
    assert {k: made[k] for k in EXAMPLE["sheets"]} == {k: want[k] for k in EXAMPLE["sheets"]}
    assert rules_view.companies(made)["missing"] == []
    assert check_inputs(made, {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "mago"})["problems"] == []


@needs_pack
def test_an_actors_row_wins_over_its_types_and_a_list_grows_and_shrinks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    made = choose(sheets(), "rule", applies_to="generator", stage="ST", decision="offer", rule="offer_for_profit")
    made = choose(made, "values", applies_to="generator", decision="offer", values={"markup": [0, 10, 20], "price_cap": 200, "trying": 0, "forgetting": 0.5})
    assert [r["name"] for r in made["RAGNAROK_SimRuleValues"][-6:]] == ["markup/1", "markup/2", "markup/3", "price_cap", "trying", "forgetting"]
    assert {r["name"]: r["unit"] for r in made["RAGNAROK_SimRuleValues"][-6:]}["trying"] == "0-1"
    made = choose(made, "values", applies_to="GenA", decision="offer", values={"markup": [5]})

    def held(tables: Tables, actor: str) -> dict[str, Any]:
        row = next(h for h in rules_view.companies(tables)["held"] if h["actor"] == actor and h["decision"] == "offer")
        return row | {"values": {v["name"]: (v["by"], [r["value"] for r in v["rows"]]) for v in row["values"]}}

    assert held(made, "GenA")["by"] == "type" and held(made, "GenA")["values"]["markup"] == ("actor", [5])
    assert held(made, "GenA")["values"]["price_cap"] == ("type", [200]) and held(made, "GenB")["values"]["markup"] == ("type", [0, 10, 20])
    made = choose(made, "values", applies_to="generator", decision="offer", values={"markup": [0, 15]})
    assert held(made, "GenB")["values"]["markup"] == ("type", [0, 15])
    own = choose(made, "rule", applies_to="GenA", stage="ST", decision="offer", rule="offer_at_cost", active=False, order=2)
    assert own["RAGNAROK_SimRules"][-1] == {"applies_to": "GenA", "stage": "ST", "decision": "offer", "rule": "offer_at_cost", "active": "no", "order": 2}
    assert (held(own, "GenA")["by"], held(own, "GenA")["active"]) == ("actor", False)
    on = choose(own, "rule", applies_to="GenA", stage="ST", decision="offer", active=True, order="")
    assert on["RAGNAROK_SimRules"][-1] == {"applies_to": "GenA", "stage": "ST", "decision": "offer", "rule": "offer_at_cost", "active": "yes", "order": None}
    assert choose(on, "rule", applies_to="GenA", stage="ST", decision="offer", remove=True)["RAGNAROK_SimRules"] == made["RAGNAROK_SimRules"]
    assert choose(made, "values", applies_to="GenA", decision="offer", values={"markup": None})["RAGNAROK_SimRuleValues"] == \
        [r for r in made["RAGNAROK_SimRuleValues"] if r["applies_to"] != "GenA"]


@needs_pack
@pytest.mark.parametrize(("kind", "given", "said"), [
    ("rule", {"applies_to": "Nobody", "stage": "ST", "decision": "offer", "rule": "offer_at_cost"}, "no actor and no type"),
    ("rule", {"applies_to": "generator", "stage": "MT", "decision": "offer", "rule": "offer_at_cost"}, "MT does not decide offer"),
    ("rule", {"applies_to": "generator", "stage": "ST", "decision": "offer", "rule": "month_of_lowest_margin"}, "no rule for offer"),
    ("rule", {"applies_to": "GenA", "stage": "MT", "decision": "outage", "active": False}, "state its rule"),
    ("values", {"applies_to": "generator", "decision": "offer", "values": {"markup": 1}}, "choose the rule first"),
    ("values", {"applies_to": "GenA", "decision": "outage", "values": {"weeks": 1}}, "asks for months"),
    ("values", {"applies_to": "GenA", "decision": "outage", "values": {"months": [1, 2]}}, "give one number"),
    ("values", {"applies_to": "GenA", "decision": "outage", "values": {"months": "some"}}, "not a number"),
])
def test_a_choice_that_cannot_hold_is_refused(kind: str, given: dict[str, Any], said: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    with pytest.raises(ExchangeError, match=said):
        rules_routes.KIND[kind](sheets(), given)


def test_without_the_pack_it_says_so_and_shows_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pack, "unavailable", lambda: "the power pack mago-ragnarok is not installed")
    seen = rules_view.companies(sheets())
    assert not seen["connected"] and "not installed" in seen["why"] and seen["rules"] == [] and seen["missing"] == []
    assert len(seen["stated"]["RAGNAROK_SimRules"]) == 3 and {h["actor"] for h in seen["held"]} == {"GenA", "GenB", "Entrant", "Compute"}
    said = rules_edit.rule(sheets(), {"applies_to": "generator", "stage": "ST", "decision": "offer", "rule": "mine"})
    assert "was not looked up" in said["notes"][0]
    with pytest.raises(ExchangeError, match="state its unit"):
        rules_edit.values(sheets(), {"applies_to": "generator", "decision": "offer", "values": {"markup": [1]}})


def test_the_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.market.market.rules import market_routes

    monkeypatch.setattr(market_routes.model_store, "load_full_model", lambda session, static_only: sheets())
    client = TestClient(app)
    assert client.get("/api/market/rules").json()["missing"] == []
    assert client.post("/api/market/rules/companies", json={"sheets": {}}).json()["held"] == []
    planned = client.post("/api/market/rules/plan", json={"kind": "market", "choice": {"name": "price_rule", "value": "zonal"}}).json()
    assert planned["ops"] == [{"op": "set", "row": 0, "column": "value", "value": "zonal"}]
    refused = client.post("/api/market/rules/plan", json={"kind": "market", "choice": {"name": "price_rule", "value": "nodal"}})
    assert refused.status_code == 422 and "uniform, zonal" in refused.json()["detail"]


# ── the tools ─────────────────────────────────────────────────────────────────


class _Client:
    """The API of a project held here: the plan comes from the backend's own code, and an edit is applied as the session store does it."""

    def __init__(self) -> None:
        self.tables = sheets()

    async def get_market_rules(self) -> Any:
        return market_view.market(self.tables)

    async def get_company_rules(self) -> Any:
        return rules_view.companies(self.tables)

    async def plan_market_choice(self, kind: str, choice: dict[str, Any]) -> Any:
        return rules_routes.KIND[kind](self.tables, choice)

    async def patch_sheet(self, name: str, ops: list[dict[str, Any]]) -> Any:
        self.tables[name] = _apply_ops(self.tables.get(name, []), ops)


@needs_pack
def test_the_tools_show_choose_and_ask_first(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp import server
    from backend.mcp.tools.market import company_rules
    from backend.mcp.tools.market import market_rules as tools

    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    client = _Client()
    monkeypatch.setattr(server, "_client", client)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
    asked = asyncio.run(tools.set_market_rule("price_rule", "zonal"))
    assert asked["status"] == "preview" and asked["plan"]["changes"][0]["after"]["value"] == "zonal"
    assert client.tables["RAGNAROK_SimMarket"][0]["value"] == "uniform"
    assert asyncio.run(tools.set_market_rule("price_rule", "zonal", confirm=True))["status"] == "applied"
    shown = asyncio.run(tools.list_market_rules("price"))
    assert {e["group"] for e in shown["names"]} == {"price"} and [r["value"] for r in shown["rows"] if r["name"] == "price_rule"] == ["zonal"]
    asyncio.run(company_rules.set_company_rule("generator", "ST", "offer", "offer_for_profit", confirm=True))
    asyncio.run(company_rules.set_company_rule_values("generator", "offer", {"markup": [0, 10], "price_cap": 200, "trying": 0, "forgetting": 0.5}, confirm=True))
    seen = asyncio.run(company_rules.list_company_rules("GenA", "offer"))
    assert seen["missing"] == [] and [h["rule"] for h in seen["held"]] == ["offer_for_profit"] and {r["decision"] for r in seen["rules"]} == {"offer"}
    assert "no actor" in asyncio.run(company_rules.list_company_rules("Nobody"))["error"]
    assert asyncio.run(tools.set_market_rule("price_rule", "zonal", confirm=True))["status"] == "unchanged"
