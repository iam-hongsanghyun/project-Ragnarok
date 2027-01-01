"""Demand charge, tiers, levies and the choice between offers and between tariffs, against bills worked out by hand."""
from __future__ import annotations

from typing import Any

import pytest

from backend.market.procurement.tables import OFFERS, SITES, TARIFFS
from backend.model.time.temporal_cluster import temporal_cluster
from backend.tests.market.procurement.test_procurement_run import (
    TARIFF,
    close,
    lines,
    one_hour,
    refused,
    site_of,
    solve,
)

JAN, FEB = 744.0, 672.0
FIRST = [("2030-01-01T00:00:00", JAN), ("2030-02-01T00:00:00", FEB), ("2030-03-01T00:00:00", JAN)]
DEMAND = {"tariff": "T", "line": "peak", "part": "demand", "demand_basis": "month", "price": 1000}


def over(steps: list[tuple[str, float]], load: list[float], *offers: dict[str, Any], tariff: list[dict[str, Any]] | None = None, **sheets: Any) -> dict[str, Any]:
    """One bus over ``steps`` of (time, hours)."""
    return {
        **one_hour(*offers, tariff=tariff, **sheets), "snapshots": [{"snapshot": t, "objective": w, "generators": w, "stores": w} for t, w in steps],
        "loads": [{"name": "L", "bus": "b"}], "loads-p_set": [{"snapshot": t, "L": v} for (t, _), v in zip(steps, load, strict=True)],
    }


def a_day(tariff: list[dict[str, Any]], battery_cost: float, **sheets: Any) -> dict[str, Any]:
    """Four steps of 6 h on 1 January: 10 MW, and 20 MW in the third. A battery that may be built, at a cost for each MW and year."""
    steps = [(f"2030-01-01T{h:02d}:00:00", 6.0) for h in (0, 6, 12, 18)]
    battery = {"name": "battery", "bus": "b", "p_nom_extendable": True, "p_nom_max": 50, "max_hours": 6, "cyclic_state_of_charge": True, "fom_cost": battery_cost}
    return over(steps, [10, 10, 20, 10], tariff=tariff, storage_units=[battery], **sheets)


# ── demand charge ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("cost", "size", "peak"), [(10_000, 7.5, 12.5), (13_000, 0, 20)])
def test_a_battery_lowers_the_peak_only_if_the_charge_is_above_its_cost(cost: float, size: float, peak: float) -> None:
    """1 MW of peak costs 1000 x 24/744 = 32.26 in this day, 1 MW of battery cost/365: 27.40 or 35.62. At 7.5 MW the charging hours reach 12.5 MW too."""
    result = solve(a_day([TARIFF, DEMAND], cost))
    site = site_of(result)
    close([site["equipment"][0]["size"], site["demand"][0]["peakMw"], lines(site)["T peak"]], [size, peak, 1000 * peak * 24 / JAN])
    close(site["total"], result["runMeta"]["totalCost"])
    assert site["tariffs"][0]["chosen"] and not any("No demand charge" in n for n in result["procurement"]["notes"])


@pytest.mark.parametrize(("line", "billed"), [
    ({}, [10, 4, 6]),
    ({"demand_basis": "last_months", "look_back_months": 2, "floor_share": 0.8, "earlier_peaks": "12, 5"}, [10, 8, 8]),
    ({"demand_basis": "last_months", "look_back_months": 2, "floor_share": 1, "earlier_peaks": 12}, [12, 12, 10]),
    ({"demand_basis": "contracted"}, [10, 10, 10]),
])
def test_the_power_that_is_paid_in_each_month(line: dict[str, Any], billed: list[float]) -> None:
    """Loads of 10, 4 and 6 MW in three months. In the second case February pays 0.8 x 10 of January, and January more than 0.8 x 12 of November."""
    result = solve(over(FIRST, [10, 4, 6], tariff=[TARIFF, {**DEMAND, **line}]))
    site = site_of(result)
    close([r["billedMw"] for r in site["demand"]], billed)
    close([lines(site)["T peak"], site["total"]], [1000 * sum(billed), result["runMeta"]["totalCost"]])


