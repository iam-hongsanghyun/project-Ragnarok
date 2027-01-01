"""The site of a buyer over several years, against sums worked out by hand. A period has one hour that stands for its year unless a case needs more."""
from __future__ import annotations

from typing import Any

import pandas as pd
import pytest

from backend.market.procurement.edit import set_series, summary
from backend.market.procurement.series import realign
from backend.market.procurement.tables import PROGRAMS, SERIES, TARGETS
from backend.tests.market.procurement.test_procurement_heat import GAS, heated, with_pump
from backend.tests.market.procurement.test_procurement_run import (
    SITE,
    TARIFF,
    H,
    close,
    lines,
    one_hour,
    refused,
    site_of,
    solve,
)

RATE = 0.05
#: Three periods of five years.
THREE = (2030, 2035, 2040)


def over_years(*years: int, stands: float = 1, rate: float | None = None, mapping: str = "repeat_all_snapshots") -> dict[str, Any]:
    rows = [{"period": y, "yearsWeight": stands, "objectiveWeight": stands} for y in years]
    return {"pathwayConfig": {"enabled": True, "periods": rows, "snapshotMappingMode": mapping, **({} if rate is None else {"socialDiscountRate": rate})}}


def worth(year: int, stands: int = 5) -> float:
    """1 of money in each of the years from ``year`` on, seen from 2030."""
    return sum(1 / (1 + RATE) ** (year - 2030 + k) for k in range(stands))


def test_a_contract_of_ten_years_ends_and_the_present_value_is_the_sum_of_the_years() -> None:
    """10 MW at 40 and 100 a MW and year until 2039, then the tariff at 50."""
    result = solve(one_hour({"offer": "A", "price": 40, "max_mw": 10, "fixed_cost": 100, "term_years": 10}, tariff=[TARIFF]), **over_years(*THREE, stands=5, rate=RATE))
    site = site_of(result)
    costs = [400 * H + 1000, 400 * H + 1000, 500 * H]
    present = sum(worth(y) * c for y, c in zip(THREE, costs, strict=True))
    close([y["total"] for y in site["years"]], costs)
    close([site["total"], result["runMeta"]["totalCost"], site["undiscounted"]], [present, present, 5 * sum(costs)])
    a = site["offers"][0]
    assert [a["start"], a["end"], a["countedTo"]] == [2030, 2039, 2039]
    close([y["offers"][0]["mw"] for y in site["years"]], [10, 10, 0])
    close([a["energyMwh"], a["cost"], lines(site)["T energy"]], [100 * H, sum(worth(y) * costs[0] for y in THREE[:2]), worth(2040) * costs[2]])


@pytest.mark.parametrize("more", [{}, {"take_share": 1}])
def test_an_offer_whose_price_falls_is_signed_once_and_late(more: dict[str, Any]) -> None:
    """60 in 2030 and 3 % less each year: 51.5 in 2035, 44.2 in 2040. Under 50 only in 2040, so it begins then, also where signing early and waiting would cost the same."""
    site = site_of(solve(one_hour({"offer": "A", "price": 60, "max_mw": 10, "indexation": -0.03, "price_year": 2030, "start_to": 2040, **more}, tariff=[TARIFF]), **over_years(*THREE, stands=5)))
    assert site["offers"][0]["start"] == 2040
    close(site["total"], 5 * (2 * 500 + 600 * 0.97**10) * H)


def test_a_contract_in_force_rises_from_its_start_and_counts_to_the_end_of_a_period() -> None:
    """In force since 2026 for 10 years at 40 and 2 % more each year. It ends with 2035, the first year of the period 2035 to 2039, and counts for all of it."""
    result = solve(one_hour({"offer": "A", "price": 40, "max_mw": 10, "signed": "yes", "start_from": 2026, "term_years": 10, "indexation": 0.02}, tariff=[TARIFF]), **over_years(*THREE, stands=5))
    site = site_of(result)
    close([y["total"] for y in site["years"]], [400 * 1.02**4 * H, 400 * 1.02**9 * H, 500 * H])
    assert site["offers"][0]["countedTo"] == 2039 and any("A ends after 2035, inside an investment period, and counts to the end of it, 2039" in n for n in site["notes"])


def test_a_short_and_a_long_contract_of_a_group() -> None:
    """A at 45 saves 5 for one period, B at 47 saves 3 for three."""
    site = site_of(solve(one_hour({"offer": "A", "price": 45, "max_mw": 10, "term_years": 5, "choose_one": "deal"}, {"offer": "B", "price": 47, "max_mw": 10, "choose_one": "deal"}, tariff=[TARIFF]),
                         **over_years(*THREE)))
    close([o["mw"] for o in site["offers"]], [0, 10])
    close(site["total"], 3 * 470 * H)


