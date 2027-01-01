"""Programs that pay own equipment, against a day worked out by hand: four steps of 6 h, 10 MW and 20 MW in the third. A battery of 5 MW and 30 MWh without losses stands."""
from __future__ import annotations

from typing import Any

import pytest

from backend.market.procurement.tables import PROGRAMS, SERIES
from backend.tests.market.procurement.test_procurement_run import (
    TARIFF,
    close,
    lines,
    refused,
    site_of,
    solve,
)
from backend.tests.market.procurement.test_procurement_tariff import DEMAND, JAN, over

STEPS = [(f"2030-01-01T{h:02d}:00:00", 6.0) for h in (0, 6, 12, 18)]
BATTERY = {"name": "battery", "bus": "b", "p_nom": 5, "max_hours": 6, "cyclic_state_of_charge": True}
READY = {"program": "P", "available_price": 2, "available_per": "hour", "call_hours": 6}
ENERGY = 50 * 50 * 6  # 50 MW over the four steps at 50
CHARGE = 1000 * 24 / JAN  # a demand charge of 1000 for the day, for 1 MW


def day(*programs: dict[str, Any], tariff: tuple[dict[str, Any], ...] = (TARIFF,), calls: tuple[float, ...] = (0, 0, 1, 0), units: dict[str, Any] | None = None) -> dict[str, Any]:
    series = {SERIES: [{"snapshot": t, "call": v} for (t, _), v in zip(STEPS, calls, strict=True)]}
    return over(STEPS, [10, 10, 20, 10], tariff=list(tariff), **{"storage_units": [BATTERY], **series, **(units or {}), PROGRAMS: [{**READY, **p} for p in programs]})


@pytest.mark.parametrize(("programs", "tariff", "promised", "total"), [
    # ready all day: 5 MW x 2 x 24 h
    (({},), (TARIFF,), [5], ENERGY - 240),
    # the same MW would save 32.26 a day at the peak: a program that pays 48 wins, one that pays 24 does not
    (({},), (TARIFF, DEMAND), [5], ENERGY + 20 * CHARGE - 240),
    (({"available_price": 1},), (TARIFF, DEMAND), [0], ENERGY + 15 * CHARGE),
    # callable in the first step only: the peak comes later, so both are served
    (({"hours": "0-5"},), (TARIFF, DEMAND), [5], ENERGY + 15 * CHARGE - 60),
    # two programs share the battery: the better one gets it
    (({}, {"program": "Q", "available_price": 3}), (TARIFF,), [0, 5], ENERGY - 360),
    # by month and by year: for the part of it that the run is
    (({"available_price": 744, "available_per": "month"},), (TARIFF,), [5], ENERGY - 120),
    (({"available_price": 365, "available_per": "year", "max_mw": 4},), (TARIFF,), [4], ENERGY - 4),
])
def test_what_is_ready_is_not_used_for_the_site(programs: tuple[dict[str, Any], ...], tariff: tuple[dict[str, Any], ...], promised: list[float], total: float) -> None:
    result = solve(day(*programs, tariff=tariff))
    site = site_of(result)
    close([p["mw"] for p in site["programs"]], promised)
    close([site["total"], result["runMeta"]["totalCost"]], [total, total])
    assert "only kept ready" in site["programs"][0]["how"]


def test_a_call_is_delivered_and_does_not_lower_the_bill() -> None:
    """5 MW for 6 h at 100 when the site draws its most. The battery fills again in the last step: 30 MWh more at 50. The peak that is paid stays 20 MW."""
    result = solve(day({"calls": "call", "delivered_price": 100}, tariff=(TARIFF, DEMAND)))
    site = site_of(result)
    program = site["programs"][0]
    close([program["mw"], program["deliveredMwh"], program["deliveredPayment"], program["availablePayment"], program["equipment"][0]["deliveredMwh"]], [5, 30, 3000, 240, 30])
    close([site["demand"][0]["peakMw"], lines(site)["P energy delivered"]], [20, -3000])
    close([site["total"], result["runMeta"]["totalCost"]], [ENERGY + 1500 + 20 * CHARGE - 3240] * 2)


@pytest.mark.parametrize(("penalty", "promised", "missed"), [(None, 3, 0), (1, 5, 12), (10, 3, 0)])
def test_a_penalty_against_what_readiness_pays(penalty: float | None, promised: float, missed: float) -> None:
    """A generator of 5 MW gives 3 MW in the step of the call, paid at what it costs. 1 MW more is paid 48 and misses 6 MWh."""
    unit = {"storage_units": [], "generators": [{"name": "diesel", "bus": "b", "p_nom": 5, "marginal_cost": 200}],
            "generators-p_max_pu": [{"snapshot": t, "diesel": v} for (t, _), v in zip(STEPS, (1, 1, 0.6, 1), strict=True)]}
    result = solve(day({"calls": "call", "penalty": penalty, "delivered_price": 200}, units=unit))
    program = site_of(result)["programs"][0]
    close([program["mw"], program["missedMwh"], program["penalty"]], [promised, missed, missed * (penalty or 0)])
    close(result["runMeta"]["totalCost"], ENERGY - 48 * promised + missed * (penalty or 0))


def test_after_the_last_call_the_battery_is_free() -> None:
    """Called in the first step, once at most, and paid what the battery costs to fill: then it lowers the peak of the third step."""
    site = site_of(solve(day({"calls": "call", "most_calls": 1, "delivered_price": 50}, tariff=(TARIFF, DEMAND), calls=(1, 0, 0, 0))))
    close([site["programs"][0]["mw"], site["demand"][0]["peakMw"], site["programs"][0]["readyHours"]], [5, 15, 0])


@pytest.mark.parametrize(("program", "calls", "said"), [
    ({"call_hours": ""}, (0,) * 4, "call_hours is missing"), ({"available_price": ""}, (0,) * 4, "without available_price"), ({"available_price": "", "available_per": ""}, (0,) * 4, "delivered_price"),
    ({"available_per": ""}, (0,) * 4, "available_per is missing"), ({"calls": "x"}, (0,) * 4, "no series 'x'"), ({"calls": "call"}, (0, 2, 0, 0), "0 to 1"),
    ({"calls": "call", "hours": "0-5"}, (0, 0, 1, 0), "not in its months"), ({"calls": "call", "most_calls": 1}, (1, 0, 1, 0), "calls 2 times"), ({"calls": "call"}, (1, 1, 0, 0), "lasts 12 h"),
    ({"calls": "call", "rest_hours": 7}, (1, 0, 1, 0), "within rest_hours"), ({"equipment": "roof"}, (0,) * 4, "'roof'"), ({"penalty": -1}, (0,) * 4, "penalty is -1"),
])
def test_a_wrong_or_missing_value_of_a_program_is_named(program: dict[str, Any], calls: tuple[float, ...], said: str) -> None:
    assert said in refused(day(program, calls=calls))


def test_a_program_needs_own_equipment() -> None:
    assert "no own equipment" in refused(day({}, units={"storage_units": []}))
