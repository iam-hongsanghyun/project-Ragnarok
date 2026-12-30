"""The storage plants, each on one bus, one generator and one load for 24 hours (20 MW for twelve hours, then 80 MW).

One row of :data:`STEPS` is one plant; a new one is one more row. The generator has 60 MW, so 12 h * 20 MW of the day are not served without storage, at the value
of lost load; a storage fills up at night. The checks: 1 a run without it, 2 a required value that is missing stops the preview and the write with the same error,
3 the required values are enough, 4 the cost is that of the formula stated in the row, 5 a value of Settings reaches the plant.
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
    ENERGY,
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

VOLL = 1000.0  # currency per MWh not served
SHED = {"enableLoadShedding": True, "loadSheddingCost": VOLL}
SHORT = 240.0  # MWh of the day above 60 MW
RATE = 0.08


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return open_desk(tmp_path, monkeypatch)


def _short() -> Rows:
    return one_day(generator={"p_nom": 60})


def day_with(taken: float, given: float) -> float:
    """cost = c * (E - short + what the storage takes) + VOLL * (short - what it gives)."""
    return COST * (ENERGY - SHORT + taken) + VOLL * (SHORT - given)


def _costs(formula: Callable[[], float]) -> Callable[[Desk, dict[str, Any]], None]:
    def check(desk: Desk, _said: dict[str, Any]) -> None:
        assert_allclose(cost(desk.solve(SHED)), formula(), rtol=1e-6)

    return check


def _plant(kind: str, spec: dict[str, Any], required: dict[str, tuple[str, ...]], formula: Callable[..., None], **full: Any) -> Step:
    return Step("/api/build/plant", {"type": kind, "spec": {"plantId": "p", **spec}}, {f"spec.{k}": v for k, v in required.items()}, formula, {"spec": full}, _short)


BATTERY = {"pNom": 10, "maxHours": 4, "cyclicSoc": True}
PARTS = {"bess.inverter_capex": 100, "bess.storage_capex": 200}  # currency per kW and per kWh
PUMPED = {"pNom": 10, "pumpPower": 0.5, "maxHours": 4, "cyclicSoc": True}


def _two_lives() -> float:
    """10 MW of 4 h: K = K_i * a(r, 10) / a(r, 20) + K_s * h a MW, paid as K * a(r, 20) * 24 / 8760, which is the annuity of each part over its own life."""
    return day_with(40, 40) + 10 * (100_000 * annuity(RATE, 10) + 800_000 * annuity(RATE, 20)) * YEARS


STEPS: dict[str, Step] = {
    # full it holds 40 MWh: it gives 40 * eta and takes 40 / eta
    "battery": _plant("bess", BATTERY, {"pNom": ("pNom",), "maxHours": ("duration", "maxHours"), "cyclicSoc": ("cyclicSoc",)},
                      _costs(lambda: day_with(40 / 0.9, 40 * 0.9)), efficiency=0.9),
    # half full at the start and empty at the end: it gives 40 and takes 20
    "battery with a charge at the start": _plant("bess", {**BATTERY, "cyclicSoc": False}, {}, _costs(lambda: day_with(20, 40)), initialSoc=0.5),
    "battery sized by the solver": _plant("bess", {"extendable": True, "pNomMax": 10, "maxHours": 4, "cyclicSoc": True, "params": PARTS}, {
        "params.bess.inverter_capex": ("bess.inverter_capex",), "params.bess.storage_capex": ("bess.storage_capex",)}, _costs(_two_lives),
        discountRate=RATE, params={"bess.inverter_lifetime": 10, "bess.storage_lifetime": 20}),
    # 4 h at full output: it gives 40, holds 40 / 0.9 and takes 40 / 0.9 / 0.8, below the 5 MW * 12 h of its pump; 2 per MWh generated
    "pumped hydro": _plant("pumped_hydro", PUMPED, {
        "pNom": ("pNom",), "pumpPower": ("pump power", "pumpPower"), "maxHours": ("hours", "maxHours"), "cyclicSoc": ("cyclicSoc",)},
        _costs(lambda: day_with(40 / 0.9 / 0.8, 40) + 2 * 40), pumpEfficiency=0.8, turbineEfficiency=0.9, variableCost=2),
    # the overnight cost has the annuity, the fixed cost is per year
    "pumped hydro sized by the solver": _plant("pumped_hydro", {
        "extendable": True, "pNomMax": 10, "pumpPower": 1, "maxHours": 4, "cyclicSoc": True, "overnightCost": 500_000}, {"overnightCost": ("overnight cost", "overnightCost")},
        _costs(lambda: day_with(40, 40) + 10 * (500_000 * annuity(RATE, 40) + 3000) * YEARS), discountRate=RATE, lifetime=40, fixedCost=3000),
}


def test_1_the_smallest_model_runs_without_any_module() -> None:
    with mh.isolated(empty=True):
        assert_allclose(cost(run_pypsa(_short(), {}, SHED)), day_with(0, 0), rtol=1e-9)


@pytest.mark.parametrize(("name", "field_name"), [pytest.param(n, k, id=f"{n}-{k}") for n, s in STEPS.items() for k in s.required])
def test_2_a_missing_value_stops_the_preview_and_the_write(desk: Desk, name: str, field_name: str) -> None:
    check_step_missing(desk, STEPS[name], field_name)


@pytest.mark.parametrize("name", STEPS)
def test_3_the_required_values_are_enough(desk: Desk, name: str) -> None:
    check_step_required_only(desk, STEPS[name])


@pytest.mark.parametrize("name", STEPS)
def test_4_the_cost_is_that_of_the_formula(desk: Desk, name: str) -> None:
    check_step_formula(desk, STEPS[name])


@pytest.mark.parametrize("rate", [0.03, 0.09])
def test_5_the_discount_rate_of_settings_reaches_the_annuity(desk: Desk, rate: float) -> None:
    desk.store(_short(), {"discountRate": rate})
    said = desk.post("/api/build/plant", type="pumped_hydro", apply=True, spec={
        "plantId": "p", "extendable": True, "pNomMax": 10, "pumpPower": 1, "maxHours": 4, "cyclicSoc": True, "overnightCost": 500_000, "lifetime": 40})
    assert said.status_code == 200, said.text
    assert_allclose(cost(desk.solve(SHED)), day_with(40, 40) + 10 * 500_000 * annuity(rate, 40) * YEARS, rtol=1e-6)


def test_5_the_lost_load_of_settings_is_what_a_storage_saves(desk: Desk) -> None:
    desk.store(_short(), {"loadShedding": True, "loadSheddingCost": 700})
    assert desk.post("/api/build/plant", type="bess", spec={"plantId": "p", **BATTERY}, apply=True).status_code == 200
    assert_allclose(cost(desk.solve()), COST * (ENERGY - SHORT + 40) + 700 * (SHORT - 40), rtol=1e-6)
