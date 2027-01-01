"""The functions of the network on the fewest buses they need: two for a line, three for a ring; 24 hours (20 MW, then 80 MW).

One row of :data:`FUNCTIONS` is a function that a run puts in use, one row of :data:`STEPS` one that writes into the model; a new one is one more row. Power costs 10
at bus a and 100 at bus b, where the load is. The checks: 1 a run without any of them, 2 a required value that is missing stops both ways with the same error, 3 the
required values are enough, 4 the numbers are those of the formula stated in the row, 5 a value changed at its source reaches the result.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.run.engine.results import run_pypsa
from backend.tests._component_checks import (
    COST,
    DAY,
    ENERGY,
    NIGHT,
    SID,
    YEARS,
    Desk,
    Function,
    Rows,
    Step,
    annuity,
    check_formula,
    check_required_only,
    check_step_formula,
    check_step_missing,
    check_step_required_only,
    cost,
    one_day,
    open_desk,
    reason,
    series,
)

DEAR = 100.0
VOLTS = 100.0  # kV


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return open_desk(tmp_path, monkeypatch)


def _bus(name: str, **columns: Any) -> dict[str, Any]:
    return {"name": name, "carrier": "AC", "v_nom": VOLTS, **columns}


def _line(name: str, start: str, end: str, s_nom: float | None = 50, **columns: Any) -> dict[str, Any]:
    return {"name": name, "bus0": start, "bus1": end, "x": 1, "r": 1, "s_nom": s_nom, **columns}


def _plants(*buses: tuple[str, float]) -> list[dict[str, Any]]:
    return [{"name": f"at_{bus}", "bus": bus, "carrier": "gas", "p_nom": 200, "marginal_cost": price} for bus, price in buses]


def two_buses(s_nom: float | None = 50, alone: bool = False, **line: Any) -> Rows:
    """a -- ab -- b. ``alone``: no generator at b."""
    return one_day(buses=[_bus("a", x=0, y=0), _bus("b", x=1, y=0)], lines=[_line("ab", "a", "b", s_nom, **line)], loads=[{"name": "l", "bus": "b"}],
                   generators=_plants(("a", COST)) if alone else _plants(("a", COST), ("b", DEAR)))


def ring(s_nom: float | None = 50, alone: bool = False) -> Rows:
    """Three equal lines between a, m and b; ``alone``: no generator at b."""
    return one_day(buses=[_bus("a"), _bus("m"), _bus("b")], loads=[{"name": "l", "bus": "b"}], generators=_plants(("a", COST)) if alone else _plants(("a", COST), ("b", DEAR)),
                   lines=[_line("ab", "a", "b", s_nom), _line("am", "a", "m", s_nom), _line("mb", "m", "b", s_nom)])


def through(day: float, night: float = NIGHT) -> float:
    """The cost of the day when ``day`` MW, and ``night`` MW at night, come from a and the rest from b."""
    return COST * 12 * (night + day) + DEAR * 12 * (NIGHT - night + DAY - day)


def _costs(formula: Callable[[], float], rtol: float = 1e-6) -> Callable[[dict[str, Any]], None]:
    return lambda result: assert_allclose(cost(result), formula(), rtol=rtol)


def _loading(result: dict[str, Any]) -> dict[str, float]:
    return {row["label"]: row["value"] for row in result["lineLoading"]}


def _linear(result: dict[str, Any]) -> None:
    """Equal lines: two thirds of the load take the direct way and one third the other, which is twice as long."""
    assert_allclose(series(result, "lines-p0", "ab"), [2 / 3 * mw for mw in (NIGHT,) * 12 + (DAY,) * 12], rtol=1e-4)
    assert_allclose(series(result, "lines-p0", "am"), [1 / 3 * mw for mw in (NIGHT,) * 12 + (DAY,) * 12], rtol=1e-4)
    assert result["powerFlow"]["lossesMwh"] == 0


def _loss() -> float:
    """r * P^2 / V^2 of every hour, MWh, with the voltage at its nominal value."""
    return 12 * (NIGHT**2 + DAY**2) / VOLTS**2


def _alternating(result: dict[str, Any]) -> None:
    assert result["powerFlow"]["converged"] and result["powerFlow"]["error"] is None
    assert_allclose(result["powerFlow"]["lossesMwh"], _loss(), rtol=0.03)


def _one_out(result: dict[str, Any]) -> None:
    """Without the direct line, or without one of the other two, the whole load is on the way that is left: L / S."""
    found = result["contingency"]
    assert found["error"] is None and found["outagesTested"] == 3
    assert_allclose(found["baseMaxLoadingPct"], 2 / 3 * DAY / 100 * 100, atol=0.1)
    assert_allclose([c["worstLoadingPct"] for c in found["contingencies"]], DAY / 100 * 100, atol=0.1)
    assert not found["secure"]  # 80 % is above the factor of 0.7


def _with_losses(result: dict[str, Any]) -> None:
    """What is generated above the load is the loss. Its curve is cut into straight pieces that lie above it, by a tenth at most (``rtol`` of PyPSA)."""
    assert _loss() <= cost(result) / COST - ENERGY <= 1.1 * _loss()


def _whole_line(result: dict[str, Any]) -> None:
    """The loss at 50 MW is r * p^2 = 0.25 MW, below the 1 MW that PyPSA lets its secants err by, so one secant from 0 to p1 = 2 * sqrt(1 / r) = 200 MW stands for it:
    loss = m * p with m = r * p1 = 0.02, half of it at each end, and p + loss <= 50. At night a gives (1 + m / 2) / (1 - m / 2) MW for each at b."""
    slope = 1 / VOLTS**2 * 200
    flow = 50 / (1 + slope)
    night = COST * NIGHT * (1 + slope / 2) / (1 - slope / 2)
    day = COST * flow * (1 + slope / 2) + DEAR * (DAY - flow * (1 - slope / 2))
    assert_allclose(cost(result), 12 * (night + day), rtol=1e-6)


def _checked(result: dict[str, Any]) -> None:
    """The dispatch of the optimum is that of lines without loss; the alternating current flow of it has the loss."""
    assert_allclose(cost(result), COST * ENERGY, rtol=1e-6)
    assert result["acFeasibility"]["converged"]
    assert_allclose(result["acFeasibility"]["lossesMwh"], _loss(), rtol=0.03)


def _grown(step: float) -> Callable[[dict[str, Any]], None]:
    """cost = c * E + K * a(r, n) * 24 / 8760 * S, with S the peak, in whole units of ``step``."""
    size = -(-DAY // step) * step
    return _costs(lambda: COST * ENERGY + 1e5 * annuity(0.08, 40) * YEARS * size)


def _turned(result: dict[str, Any]) -> None:
    """A transformer beside the line turns its phase so that each takes its 50 MW: nothing is bought at b, which without it takes 20 MW of the day."""
    assert_allclose(cost(result), through(DAY), rtol=1e-6)


def _phase_shifter(**free: Any) -> Rows:
    """A line of 60 MVA beside a transformer with a third of its reactance and 50 MVA: without a phase shift the load splits 1 : 3."""
    return {**two_buses(60), "transformers": [{"name": "t", "bus0": "a", "bus1": "b", "x": 0.01 / 3 * 50 / 100, "r": 0, "s_nom": 50, "model": "pi", "tap_ratio": 1, "phase_shift": 0, **free}]}


GROWING = {"s_nom_extendable": True, "overnight_cost": 1e5, "discount_rate": 0.08, "lifetime": 40}

FUNCTIONS: dict[str, Function] = {
    # the line takes what it can, the rest comes from b
    "line": Function(two_buses, {}, {}, _costs(lambda: through(50))),
    "line limit": Function(lambda: two_buses(s_max_pu=0.6), {}, {}, _costs(lambda: through(30))),
    # a dc link of 40 MW with a loss of a tenth: what arrives is 36
    "link": Function(lambda: {**two_buses(), "lines": [], "links": [{"name": "dc", "bus0": "a", "bus1": "b", "p_nom": 40, "efficiency": 0.9}]}, {}, {},
                     _costs(lambda: COST * 12 * (NIGHT / 0.9 + 40) + DEAR * 12 * (DAY - 36))),
    "linear power flow": Function(lambda: ring(100, alone=True), {"powerFlowConfig": {"enabled": True, "linear": True}}, {}, _linear),
    "alternating current power flow": Function(lambda: two_buses(100, alone=True), {"powerFlowConfig": {"enabled": True}}, {}, _alternating),
    "one line out": Function(lambda: ring(100, alone=True), {"contingencyConfig": {"enabled": True}}, {}, _one_out, {"contingencyConfig": {"ratingFactor": 0.7}}),
    # with one line out the rest has to carry the import: 50 MW and not 75
    "secure dispatch": Function(ring, {"securityConstrainedConfig": {"enabled": True}}, {}, _costs(lambda: through(50))),
    "secure against one branch": Function(ring, {"securityConstrainedConfig": {"enabled": True, "branchOutages": ["ab"]}}, {}, _costs(lambda: through(50))),
    "ring without security": Function(ring, {}, {}, _costs(lambda: through(75))),
    "losses": Function(lambda: two_buses(100), {"transmissionLosses": True}, {}, _with_losses, {"transmissionLosses": {"mode": "secants", "atol": 0.01}}),
    "losses on a line that loses little": Function(two_buses, {"transmissionLosses": True}, {}, _whole_line),
    "check of the dispatch": Function(lambda: two_buses(100, alone=True), {"nonLinearPowerFlowAfterOptimise": {"enabled": True}}, {}, _checked),
    "expansion in rounds": Function(lambda: two_buses(10, alone=True, **GROWING), {"iterativeExpansion": {"enabled": True}}, {}, _grown(80)),
    "expansion in whole lines": Function(lambda: two_buses(10, alone=True, **GROWING), {"iterativeExpansion": {"enabled": True, "lineUnitSize": 30}}, {}, _grown(30)),
    "phase shifter": Function(lambda: _phase_shifter(phase_shift_min=-30, phase_shift_max=30), {}, {}, _turned),
}

RATING: dict[str, Any] = {"ratings": {"ab": {"summer": 25, "winter": 50}}, "summerMonths": [5, 6, 7, 8, 9], "compose": False}


def _rated(day: float) -> Callable[[Desk, dict[str, Any]], None]:
    def check(desk: Desk, _said: dict[str, Any]) -> None:
        assert_allclose(cost(desk.solve()), through(day), rtol=1e-6)

    return check


STEPS: dict[str, Step] = {
    # the day is in June: s_max_pu = rating / s_nom
    "rating of the season": Step("/api/transform/seasonal-rating", RATING, {"summerMonths": ("summerMonths", "Line rating"), "ratings.ab.summer": ("summer", "'ab'", "Network > Line rating")}, _rated(25), {},
                                 two_buses, previews=False),
    # s_max_pu' = s_max_pu * rating / s_nom
    "rating on top of the limit": Step("/api/transform/seasonal-rating", {**RATING, "compose": True}, {}, _rated(0.9 * 25), {}, lambda: two_buses(s_max_pu=0.9), previews=False),
    "rating of the month": Step("/api/transform/seasonal-rating", {"ratings": {"ab": {str(m): 40 if m == 6 else 10 for m in range(1, 13)}}, "compose": False}, {
        "ratings.ab.6": ("ratings", "'ab'", " 6 ", "Network > Line rating")}, _rated(40), {}, two_buses, previews=False),
}


def test_1_the_smallest_model_runs_without_any_module() -> None:
    with mh.isolated(empty=True):
        assert_allclose(cost(run_pypsa(one_day(), {}, {})), COST * ENERGY, rtol=1e-9)


@pytest.mark.parametrize(("name", "field_name"), [pytest.param(n, k, id=f"{n}-{k}") for n, s in STEPS.items() for k in s.required])
def test_2_a_missing_value_stops_the_write(desk: Desk, name: str, field_name: str) -> None:
    check_step_missing(desk, STEPS[name], field_name)


def test_2_a_study_of_outages_without_any_rating_stops(desk: Desk) -> None:
    """One line without a rating is left out of the loading; without any there is nothing to judge."""
    desk.store(ring(None, alone=True))
    options = {"contingencyConfig": {"enabled": True}}
    submitted, dry = desk.submit(options), desk.dry_run(options)
    assert (submitted.status_code, dry.status_code) == (400, 400), submitted.text
    assert reason(submitted) == reason(dry) and "s_nom" in reason(dry) and "lines" in reason(dry)


@pytest.mark.parametrize("name", STEPS)
def test_3_the_required_values_are_enough(desk: Desk, name: str) -> None:
    check_step_required_only(desk, STEPS[name])


@pytest.mark.parametrize("name", FUNCTIONS)
def test_3_a_run_with_the_required_values(desk: Desk, name: str) -> None:
    check_required_only(desk, FUNCTIONS[name])


@pytest.mark.parametrize("name", STEPS)
def test_4_what_is_written_has_the_numbers_of_the_formula(desk: Desk, name: str) -> None:
    check_step_formula(desk, STEPS[name])


@pytest.mark.parametrize("name", FUNCTIONS)
def test_4_a_run_has_the_numbers_of_the_formula(desk: Desk, name: str) -> None:
    check_formula(desk, FUNCTIONS[name])


def test_4_the_phase_shifter_does_something(desk: Desk) -> None:
    """At a phase shift of 0 the transformer is full at 50 MW and the line has a third of that."""
    desk.store(_phase_shifter())
    assert_allclose(cost(desk.solve()), through(50 + 50 / 3), rtol=1e-4)


# ── a smaller network ────────────────────────────────────────────────────────


def _reduced(desk: Desk, path: str, **body: Any) -> dict[str, Any]:
    said = desk.post(path, **body)
    assert said.status_code == 200, said.text
    return said.json()["model"]


@pytest.mark.parametrize("body", [{"nClusters": 1, "method": "kmeans"}, {"nClusters": 1, "method": "hac"}, {"nClusters": 1, "groupByColumn": "region"}])
def test_4_buses_in_one_cluster_have_no_line_between_them(desk: Desk, body: dict[str, Any]) -> None:
    """a and b become one bus: every MWh comes from the plant at 10."""
    day = two_buses()
    desk.store({**day, "buses": [{**b, "region": "north"} for b in day["buses"]]})
    small = _reduced(desk, "/api/transform/cluster", **body)
    assert len(small["buses"]) == 1 and not small.get("lines")
    desk.store(small)
    assert_allclose(cost(desk.solve()), COST * ENERGY, rtol=1e-6)


@pytest.mark.parametrize(("body", "expected"), [({"start": 12, "end": 24}, COST * 12 * 50 + DEAR * 12 * 30), ({"buses": ["b"]}, DEAR * ENERGY)])
def test_4_a_part_of_the_model_has_the_cost_of_the_part(desk: Desk, body: dict[str, Any], expected: float) -> None:
    desk.store(two_buses())
    desk.store(_reduced(desk, "/api/transform/slice", **body))
    assert_allclose(cost(desk.solve()), expected, rtol=1e-6)


def test_2_a_cluster_needs_its_number(desk: Desk) -> None:
    desk.store(two_buses())
    said = desk.post("/api/transform/cluster")
    assert said.status_code == 400 and all(w in said.json()["detail"] for w in ("nClusters", "Network > Reduction")), said.text
    assert desk.post("/api/transform/cluster", method="single").status_code == 200  # one bus: there is no number to give


# ── 5: links ─────────────────────────────────────────────────────────────────


def test_5_the_rating_reaches_the_flow_and_the_price(desk: Desk) -> None:
    """A new rating takes the place of the one before; the price at b is that of its own plant while the line is full."""
    desk.store(two_buses())
    for rating in (25, 40):
        assert desk.post("/api/transform/seasonal-rating", **{**RATING, "ratings": {"ab": {"summer": rating, "winter": 50}}}).status_code == 200
        found = desk.solve()
        assert_allclose(series(found, "lines-p0", "ab"), [NIGHT] * 12 + [rating] * 12, rtol=1e-6)
        assert_allclose(series(found, "buses-marginal_price", "b"), [COST] * 12 + [DEAR] * 12, rtol=1e-6)


def test_5_the_carbon_price_reaches_the_flow(desk: Desk) -> None:
    """At 10 + 0.5 * 200 = 110 the plant at a is dearer than the one at b, so the line stands still."""
    day = two_buses()
    day["carriers"].append({"name": "coal", "co2_emissions": 0.5})
    day["generators"][0]["carrier"] = "coal"
    desk.store(day, {"carbonPrice": 200})
    found = desk.solve()
    assert_allclose(cost(found), DEAR * ENERGY, rtol=1e-6)
    assert not any(series(found, "lines-p0", "ab"))


def test_5_the_slack_of_settings_reaches_the_power_flow(desk: Desk) -> None:
    """The loss of the line falls on both plants by their capacity, 200 and 200 MW: half of it at b."""
    day = two_buses(100)
    day["generators"] = [{**g, "p_set": mw} for g, mw in zip(day["generators"], (30, 0))]
    day["loads-p_set"] = [{**row, "l": 30} for row in day["loads-p_set"]]
    desk.store(day, {"networkConfig": {"slackWeights": "p_nom"}})
    found = desk.solve({"powerFlowConfig": {"enabled": True, "distributeSlack": True}})
    assert desk.sent[-1].options["networkConfig"]["slackWeights"] == "p_nom"
    assert_allclose(series(found, "generators-p", "at_b"), found["powerFlow"]["lossesMwh"] / 24 / 2, rtol=0.02)


def test_5_a_dispatch_is_read_from_the_project_and_not_from_the_run_before(desk: Desk) -> None:
    desk.store(two_buses())
    assert_allclose(cost(desk.solve()), through(50), rtol=1e-6)
    day = desk.model()
    day["lines"][0]["s_nom"] = 60
    desk.store(day)
    assert_allclose(cost(desk.solve()), through(60), rtol=1e-6)
    assert desk.sent[-1].sessionId == SID


def _refused(desk: Desk, options: dict[str, Any], *words: str) -> None:
    dry, run = desk.dry_run(options), desk.submit(options)
    assert dry.status_code == run.status_code == 400 and not desk.sent, (dry.text[:300], run.text[:300])
    assert all(w in str(said.json()["detail"]) for w in words for said in (dry, run)), dry.text


def test_2_a_contingency_study_names_the_branch_it_does_not_have(desk: Desk) -> None:
    desk.store(two_buses())
    _refused(desk, {"contingencyConfig": {"enabled": True, "branchOutages": ["nope"]}}, "nope")


def test_2_a_secure_dispatch_without_a_branch_is_refused(desk: Desk) -> None:
    """PyPSA fails there with an error of its own about an argument given twice."""
    desk.store(one_day())
    _refused(desk, {"securityConstrainedConfig": {"enabled": True}}, "securityConstrainedConfig", "no line or transformer")


def test_2_a_unit_size_of_a_link_that_does_not_exist_is_refused(desk: Desk) -> None:
    desk.store(two_buses())
    _refused(desk, {"iterativeExpansion": {"enabled": True, "linkUnitSize": {"nope": 30}}}, "linkUnitSize", "'nope'")


def test_4_the_unit_size_rounds_the_named_link_and_leaves_a_fixed_line_alone(desk: Desk) -> None:
    """80 MW: 55 on the fixed line, 25 on the link in one unit of 30. Unrounded the line would become 40 or 80."""
    day = two_buses(55)
    day["lines"] = [{**day["lines"][0], "x": 1e-4}]
    day["links"] = [{"name": "dc", "bus0": "a", "bus1": "b", "carrier": "hv", "p_nom_extendable": True, "p_nom_max": 300, "capital_cost": 1}]
    day["carriers"].append({"name": "hv"})
    desk.store(day)
    found = desk.solve({"iterativeExpansion": {"enabled": True, "lineUnitSize": 40, "linkUnitSize": {"dc": 30}}})
    assert {r["name"]: r["p_nom_opt_mw"] for r in found["expansionResults"]} == {"dc": 30}
    assert 50 - 1e-6 <= max(series(found, "lines-p0", "ab")) <= 55 + 1e-6
    assert_allclose(cost(found), COST * ENERGY + 30, rtol=1e-6)  # the 30 MW of the link at 1; a line cut to 40 would need the dear plant at b


def test_2_the_model_tools_name_what_the_model_does_not_have(desk: Desk) -> None:
    """An unknown bus gave pandas' text, a position outside the model was cut, and an unknown part or component class was passed over."""
    desk.store(one_day())
    for path, body, name in (
        ("/api/transform/slice", {"buses": ["nowhere"]}, "no bus 'nowhere'"),
        ("/api/transform/slice", {"start": "soon"}, "start 'soon'"),
        ("/api/transform/slice", {"start": 0, "end": 99}, "end 99"),
        ("/api/transform/merge", {"otherSessionId": "checks", "componentsToSkip": ["Foo"]}, "'Foo'"),
        ("/api/transform/merge", {"otherSessionId": "checks"}, "Both models have: Bus "),
        ("/api/analysis/network", {"include": ["foo"]}, "'foo'"),
    ):
        said = desk.post(path, **body)
        assert said.status_code == 400 and name in said.json()["detail"], said.text
