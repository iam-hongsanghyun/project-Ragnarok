"""LT optimised as a stage of its own, and which instruments of a policy it sees. The cases are those of the baselines, solved by hand there."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.policy.support.policy_instruments import entries
from backend.market.structure.stages.market_baseline import decide_year
from backend.market.structure.stages.market_baseline.solve import Task, _Model
from backend.market.structure.stages.market_optimise import lt, notes, policy
from backend.market.structure.stages.market_optimise.lt import of_year
from backend.tests.market.structure.test_market_baseline import path, project, settings, step, system


def _builds(found: Tables) -> dict[tuple[str, str], float]:
    return {(r["subject"], r["time"]): r["quantity"] for r in found["decisions"] if r["kind"] == "build"}


def _long(first: int, last: int, said: str = "") -> Row:
    return step(first, said) | {"end": f"{last}-12-31"}


def test_a_year_gives_what_the_baseline_gives_whatever_was_decided_by_others() -> None:
    sheets = system()
    stale = [{"step": 2030, "actor": "entrant", "kind": "build", "subject": "new", "time": "2030", "quantity": 1, "unit": "MW"}]
    assert _builds(lt(sheets | {"decisions": stale}, step(2030), "yearly")) == pytest.approx({("new", "2030"): 50})
    assert _builds(lt(sheets, step(2030), "whole")) == pytest.approx({("new", "2030"): 50})
    with pytest.raises(ExchangeError, match="way is 'both'"):
        lt(sheets, step(2030), "both")


def test_a_step_of_several_years_decides_all_of_them() -> None:
    """20 MW a year may begin; use of 100 MW wants all 50 MW as soon as it can have them."""
    sheets = system(RAGNAROK_SimBuildLimits=[{"kind": "building", "applies_to": "new", "mw": 20}])
    want = {("new", "2030"): 20, ("new", "2031"): 20, ("new", "2032"): 10}
    for way in ("yearly", "whole"):
        found = lt(sheets, _long(2030, 2032), way)
        assert _builds(found) == pytest.approx(want)
        assert _builds({"decisions": of_year(found["decisions"], 2031)}) == pytest.approx({("new", "2031"): 20})


def test_a_long_step_knows_what_its_first_year_knows() -> None:
    """From 2031 on it is known that the use of 2033 is 10 MW. A step that covers 2030 and 2031 is decided before."""
    years = [(y, 100, None) for y in range(2030, 2035)] + [(2033, 10, 2031)]
    sheets = system(RAGNAROK_SimDemandPath=path(*years), RAGNAROK_SimBuildLimits=[{"kind": "building", "applies_to": "new", "mw": 20}])
    assert _builds(lt(sheets, _long(2030, 2031), "yearly")) == pytest.approx({("new", "2030"): 20, ("new", "2031"): 20})
    assert decide_year(sheets, 2031)[0] == {("build", "new", 2031): pytest.approx(10)}


def test_a_second_step_in_the_same_year_does_not_decide_again() -> None:
    sheets = system(RAGNAROK_SimProjects=[project("new", max_mw=80)])
    sheets["state_assets"] = [
        {"asset": "gas", "component": "generators", "actor": "G", "status": "running", "mw": 100},
        {"asset": "new", "component": "generators", "actor": "entrant", "status": "building", "mw": 50, "project": "new", "decided_year": 2030, "online_year": 2032},
    ]
    found = lt(sheets, step(2030), "yearly")
    assert _builds(found) == {}
    assert notes.read(found["state_memory"], "LT")[-1] == "Decided before in the same year and not again: new."


def _policy(*rows: tuple[str, Any, str]) -> list[Row]:
    return [{"policy": "P", "instrument": i, "applies_to": "all", "value": v, "unit": u} for i, v, u in rows]


def test_every_instrument_is_known_to_act_or_not() -> None:
    assert policy.covered() == set(entries())
    assert not set(policy.ACTS) & set(policy.WITHOUT)


def test_a_subsidy_and_a_carbon_price_move_the_plan_and_a_certificate_does_not() -> None:
    dear = system(RAGNAROK_SimProjects=[project("new", capex=11_000_000, co2=0)])  # a MW costs more a year than the 876,000 it saves
    assert _builds(lt(dear, step(2030), "yearly")) == {}
    helped = dear | {"RAGNAROK_SimPolicies": _policy(("investment_subsidy", 0.5, "0-1"))}
    assert _builds(lt(helped, step(2030, "P"), "yearly")) == pytest.approx({("new", "2030"): 50})
    priced = dear | {"RAGNAROK_SimPolicies": _policy(("carbon_price", 100, "currency/t")), "carriers": [{"name": "gas", "co2_emissions": 0.5}, {"name": "new", "co2_emissions": 0}]}
    assert _builds(lt(priced, step(2030, "P"), "yearly")) == pytest.approx({("new", "2030"): 50})
    paid = dear | {"RAGNAROK_SimPolicies": _policy(("rec_price", 500, "currency/MWh"), ("rec_weight", 1, "-"), ("rec_payer", "C", "actor"))}
    found = lt(paid, step(2030, "P"), "yearly")
    assert _builds(found) == {}
    assert any("rec_income does not act on an optimised LT" in n for n in notes.read(found["state_memory"]))
    assert policy.notes(helped, step(2030, "P"), "ST") == ["Policy: investment_subsidy change no running cost, so the optimised ST does not see them. The ledger settles what they pay."]


def test_what_a_policy_pays_is_left_out_when_the_user_says_so() -> None:
    sheets = system(RAGNAROK_SimPolicies=_policy(("investment_subsidy", 0.5, "0-1")), RAGNAROK_SimBaseline=settings(project_cost="no_policy"))
    assert any("project_cost is no_policy" in n for n in notes.read(lt(sheets, step(2030, "P"), "yearly")["state_memory"]))


def test_a_row_that_is_off_or_of_other_years_is_no_instrument_of_the_step() -> None:
    rows = _policy(("rec_price", 500, "currency/MWh"), ("carbon_price", 1, "currency/t"), ("investment_subsidy", 0.5, "0-1"))
    rows[0]["active"], rows[1]["from_year"] = "no", 2031
    assert policy.chosen(system(RAGNAROK_SimPolicies=rows), step(2030, "P")) == ["investment_subsidy"]
    assert policy.chosen(system(RAGNAROK_SimPolicies=rows), _long(2030, 2031, "P")) == ["carbon_price", "investment_subsidy"]


def test_the_optimised_lt_charges_what_the_dispatch_charges() -> None:
    """A price for the region of A, another for one plant, one left out, and a row that is off: the numbers of the same case in the dispatch, MT and ST."""
    price = {"policy": "P", "instrument": "carbon_price", "unit": "currency/t"}
    units = [{"name": n, "bus": b, "carrier": "coal", "owner": "G", "p_nom": 100, "marginal_cost": 10} for n, b in (("a", "A"), ("own", "A"), ("free", "A"), ("b", "B"))]
    sheets = system(generators=units, buses=[{"name": "A", "region": "RA"}, {"name": "B", "region": "RB"}], carriers=[{"name": "coal", "co2_emissions": 1.0}], RAGNAROK_SimPolicies=[
        {**price, "applies_to": "coal", "region": "RA", "leave_out": "free", "value": 30}, {**price, "applies_to": "own", "value": 70}, {**price, "applies_to": "all", "value": 99, "active": "no"}])
    sheets["RAGNAROK_SimMarket"].append({"name": "pasa_region_column", "value": "region"})
    charge = _Model(Task(sheets, 2030, [2030], "P")).parts[0].carbon
    assert charge.iloc[0][["a", "own", "free", "b"]].to_dict() == {"a": 30, "own": 70, "free": 0, "b": 0}
