"""What stopped runs of mixed settings: the cost a company offers by, lines by least cost with the series of one year, and gaps the check has to name."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.market.exchange import ExchangeError, Row, Tables
from backend.app.market.market_clock import answer, seen
from backend.app.market.market_clock.inputs import check_inputs
from backend.app.market.market_clock.parts import resolve
from backend.app.market.market_clock.runner import Simulation
from backend.tests import test_market_together as together

pytest.importorskip("mago_ragnarok")
MONEY = "currency/MWh"
_own_folder = together._own_folder


def _market(tables: Tables, **values: Any) -> Tables:
    kept = [r for r in tables["RAGNAROK_SimMarket"] if r["name"] not in values]
    return tables | {"RAGNAROK_SimMarket": [*kept, *({"name": n, "value": v} for n, v in values.items())]}


def _problems(tables: Tables, **more: Any) -> list[str]:
    return check_inputs(tables, together.settings_of(tables, **more))["problems"]


def _rule(tables: Tables, stage: str, decision: str, rule: str, values: list[Row] | None = None) -> Tables:
    return tables | {"RAGNAROK_SimRules": [*tables["RAGNAROK_SimRules"], {"applies_to": "generator", "stage": stage, "decision": decision, "rule": rule}],
                     "RAGNAROK_SimRuleValues": [*tables["RAGNAROK_SimRuleValues"], *(values or [])]}


def test_an_offer_at_cost_has_the_carbon_price_in_it() -> None:
    """A company is told the cost the dispatch works out, so an offer at cost is never below it."""
    tables = _rule(_market(together.example("carbon"), offer_rule="offer"), "ST", "offer", "offer_at_cost")
    tables["RAGNAROK_SimRules"].append(tables["RAGNAROK_SimRules"][-1] | {"applies_to": "entrant"})
    _, done = together.play(tables, "carbon-offers")
    day = next(d for d in done if d.entry.stage == "ST")
    plain, dirty = {g["name"]: g.get("marginal_cost") or 0.0 for g in tables["generators"]}, 0
    told = {(r["item"], r.get("time")): r["value"] for r in day.results["seen"] if r["name"] == "cost"}
    for r in day.results["dispatch"]:
        cost = told.get((r["asset"], r["snapshot"]), told.get((r["asset"], None)))
        assert cost == pytest.approx(r["cost"], abs=1e-6)
        assert r["offer_price"] == pytest.approx(r["cost"], abs=1e-6)
        dirty += r["cost"] > plain.get(r["asset"], r["cost"]) + 1
    assert dirty  # the policy counts


def test_the_check_names_what_a_later_step_would_stop_at() -> None:
    plain = together.example()
    assert not _problems(plain)
    assert any("as_offered needs offer_rule" in p for p in _problems(_market(plain, payment_rule="as_offered", offer_rule="cost")))
    found = _market(together.example("rps"), certificate_price_rule="found")
    found["RAGNAROK_SimMarket"] = [r for r in found["RAGNAROK_SimMarket"] if r["name"] != "certificate_price"]
    assert any("No certificate price was found before 2030" in p for p in _problems(found))
    solved = {"LT": "optimise"}
    found["RAGNAROK_SimBaseline"] = [{"name": "project_cost", "value": "no_policy"}]
    assert not any("No certificate price" in p for p in _problems(found, stages=solved))
    assert any("No certificate price" in n and "a loan is sized with it" in n for n in check_inputs(found, together.settings_of(found, stages=solved))["notes"])


def test_the_check_names_the_plants_without_a_margin_of_earlier_months() -> None:
    tables = _rule(together.example(), "MT", "outage", "month_of_lowest_margin", [{"applies_to": "generator", "decision": "outage", "name": "months", "value": 1, "unit": "month"}])
    said = [p for p in _problems(tables) if p.startswith("RAGNAROK_Sim_seen: no margin of")]
    assert len(said) == 1 and "coal" in said[0]
    own = [g["name"] for g in tables["generators"] if g["owner"] == "Coal"]
    tables["RAGNAROK_Sim_seen"] = [{"actor": "Coal", "name": "margin", "item": g, "time": f"2029-{m:02d}", "value": m, "unit": MONEY} for g in own for m in range(1, 13)]
    assert not [p for p in _problems(tables) if "no margin of" in p]


def test_the_check_names_limits_that_share_a_name_where_mt_plans_them() -> None:
    tables = together.example()
    tables["RAGNAROK_PeriodBudgets"] = [{"name": "gas", "measure": "energy", "carrier": "gas", "sense": "<=", "value": 1e6, "period": str(y)} for y in (2030, 2031)]
    assert any("several limits have this name" in p for p in _problems(tables, stages={"MT": "optimise"}))
    assert not any("several limits" in p for p in _problems(tables))
    for k, r in enumerate(tables["RAGNAROK_PeriodBudgets"]):
        r["name"] = f"gas {k}"
    assert not any("several limits" in p for p in _problems(tables, stages={"MT": "optimise"}))


def test_a_tariff_that_covers_lines_nobody_knows_the_cost_of_is_named() -> None:
    tables = together.example("lines", "tariff")
    covers = any("grid" in str(r.get("costs")) for r in tables.get("RAGNAROK_SimTariffRules", []))
    said = [p for p in _problems(tables, stages={"LT": "off"}) if "have no yearly cost, because" in p]
    assert bool(said) == covers and covers
    assert not [p for p in _problems(tables) if "have no yearly cost, because" in p]


def test_limits_on_offers_are_told_where_a_rule_can_pass_them_or_nobody_offers() -> None:
    tables = _market(together.example(), offer_rule="offer", price_cap=60, price_floor=20)
    tables = _rule(tables, "ST", "offer", "offer_at_markup", [{"applies_to": "generator", "decision": "offer", "name": n, "value": v, "unit": MONEY} for n, v in (("markup", 20), ("price_cap", 200))])
    notes = check_inputs(tables, together.settings_of(tables))["notes"]
    assert any("price_cap 200 of generator is above price_cap 60" in n for n in notes) and any("price_floor is 20" in n and "sun" in n for n in notes)
    solved = check_inputs(tables, together.settings_of(tables, stages={"ST": "optimise"}))["notes"]
    assert any("price_cap and price_floor of RAGNAROK_SimMarket: no effect" in n for n in solved)


def test_a_day_without_a_solution_names_the_limits_that_ask_for_a_least_use() -> None:
    tables = together.example()
    tables["RAGNAROK_PeriodBudgets"] = [{"name": "much gas", "measure": "energy", "carrier": "gas", "sense": ">=", "value": 1e9}]
    with pytest.raises(ExchangeError, match="least use, which a plant that is out or too small cannot give: much gas"):
        run = Simulation(tables, together.settings_of(tables, stages={"LT": "off", "PASA": "off", "MT": "off", "ST": "optimise"}), resolve(tables, "mago"), "least")
        while not run.finished:
            run.advance()


def test_the_times_of_a_day_are_looked_up_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not once for each offer or plant: ``snapshots`` has a row for each hour of the year, so a day would take longer with every plant."""
    tables = _rule(_market(together.example(), offer_rule="offer"), "ST", "offer", "offer_at_cost")
    tables["RAGNAROK_SimRules"].append(tables["RAGNAROK_SimRules"][-1] | {"applies_to": "entrant"})
    asked: list[str] = []
    for part in (answer, seen):
        plain = part.window
        monkeypatch.setattr(part, "window", lambda t, s, plain=plain, name=part.__name__: asked.append(f"{name} {s['step']}") or plain(t, s))
    _, done = together.play(tables, "times-once")
    offers = [r for d in done for r in d.results.get("decisions") or [] if r["kind"] == "offer"]
    days = sum(d.entry.stage == "ST" for d in done)
    assert len(offers) > 10 * days
    assert max(asked.count(a) for a in asked) <= 3