def test_an_offer_that_is_not_taken_says_the_price_of_its_own_years() -> None:
    """Tariff 50, and 3 % more each year: an offer that stays at one price is worth the mean, one with indexation 3 % is worth 50 in 2030."""
    rises = [{**TARIFF, "change": 0.03, "price_year": 2030}]
    offers = [{"offer": "flat", "price": 90, "max_mw": 10}, {"offer": "index", "price": 90, "max_mw": 10, "indexation": 0.03}]
    site = site_of(solve(one_hour(*offers, tariff=rises), **over_years(2030, 2035)))
    # the flat one may also be used in the dear year alone, for nothing has to be taken
    close([o["takenAt"] for o in site["offers"]], [50 * 1.03**5, 50])


def test_a_battery_is_bought_in_the_second_period() -> None:
    """One hour at 50, one at 100, so 1 MW moved saves 50. In 2030 it costs 60, in 2035 it costs 30: 5 MW then. A fixed part of 876 a month is paid for 2 of 8760 h in each year."""
    model = one_hour(tariff=[{**TARIFF, "hours": "0"}, {**TARIFF, "line": "day", "price": 100, "hours": "1"}, {"tariff": "T", "line": "base", "part": "fixed", "price": 876}])
    model["snapshots"] = [{"snapshot": f"2030-01-01T0{h}:00:00"} for h in (0, 1)]
    battery = {"bus": "b", "carrier": "battery", "p_nom_extendable": True, "p_nom_max": 5, "max_hours": 1, "cyclic_state_of_charge": True}
    model["storage_units"] = [{"name": "early", **battery, "build_year": 2030, "lifetime": 5, "capital_cost": 60}, {"name": "late", **battery, "build_year": 2035, "lifetime": 15, "capital_cost": 30}]
    result = solve(model, **over_years(2030, 2035))
    site, fixed = site_of(result), 12 * 876 * 2 / H
    close([y["total"] for y in site["years"]], [1500 + fixed, 1500 - 250 + 150 + fixed])
    close([site["total"], result["runMeta"]["totalCost"]], [2900 + 2 * fixed] * 2)
    close([[e["size"] for e in y["equipment"]] for y in site["years"]], [[0, 0], [0, 5]])
    assert [(e["standsFrom"], e["fixedCost"]) for e in site["equipment"]] == [(2030, 0), (2035, 150)]


def combined() -> tuple[dict[str, Any], dict[str, float]]:
    """A renewable contract for the first period, a tariff that rises by 2 % a year, a battery from 2035 on, a target with certificates and a program: the model, and its costs by year.

    2030: 4 MW of the contract at 45, 6 MW at 50 and at 100. 2035: the battery moves 5 MWh to the day (30 for each MW) and is kept ready at night (20 for each MW), and certificates cover half of
    20 MWh at 5; prices are 1.02^5 of those of 2030.
    """
    model = one_hour({"offer": "sun", "price": 45, "max_mw": 4, "renewable": "yes", "term_years": 5},
                     {"offer": "paper", "kind": "certificate", "price": 5, "indexation": 0.02, "price_year": 2030},
                     tariff=[{**TARIFF, "hours": "0", "change": 0.02, "price_year": 2030}, {**TARIFF, "line": "day", "price": 100, "hours": "1", "change": 0.02, "price_year": 2030}])
    model["snapshots"] = [{"snapshot": f"2030-01-01T0{h}:00:00"} for h in (0, 1)]
    model["storage_units"] = [{"name": "battery", "bus": "b", "carrier": "battery", "p_nom_extendable": True, "p_nom_max": 5, "max_hours": 1, "cyclic_state_of_charge": True, "build_year": 2035, "capital_cost": 30}]
    model[TARGETS] = [{"target": "first", "share": 0.2, "matching": "year", "year": 2030}, {"target": "then", "share": 0.5, "matching": "year", "year": 2035}]
    model[PROGRAMS] = [{"program": "ready", "available_price": 20, "available_per": "hour", "hours": "0", "call_hours": 1}]
    risen = 1.02**5
    return model, {"2030": 4 * 2 * 45 + 6 * 150, "2035": risen * (15 * 50 + 5 * 100 + 10 * 5) + 150 - 100}


