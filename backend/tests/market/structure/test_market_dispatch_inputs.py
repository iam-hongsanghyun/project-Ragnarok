"""What a market day reads: decisions, plants, charges, reserves, and the errors that name a missing value. Hand-made answers."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError
from backend.market.structure.stages.market_dispatch import routes, run, solve_day
from backend.market.structure.stages.market_dispatch.routes import (
    DispatchRequest,
    try_day,
)
from backend.tests._market_dispatch_case import by, case, smp, step_of

FLAT = [{"name": "base", "p_nom": 100, "marginal_cost": 10}, {"name": "peak", "p_nom": 100, "marginal_cost": 50}]


def decision(kind: str, subject: str, quantity: float, **more: Any) -> dict[str, Any]:
    return {"step": 1, "actor": "X", "kind": kind, "subject": subject, "quantity": quantity, "unit": "MW", **more}


def test_demand_is_the_decision_else_the_base_demand() -> None:
    """175,200 MWh in a year of 8,760 h with a flat shape are 20 MW. A decision of 70 MW in one hour takes its place, and the other hours are 0."""
    tables = case({"A": [30.0] * 3}, FLAT)
    tables["RAGNAROK_SimSites"] = [{"site": "plant", "actor": "X", "bus": "A"}]
    tables["RAGNAROK_SimDemands"] = [{"demand": "use", "site": "plant", "use": "industry", "annual_mwh": 175200, "shape": "flat"}]
    tables["RAGNAROK_SimShapes"] = [{"snapshot": t["snapshot"], "flat": 1} for t in tables["snapshots"]]
    out = run(tables, step_of(0, hours=3))
    assert by(out["dispatch"], "mw")["base"] == pytest.approx([50] * 3)
    out = run({**tables, "decisions": [decision("demand", "use", 70, place="plant", time="2030-01-01 01:00")]}, step_of(0, hours=3))
    assert by(out["dispatch"], "mw")["base"] == pytest.approx([30, 100, 30])
    # the table that the clock makes of all decisions counts before them
    clock = [{"demand": "use", "site": "plant", "snapshot": t["snapshot"], "mw": 5.0 * i, "base_mw": 20} for i, t in enumerate(tables["snapshots"])]
    assert by(run({**tables, "demand": clock}, step_of(0, hours=3))["dispatch"], "mw")["base"] == pytest.approx([30, 35, 40])


def test_an_outage_decision_takes_its_mw_out_in_its_month() -> None:
    tables = case({"A": [90.0] * 3}, FLAT)
    out = run({**tables, "decisions": [decision("outage", "base", 60, time="2030-01"), decision("outage", "peak", 100, time="2030-02")]}, step_of(0, hours=3))
    assert by(out["dispatch"], "mw") == {"base": pytest.approx([40] * 3), "peak": pytest.approx([50] * 3)}
    with pytest.raises(ExchangeError, match=r"decisions, row 1 .*110 MW is more than its size of 100 MW"):
        run({**tables, "decisions": [decision("outage", "base", 110, time="2030-01")]}, step_of(0, hours=3))


def test_sizes_come_from_the_state_and_projects_become_plants() -> None:
    tables = case({"A": [150.0] * 2}, FLAT)
    tables["state_assets"] = [
        {**tables["state_assets"][0], "mw": 80}, {**tables["state_assets"][1], "status": "retired"},
        {"asset": "new gas", "component": "generators", "actor": "Y", "status": "running", "mw": 90},
    ]
    project = {"project": "new gas", "actor": "Y", "bus": "A", "carrier": "gas", "max_mw": 90, "variable_cost": 30, "availability": 0.9, "capex": 1, "fixed_cost": 0, "lead_years": 1, "life_years": 20, "finance": "f"}
    tables["RAGNAROK_SimProjects"] = [project]
    out = run(tables, step_of(0, hours=2))
    assert by(out["dispatch"], "mw") == {"base": pytest.approx([80] * 2), "new gas": pytest.approx([70] * 2)}
    assert by(out["dispatch"], "available_mw")["new gas"] == pytest.approx([81] * 2)
    # 100/t on the 0.5 t/MWh of gas: the cost of a gas unit and the price go up by 50
    tables["carriers"] = [{"name": "gas", "co2_emissions": 0.5}]
    tables["RAGNAROK_SimPolicies"] = [{"policy": "P", "instrument": "carbon_price", "applies_to": "gas", "value": 100, "unit": "currency/t"}]
    taxed = run(tables, step_of(0, hours=2, policy="P"))
    assert smp(out) == [30, 30] and smp(taxed) == [80, 80]
    del tables["state_assets"][0]
    with pytest.raises(ExchangeError, match="state_assets: no row for base"):
        run(tables, step_of(0, hours=2))


def test_a_stated_value_of_water_keeps_stored_energy() -> None:
    """Stored energy is worth 60 after the day by the user's plan: it is not used against a peak unit of 50, and is against one of 70."""
    dam = {"name": "dam", "bus": "A", "p_nom": 50, "max_hours": 100, "state_of_charge_initial": 5000, "efficiency_store": 0.9, "efficiency_dispatch": 1}
    plan = [{"kind": "storage_level", "name": "dam", "time": t, "value": 5000, "price": 60, "method": "price"} for t in ("2030-01-01", "2030-12-31")]
    for peak, used in ((50, 0), (70, 50)):
        units = [FLAT[0], {**FLAT[1], "marginal_cost": peak}]
        load = [150.0] * 48  # base is full in every hour, so nothing cheap is left to store
        tables = case({"A": load}, units, storage_units=[dam], RAGNAROK_ChainPaths=plan)
        assert by(run(tables, step_of(0))["dispatch"], "mw")["dam"] == pytest.approx([used] * 24)