def test_a_charge_in_peak_hours_only() -> None:
    """The third step is outside the hours of the line, so 20 MW there cost nothing."""
    site = site_of(solve(a_day([TARIFF, {**DEMAND, "hours": "18-11"}], 13_000)))
    close([site["demand"][0]["billedMw"], site["equipment"][0]["size"]], [10, 0])


# ── tiers and levies ─────────────────────────────────────────────────────────

def test_rising_tiers_stay_linear_and_follow_the_part_of_the_month() -> None:
    """Half of January, 10 MW: 3720 MWh. The cheap tier of 5000 MWh a month holds 2500; an offer at 50 is below the tier of 60."""
    tiers = [{**TARIFF, "line": "low", "price": 30, "to_mwh": 5000}, {**TARIFF, "line": "high", "price": 60, "from_mwh": 5000}]
    result = solve(over([(FIRST[0][0], JAN / 2)], [10], {"offer": "A", "price": 50, "max_mw": 10}, tariff=tiers))
    close([lines(site_of(result)).get(k, 0) for k in ("T low", "T high", "A energy")], [2500 * 30, 0, 1220 * 50])
    close(site_of(result)["total"], result["runMeta"]["totalCost"])
    assert result["procurement"]["wholeNumbers"] is False and any("need no whole numbers" in n for n in result["procurement"]["notes"])


def test_falling_tiers_are_filled_in_order() -> None:
    """7440 MWh: 5000 at 60 and 2440 at 20 cost 348,800, an offer at 48 for all of it 357,120. The cheap tier alone is not to be had."""
    tiers = [{**TARIFF, "line": "low", "price": 60, "to_mwh": 5000}, {**TARIFF, "line": "high", "price": 20, "from_mwh": 5000}]
    offer = {"offer": "A", "price": 48, "max_mw": 10}
    result = solve(over(FIRST[:1], [10], offer, tariff=tiers))
    close([site_of(result)["total"], result["runMeta"]["totalCost"]], [348_800, 348_800])
    assert result["procurement"]["wholeNumbers"] and "falling price" in site_of(result)["offers"][0]["takenAtReason"]
    assert any("price of a tier falls" in n for n in result["procurement"]["notes"])
    endless = a_day(tiers, 0)
    endless["storage_units"][0].pop("p_nom_max")
    assert "battery has no greatest power" in refused(endless)


def test_a_levy_counts_in_the_choice() -> None:
    """50 with levies of 10 % on all and 5 % on energy is 57.5, so the offer at 54 is taken; the fixed part pays 10 %."""
    levies = [{"tariff": "T", "line": "fund", "part": "levy", "price": 0.1}, {"tariff": "T", "line": "tax", "part": "levy", "price": 0.05, "levy_on": "energy"}]
    result = solve(over(FIRST[:1], [10], {"offer": "A", "price": 54, "max_mw": 6}, tariff=[TARIFF, {"tariff": "T", "line": "meter", "part": "fixed", "price": 1000}, *levies]))
    site, fixed = site_of(result), 12_000 * JAN / 8760
    close([lines(site)[k] for k in ("A energy", "T energy", "T fund", "T tax")], [6 * 54 * JAN, 4 * 50 * JAN, 0.1 * (200 * JAN + fixed), 10 * JAN])
    close(site["total"], result["runMeta"]["totalCost"])
    assert next(r["note"] for r in site["bill"] if r["line"] == "fund") == "10 % of energy, meter"


# ── one of a group ───────────────────────────────────────────────────────────

def test_one_offer_of_a_group() -> None:
    """Against a tariff of 50: 6 MW at 40 save 60 an hour, 5 MW at 39 save 55. Both are signed without a group, the first with one."""
    offers = [{"offer": "ten", "price": 40, "max_mw": 6}, {"offer": "fifteen", "price": 39, "max_mw": 5}]
    both = site_of(solve(over(FIRST[:1], [10], *offers, tariff=[TARIFF])))
    close([x["mw"] for x in both["offers"]], [5, 5])
    one = site_of(solve(over(FIRST[:1], [10], *({**o, "choose_one": "deal"} for o in offers), tariff=[TARIFF])))
    close([x["mw"] for x in one["offers"]], [6, 0])
    assert "ten of the same group (deal) is signed" in one["offers"][1]["takenAtReason"]