def check_combined(site: dict[str, Any], total: float, costs: dict[str, float]) -> None:
    present = worth(2030) * costs["2030"] + worth(2035) * costs["2035"]
    close([y["total"] for y in site["years"]], list(costs.values()))
    close([site["total"], total, site["undiscounted"]], [present, present, 5 * sum(costs.values())])
    close([t["reached"] for t in site["targets"]], [0.4, 0.5])
    close([p["mw"] for p in site["programs"]], [0, 5])
    close([o["mw"] for o in site["offers"]], [4, 0])


def test_contract_tariff_battery_target_and_program_over_two_periods() -> None:
    model, costs = combined()
    result = solve(model, **over_years(2030, 2035, stands=5, rate=RATE))
    check_combined(site_of(result), result["runMeta"]["totalCost"], costs)


def test_a_target_rises_and_a_target_of_another_year_is_said() -> None:
    """20 % in 2030 and 50 % in 2035 with a renewable offer at 70 against 50."""
    targets = [{"target": f"Green {y}", "share": s, "matching": "year", "year": y} for y, s in ((2030, 0.2), (2035, 0.5), (2050, 1))]
    result = solve(one_hour({"offer": "sun", "price": 70, "max_mw": 10, "renewable": "yes"}, tariff=[TARIFF], **{TARGETS: targets}), **over_years(2030, 2035))
    site = site_of(result)
    close([y["total"] for y in site["years"]], [540 * H, 600 * H])
    close([t["reached"] for t in site["targets"]], [0.2, 0.5])
    close(site["offers"][0]["mw"], 5)
    assert any("Green 2050 is for 2050 and does not count" in n for n in result["procurement"]["notes"])


def test_a_peak_of_december_counts_in_january_of_the_next_year() -> None:
    """3 hours at the end of 2030 with 10 MW, 3 in January 2031 with 4 MW: January pays 0.8 of 10 MW, for 3 of its 744 hours."""
    demand = {"tariff": "T", "line": "peak", "part": "demand", "price": 1000, "demand_basis": "last_months", "look_back_months": 1, "floor_share": 0.8, "earlier_peaks": 0}
    model = one_hour(tariff=[TARIFF, demand])
    times = [(2030, f"2030-12-31T{h}:00:00") for h in (21, 22, 23)] + [(2031, f"2031-01-01T0{h}:00:00") for h in range(3)]
    model |= {"snapshots": [{"snapshot": t, "period": p} for p, t in times], "loads": [{"name": "L", "bus": "b"}], "loads-p_set": [{"snapshot": t, "period": p, "L": 10 if p == 2030 else 4} for p, t in times]}
    result = solve(model, **over_years(2030, 2031, mapping="explicit_period_column"))
    site, part = site_of(result), 3 / 744
    close([d["billedMw"] for d in site["demand"]], [10, 8])
    close([y["total"] for y in site["years"]], [1500 + 10_000 * part, 600 + 8000 * part])
    close(result["runMeta"]["totalCost"], 2100 + 18_000 * part)
    assert site["demand"][1]["month"] == "2031-01" and "2030-12" in site["demand"][1]["because"]


def test_a_series_has_a_value_for_each_period_of_the_same_time() -> None:
    """The market price is 20 in 2030 and 30 in 2035 at the same time; an index offer of +1 follows it. A change of the time axis keeps the periods apart."""
    model = one_hour({"offer": "A", "structure": "index", "margin": 1, "max_mw": 10}, site={**SITE, "market_price": "spot"})
    model["snapshots"] = [{"snapshot": "2030-01-01T00:00:00", "period": p} for p in (2030, 2035)]
    model[SERIES] = set_series(model, "spot", [20, 30])
    assert model[SERIES] == [{"snapshot": "2030-01-01T00:00:00", "period": p, "spot": v} for p, v in ((2030, 20), (2035, 30))]
    site = site_of(solve(model, **over_years(2030, 2035, mapping="explicit_period_column")))
    close([y["total"] for y in site["years"]], [210, 310])
    label = "2030-01-01T00:00:00"
    for mode in ("filter", "blocks"):
        assert realign(model[SERIES], [label], pd.DatetimeIndex([label]), mode=mode) == model[SERIES]


def test_the_price_by_hour_states_its_years() -> None:
    """50 as entered for 2030 until 2034 with 2 % a year, and 60 from 2035 on."""
    lines = [{**TARIFF, "to_year": 2034, "change": 0.02, "price_year": 2030}, {**TARIFF, "line": "later", "price": 60, "from_year": 2035}]
    days = summary(one_hour(tariff=lines))["tariffByHour"]["T"]
    assert [(d["years"], d["hours"][0]) for d in days] == [([None, 2034], 50), ([2035, None], 60)]