def test_reserve_binds_the_actual_day_and_its_shortfall_shows() -> None:
    """30 MW of reserve on one unit of 100 MW with 90 MW of load: 20 MW are missing at 7 each. In the market schedule it counts only when that is said."""
    settings = {"reserve.requirementMw": 30, "reserve.requirementType": "fixed", "reserve.shortfallPrice": 7}
    tables = case({"A": [90.0] * 2}, FLAT[:1], settings)
    out = run(tables, step_of(0, hours=2))
    rows = [r for r in out["shortage"] if r["what"] == "reserve"]
    assert [(r["market"], r["actual"], r["value"]) for r in rows] == [(0, pytest.approx(20), 7)] * 2


def test_errors_name_table_row_and_column() -> None:
    tables = case({"A": [90.0] * 2}, FLAT)

    def fails(match: str, **change: Any) -> None:
        with pytest.raises(ExchangeError, match=match):
            run({**tables, **change}, step_of(0, hours=2))

    fails("RAGNAROK_SimMarket.*price_rule", RAGNAROK_SimMarket=[])
    fails("RAGNAROK_SimMarket, row 1.*price_rule.*nodal", RAGNAROK_SimMarket=[{"name": "price_rule", "value": "nodal"}])
    fails("decisions, row 1.*place", decisions=[decision("sell_reduction", "use A", 5, place="nowhere", price=3)])
    fails("decisions, row 1.*nobody", decisions=[decision("offer", "nobody", 5, price=3)])
    fails("RAGNAROK_SimMustRun, row 1 .*bus=Z", RAGNAROK_SimMustRun=[{"rule": "r", "reason": "x", "owner": "K", "units": "bus=Z", "kind": "min_mw", "value": 1}])
    fails("state_operation.*hours", generators=[{**tables["generators"][0], "committable": True}, tables["generators"][1]],
          state_operation=[{"asset": "base", "on": 1, "mw": 50}])


def test_the_route_solves_a_day_of_the_model(monkeypatch) -> None:
    tables = case({"A": [90.0] * 24 + [130.0] * 24}, [{**g, "owner": "G"} for g in FLAT])
    tables.pop("state_assets")
    monkeypatch.setattr(routes.model_store, "load_full_model", lambda session: tables)
    out = try_day(DispatchRequest(day="2030-01-02", compareRules=True))
    assert out["assets"] == [
        {"asset": "base", "market_mwh": 2400, "mwh": 2400, "energy_cost": 24000}, {"asset": "peak", "market_mwh": 720, "mwh": 720, "energy_cost": 36000},
    ]
    assert out["costs"]["actual"]["total"] == 60000 and out["market_fits"] is True and out["rule_cost"] is None
    with pytest.raises(routes.HTTPException) as error:
        try_day(DispatchRequest(day="2031-01-02"))
    assert error.value.status_code == 422 and "no 2031-01-02" in error.value.detail


def test_day_cost_counts_what_every_part_is_charged() -> None:
    """2 h: base 100 MW x 10, battery 20 MW x 3, peak 10 MW x 50: 2 x (1,000 + 60 + 500)."""
    battery = {"name": "bat", "bus": "A", "p_nom": 20, "max_hours": 4, "state_of_charge_initial": 40, "marginal_cost": 3}
    day = solve_day(case({"A": [130.0] * 2}, FLAT, storage_units=[battery]), step_of(0, hours=2))
    assert day.costs["actual"] == {"energy": 3120, "commitment": 0, "shortage": 0, "rules": 0, "total": 3120}