def test_one_tariff_of_a_group_each_solved_again() -> None:
    """Flat at 53, or 50 with a charge on the peak. 300 MWh. Under the charge the battery is built, and the total is the one of a run with that tariff alone."""
    flat = {**TARIFF, "tariff": "Flat", "price": 53, "choose_one": "supply"}
    peak = [{**TARIFF, "tariff": "Peak", "choose_one": "supply"}, {**DEMAND, "tariff": "Peak"}]
    result = solve(a_day([flat, *peak], 10_000))
    site = site_of(result)
    alone = 300 * 50 + 12.5 * 1000 * 24 / JAN + 7.5 * 10_000 / 365
    close([x["total"] for x in site["tariffs"]], [300 * 53, alone])
    close([site["total"], result["runMeta"]["totalCost"]], [alone, alone])
    assert site["tariff"] == "Peak" and site["equipment"][0]["size"] > 7 and result["procurement"]["wholeNumbers"] is False
    other = site_of(solve(a_day([{**flat, "price": 51}, *peak], 10_000)))
    close([other["total"], other["equipment"][0]["size"], other["tariffs"][1]["more"]], [300 * 51, 0, alone - 300 * 51])


def combined() -> dict[str, Any]:
    """Solar, a battery, two terms of one offer and two tariffs on one day."""
    tiers = [{"tariff": "Steps", "line": "low", "part": "energy", "price": 60, "to_mwh": 3100, "choose_one": "supply"}, {"tariff": "Steps", "line": "high", "part": "energy", "price": 45, "from_mwh": 3100}]
    hours = [{"tariff": "Hours", "line": "night", "part": "energy", "price": 30, "hours": "18-5", "choose_one": "supply"}, {"tariff": "Hours", "line": "day", "part": "energy", "price": 70, "hours": "6-17"},
             {**DEMAND, "tariff": "Hours"}, {"tariff": "Hours", "line": "fund", "part": "levy", "price": 0.1}]
    model = a_day([*tiers, *hours], 10_000)
    model["storage_units"][0]["p_nom_max"] = 2
    model["generators"] = [{"name": "roof", "bus": "b", "carrier": "solar", "p_nom_extendable": True, "p_nom_max": 5, "fom_cost": 30_000}]
    model["generators-p_max_pu"] = [{"snapshot": r["snapshot"], "roof": v} for r, v in zip(model["snapshots"], (0, 0.5, 1, 0), strict=True)]
    model[OFFERS] = [{"offer": "ten", "kind": "delivered", "structure": "fixed", "price": 48, "max_mw": 4, "choose_one": "deal"},
                     {"offer": "fifteen", "kind": "delivered", "structure": "fixed", "price": 44, "max_mw": 3, "take_share": 1, "choose_one": "deal"}]
    return model


def test_all_of_it() -> None:
    """Each total of the comparison is that of a run with that tariff alone, and the bill adds up to the cost of the run."""
    result = solve(combined())
    site = site_of(result)
    close([site["total"], sum(r["cost"] for r in site["bill"]) + site["equipmentTotal"]], [result["runMeta"]["totalCost"]] * 2)
    close([x["mw"] for x in site["offers"]], [4, 0])
    assert site["tariff"] == "Hours" and site["total"] == min(t["total"] for t in site["tariffs"])
    other = next(t for t in site["tariffs"] if not t["chosen"])
    alone = combined()
    alone[TARIFFS] = [r for r in alone[TARIFFS] if r["tariff"] == other["tariff"]]
    close(other["total"], site_of(solve(alone))["total"])


# ── what is refused, in the dry run and in the run ───────────────────────────

LOOK = {**DEMAND, "demand_basis": "last_months", "look_back_months": 3, "floor_share": 0.5}


