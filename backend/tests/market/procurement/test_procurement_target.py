"""Renewable targets and certificates, against bills worked out by hand. Two halves of a year of 4380 h, 10 MW in both; the sun shines in the first."""
from __future__ import annotations

from typing import Any

import pytest

from backend.market.procurement.tables import SERIES, TARGETS
from backend.tests.market.procurement.test_procurement_run import (
    TARIFF,
    close,
    lines,
    refused,
    site_of,
    solve,
)
from backend.tests.market.procurement.test_procurement_tariff import over

W = 4380.0
HALVES = [("2030-01-01T00:00:00", W), ("2030-07-01T00:00:00", W)]
SUN = {"offer": "sun", "price": 60, "max_mw": 30, "profile": "day", "renewable": "yes"}
WIND = {"offer": "wind", "price": 100, "max_mw": 30, "renewable": "yes"}
PAPER = {"offer": "paper", "kind": "certificate", "structure": "", "price": 5}
GREEN = {"target": "green", "share": 0.8, "matching": "year"}


def year(*offers: dict[str, Any], target: dict[str, Any] | None = None, **sheets: Any) -> dict[str, Any]:
    """A tariff of 50, an export of nothing, and a market price of 20 that pays for output the site does not use."""
    model = over(HALVES, [10, 10], *offers, tariff=[TARIFF], **{SERIES: [{"snapshot": t, "day": v} for (t, _), v in zip(HALVES, (1, 0), strict=True)], **sheets})
    model["RAGNAROK_BuySites"][0]["market_price"] = 20
    return {**model, TARGETS: [{**GREEN, **(target or {})}]}


SELLS = {**SUN, "excess_share": 1}


@pytest.mark.parametrize(("offers", "target", "cost", "reached"), [
    # sun 10 MW in its half (60), wind 6 of 10 MW in the other (100) and 4 MW at 50
    ((SELLS, WIND), {"matching": "hour"}, (600 + 600 + 200) * W, 0.8),
    # its certificates are kept, so 16 MW of sun do it, 6 of them sold at 20: 40 a MWh instead of the 50 that wind costs more
    ((SELLS, WIND), {"counts": "offers, sold"}, (960 - 120 + 500) * W, 0.8),
    # nothing is sold: the year asks for the same as the hour
    ((SELLS, WIND), {}, (600 + 600 + 200) * W, 0.8),
    # a certificate at 5 is cheaper than sun, which costs 10 more than the tariff, but it is no energy of the hour
    ((SUN, WIND, PAPER), {}, 1000 * W + 5 * 16 * W, 0.8),
    ((SUN, WIND, PAPER), {"matching": "hour"}, (600 + 600 + 200) * W, 0.8),
    # 30 for each MWh that is missing: sun is worth it, wind is not
    ((SUN, WIND), {"matching": "hour", "shortfall_price": 30}, (600 + 500) * W + 30 * 6 * W, 0.5),
    # each month counts alone, so sun helps January only
    ((SUN, WIND), {"matching": "month"}, (480 + 100 + 800 + 100) * W, 0.8),
])
def test_what_a_target_costs(offers: tuple[dict[str, Any], ...], target: dict[str, Any], cost: float, reached: float) -> None:
    result = solve(year(*offers, target=target))
    site = site_of(result)
    close([site["total"], result["runMeta"]["totalCost"], site["targets"][0]["reached"]], [cost, cost, reached])
    assert len(site["targets"][0]["months"]) == 2 and [h["hour"] for h in site["targets"][0]["hoursOfDay"]] == [0]


def test_a_certificate_sets_the_price_at_which_sun_is_taken() -> None:
    """2 % of certificates are missing at most 20,000 MWh a year, so sun fills the rest: 1 MWh of it is worth 50 + 10. Wind would be taken at 60."""
    site = site_of(solve(year(SUN, WIND, {**PAPER, "max_mwh": 50_000})))
    sun, wind, paper = site["offers"]
    close([paper["certificatesMwh"], sun["energyMwh"], wind["takenAt"]], [50_000, 16 * W - 50_000, 60])
    close(lines(site)["paper certificates"], 250_000)


