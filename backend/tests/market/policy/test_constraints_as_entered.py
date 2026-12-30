"""What the user writes as a constraint is what the run keeps: terms on any component, joined conditions, both ways of writing in one run,
and limits over a period in runs with scenarios or investment periods. Every number is worked by hand.

The base case is :func:`backend.tests.market.policy.test_net_emissions.two`: 100 MW over 4 h, coal at 10, biomass with capture at 60 per MWh.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from backend.app.hook_registry import module_hooks as mh
from backend.market.policy.carbon.emissions import hooks as emission_hooks
from backend.market.policy.constraints import control_panel, scenario_view
from backend.market.policy.constraints.constraint_dsl import _spec_to_parsed, parse_line, text_beside_specs
from backend.market.policy.limits import annual_budgets, carrier_output_cap, period_budgets
from backend.run.engine.network import build_network
from backend.tests.market.policy.test_native_constraint_routing import _solve
from backend.tests.market.policy.test_net_emissions import OPTIONS, two

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def linked() -> dict[str, Any]:
    """Two nodes: cheap coal in the north, dear gas beside the load of 100 MW in the south, a link of 80 MW and 10 MW of it extendable at no cost."""
    model = two()
    model["buses"] = [{"name": "n", "region": "north"}, {"name": "s", "region": "south"}]
    model["carriers"] = [{"name": "coal", "co2_emissions": 0.4}, {"name": "gas", "co2_emissions": 0.2}, {"name": "dc"}]
    model["loads"] = [{"name": "L", "bus": "s", "p_set": 100.0}]
    model["generators"] = [
        {"name": "c", "bus": "n", "carrier": "coal", "p_nom": 200.0, "marginal_cost": 10.0},
        {"name": "c2", "bus": "s", "carrier": "coal", "p_nom": 30.0, "marginal_cost": 20.0},
        {"name": "g", "bus": "s", "carrier": "gas", "p_nom": 200.0, "marginal_cost": 60.0},
    ]
    model["links"] = [{"name": "dc", "bus0": "n", "bus1": "s", "carrier": "dc", "p_nom": 80.0, "efficiency": 1.0}]
    return model


@pytest.mark.parametrize(("line", "link", "local", "gas"), [
    ("link.p(name=dc) <= 200", 200.0, 120.0, 80.0),  # an energy limit on a link, MWh over the 4 h
    ("link.p <= 0.25 * load.p_set", 100.0, 120.0, 180.0),  # a share of the demand of 400 MWh
    ("gen(carrier=coal & region=south) <= 40", 320.0, 40.0, 40.0),  # both conditions; the region stands on the bus
    ("gen(carrier=coal|gas & region=south) >= 150", 250.0, 120.0, 30.0),
])
def test_a_line_on_any_component(line: str, link: float, local: float, gas: float, monkeypatch: pytest.MonkeyPatch) -> None:
    n, notes = _solve(linked(), dsl=line, native=True, monkeypatch=monkeypatch, options=OPTIONS)
    np.testing.assert_allclose([n.links_t.p0["dc"].sum(), n.generators_t.p["c2"].sum(), n.generators_t.p["g"].sum()], [link, local, gas], atol=1e-6)
    assert any("DSL line 1" in x and "added" in x for x in notes)


def test_a_size_is_a_stock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The link may grow at 1 per MW and saves 50 per MWh; the line keeps it at 70 MW."""
    model = linked()
    model["generators"][1]["p_nom"] = 0.0
    model["links"][0] |= {"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 1.0}
    n, _ = _solve(model, dsl="link.p_nom(carrier=dc) <= 70", native=True, monkeypatch=monkeypatch, options=OPTIONS)
    np.testing.assert_allclose(n.links.at["dc", "p_nom_opt"], 70.0, rtol=1e-6)


def test_text_and_specs_both_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    """A spec limits the link to 200 MWh; the text repeats it and asks for at least 90 MWh of gas. Each holds, and the repeated line is written once."""
    spec = {"id": "link", "lhs": [{"kind": "of", "component": "link", "attribute": "p"}], "sense": "<=", "rhs": [{"coef": 200, "kind": "const"}]}
    text = "link.p <= 200\ngen(gas) >= 90"
    assert text_beside_specs([spec], text) == "\ngen(gas) >= 90"
    n, notes = _solve(linked(), specs=[spec], dsl=text, native=False, monkeypatch=monkeypatch, options=OPTIONS)
    np.testing.assert_allclose([n.links_t.p0["dc"].sum(), n.generators_t.p["g"].sum()], [200.0, 90.0], atol=1e-6)
    assert not any("DSL line 1" in x for x in notes)


def test_a_term_survives_as_a_spec() -> None:
    term = parse_line("2 * link.p(carrier=dc|ac & region=north) <= 5", 1).lhs[0]
    again = _spec_to_parsed({"lhs": [{k: v for k, v in vars(term).items() if v is not None}], "sense": "<=", "rhs": []}, 1).lhs[0]
    assert term == again and term.where == [{"column": "carrier", "values": ["dc", "ac"]}, {"column": "region", "values": ["north"]}]


# ── scenarios and investment periods ─────────────────────────────────────────

TWO_SCENARIOS = {"enabled": True, "scenarios": [
    {"name": "low", "weight": 0.5, "overrides": [{"sheet": "loads", "attribute": "p_set", "scope": "all", "op": "multiply", "value": 0.5}]},
    {"name": "high", "weight": 0.5, "overrides": []},
]}


def _with_rows(model: dict[str, Any], options: dict[str, Any], prepare: Any) -> Any:
    n, notes = build_network(model, SCENARIO, options)
    n.optimize(solver_name="highs", extra_functionality=prepare(mh.RunContext(model=model, scenario=SCENARIO, options=options, notes=notes, network=n)))
    return n


def test_a_limit_holds_in_every_scenario() -> None:
    """Coal may give 150 MWh. Demand is 200 MWh in one scenario and 400 in the other, so capture gives 50 and 250."""
    model = {**two(), period_budgets.SHEET: [{"name": "coal", "measure": "energy", "sense": "<=", "carrier": "coal", "value": 150}]}
    n = _with_rows(model, {**OPTIONS, "stochasticConfig": TWO_SCENARIOS}, period_budgets.prepare)
    energy = n.generators_t.p.sum()
    np.testing.assert_allclose([energy["low", "coal"], energy["low", "beccs"], energy["high", "coal"], energy["high", "beccs"]], [150, 50, 150, 250], atol=1e-6)


def test_an_hourly_cap_holds_in_every_scenario() -> None:
    model = two()
    model[carrier_output_cap.SHEET] = [{"snapshot": r["snapshot"], "coal": 30.0 if i == 0 else None} for i, r in enumerate(model["snapshots"])]
    n = _with_rows(model, {**OPTIONS, "stochasticConfig": TWO_SCENARIOS}, carrier_output_cap.prepare)
    np.testing.assert_allclose(n.generators_t.p["low", "coal"], [30, 50, 50, 50], atol=1e-6)
    np.testing.assert_allclose(n.generators_t.p["high", "coal"], [30, 100, 100, 100], atol=1e-6)


def test_the_users_constraints_know_the_scenarios() -> None:
    from backend.market.policy.constraints.custom_constraints import apply_custom_constraints

    model, rule = two(), [{"enabled": True, "metric": "carrier_max_gen", "carrier": "coal", "value": 150, "label": "coal"}]

    def prepare(ctx: mh.RunContext) -> Any:
        views = scenario_view.views_of(ctx.network)
        return lambda net, sns: [apply_custom_constraints(n, rule, {}, ctx.notes, sns) for n in scenario_view.each(net, views)]

    n = _with_rows(model, {**OPTIONS, "stochasticConfig": TWO_SCENARIOS}, prepare)
    np.testing.assert_allclose(n.generators_t.p.sum()[[("low", "coal"), ("high", "coal")]], [150, 150], atol=1e-6)


def test_a_budget_in_a_plain_pathway() -> None:
    """Two periods of 4 h with 1 year each: the budget of the dates of 2030 binds there and leaves 2040 alone."""
    model = two()
    model["snapshots"] = [{"snapshot": f"{y}-01-01T{h:02d}:00:00", "period": y} for y in (2030, 2040) for h in range(4)]
    model[period_budgets.SHEET] = [{"name": "coal", "measure": "energy", "sense": "<=", "carrier": "coal", "period": "2030", "value": 150}]
    options = {"snapshotWeight": 1.0, "pathwayConfig": {
        "enabled": True, "periods": [{"period": y, "objectiveWeight": 1, "yearsWeight": 1} for y in (2030, 2040)], "snapshotMappingMode": "explicit_period_column"}}
    n = _with_rows(model, options, period_budgets.prepare)
    np.testing.assert_allclose(n.generators_t.p["coal"].groupby(level=0).sum().to_numpy(), [150, 400], atol=1e-6)


def test_a_pollutant_limit_is_not_refused_with_scenarios() -> None:
    model = {**two(), "RAGNAROK_Pollutants": [{"name": "SOx", "unit": "kg/MWh_el", "limit": 1}]}
    ctx = mh.RunContext(model=model, options={"mgaConfig": {"enabled": True}, "stochasticConfig": {"enabled": True}})
    with pytest.raises(Exception, match="MGA") as caught:
        emission_hooks._guard(ctx)
    assert "stochastic" not in str(caught.value.detail)


# ── the year of a yearly budget ──────────────────────────────────────────────

@pytest.mark.parametrize(("year_hours", "years"), [(None, 8784 / 8760), ("calendar", 1.0), (8000, 8784 / 8000)])
def test_a_leap_year_by_the_year_the_row_states(year_hours: Any, years: float) -> None:
    import pandas as pd
    import pypsa

    n = pypsa.Network(snapshots=pd.date_range("2032-01-01", periods=24, freq="366h"))  # 24 snapshots stand for the 8784 hours
    n.snapshot_weightings.loc[:, :] = 366.0
    n.add("Bus", "b")
    n.add("Generator", "g", bus="b", p_nom=1.0)
    rows = annual_budgets.read_rows({annual_budgets.SHEET: [{"component": "generators", "name": "g", "attribute": "e_sum_max", "annual": 100, "year_hours": year_hours}]})
    np.testing.assert_allclose(annual_budgets.compute_table(n, rows)[0]["value"], 100 * years, rtol=1e-12)


def test_a_year_that_cannot_be_read_is_named() -> None:
    row = {"component": "generators", "name": "g", "attribute": "e_sum_max", "annual": 100, "year_hours": "fiscal"}
    with pytest.raises(ValueError, match="row 1: year_hours"):
        annual_budgets.read_rows({annual_budgets.SHEET: [row]})


def test_off_may_be_another_value() -> None:
    rule = {"id": "r", "component": "generators", "attributes": ["p_min_pu"], "column": "carrier", "values": ["coal"], "on": False, "offValues": {"p_min_pu": 0.2}}
    model, effects = control_panel.apply_rules(two(), control_panel.parse_rules([rule]))
    assert [g.get("p_min_pu") for g in model["generators"]] == [0.2, None]
    assert "p_min_pu = 0.2 instead" in control_panel.describe(effects[0].as_dict())
    with pytest.raises(ValueError, match="offValues"):
        control_panel.parse_rules([{**rule, "offValues": {"ramp_limit_up": 1}}])