@pytest.mark.parametrize(("rows", "said"), [
    ([TARIFF, {**DEMAND, "demand_basis": None}], "demand_basis is missing"),
    ([TARIFF, LOOK], "earlier_peaks is missing"),
    ([TARIFF, {**LOOK, "earlier_peaks": "9, 8"}], "earlier_peaks has 2 values; it needs 3"),
    ([TARIFF, {**DEMAND, "floor_share": 0.5}], "floor_share is entered, and demand_basis month does not use it"),
    ([DEMAND], "a demand charge and no energy line"),
    ([{**TARIFF, "demand_basis": "month"}], "the part energy does not use it"),
    ([{**TARIFF, "line": "a", "to_mwh": 10}, {**TARIFF, "line": "b", "from_mwh": 20}], "between 10 MWh, where 'a' ends, and 20 MWh, where 'b' begins"),
    ([{**TARIFF, "line": "a", "to_mwh": 30}, {**TARIFF, "line": "b", "from_mwh": 20}], "the tiers 'a' and 'b' overlap"),
    ([{**TARIFF, "line": "a", "to_mwh": 30}], "no tier has a price above 30 MWh, where line 'a' ends"),
    ([TARIFF, {"tariff": "T", "line": "fund", "part": "levy", "price": 0.1, "levy_on": "enrgy"}], "levy_on names 'enrgy'"),
    ([{**TARIFF, "choose_one": "x"}, {**TARIFF, "line": "b", "choose_one": "y"}], "in several groups (x, y)"),
])
def test_a_wrong_or_missing_value_of_a_tariff_is_named(rows: list[dict[str, Any]], said: str) -> None:
    assert said in refused(over(FIRST[:1], [10], tariff=rows))


def test_a_demand_charge_needs_every_hour() -> None:
    tariff = [TARIFF, DEMAND]
    assert "stands for 8760 h" in refused(one_hour(tariff=tariff))
    assert "sampled blocks" in refused(a_day(tariff, 0), samplingConfig={"enabled": True, "mode": "count", "blockSize": 1, "blockCount": 2})
    thinned = over([(t, 6.0) for t, _ in FIRST], [10, 4, 6], tariff=tariff)
    assert "stands for 6 h, and the next one comes after 744 h" in refused(thinned)
    averaged = temporal_cluster(a_day(tariff, 0), method="resample", offset="12h")["model"]
    assert averaged[SITES][0]["resampled"] == "yes" and "averaged or thinned out" in refused(averaged)


def test_two_signed_offers_of_a_group_are_refused() -> None:
    row = {"price": 40, "max_mw": 2, "signed": "yes", "choose_one": "deal"}
    assert "at most one offer of the group 'deal'" in refused(over(FIRST[:1], [10], {"offer": "A", **row}, {"offer": "B", **row}, tariff=[TARIFF]))


@pytest.mark.parametrize(("of", "taken", "billed"), [({}, 10, 0), ({"demand_of": "meter"}, 10, 10)])
def test_whose_power_a_demand_charge_counts(of: dict[str, Any], taken: float, billed: float) -> None:
    """An offer at 51 and a tariff at 50 with 1000 for each MW and month, over January (744 h). Counted on the tariff, 1 MW of the offer costs 744 more and saves
    1000, so the offer takes all 10 MW. Counted at the meter it saves nothing, so the tariff is used and the charge is paid."""
    result = solve(over(FIRST[:1], [10], {"offer": "A", "price": 51, "max_mw": 20}, tariff=[TARIFF, {**DEMAND, **of}]))
    site = site_of(result)
    by_tariff = not of
    close([site["offers"][0]["mw"], site["demand"][0]["billedMw"]], [taken if by_tariff else 0, billed])
    close([site["total"], result["runMeta"]["totalCost"]], [10 * 51 * JAN if by_tariff else 10 * 50 * JAN + 10_000] * 2)
    if not by_tariff:
        close(site["offers"][0]["takenAt"], 50)
    assert site["demand"][0]["of"] == (of.get("demand_of") or "tariff")
    assert any(("does not count" if by_tariff else "that of the offers included") in n for n in result["procurement"]["notes"])