def test_each_site_has_its_own_years() -> None:
    """A second site of 2 MW with a tariff that begins in 2030 at 20 and ends; a dearer line follows in 2035."""
    model = one_hour({"offer": "A", "site": "Plant", "price": 40, "max_mw": 10, "term_years": 5}, tariff=[{**TARIFF, "site": "Plant"}])
    model["buses"] = [*model["buses"], {"name": "b2"}]
    model["loads"] = [*model["loads"], {"name": "L2", "bus": "b2", "p_set": 2}]
    model["RAGNAROK_BuySites"] = [*model["RAGNAROK_BuySites"], {"site": "Depot", "buses": "b2"}]
    model["RAGNAROK_BuyTariffs"] += [{"tariff": "D", "site": "Depot", "line": f"from {y}", "part": "energy", "price": p, "from_year": y, **end} for y, p, end in ((2030, 20, {"to_year": 2034}), (2035, 60, {}))]
    result = solve(model, **over_years(2030, 2035))
    plant, depot = result["procurement"]["sites"]
    close([[y["total"] for y in s["years"]] for s in (plant, depot)], [[400 * H, 500 * H], [40 * H, 120 * H]])
    close(result["procurement"]["total"], 1060 * H)


@pytest.mark.parametrize(("offer", "tariff", "said"), [
    ({}, {"to_year": 2034}, "no energy line holds in 2035"), ({}, {"change": 0.02}, "price_year is missing"), ({}, {"from_year": 2035, "to_year": 2031}, "to_year 2031 is before from_year 2035"),
    ({"signed": "yes", "indexation": 0.02}, {}, "price_year is missing"), ({"signed": "yes", "start_to": 2035}, {}, "start_to is entered, and a contract in force"), ({"start_from": 2030.5}, {}, "a year is a whole number"),
])
def test_what_is_missing_or_wrong_about_years_is_named(offer: dict[str, Any], tariff: dict[str, Any], said: str) -> None:
    assert said in refused(one_hour({"offer": "A", "price": 40, "max_mw": 5, **offer}, tariff=[{**TARIFF, **tariff}]), **over_years(2030, 2035))


def test_a_run_of_one_year_takes_the_prices_and_contracts_of_its_year() -> None:
    """2030: A has ended, B begins later, and the tariff has risen twice since 2028."""
    offers = [{"offer": "A", "price": 10, "max_mw": 5, "signed": "yes", "start_from": 2015, "term_years": 10}, {"offer": "B", "price": 10, "max_mw": 5, "start_from": 2033}]
    site = site_of(solve(one_hour(*offers, tariff=[{**TARIFF, "change": 0.1, "price_year": 2028}])))
    close(site["total"], 10 * 50 * 1.21 * H)
    assert [o["takenAtReason"] for o in site["offers"]] == ["It began in 2015 and ended after 10 years, and the run models 2030.", "It can begin in 2033, and the run models 2030."]


def test_gas_over_two_periods_and_a_heat_pump_that_can_stand_from_the_second() -> None:
    """9 MW of heat from 10 MW of gas at 40, rising 5 % a year, or from 3 MW of power at 50 with a pump that costs 100 a MW and hour: 450 an hour. In 2035 gas costs 510.5."""
    gas = {**GAS, "change": 0.05, "price_year": 2030}
    result = solve(with_pump(heated(one_hour(tariff=[TARIFF, gas])), build_year=2035, lifetime=20, capital_cost=100 * H), **over_years(2030, 2035, stands=5, rate=RATE))
    site = site_of(result)
    costs = [(500 + 400) * H, (500 + 150 + 300) * H]
    close([y["total"] for y in site["years"]], costs)
    close([site["total"], result["runMeta"]["totalCost"]], [worth(2030) * costs[0] + worth(2035) * costs[1]] * 2)


def test_a_tariff_line_that_holds_only_between_the_years_of_the_run_is_said() -> None:
    between = {"tariff": "T", "line": "levy of 2032", "part": "fixed", "price": 100, "from_year": 2032, "to_year": 2033}
    result = solve(one_hour(tariff=[TARIFF, between]), **over_years(2030, 2035))
    assert any("T levy of 2032 holds from 2032 to 2033 and does not count in this run" in n for n in result["procurement"]["notes"])
    close(site_of(result)["total"], 2 * 500 * H)
