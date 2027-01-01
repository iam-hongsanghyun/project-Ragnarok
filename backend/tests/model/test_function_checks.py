"""The functions that build and change a model, each on one bus, one generator and one load for 24 hours (20 MW for twelve hours, then 80 MW).

One row of :data:`STEPS` is one function; a new one is one more row. The checks: 1 a run without it, 2 a required value that is missing stops the preview and
the write with the same error, 3 the required values are enough, 4 the numbers are those of the formula stated in the row, 5 a value of Settings or of
another sheet reaches the function that reads it.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.app.session import model_store
from backend.run.engine.results import run_pypsa
from backend.tests._component_checks import (
    COST,
    DAY,
    ENERGY,
    LOAD,
    NIGHT,
    SIZE,
    STAMPS,
    YEARS,
    Desk,
    Rows,
    Step,
    annuity,
    check_step_formula,
    check_step_missing,
    check_step_required_only,
    cost,
    one_day,
    open_desk,
)

RATE = 0.08
DEAR = 100.0  # currency per MWh of the generator that a conversion takes the place of


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return open_desk(tmp_path, monkeypatch)


# ── the models ───────────────────────────────────────────────────────────────


def _dear() -> Rows:
    return one_day(generator={"marginal_cost": DEAR})


def _heat(load: float = 10, **generator: Any) -> Rows:
    """A second bus with a load of heat all day."""
    day = one_day(generator=generator)
    return {**day, "buses": [*day["buses"], {"name": "h", "carrier": "heat"}], "carriers": [*day["carriers"], {"name": "heat"}],
            "loads": [*day["loads"], {"name": "warm", "bus": "h", "p_set": load}]}


def _overnight() -> Rows:
    return one_day(generator={"p_nom": None, "p_nom_extendable": True, "overnight_cost": 5000, "lifetime": 20})


def _every_two_hours() -> Rows:
    day = one_day()
    return {**day, "snapshots": day["snapshots"][::2], "loads-p_set": day["loads-p_set"][::2]}


def _unplaced() -> Rows:
    day = one_day(generator={"bus": None, "x": 127.0, "y": 37.05})
    return {**day, "buses": [{**day["buses"][0], "x": 127.0, "y": 37.0}]}


def _battery() -> Rows:
    return one_day(storage_units=[{"name": "s", "bus": "b", "carrier": "AC", "p_nom": 10, "max_hours": 2, "cyclic_state_of_charge": True}])


# ── the formulas ─────────────────────────────────────────────────────────────


def _row(desk: Desk, sheet: str, name: str) -> dict[str, Any]:
    return next(r for r in desk.model()[sheet] if r["name"] == name)


def _turbine(desk: Desk, _said: dict[str, Any]) -> None:
    """p_nom = P / eta = 100 / 0.5 and cost = (fuel / eta + vom) * E = (20 / 0.5 + 3) * E, with vom per MWh of electricity."""
    assert_allclose(_row(desk, "links", "ccgt")["p_nom"], 200, rtol=1e-9)
    assert_allclose(cost(desk.solve()), 43 * ENERGY, rtol=1e-6)


def _sized_turbine(years: float) -> Callable[[Desk, dict[str, Any]], None]:
    """cost = K * (a(r, n) + fom) * 80 MW * (24 / 8760) + fuel / eta * E, with K = 50 000 per MW of electricity, r = 8 %, fom = 2 % and eta = 0.5; a = r without an end."""

    def check(desk: Desk, _said: dict[str, Any]) -> None:
        assert_allclose(cost(desk.solve()), 50_000 * (annuity(RATE, years) + 0.02) * DAY * YEARS + 40 * ENERGY, rtol=1e-6)

    return check


def _chp(desk: Desk, _said: dict[str, Any]) -> None:
    """10 MW of heat need 10 / eta2 of gas, which gives 10 * eta / eta2 of electricity: with 0.4, 0.5 and gas at 20,
    cost = 24 * 20 * 20 + 100 * (E - 24 * 8)."""
    assert_allclose(cost(desk.solve()), 24 * 20 * 20 + DEAR * (ENERGY - 24 * 8), rtol=1e-6)


def _heat_pump(desk: Desk, _said: dict[str, Any]) -> None:
    """10 MW of heat take 10 / COP of electricity: cost = c * (E + 24 * 10 / 4) + vom * 24 * 10 / 4, with vom = 2 per MWh that goes in."""
    assert_allclose(cost(desk.solve()), COST * (ENERGY + 60) + 2 * 60, rtol=1e-6)


def _boiler(desk: Desk, _said: dict[str, Any]) -> None:
    """cost = c * E + fuel / eta * heat = 10 * E + 30 / 0.8 * 240."""
    assert_allclose(cost(desk.solve()), COST * ENERGY + 30 / 0.8 * 240, rtol=1e-6)


def _rate(desk: Desk, _said: dict[str, Any]) -> None:
    """cost = K * a(r, n) * (24 / 8760) * P + c * E, with the rate written into the row."""
    assert _row(desk, "generators", "g")["discount_rate"] == RATE
    assert_allclose(cost(desk.solve()), 5000 * annuity(RATE, 20) * YEARS * DAY + COST * ENERGY, rtol=1e-6)


def _bounds(desk: Desk, _said: dict[str, Any]) -> None:
    """A bound of 1e12 that stands for no limit is blank, a real one stays."""
    row = _row(desk, "generators", "g")
    assert row.get("p_nom_max") in (None, "") and row["p_nom"] == SIZE


def _snapped(desk: Desk, said: dict[str, Any]) -> None:
    """The bus is 0.05 degrees of latitude away, 6371 km * pi / 180 * 0.05 = 5.56 km: inside 6 km and outside 5 km."""
    assert _row(desk, "generators", "g")["bus"] == "b" and said["applied"]
    desk.store(_unplaced())
    assert desk.post("/api/forge/snap", sheet="generators", bufferKm=5, apply=True).status_code == 200
    assert not _row(desk, "generators", "g").get("bus")


def _spacing(desk: Desk, _said: dict[str, Any]) -> None:
    """Twelve snapshots two hours apart weigh 2 h each: cost = c * sum(2 h * L), that of the whole day."""
    assert_allclose(cost(desk.solve()), COST * ENERGY, rtol=1e-9)


def _noncyclic(desk: Desk, _said: dict[str, Any]) -> None:
    assert not _row(desk, "storage_units", "s").get("cyclic_state_of_charge")


def _retargeted(desk: Desk, _said: dict[str, Any]) -> None:
    """A window of two days filled with the day again would be 48 h; of its first half only the night is left: cost = c * 12 * 20."""
    assert [str(r["snapshot"])[:10] for r in desk.model()["snapshots"]] == ["2031-01-01"] * 12
    assert_allclose(cost(desk.solve()), COST * 12 * NIGHT, rtol=1e-9)


def _written_units(desk: Desk, said: dict[str, Any]) -> None:
    """A share of 0.005 of p_nom in a minute is 60 * 0.005 = 0.3 of it in a step of one hour."""
    assert said["rows"] == desk.model()["RAGNAROK_TimeUnits"]
    shown = desk.post("/api/time-units/preview").json()
    assert shown["stepHours"] == 1
    assert_allclose(shown["table"][0]["pypsaValue"], 0.3, rtol=1e-9)


STEPS: dict[str, Step] = {
    "gas turbine": Step("/api/build/conversion", {"templateId": "ccgt", "anchorBus": "b", "pNom": 100, "values": {"capitalCost": 50_000, "fuelCost": 20}}, {
        "pNom": ("capacity", "Add conversion technology"), "values.fuelCost": ("fuel price", "Add conversion technology"),
        "values.capitalCost": ("capital cost", "Add conversion technology")},
        _turbine, {"values": {"efficiency": 0.5, "marginalCost": 3}}, _dear),
    "gas turbine, sized": Step("/api/build/conversion", {
        "templateId": "ccgt", "anchorBus": "b", "extendable": True, "values": {"capitalCost": 50_000, "fuelCost": 20}}, {
        "values.capitalCost": ("capital cost", "Add conversion technology")}, _sized_turbine(25), {"discountRate": RATE, "values": {"efficiency": 0.5, "fomPct": 2, "lifetime": 25}}, _dear),
    "gas turbine, sized, without an end": Step("/api/build/conversion", {"templateId": "ocgt", "anchorBus": "b", "extendable": True, "values": {"capitalCost": 50_000, "fuelCost": 20}}, {},
        _sized_turbine(math.inf), {"discountRate": RATE, "values": {"efficiency": 0.5, "fomPct": 2}}, _dear),
    "heat and power": Step("/api/build/conversion", {"templateId": "chp", "anchorBus": "b", "pNom": 50, "values": {"efficiency2": 0.5, "fuelCost": 20}}, {
        "values.efficiency2": ("second output", "Add conversion technology"), "values.fuelCost": ("price of the gas", "Add conversion technology")},
        _chp, {"values": {"efficiency": 0.4}}, lambda: _heat(marginal_cost=DEAR)),
    "heat pump": Step("/api/build/conversion", {"templateId": "heat_pump", "anchorBus": "b", "pNom": 20}, {"pNom": ("capacity", "Add conversion technology")},
                      _heat_pump, {"values": {"efficiency": 4, "marginalCost": 2}}, _heat),
    "gas boiler": Step("/api/build/conversion", {"templateId": "gas_boiler", "anchorBus": "b", "pNom": 20, "values": {"fuelCost": 30}}, {
        "values.fuelCost": ("price of the gas", "Add conversion technology")}, _boiler, {"values": {"efficiency": 0.8}}, _heat),
    "fill discount rate": Step("/api/forge/fill-discount-rate", {"discountRate": RATE}, {"discountRate": ("discountRate", "Settings > Discount rate")}, _rate, model=_overnight),
    "clean bounds": Step("/api/forge/clean-placeholder-bounds", formula=_bounds, model=lambda: one_day(generator={"p_nom_max": 1e12})),
    "snap to bus": Step("/api/forge/snap", {"sheet": "generators", "bufferKm": 6}, {"bufferKm": ("bufferKm", "Model > Build")}, _snapped, model=_unplaced),
    "weightings from spacing": Step("/api/model/set-weightings-from-spacing", formula=_spacing, model=_every_two_hours, previews=False),
    "storage not cyclic": Step("/api/model/make-noncyclic", formula=_noncyclic, model=_battery, previews=False),
    "new window": Step("/api/session/snapshots/retarget", {"start": "2031-01-01", "end": "2031-01-01 11:00", "stepHours": 1}, {
        "start": ("start", "Model > Time"), "end": ("end", "Model > Time"), "stepHours": ("stepHours", "Model > Time")}, _retargeted, previews=False),
    "time units": Step("/api/time-units/set", {"rows": [{"component": "generators", "name": "g", "attribute": "ramp_limit_up", "value": 0.005, "unit": "per_minute"}]}, {
        "rows.0.value": ("value",)}, _written_units, previews=False),
}


def _with_field() -> list[Any]:
    return [pytest.param(name, key, id=f"{name}-{key}") for name, step in STEPS.items() for key in step.required]


# ── 1: without the function ──────────────────────────────────────────────────


def test_1_the_smallest_model_runs_without_any_module() -> None:
    with mh.isolated(empty=True):
        assert_allclose(cost(run_pypsa(one_day(), {}, {})), COST * ENERGY, rtol=1e-9)


# ── 2 to 4: the functions that write into the project ────────────────────────


@pytest.mark.parametrize(("name", "field_name"), _with_field())
def test_2_a_missing_value_stops_the_preview_and_the_write(desk: Desk, name: str, field_name: str) -> None:
    check_step_missing(desk, STEPS[name], field_name)


@pytest.mark.parametrize("name", STEPS)
def test_3_the_required_values_are_enough(desk: Desk, name: str) -> None:
    check_step_required_only(desk, STEPS[name])


@pytest.mark.parametrize("name", STEPS)
def test_4_the_numbers_are_those_of_the_formula(desk: Desk, name: str) -> None:
    check_step_formula(desk, STEPS[name])


# ── the functions that answer with a new model ───────────────────────────────

#: function -> (route, body, required field -> words, cost of a day at 10 per MWh with it)
REDUCTIONS: dict[str, tuple[str, dict[str, Any], dict[str, tuple[str, ...]], float]] = {
    "resample": ("/api/transform/temporal", {"method": "resample", "offset": "2h"}, {"offset": ("offset", "Temporal clustering")}, COST * ENERGY),
    "downsample": ("/api/transform/temporal", {"method": "downsample", "stride": 3}, {"stride": ("stride", "Temporal clustering")}, COST * ENERGY),
    "segment": ("/api/transform/temporal", {"method": "segment", "numSegments": 2}, {"numSegments": ("numSegments", "Temporal clustering")}, COST * ENERGY),
    "sample": ("/api/transform/sample", {"options": {"samplingConfig": {"enabled": True, "mode": "count", "blockSize": 6, "blockCount": 2}}}, {}, COST * ENERGY),
}


@pytest.mark.parametrize("name", REDUCTIONS)
def test_4_a_shorter_day_costs_as_much(desk: Desk, name: str) -> None:
    """The snapshots that are kept stand for the hours of those that are not: sum(w * L) = E, as each step has one load, and cost = c * E."""
    path, body, _, expected = REDUCTIONS[name]
    if name == "segment":
        pytest.importorskip("tsam", reason="an optional package of the app")
    desk.store(one_day())
    said = desk.post(path, **body)
    assert said.status_code == 200, said.text
    reduced = said.json()["model"]
    assert len(reduced["snapshots"]) < 24
    desk.store(reduced)
    assert_allclose(cost(desk.solve()), expected, rtol=1e-6)


@pytest.mark.parametrize(("name", "field_name"), [(n, f) for n, r in REDUCTIONS.items() for f in r[2]])
def test_2_a_reduction_asks_for_its_step(desk: Desk, name: str, field_name: str) -> None:
    path, body, required, _ = REDUCTIONS[name]
    desk.store(one_day())
    said = desk.post(path, **{k: v for k, v in body.items() if k != field_name})
    assert said.status_code == 400 and all(w in said.json()["detail"] for w in required[field_name]), said.text


def test_2_a_longer_window_asks_how_it_is_filled(desk: Desk) -> None:
    desk.store(one_day(load=LOAD[:12]))
    said = desk.post("/api/session/snapshots/retarget", start="2030-06-03", end="2030-06-03 23:00", stepHours=1)
    assert said.status_code == 400 and "state fill" in said.json()["detail"], said.text
    assert desk.post("/api/session/snapshots/retarget", start="2030-06-03", end="2030-06-03 23:00", stepHours=1, fill="pad").status_code == 200
    assert_allclose(cost(desk.solve()), COST * 24 * NIGHT, rtol=1e-9)


def test_4_a_merged_model_costs_the_sum_of_both(desk: Desk) -> None:
    """Two systems without a line between them: cost = 10 * E + 30 * E / 2."""
    other = {"buses": [{"name": "b2", "carrier": "AC", "v_nom": 100}], "generators": [{"name": "g2", "bus": "b2", "carrier": "gas", "p_nom": 50, "marginal_cost": 30}],
             "carriers": [{"name": "AC"}, {"name": "gas", "color": "red"}, {"name": "wind"}],
             "loads": [{"name": "l2", "bus": "b2"}], "loads-p_set": [{"snapshot": t, "l2": mw / 2} for t, mw in zip(STAMPS, LOAD)]}
    model_store.save_model("other", {**one_day(), **other}, filename="other")
    desk.store(one_day())
    nothing = desk.post("/api/transform/merge")
    assert nothing.status_code == 400 and "otherRun or otherSessionId" in nothing.json()["detail"]
    said = desk.post("/api/transform/merge", otherSessionId="other")  # both have the carriers AC and gas
    assert said.status_code == 200, said.text
    desk.store(said.json()["model"])
    assert sorted(c["name"] for c in desk.model()["carriers"]) == ["AC", "gas", "wind"]
    assert_allclose(cost(desk.solve()), COST * ENERGY + 30 * ENERGY / 2, rtol=1e-9)


def test_4_a_carrier_with_two_values_is_named_and_never_chosen_silently(desk: Desk) -> None:
    other = {**one_day(), "buses": [{"name": "b2", "carrier": "AC"}], "generators": [], "loads": [], "loads-p_set": [], "carriers": [{"name": "AC"}, {"name": "gas", "co2_emissions": 0.2}]}
    model_store.save_model("other", other, filename="other")
    desk.store(one_day())
    said = desk.post("/api/transform/merge", otherSessionId="other")
    assert said.status_code == 400 and all(w in said.json()["detail"] for w in ("gas", "co2_emissions", "0.2", "carriers sheet", "componentsToSkip")), said.text
    kept = desk.post("/api/transform/merge", otherSessionId="other", componentsToSkip=["Carrier"])
    assert kept.status_code == 200 and not [c for c in kept.json()["model"]["carriers"] if c.get("co2_emissions")]


# ── the changes of a series ──────────────────────────────────────────────────

#: operation -> (its values, the load of an hour after it, from the load and the place in the day)
CHANGES: dict[str, tuple[dict[str, Any], Callable[[float, int], float]]] = {
    "set": ({"value": 30}, lambda _mw, _t: 30),
    "scale": ({"factor": 1.1}, lambda mw, _t: 1.1 * mw),
    "offset": ({"delta": 5}, lambda mw, _t: mw + 5),
    "shift": ({"shift": 1}, lambda _mw, t: LOAD[t - 1]),
    "clip": ({"minValue": 25, "maxValue": 60}, lambda mw, _t: min(max(mw, 25), 60)),
    "grow": ({"growthPct": 10}, lambda mw, t: mw * (1 + 0.1 * t / 23)),
}


@pytest.mark.parametrize("op", CHANGES)
def test_4_a_change_of_a_series_gives_the_load_of_the_formula(desk: Desk, op: str) -> None:
    values, formula = CHANGES[op]
    desk.store(one_day())
    said = desk.post("/api/session/series/loads-p_set/transform", op=op, **values)
    assert said.status_code == 200, said.text
    expected = [formula(mw, t) for t, mw in enumerate(LOAD)]
    assert_allclose([r["l"] for r in desk.model()["loads-p_set"]], expected, rtol=1e-9)
    assert_allclose(cost(desk.solve()), COST * sum(expected), rtol=1e-9)


@pytest.mark.parametrize("op", sorted(set(CHANGES) - {"set"}))
def test_2_a_change_without_its_value_is_refused_and_the_series_stays(desk: Desk, op: str) -> None:
    desk.store(one_day())
    said = desk.post("/api/session/series/loads-p_set/transform", op=op)
    assert said.status_code == 400 and "needs" in said.json()["detail"], said.text
    assert_allclose([r["l"] for r in desk.model()["loads-p_set"]], LOAD, rtol=1e-12)


def test_4_interpolation_fills_a_gap_on_a_straight_line(desk: Desk) -> None:
    day = one_day()
    day["loads-p_set"][12]["l"] = None
    desk.store(day)
    assert desk.post("/api/session/series/loads-p_set/transform", op="interpolate").status_code == 200
    assert_allclose(desk.model()["loads-p_set"][12]["l"], (NIGHT + DAY) / 2, rtol=1e-9)


# ── cost curves ──────────────────────────────────────────────────────────────

CURVE = [{"name": "g", "p_pu": 0, "marginal_cost": 0}, {"name": "g", "p_pu": 0.5, "marginal_cost": 10}, {"name": "g", "p_pu": 1, "marginal_cost": 40}]


def test_4_a_cost_curve_prices_each_segment(desk: Desk) -> None:
    """C(p) = 10 * min(p, 50) + 40 * max(p - 50, 0): cost = 12 * 200 + 12 * (500 + 1200)."""
    said = desk.post("/api/piecewise/check", listName="generators", attribute="marginal_cost", rows=CURVE).json()
    assert said["ok"] and said["curves"][0]["points"] == 3 and not said["curves"][0]["mip"]
    desk.store(one_day(generator={"marginal_cost": None}, **{"generators-marginal_cost-pw": CURVE}))
    assert_allclose(cost(desk.solve()), 12 * 200 + 12 * 1700, rtol=1e-6)


@pytest.mark.parametrize("column", ["p_pu", "marginal_cost"])
def test_2_a_cost_curve_asks_for_both_columns(desk: Desk, column: str) -> None:
    rows = [{**CURVE[0]}, {k: v for k, v in CURVE[1].items() if k != column}, {**CURVE[2]}]
    checked = desk.post("/api/piecewise/check", listName="generators", attribute="marginal_cost", rows=rows).json()
    desk.store(one_day(**{"generators-marginal_cost-pw": rows}))
    submitted, dry = desk.submit(), desk.dry_run()
    assert not checked["ok"] and column in checked["errors"][0], checked
    assert dry.status_code == 400 and column in dry.text, dry.text
    assert submitted.status_code == 400 and column in submitted.text, submitted.text


def test_4_a_quadratic_cost_is_the_line_through_its_points(desk: Desk) -> None:
    """MC = 10 + 0.2 p gives c1 = 10 and c2 = 0.1, and cost = sum(c1 * L + c2 * L^2)."""
    fit = desk.post("/api/piecewise/quadratic-fit", points=[[0, 10], [100, 30]]).json()
    assert_allclose((fit["marginal_cost"], fit["marginal_cost_quadratic"]), (10, 0.1), rtol=1e-9)
    nothing = desk.post("/api/piecewise/quadratic-fit", points=[])
    assert nothing.status_code == 400 and "point" in nothing.json()["detail"]
    desk.store(one_day(generator={"marginal_cost": fit["marginal_cost"], "marginal_cost_quadratic": fit["marginal_cost_quadratic"]}))
    assert_allclose(cost(desk.solve()), sum(10 * mw + 0.1 * mw**2 for mw in LOAD), rtol=1e-5)


# ── the checks of a model ────────────────────────────────────────────────────


def test_4_the_checks_find_nothing_in_a_sound_model_and_a_bus_that_is_not_there(desk: Desk) -> None:
    desk.store(one_day())
    assert desk.post("/api/validate").json()["valid"] and not desk.post("/api/analysis/consistency").json()["errors"]
    assert desk.post("/api/model-check").status_code == 200 and desk.post("/api/analysis/network").status_code == 200
    desk.store(one_day(generator={"bus": "nowhere"}))
    said = desk.post("/api/validate").json()
    assert not said["valid"] and any("nowhere" in e for e in said["errors"])


def test_2_the_check_of_a_model_says_what_a_submission_says(desk: Desk) -> None:
    desk.store(_overnight())
    assert any("discount_rate" in e for e in desk.post("/api/validate").json()["errors"])


# ── 5: links ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("template", ["ccgt", "heat_pump"])
def test_5_the_discount_rate_of_settings_reaches_a_conversion(desk: Desk, template: str) -> None:
    """The row takes the rate of Settings, and one that is stated goes before it."""
    body = {"templateId": template, "anchorBus": "b", "extendable": True, "values": {"capitalCost": 1000, "lifetime": 10, **({"fuelCost": 20} if template == "ccgt" else {})}}
    for rate in (0.03, 0.09):
        desk.store(_heat(), {"discountRate": rate})
        assert desk.post("/api/build/conversion", **body, apply=True).status_code == 200
        assert _row(desk, "links", template)["discount_rate"] == rate
    said = desk.post("/api/build/conversion", **body, discountRate=RATE)
    assert said.json()["fragment"]["sheets"]["links"][0]["discount_rate"] == RATE


def test_5_the_emission_factor_of_a_conversion_reaches_the_carbon_cost(desk: Desk) -> None:
    """cost = (fuel + factor * price) / eta * E = (20 + 0.2 * 50) / 0.5 * E."""
    desk.store(_dear(), {"carbonPrice": 50})
    model = desk.model()
    model["carriers"] = [c for c in model["carriers"] if c["name"] != "gas"]
    model["generators"][0]["carrier"] = "AC"
    model_store.save_model("checks", model, filename="checks")
    said = desk.post("/api/build/conversion", templateId="ccgt", anchorBus="b", pNom=100, apply=True,
                     values={"efficiency": 0.5, "fuelCost": 20, "co2": 0.2, "capitalCost": 0, "lifetime": 25})
    assert said.status_code == 200, said.text
    assert_allclose(cost(desk.solve()), 60 * ENERGY, rtol=1e-6)


def test_5_a_conversion_burns_the_gas_the_model_already_has(desk: Desk) -> None:
    """A supply of gas in the model gives the price, and no second one is made: cost = 15 / 0.5 * E."""
    day = _dear()
    desk.store({**day, "buses": [*day["buses"], {"name": "G", "carrier": "gas"}],
                "generators": [*day["generators"], {"name": "well", "bus": "G", "carrier": "gas", "p_nom": 1000, "marginal_cost": 15}]})
    said = desk.post("/api/build/conversion", templateId="chp", anchorBus="b", pNom=100, apply=True, values={"efficiency": 0.5, "efficiency2": 0})
    assert said.status_code == 200, said.text
    assert len(desk.model()["generators"]) == 2
    assert_allclose(cost(desk.solve()), 30 * ENERGY, rtol=1e-6)


def test_2_the_time_and_series_tools_name_what_they_cannot_use(desk: Desk) -> None:
    desk.store(one_day())
    series = "/api/session/series/loads-p_set/transform"
    for path, body, word in (
        ("/api/session/snapshots/retarget", {"start": "2030-06-03", "end": "2030-06-04", "stepHours": 0, "fill": "tile"}, "stepHours"),
        ("/api/transform/sample", {"options": {"samplingConfig": {"enabled": True, "mode": "foo", "blockSize": 1, "blockCount": 2}}}, "is 'foo', which is not one of count, gap, average"),
        (series, {"op": "scale", "factor": 2, "columns": ["zz"]}, "no column 'zz'"),
        (series, {"op": "clip", "minValue": 5, "maxValue": 1}, "above the upper bound"),
    ):
        said = desk.post(path, **body)
        assert said.status_code == 400 and word in said.json()["detail"], said.text


def test_2_maintenance_that_cannot_be_placed_is_refused_at_submission(desk: Desk) -> None:
    for need, options, word in (
        ({}, {}, "maintenance_duration"),
        ({"maintenance_duration": 2, "maintenance_events": 1, "maintenance_pu": -0.5}, {}, "maintenance_pu"),
        ({"maintenance_duration": 2, "maintenance_events": 1, "maintenance_pu": 1}, {"forceLp": True}, "Force-LP cannot relax"),
    ):
        model = one_day()
        model["generators"][0].update(maintainable=True, **need)
        desk.store(model)
        for said in (desk.submit(options), desk.dry_run(options)):
            assert said.status_code == 400 and word in said.json()["detail"], said.text


def test_2_a_conversion_refuses_a_size_below_zero_and_a_fuel_price_it_has_no_use_for(desk: Desk) -> None:
    desk.store(one_day())
    for body, word in (({"pNom": -1, "values": {"efficiency": 3}}, "pNom"), ({"pNom": 1, "values": {"efficiency": 3, "fuelCost": 2}}, "no fuelCost")):
        said = desk.post("/api/build/conversion", templateId="heat_pump", **body)
        assert said.status_code == 400 and word in said.json()["detail"], said.text


def test_2_an_adjustment_says_which_line_had_nothing_to_act_on(desk: Desk) -> None:
    desk.store(one_day())
    line = {"sheet": "generators", "attribute": "p_nom", "action": "multiply", "amount": 100, "filters": [{"column": "name", "value": "zz"}]}
    assert "no row of generators matches" in desk.post("/api/forge/adjust", adjustments=[line], apply=True).json()["notes"][0]
