"""The site of a buyer in a run, against bills worked out by hand. One bus; one hour that stands for a year of 8760 h unless the case needs a day."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.market.procurement.tables import OFFERS, SERIES, SITES, TARIFFS
from backend.run.engine.results import run_pypsa

H = 8760.0
SITE = {"site": "Plant", "buses": "b"}
SOLAR = {"name": "roof", "bus": "b", "carrier": "solar", "p_nom_extendable": True, "p_nom_max": 4, "capital_cost": 20 * H}
TARIFF = {"tariff": "T", "line": "energy", "part": "energy", "price": 50}


def one_hour(*offers: dict[str, Any], site: dict[str, Any] | None = None, tariff: list[dict[str, Any]] | None = None, **sheets: Any) -> dict[str, Any]:
    """A load of 10 MW in one hour that stands for the year."""
    return {
        "snapshots": [{"snapshot": "2030-01-01T00:00:00", "objective": H, "generators": H, "stores": H}], "buses": [{"name": "b"}], "carriers": [{"name": "solar"}],
        "loads": [{"name": "L", "bus": "b", "p_set": 10}], "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}], SITES: [{**SITE, **(site or {})}],
        **({OFFERS: [{"kind": "delivered", "structure": "fixed", **o} for o in offers]} if offers else {}), **({TARIFFS: tariff} if tariff else {}), **sheets,
    }


def solve(model: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    """Submission, guard and run, as the queue does them."""
    data = mh.run_submit({"model": model, "scenario": scenario or {"carbonPrice": 0.0}, "options": {"enableLoadShedding": False, "procurementConfig": {"enabled": True}, **options}})
    mh.run_guards(mh.RunContext(model=data["model"], options=data["options"]))
    return run_pypsa(data["model"], data["scenario"], data["options"])


def site_of(result: dict[str, Any]) -> dict[str, Any]:
    return result["procurement"]["sites"][0]


def lines(site: dict[str, Any]) -> dict[str, float]:
    return {f"{r['name']} {r['line']}": r["cost"] for r in site["bill"]}


def close(got: Any, want: Any) -> None:
    np.testing.assert_allclose(got, want, rtol=1e-6, atol=1e-3)


def refused(model: dict[str, Any], **options: Any) -> str:
    with pytest.raises(HTTPException) as caught:
        solve(model, **options)
    return str(caught.value.detail)


# ── each part alone ──────────────────────────────────────────────────────────

def test_the_cheaper_offer_is_taken_to_its_most_and_the_other_says_when() -> None:
    """B 40 x 6 MW, then A 55 x 4 MW. C at 60 would be taken at 55, the price that A sets."""
    result = solve(one_hour({"offer": "A", "price": 55, "max_mw": 20}, {"offer": "B", "price": 40, "max_mw": 6, "fixed_cost": 100}, {"offer": "C", "price": 60, "max_mw": 20}))
    site = site_of(result)
    a, b, c = site["offers"]
    close([a["mw"], b["mw"], c["mw"]], [4, 6, 0])
    close([b["energyMwh"], b["cost"]], [6 * H, 40 * 6 * H + 600])
    close(c["takenAt"], 55)
    assert a["takenAt"] is None and a["takenAtReason"]
    close([site["total"], site["billTotal"], result["runMeta"]["totalCost"]], [(4 * 55 + 6 * 40) * H + 600] * 3)
    assert site["equipment"] == [] and any("demand charge" in n for n in result["procurement"]["notes"])


def test_own_solar_alone_against_the_market_price() -> None:
    """Solar costs 20, an index offer 30 + 2. 4 MW of solar, 6 MW bought."""
    site = site_of(solve(one_hour({"offer": "spot", "structure": "index", "margin": 2, "max_mw": 10}, site={"market_price": 30}, generators=[SOLAR])))
    close([site["offers"][0]["mw"], site["equipment"][0]["size"], site["equipment"][0]["cost"]], [6, 4, 80 * H])
    close(site["total"], (4 * 20 + 6 * 32) * H)
    alone = site_of(solve(one_hour(generators=[{**SOLAR, "p_nom_max": 50}])))
    close(alone["total"], 200 * H)
    assert alone["offers"] == [] and alone["bill"] == []


def test_a_tariff_alone_with_a_fixed_part() -> None:
    """10 MW at 50, and 12 months at 1000. The fixed part is in the total of the run too."""
    result = solve(one_hour(tariff=[TARIFF, {"tariff": "T", "line": "meter", "part": "fixed", "price": 1000}]))
    assert {k: round(v) for k, v in lines(site_of(result)).items()} == {"T energy": round(500 * H), "T meter": 12_000}
    close([site_of(result)["total"], result["runMeta"]["totalCost"]], [500 * H + 12_000] * 2)


def test_a_surplus_is_sold_and_bought_power_is_not() -> None:
    """Solar of 15 MW that stands, load 10. 5 MW are sold at 60, above the tariff of 50: more than the own output is never sold."""
    site = site_of(solve(one_hour(site={"export_price": 60}, tariff=[TARIFF], generators=[{"name": "roof", "bus": "b", "carrier": "solar", "p_nom": 15}])))
    close([lines(site)["Plant sold"], lines(site)["T energy"]], [-60 * 15 * H, 50 * 10 * H])


# ── terms ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("offer", "market", "price"), [
    ({"structure": "floor", "price": 45, "premium": 1}, 30, 46), ({"structure": "cap", "cap_price": 25}, 30, 25), ({"structure": "collar", "price": 20, "cap_price": 40}, 30, 30),
])
def test_price_of_each_structure(offer: dict[str, Any], market: float, price: float) -> None:
    close(site_of(solve(one_hour({"offer": "A", "max_mw": 10, **offer}, site={"market_price": market})))["total"], 10 * price * H)


def test_take_or_pay_and_resale() -> None:
    """In force with 15 MW at 40, all of it paid. The load takes 10 MW; the rest brings half of the market price of 30."""
    row = {"offer": "A", "price": 40, "max_mw": 15, "signed": "yes", "take_share": 1}
    unused = site_of(solve(one_hour(row)))
    close([unused["offers"][0]["unusedMwh"], unused["total"]], [5 * H, 15 * 40 * H])
    sold = site_of(solve(one_hour({**row, "excess_share": 0.5}, site={"market_price": 30})))
    close([sold["offers"][0]["resoldMwh"], lines(sold)["A output sold on"], sold["total"]], [5 * H, -5 * 15 * H, (600 - 75) * H])


def test_a_settled_offer_is_money_only() -> None:
    """Market 60, strike 40: 3 MW bring 20 for each MWh. At 20 nobody signs: it would need 40 less."""
    spot = {"offer": "spot", "structure": "index", "max_mw": 20}
    good = site_of(solve(one_hour(spot, {"offer": "CfD", "kind": "settled", "price": 40, "max_mw": 3}, site={"market_price": 60})))
    close([good["offers"][1]["mw"], good["offers"][1]["settlement"], good["total"]], [3, -60 * H, (600 - 60) * H])
    bad = site_of(solve(one_hour(spot, {"offer": "CfD", "kind": "settled", "price": 40, "max_mw": 3}, site={"market_price": 20})))
    close([bad["offers"][1]["mw"], bad["offers"][1]["takenAt"]], [0, 20])


def test_least_power_and_whole_lots() -> None:
    """Lots of 4 MW at 40 beside a tariff of 50: three lots for 10 MW, for unused power costs nothing. An offer of at least 12 MW is dearer with its fixed cost."""
    site = site_of(solve(one_hour({"offer": "lots", "price": 40, "max_mw": 12, "lot_mw": 4}, {"offer": "big", "price": 39, "min_mw": 12, "max_mw": 20, "fixed_cost": 20 * H}, tariff=[TARIFF])))
    close([x["mw"] for x in site["offers"]], [12, 0])
    assert site["offers"][1]["takenAt"] is None and "whole numbers" in site["offers"][1]["takenAtReason"]


# ── what is refused, in the dry run and in the run ───────────────────────────

@pytest.mark.parametrize(("model", "said"), [
    (one_hour({"offer": "A", "max_mw": 5}), "'A': price is missing"),
    (one_hour({"offer": "A", "price": 5}), "'A': max_mw is missing"),
    (one_hour({"offer": "A", "structure": "index", "max_mw": 5}), "needs a market price, and the site 'Plant' has none"),
    (one_hour({"offer": "A", "price": 5, "max_mw": 5, "term_years": 10}), "term_years is entered (10), and several years is not available yet"),
    (one_hour({"offer": "A", "price": 5, "max_mw": 5, "margin": 1}), "margin is entered, and the structure fixed does not use it"),
    (one_hour({"offer": "A", "price": 5, "max_mw": 5, "profile": "wind"}), "profile 'wind' is no generator"),
    (one_hour({"offer": "A", "price": 5, "max_mw": 5, "site": "North"}), "the site 'North' is not in"),
    (one_hour(tariff=[{**TARIFF, "from_year": 2031}]), "from_year is entered (2031), and several years is not available yet"),
    (one_hour(tariff=[{**TARIFF, "hours": "8-20"}]), "no energy line holds at 2030-01-01"),
    (one_hour(tariff=[TARIFF, {**TARIFF, "tariff": "U"}]), "Enter the same choose_one for all of them"),
    (one_hour(), "nothing supplies it"),
    (one_hour(tariff=[TARIFF], site={"buses": "x"}), "'x' is not a bus"),
    (one_hour(tariff=[TARIFF], loads=[]), "no load stands on its buses"),
    (one_hour(tariff=[TARIFF], site={"market_price": "spot"}), "there is no series 'spot'"),
    (one_hour(tariff=[TARIFF], site={"price_run": "nowhere", "price_bus": "b"}), "there is no stored run 'nowhere'"),
])
def test_a_wrong_or_missing_value_is_named(model: dict[str, Any], said: str) -> None:
    assert said in refused(model)


def test_modes_that_do_not_fit_are_named_and_a_plain_run_is_not_touched() -> None:
    assert "rolling horizon" in refused(one_hour(tariff=[TARIFF]), rollingConfig={"enabled": True})
    plain = run_pypsa({**one_hour({"offer": "A"}), "generators": [{"name": "g", "bus": "b", "p_nom": 20, "marginal_cost": 7}]}, {}, {"enableLoadShedding": False})
    assert plain["procurement"] is None
    close(plain["runMeta"]["totalCost"], 70 * H)


# ── all of it, and a site out of a model ─────────────────────────────────────

def a_day() -> dict[str, Any]:
    """Four steps of 6 h for a day, each weighted so that the day is a year. Load 10 MW. Solar 1 in the third step. Night is cheap."""
    times = [f"2030-01-01T{h:02d}:00:00" for h in (0, 6, 12, 18)]
    w = H / 4
    return {
        **one_hour(
            {"offer": "base", "price": 45, "max_mw": 3, "signed": "yes", "take_share": 1}, {"offer": "dear", "price": 80, "max_mw": 9},
            site={"buses": "b, battery"}, tariff=[{"tariff": "T", "line": "night", "part": "energy", "price": 30, "hours": "22-5"}, {"tariff": "T", "line": "day", "part": "energy", "price": 70, "hours": "6-21"},
                                         {"tariff": "T", "line": "meter", "part": "fixed", "price": 500}],
        ),
        "snapshots": [{"snapshot": t, "objective": w, "generators": w, "stores": 6} for t in times],
        "generators": [{"name": "roof", "bus": "b", "carrier": "solar", "p_nom_extendable": True, "p_nom_max": 5, "capital_cost": 10 * w}],
        "generators-p_max_pu": [{"snapshot": t, "roof": v} for t, v in zip(times, (0, 0, 1, 0), strict=True)],
        "buses": [{"name": "b"}, {"name": "battery", "carrier": "battery"}],
        "links": [{"name": "charge", "bus0": "b", "bus1": "battery", "p_nom": 2}, {"name": "discharge", "bus0": "battery", "bus1": "b", "p_nom": 2}],
        "stores": [{"name": "cells", "bus": "battery", "e_nom": 12, "e_cyclic": True}],
    }


def test_solar_battery_two_offers_and_a_tariff() -> None:
    """Base 3 MW all day. Solar 5 MW at noon for 10 instead of 70. The battery moves 2 MW from the night to one step of the day.

    Tariff: night 7 + 2 MW at 30, day 7 + 2 + 7 - 2 MW at 70. ``dear`` at 80 would be taken at 70.
    """
    site, w = site_of(solve(a_day())), H / 4
    close([x["mw"] for x in site["offers"]], [3, 0])
    close(site["offers"][1]["takenAt"], 70)
    want = {"base energy": 3 * 45 * 4 * w, "T night": 9 * 30 * w, "T day": 14 * 70 * w, "T meter": 6000}
    assert {k: round(v, 3) for k, v in lines(site).items()} == pytest.approx(want)
    assert {x["name"]: round(x["size"], 6) for x in site["equipment"]} == {"roof": 5, "charge": 2, "discharge": 2, "cells": 12}
    close([site["equipmentTotal"], site["total"], site["demandMwh"]], [50 * w, sum(want.values()) + 50 * w, 10 * H])


def test_the_site_is_taken_out_of_a_model() -> None:
    """Three buses: the grid stays behind with its line; its wind is the profile of an offer; the battery bus comes along without being named."""
    model = a_day()
    model["buses"].append({"name": "grid"})
    model["lines"] = [{"name": "feeder", "bus0": "grid", "bus1": "b", "x": 0.1, "s_nom": 50}]
    model["generators"].append({"name": "wind", "bus": "grid", "p_nom": 90, "p_max_pu": 0.5})
    model[SITES][0]["buses"] = "b"
    model[OFFERS][0] |= {"profile": "wind", "max_mw": 6}
    result = solve(model)
    close([site_of(result)["offers"][0]["energyMwh"], site_of(result)["offers"][1]["mw"]], [3 * H, 0])
    notes = " ".join(result["notes"] if "notes" in result else result["narrative"])
    assert "2 of 3 buses" in notes and "left out" in notes and "feeder" in notes


def test_a_price_series_with_a_gap_is_refused() -> None:
    model = a_day()
    model[SITES][0]["market_price"] = "spot"
    model[OFFERS] = [{"offer": "A", "kind": "delivered", "structure": "index", "max_mw": 9}]
    model[SERIES] = [{"snapshot": r["snapshot"], "spot": None if i == 2 else 50} for i, r in enumerate(model["snapshots"])]
    assert "no value at 2030-01-01 12:00:00" in refused(model)