def test_own_solar_counts_when_its_carrier_says_so_and_sold_power_does_not() -> None:
    """15 MW of solar that stand, 5 of them sold in the first half at 30. Of the 20 MW used in both halves 10 count; without the word of the carrier none does."""
    roof = {"generators": [{"name": "roof", "bus": "b", "carrier": "solar", "p_nom": 15}], "generators-p_max_pu": [{"snapshot": t, "roof": v} for (t, _), v in zip(HALVES, (1, 0), strict=True)]}
    for said, share in (("yes", 0.5), ("", 0)):
        model = year(target={"shortfall_price": 1}, carriers=[{"name": "solar", "renewable": said}], **roof)
        model["RAGNAROK_BuySites"][0]["export_price"] = 30
        site = site_of(solve(model))
        close([site["targets"][0]["shareYear"], site["targets"][0]["shareHour"], lines(site)["green shortfall"]], [share, share, (0.8 - share) * 20 * W])
        assert any("Not counted in a target" in n for n in site["notes"]) == (not said)


def test_a_target_out_of_reach_says_how_much_can_be_reached() -> None:
    said = refused(year(SUN))
    assert "'green'" in said and "reaches 50 %" in said and "shortfall_price" in said


@pytest.mark.parametrize(("offers", "target", "said"), [
    ((), {"share": ""}, "share is missing"), ((), {"share": 80}, "share is 80"), ((), {"matching": ""}, "matching is missing"), ((), {"matching": "week"}, "week"),
    ((), {"matching": "hour", "counts": "certificates"}, "same hour"), ((), {"counts": "nuclear"}, "nuclear"), ((), {"year": 2035.5}, "whole number"), ((), {"site": "X"}, "'X'"),
    (({**PAPER, "max_mw": 5},), {}, "max_mwh"), (({**PAPER, "price": ""},), {}, "price is missing"), (({**PAPER, "signed": "yes"},), {}, "max_mwh is missing"), (({**SUN, "max_mwh": 5},), {}, "only a certificate"),
])
def test_a_wrong_or_missing_value_of_a_target_is_named(offers: tuple[dict[str, Any], ...], target: dict[str, Any], said: str) -> None:
    assert said in refused(year(*offers, target=target))


# ── a size that costs nothing ────────────────────────────────────────────────

def day(*offers: dict[str, Any], target: dict[str, Any], **sheets: Any) -> dict[str, Any]:
    """24 hours with 10 MW, a tariff of 50 and a target for half of the power."""
    hours = [(f"2030-01-01T{h:02d}:00:00", 1.0) for h in range(24)]
    return {**over(hours, [10] * 24, *offers, tariff=[TARIFF], **sheets), TARGETS: [{**GREEN, "share": 0.5, **target}]}


def test_the_least_size_that_gives_the_plan_is_stated() -> None:
    """Half of 240 MWh at 70 and half at 50 = 14,400. 6 MW in 20 hours cost the same as 5 MW in 24, and 5 is the advice."""
    result = solve(day({"offer": "green", "price": 70, "max_mw": 6, "renewable": "yes"}, PAPER, target={"matching": "hour"}))
    site = site_of(result)
    green = site["offers"][0]
    close([green["mw"], green["sameCostUpToMw"], green["energyMwh"], site["total"], result["runMeta"]["totalCost"]], [5, 6, 120, 14_400, 14_400])
    assert any("costs the same" in n for n in result["procurement"]["notes"])


@pytest.mark.parametrize(("row", "mw", "more"), [({"min_mw": 5.5}, 5.5, 6), ({"lot_mw": 2}, 6, None), ({"fixed_cost": 365}, 5, None), ({"take_share": 1}, 5, None)])
def test_least_power_lots_and_sizes_that_cost_something_are_kept(row: dict[str, Any], mw: float, more: float | None) -> None:
    site = site_of(solve(day({"offer": "green", "price": 70, "max_mw": 6, "renewable": "yes", **row}, target={"matching": "hour"})))
    close(site["offers"][0]["mw"], mw)
    assert site["offers"][0]["sameCostUpToMw"] == more


def test_own_equipment_without_a_cost_has_its_least_size() -> None:
    """Solar that costs nothing and may be up to 30 MW serves 10 MW."""
    roof = {"generators": [{"name": "roof", "bus": "b", "carrier": "solar", "p_nom_extendable": True, "p_nom_max": 30}]}
    item = site_of(solve(day(target={"shortfall_price": 0}, **roof)))["equipment"][0]
    close([item["size"], item["sameCostUpTo"]], [10, 30])
    assert item["sameCostAbove"]
