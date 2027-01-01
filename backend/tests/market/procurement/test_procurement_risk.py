"""The plan of a site in several scenarios, and the mix at each level of risk, against sums worked out by hand. One hour that stands for a year unless a case needs a day."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from backend.market.procurement.risk import empirical_cvar
from backend.market.procurement.tables import CASES, RISK, SERIES, TARGETS
from backend.tests.market.procurement.test_procurement_run import TARIFF, H, close, one_hour, refused, site_of, solve
from backend.tests.market.procurement.test_procurement_years import over_years

#: The market price of 50 becomes 30, 40, 50 and 80: 50 on average, and 80 in the worst quarter.
PRICES = (30, 40, 50, 80)
STATED = [{"scenario": f"at {p}", "price_factor": p / 50} for p in PRICES]
INDEX = {"offer": "index", "structure": "index", "max_mw": 10}
FIXED = {"offer": "fixed", "price": 60, "max_mw": 10}


def under_risk(*offers: dict[str, Any], scenarios: list[dict[str, Any]] | None = None, risk: dict[str, Any] | None = None, **model: Any) -> dict[str, Any]:
    return {**one_hour(*offers, site={"market_price": 50, **model.pop("site", {})}, **model), RISK: [{"risk": "R", "cvar_level": 0.75, **(risk or {})}], CASES: STATED if scenarios is None else scenarios}


def risk_of(model: dict[str, Any], **options: Any) -> dict[str, Any]:
    result = solve(model, **options)
    found = result["procurement"]["risk"]
    assert found, [n for n in result["runMeta"].get("notes", []) if "risk" in str(n)]
    return found


def mw(mix: dict[str, Any]) -> dict[str, float]:
    return {o["offer"]: o["mw"] for o in mix["offers"]}


def test_a_fixed_contract_has_no_spread_an_index_one_all_of_it_and_a_cap_cuts_the_dear_scenarios() -> None:
    """2 MW fixed at 60, 3 MW index + 1, 5 MW with a cap of 45 and a premium of 2, all in force. The worst half is the mean of 50 and 80."""
    offers = [{"offer": "fixed", "price": 60, "max_mw": 2, "signed": "yes"}, {**INDEX, "margin": 1, "max_mw": 3, "signed": "yes"}, {"offer": "cap", "structure": "cap", "cap_price": 45, "premium": 2, "max_mw": 5, "signed": "yes"}]
    found = risk_of(under_risk(*offers, risk={"cvar_level": 0.5}))
    by = {o["offer"]: o for o in found["offers"]}
    close([by["fixed"][k] for k in ("planned", "expected", "cvar", "best", "worst")], [120 * H] * 5)
    close([by["index"][k] for k in ("planned", "expected", "cvar", "best", "worst")], [v * 3 * H for v in (51, 51, 66, 31, 81)])
    close([by["cap"][k] for k in ("planned", "expected", "cvar", "best", "worst")], [v * 5 * H for v in (47, (32 + 42 + 47 + 47) / 4, 47, 32, 47)])
    costs = [(120 + 3 * (p + 1) + 5 * (min(p, 45) + 2)) * H for p in PRICES]
    close([s["cost"] for s in found["scenarios"]], costs)
    close([found["plan"][k] for k in ("expected", "cvar", "best", "worst")], [np.mean(costs), np.mean(costs[2:]), costs[0], costs[3]])
    assert found["mixes"] == [] and found["stated"] == ["at 30", "at 40", "at 50", "at 80"]


def test_cvar_by_hand() -> None:
    """Of 4 scenarios at 0.6 the tail is 1.6 of them: the worst and 0.6 of the next."""
    close(empirical_cvar(np.array([10.0, 40.0, 20.0, 30.0]), 0.6), (40 + 0.6 * 30) / 1.6)
    close(empirical_cvar(np.array([10.0, 40.0, 20.0, 30.0]), 0.0), 25)


def test_more_weight_on_risk_moves_the_mix_from_index_to_fixed() -> None:
    """A MW of index costs 50 + 30 x weight, a fixed one 60: they change at 1/3. A CVaR of 700 an hour needs 5 MW of each; 590 cannot be had."""
    found = risk_of(under_risk(INDEX, FIXED, risk={"risk_weight": "0, 0.3, 0.4, 1", "cvar_most": f"{700 * H}, {590 * H}"}))
    assert [[round(v, 4) for v in mw(m).values()] for m in found["mixes"][:5]] == [[10, 0], [10, 0], [0, 10], [0, 10], [5, 5]]
    close([m["expected"] for m in found["mixes"][:5]], [v * H for v in (500, 500, 600, 600, 550)])
    close([m["cvar"] for m in found["mixes"][:5]], [v * H for v in (800, 800, 600, 600, 700)])
    last = found["mixes"][5]
    assert last["offers"] == [] and "The lowest that can be reached is 5.256e+06" in last["reason"]
    close([found["plan"]["expected"], found["plan"]["cvar"]], [500 * H, 800 * H])


@pytest.mark.parametrize(("offers", "most", "want"), [
    ([{**FIXED, "min_mw": 7}], 700, {"index": 5, "fixed": 7}), ([{**FIXED, "lot_mw": 3, "take_share": 1}], 700, {"index": 4, "fixed": 6}),
    ([{**FIXED, "choose_one": "deal"}, {"offer": "short", "price": 58, "max_mw": 5, "choose_one": "deal"}], 660, {"index": 3, "fixed": 7, "short": 0}),
    ([{**FIXED, "signed": "yes", "max_mw": 2}, {"offer": "short", "price": 62, "max_mw": 5}], 700, {"index": 8 - 60 / 18, "fixed": 2, "short": 60 / 18}),
])
def test_what_holds_in_the_plan_holds_in_a_mix(offers: list[dict[str, Any]], most: float, want: dict[str, float]) -> None:
    """Least size (7 MW are signed and 5 taken, for nothing is paid for the rest), whole lots that are paid for whole, a group (without it 5 MW of the short one and 1.5 of the other), and a contract in force."""
    found = risk_of(under_risk(INDEX, *offers, risk={"cvar_most": most * H}))
    assert {k: round(v, 4) for k, v in mw(found["mixes"][0]).items()} == {k: round(v, 4) for k, v in want.items()}


def test_a_target_and_take_or_pay_hold_in_a_mix_and_the_plan_stays() -> None:
    """Half of the power is renewable. The wind is fixed at 65 and paid for whole; the other fixed one is 60. With all weight on risk: 5 MW of each."""
    wind = {"offer": "wind", "price": 65, "max_mw": 10, "renewable": "yes", "take_share": 1}
    model = under_risk(INDEX, FIXED, wind, risk={"risk_weight": 1}, **{TARGETS: [{"target": "half", "share": 0.5, "matching": "year"}]})
    result = solve(model)
    found = result["procurement"]["risk"]
    assert {k: round(v, 4) for k, v in mw(found["mixes"][0]).items()} == {"index": 0, "fixed": 5, "wind": 5}
    close([found["mixes"][0]["cvar"], found["plan"]["expected"]], [625 * H, 575 * H])
    plain = solve({k: v for k, v in model.items() if k not in (RISK, CASES)})
    close([site_of(result)["total"], *(o["mw"] for o in site_of(result)["offers"])], [site_of(plain)["total"], *(o["mw"] for o in site_of(plain)["offers"])])
    close(result["runMeta"]["totalCost"], plain["runMeta"]["totalCost"])


def test_own_solar_a_group_a_target_and_a_tariff_together() -> None:
    """2 MW of own solar leave 8 MW to buy, and half of the load is renewable, so at least 3 MW are wind. The other 5 are index at 50. With all weight on risk
    they are of one contract of the group: 4 MW at 58 and one more of wind cost 492, 5 MW at 60 would cost 495, and both of the group 487. The tariff of 90 is never used."""
    offers = [INDEX, {**FIXED, "choose_one": "deal"}, {"offer": "short", "price": 58, "max_mw": 4, "choose_one": "deal"}, {"offer": "wind", "price": 65, "max_mw": 10, "renewable": "yes", "take_share": 1}]
    roof = {"name": "roof", "bus": "b", "carrier": "solar", "p_nom": 2, "renewable": "yes"}
    found = risk_of(under_risk(*offers, risk={"risk_weight": "0, 1"}, tariff=[{**TARIFF, "price": 90}], generators=[roof], **{TARGETS: [{"target": "half", "share": 0.5, "matching": "year"}]}))
    assert [{k: round(v, 4) for k, v in mw(m).items()} for m in found["mixes"]] == [{"index": 5, "fixed": 0, "short": 0, "wind": 3}, {"index": 0, "fixed": 0, "short": 4, "wind": 4}]
    close([found["mixes"][0][k] for k in ("expected", "cvar")], [(195 + 250) * H, (195 + 400) * H])
    close([found["mixes"][1][k] for k in ("expected", "cvar")], [492 * H] * 2)


def test_a_settled_contract_hedges_and_can_be_sold() -> None:
    """Power at the market price, and a contract for the difference at 60: each MW takes one from the spread. Sold at 60 it earns 60 - price."""
    found = risk_of(under_risk({**INDEX, "signed": "yes"}, {**FIXED, "offer": "swap", "kind": "settled"}, risk={"risk_weight": "0, 1"}))
    assert [round(mw(m)["swap"], 4) for m in found["mixes"]] == [0, 10]
    close([found["mixes"][1]["expected"], found["mixes"][1]["best"]], [600 * H] * 2)
    result = solve(under_risk({**INDEX, "signed": "yes"}, {**FIXED, "offer": "sold", "kind": "settled", "side": "sell"}, risk={"risk_weight": 1}))
    close([site_of(result)["offers"][1]["mw"], site_of(result)["total"]], [10, 400 * H])
    found = result["procurement"]["risk"]
    close([found["plan"]["expected"], found["plan"]["worst"]], [400 * H, (1600 - 600) * H])
    assert round(mw(found["mixes"][0])["sold"], 4) == 0


def test_load_and_output_that_differ_are_balanced_at_the_tariff() -> None:
    """A PPA of 4 MW at 40, tariff 50. Load 20 % higher: + 2 MW. Output 50 % lower: 2 MW are bought and not paid for. Load at a quarter: 2.5 MW, the PPA gives 4, so 1.5 MW are lost."""
    offer = {"offer": "ppa", "price": 40, "max_mw": 4, "signed": "yes", "profile": "one"}
    cases = [{"scenario": "load", "load_factor": 1.2}, {"scenario": "calm", "volume_factor": 0.5}, {"scenario": "idle", "load_factor": 0.25}, {"scenario": "both", "load_factor": 1.2, "volume_factor": 0.5}]
    found = risk_of(under_risk(offer, tariff=[TARIFF], scenarios=cases, **{SERIES: [{"snapshot": "2030-01-01T00:00:00", "one": 1}]}))
    close([s["cost"] for s in found["scenarios"]], [v * H for v in (160 + 400, 80 + 400, 160, 80 + 500)])
    assert any("lost" in n or "energy price of the tariff" in n for n in found["notes"])


def four_days() -> dict[str, Any]:
    """Two days of four steps; the second is dearer. All power at the market price."""
    times = [f"2030-01-0{d}T{h:02d}:00:00" for d in (1, 2) for h in (0, 6, 12, 18)]
    return {**under_risk({**INDEX, "signed": "yes"}, scenarios=[], site={"market_price": "spot"}),
            "snapshots": [{"snapshot": t, "objective": H / 8, "generators": H / 8, "stores": 6} for t in times],
            SERIES: [{"snapshot": t, "spot": p} for t, p in zip(times, (20, 40, 60, 40, 60, 80, 100, 80), strict=True)]}


def test_the_same_seed_gives_the_same_scenarios_and_a_drawn_day_keeps_its_hours() -> None:
    """A scenario has two days of 40 or 80 on average: 400, 600 or 800 an hour for 10 MW. The level moves them all."""
    def drawn(**risk: Any) -> list[float]:
        return [s["cost"] / H for s in risk_of({**four_days(), RISK: [{"risk": "R", "cvar_level": 0.5, "scenarios": 4, **risk}]})["scenarios"]]

    plain = drawn()
    assert {round(c) for c in plain} <= {400, 600, 800} and len(set(plain)) > 1 and len(plain) == 4
    assert drawn(seed=7) == plain
    wide = drawn(price_spread=0.3)
    assert wide != plain and drawn(price_spread=0.3) == wide


def test_drawn_days_bring_their_load_too() -> None:
    """With the whole day drawn, a scenario is a count of the two days: 10 MW x 40 and 4 MW x 80 an hour."""
    model = {**four_days(), RISK: [{"risk": "R", "cvar_level": 0.5, "scenarios": 4, "draws": "all"}]}
    model["loads-p_set"] = [{"snapshot": s["snapshot"], "L": 10 if i < 4 else 4} for i, s in enumerate(model["snapshots"])]
    found = {round(s["cost"] / H) for s in risk_of(model)["scenarios"]}
    assert found <= {400, 360, 320} and len(found) > 1


def test_two_years_count_with_their_present_value() -> None:
    """Index power in 2030 and 2031 at 50; 5 % discount: a price 60 % higher costs 60 % more in both."""
    result = solve(under_risk({**INDEX, "signed": "yes"}, risk={"cvar_level": 0.75}), **over_years(2030, 2031, rate=0.05))
    total, found = result["procurement"]["total"], result["procurement"]["risk"]
    close([found["plan"]["expected"], found["plan"]["cvar"]], [total, 1.6 * total])


@pytest.mark.parametrize(("change", "said"), [
    ({RISK: [{"risk": "R"}]}, "cvar_level is missing"), ({RISK: [{"risk": "R", "cvar_level": 1}]}, "it must be below 1"), ({RISK: []}, "RAGNAROK_BuyRisk has no row"),
    ({RISK: [{"risk": "R", "cvar_level": 0.9}], CASES: []}, "there are no scenarios"), ({RISK: [{"risk": "R", "cvar_level": 0.9, "seed": 3}]}, "seed is entered, and no scenarios are drawn"),
    ({RISK: [{"risk": "R", "cvar_level": 0.9, "risk_weight": "0.5, 2"}]}, "risk_weight is '0.5, 2'"), ({CASES: [{"scenario": "a", "price_factor": "x"}]}, "price_factor is 'x'"),
    ({CASES: [{"scenario": "a", "load_factor": 2}]}, "has neither"),
])
def test_what_is_missing_or_wrong_is_named(change: dict[str, Any], said: str) -> None:
    model = {**under_risk({**FIXED, "signed": "yes"}), **change}
    del model["RAGNAROK_BuySites"][0]["market_price"]
    assert said in refused(model)


def test_rows_that_are_not_active_are_left_out_and_said() -> None:
    result = solve(under_risk(INDEX, {**FIXED, "price": 10, "active": "no"}, risk={"active": "no"}, scenarios=[]))
    close(site_of(result)["total"], 500 * H)
    assert result["procurement"]["risk"] is None and any("active is no: fixed, R." in n for n in result["procurement"]["notes"])
    assert "neither yes nor no" in refused(under_risk({**INDEX, "active": "maybe"}))
