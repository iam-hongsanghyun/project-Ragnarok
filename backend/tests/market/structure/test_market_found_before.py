"""What stopped runs of mixed settings: the cost a company offers by, lines by least cost with the series of one year, and gaps the check has to name."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.structure.stages.market_clock import answer, seen, state
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.settings import optimised, running
from backend.tests.market.structure import test_market_together as together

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


def _burner(tables: Tables) -> Tables:
    """With a plant that is a link from a fuel bus, whose supply has an owner too."""
    tables["buses"].append({"name": "fuel", "carrier": "gas"})
    tables["generators"].append({"name": "well", "bus": "fuel", "carrier": "gas", "p_nom": 400, "marginal_cost": 20, "owner": "Coal"})
    tables["links"] = [{"name": "cc", "bus0": "fuel", "bus1": "S", "p_nom": 200, "efficiency": 0.5, "marginal_cost": 1, "owner": "Coal", "carrier": "gas"}]
    return tables


def test_a_supply_of_fuel_is_no_plant_of_its_owner() -> None:
    """The plant is the link: it runs at its cost with the fuel in it, and the supply is no asset to offer or to take out."""
    sim, done = together.play(_burner(together.example()), "fuel-supply")
    assert "cc" in {a["asset"] for a in sim.state["tables"]["state_assets"]} and "well" not in {a["asset"] for a in sim.state["tables"]["state_assets"]}
    ran = [r for d in done for r in d.results.get("dispatch") or [] if r["asset"] == "cc"]
    assert all(r["cost"] == pytest.approx(42) for r in ran)  # (20 + 1) / 0.5, the cheapest plant that burns
    assert max(r["mw"] for r in ran) == pytest.approx(100)


def test_a_plant_that_is_a_link_is_named_before_a_run_with_offers() -> None:
    said = _problems(_market(_burner(together.example()), offer_rule="offer"))
    assert any("cc is a link, which has no offer" in p for p in said)
    assert not any("is a link" in p for p in _problems(_burner(together.example())))


def _outages(tables: Tables) -> Tables:
    return _rule(tables, "MT", "outage", "month_of_lowest_margin", [{"applies_to": "generator", "decision": "outage", "name": "months", "value": 1, "unit": "month"}])


def test_outages_by_margin_are_of_plants_and_not_of_the_grid() -> None:
    """An owner of plants and a line: the line has no margin. A plant that is a link has one, which is asked for before the run."""
    tables = _outages(_burner(together.example()))
    tables["lines"][0]["owner"] = "Coal"
    tables["RAGNAROK_SimLines"][0]["actor"] = "Coal"
    seen_before = [{"actor": "Coal", "name": "margin", "item": g, "time": f"2029-{m:02d}", "value": m, "unit": MONEY} for g in ("coal", "gas", "cc") for m in range(1, 13)]
    tables["RAGNAROK_Sim_seen"] = [r for r in seen_before if r["item"] != "cc"]
    assert any("no margin of cc" in p for p in _problems(tables))
    tables["RAGNAROK_Sim_seen"] = seen_before
    _, done = together.play(tables, "own-grid")
    out = {r["subject"] for d in done for r in d.results.get("decisions") or [] if r["kind"] == "outage"}
    assert out == {"coal", "gas", "cc"}


def test_a_store_behind_links_is_paid_the_price_of_the_bus_it_delivers_to() -> None:
    tables = _market(together.example(), price_rule="zonal")
    tables["generators-p_max_pu"] = [r | {"coal": 1.0 if i % 2 else 0.2} for i, r in enumerate(tables["generators-p_max_pu"])]
    tables["buses"].append({"name": "cell", "carrier": "battery"})
    tables["links"] = [{"name": "in", "bus0": "S", "bus1": "cell", "p_nom": 30, "efficiency": 0.9}, {"name": "out", "bus0": "cell", "bus1": "S", "p_nom": 30, "efficiency": 0.9}]
    before = state.assets_of(tables | {"links": []})
    tables["stores"] = [{"name": "tank", "bus": "cell", "e_nom": 240, "e_initial": 100, "owner": "Coal"}]
    tables["RAGNAROK_Sim_state_assets"] = [*before, {"asset": "tank", "component": "stores", "actor": "Coal", "status": "running", "mw": 30}]
    _, done = together.play(tables, "store-zonal")
    day = next(d for d in done if d.entry.stage == "ST")
    price = {r["snapshot"]: r["value"] for r in day.results["prices"] if r["name"] == "zone" and r["place"] == "S"}
    worth = sum(r["mw"] * price[r["snapshot"]] * 6 * day.entry.weight for r in day.results["dispatch"] if r["asset"] == "tank")
    paid = sum(r["amount"] * (1 if r["receiver"] == "Coal" else -1) for r in day.results["ledger"] if r["reason"] == "energy" and r["subject"] == "tank")
    assert worth != 0
    assert paid == pytest.approx(worth, rel=1e-6)


def test_a_storage_plan_reaches_over_a_gap_between_the_days_of_the_project() -> None:
    """The rows of the project are two days half a year apart: the plan of the first month ends where the next day of the project begins."""
    tables = together.example()
    for name, rows in list(tables.items()):
        if rows and "snapshot" in rows[0]:
            tables[name] = rows + [r | {"snapshot": r["snapshot"].replace("-01-10", "-07-10")} for r in rows]
    tables["storage_units"] = [{"name": "dam", "bus": "N", "carrier": "hydro", "p_nom": 40, "max_hours": 48, "state_of_charge_initial": 300, "marginal_cost": 1, "owner": "Coal"}]
    tables["RAGNAROK_SimBaseline"] = [{"name": k, "value": v} for k, v in
                                      {"time": "all", "demand": "uses", "retirement": "none", "project_cost": "policy", "discount_rate": 0.05, "last_year": 2033}.items()]
    settings = together.settings_of(tables, stages={"LT": "off", "PASA": "off", "MT": "optimise", "ST": "optimise"}, toYear=2030,
                                    periods=[{"from": d, "to": d, "weight": 182.5} for d in ("01-10", "07-10")])
    sim = Simulation(tables, settings, resolve(tables, "mago", running(settings), optimised(settings)), "gap-plan")
    days = []
    while not sim.finished:
        done = sim.advance()
        days += [done.entry.start[:10]] if done.entry.stage == "ST" else []
    assert sim.state.get("paths")
    assert days == ["2030-01-10", "2030-07-10"]


@pytest.mark.parametrize("way", ["out", "back"])
def test_an_outage_from_the_first_hour_of_the_year_is_not_held_by_a_ramp(way: str) -> None:
    """No row before the first one tells that the outage begins or ends there; the last output of the day before does."""
    tables = together.example()
    coal = next(g for g in tables["generators"] if g["name"] == "coal")
    coal.update(ramp_limit_up=0.05, ramp_limit_down=0.05, p_min_pu=0.2)
    year = 2031 if way == "out" else 2030
    tables["RAGNAROK_MaintenanceSchedule"] = [{"component": "generators", "name": "coal", "start": f"{year}-01-01", "end": f"{year}-12-31"}]
    _, done = together.play(tables, f"ramp-{way}")
    mw = {(d.entry.year, r["snapshot"]): r["mw"] for d in done for r in d.results.get("dispatch") or [] if r["asset"] == "coal"}
    out, there = [v for (y, _), v in mw.items() if y == year], [v for (y, _), v in mw.items() if y == year + (1 if way == "back" else -1)]
    assert out and there
    assert max(out) == pytest.approx(0)
    assert min(there) >= 80 - 1e-6
