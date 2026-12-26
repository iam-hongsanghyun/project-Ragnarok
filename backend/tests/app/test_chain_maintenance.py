"""Maintenance dates: the placement rule and the MILP against cases worked by hand, the limits, and a run that obeys the sheet."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.app.outages import maintenance as mt
from backend.market.structure.stages.chain import settings as chain_settings
from backend.app.outages import maintenance_schedule as ms
from backend.app.outages import pasa
from backend.run.engine.network import build_network

D0 = pd.Timestamp("2030-01-01")


def _weeks(loads: list[float], units: list[dict[str, Any]], **sheets: Any) -> dict[str, Any]:
    """One load level per week, on 6 h steps."""
    stamps = pd.date_range(D0, periods=28 * len(loads), freq="6h")
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": c} for c in ("gas", "solar")],
        "snapshots": [{"snapshot": s.isoformat()} for s in stamps],
        "loads": [{"name": "L", "bus": "b", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": s.isoformat(), "L": loads[i // 28]} for i, s in enumerate(stamps)],
        "generators": [{"name": "rest", "bus": "b", "carrier": "gas", "p_nom": 1000.0, "marginal_cost": 100.0}]
        + [{"bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0, "maintainable": True, "maintenance_duration": 168.0, **u} for u in units],
        **sheets,
    }


def _make(model: dict[str, Any], **values: Any) -> dict[str, Any]:
    return mt.make(model, chain_settings.to_settings(chain_settings.clean(values)))


def _dates(plan: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    for r in plan["rows"]:
        if r["start"]:
            out.setdefault(r["name"], []).append((r["start"], r["end"]))
    return out


WEEK = [("2030-01-01", "2030-01-07"), ("2030-01-08", "2030-01-14"), ("2030-01-15", "2030-01-21"), ("2030-01-22", "2030-01-28")]


@pytest.mark.parametrize("method", ["rule", "exact"])
def test_two_equal_units_take_one_low_week_each(method: str) -> None:
    plan = _make(_weeks([500, 300, 500, 310], [{"name": "A"}, {"name": "B"}]), placeMethod=method)
    assert sorted(_dates(plan).values()) == [[WEEK[1]], [WEEK[3]]]  # together in week 2 they would reach 500 as well as one at 410
    assert (plan["peakBefore"], plan["peakAfter"], plan["placed"], plan["method"]) == (500, 500, 2, method)


def test_length_number_and_share_of_each_unit() -> None:
    """Three days twice, half of 100 MW, next to a full week of 200 MW."""
    plan = _make(_weeks([300, 500, 320], [
        {"name": "big", "p_nom": 200.0},
        {"name": "half", "maintenance_duration": 60.0, "maintenance_events": 2, "maintenance_pu": 0.5},
    ]))
    dates = _dates(plan)
    assert dates["big"] == [WEEK[0]]
    assert dates["half"] == [("2030-01-15", "2030-01-17"), ("2030-01-18", "2030-01-20")]  # 60 h are three days
    assert {r["share_out"] for r in plan["rows"] if r["name"] == "half"} == {0.5}
    assert plan["peakAfter"] == 500


def test_nothing_is_placed_without_a_need_and_a_night_is_not_maintenance() -> None:
    model = _weeks([300, 500], [{"name": "idle", "maintainable": False}, {"name": "PV", "carrier": "solar", "maintainable": False}, {"name": "short", "maintainable": False}])
    model["generators-p_max_pu"] = [
        {"snapshot": r["snapshot"], "PV": 0.0 if 4 <= i < 40 else 1.0, "short": 0.0 if 4 <= i < 7 else 1.0} for i, r in enumerate(model["snapshots"])
    ]
    plan = _make(model)
    assert plan["rows"] == [] and plan["units"] == []  # a week without sun and an 18 h zero run


def test_an_outage_in_the_series_is_used_and_a_column_overrules_it() -> None:
    model = _weeks([300, 500, 500], [{"name": "A"}, {"name": "B"}])
    model["generators-p_max_pu"] = [{"snapshot": r["snapshot"], "A": 0.0 if 28 <= i < 56 else 1.0} for i, r in enumerate(model["snapshots"])]
    plan = _make(model)
    a, b = plan["units"]
    assert (a["class"], a["outages"]) == ("series", []) and "168 h" in a["reason"] and "not used" in a["reason"]
    assert plan["peakBefore"] == 600 and b["class"] == "place"  # A is missing in week 2
    assert [r for r in plan["rows"] if r["name"] == "A"] == [{"component": "generators", "name": "A", "start": None, "end": None, "share_out": 1.0, "source": "series"}]
    model["generators"][1]["maintenance_source"] = "place"
    assert _make(model)["units"][0]["class"] == "place"
    model["generators"][1]["maintenance_source"] = "none"
    plan = _make(model)
    assert plan["units"][0]["class"] == "none" and plan["peakBefore"] == 500
    assert _make(model, zeroRunHours=200)["units"][0]["class"] == "none"


def test_typed_rows_stay_and_the_rest_goes_around_them() -> None:
    typed = {"component": "generators", "name": "A", "start": "2030-01-08", "end": "2030-01-14"}
    model = _weeks([500, 300, 500, 310], [{"name": "A"}, {"name": "B"}], **{ms.SHEET: [typed]})
    plan = _make(model)
    assert _dates(plan) == {"A": [WEEK[1]], "B": [WEEK[3]]}
    # Placing again replaces the placed row and keeps the typed one.
    model[ms.SHEET] = plan["rows"]
    assert _dates(_make(model)) == _dates(plan)


# ── limits ───────────────────────────────────────────────────────────────────


def _rules(*rows: dict[str, Any]) -> dict[str, Any]:
    return {mt.RULES_SHEET: list(rows)}


FLAT = [300.0, 300.0, 300.0, 300.0]


def test_periods_and_gap() -> None:
    units = [{"name": "A", "maintenance_events": 2}]
    low = [300, 310, 500, 320]
    assert _dates(_make(_weeks(low, units)))["A"] == [WEEK[0], WEEK[1]]
    assert _dates(_make(_weeks(low, units, **_rules({"rule": "gap", "min_days": 7}))))["A"] == [WEEK[0], WEEK[3]]
    assert _dates(_make(_weeks(low, units, **_rules({"rule": "excluded", "start": "01-01", "end": "01-07"}))))["A"] == [WEEK[1], WEEK[3]]
    allowed = _rules({"rule": "allowed", "column": "name", "values": "A", "start": "2030-01-08", "end": "2030-01-21"})
    assert _dates(_make(_weeks(low, units, **allowed)))["A"] == [WEEK[1], WEEK[2]]


@pytest.mark.parametrize("rule", [
    {"rule": "group", "per": "site", "max_units": 1}, {"rule": "crew", "column": "site", "values": "s", "max_units": 1}, {"rule": "crew", "max_mw": 150},
])
@pytest.mark.parametrize("method", ["rule", "exact"])
def test_units_of_one_site_are_never_out_together(rule: dict[str, Any], method: str) -> None:
    """Weeks 2 and 3 have so little load that both units would go there at once."""
    units = [{"name": "A", "site": "s", "maintenance_duration": 336.0}, {"name": "B", "site": "s", "maintenance_duration": 336.0}]
    loads = [500, 100, 100, 490]
    free = _dates(_make(_weeks(loads, units), placeMethod="rule"))
    assert free["A"] == free["B"] == [("2030-01-08", "2030-01-21")]
    kept = _dates(_make(_weeks(loads, units, **_rules(rule)), placeMethod=method))
    (a,), (b,) = kept["A"], kept["B"]
    assert a[1] < b[0] or b[1] < a[0]


def test_a_typed_outage_uses_up_the_crew_and_a_broken_limit_is_said() -> None:
    typed = {"component": "generators", "name": "A", "start": "2030-01-01", "end": "2030-01-07"}
    units, crew = [{"name": "A"}, {"name": "B"}], {"rule": "crew", "max_units": 1}
    sheets = {ms.SHEET: [typed], **_rules(crew)}
    assert _dates(_make(_weeks([100, 300, 500], units)))["B"] == [WEEK[0]]
    plan = _make(_weeks([100, 300, 500], units, **sheets))
    assert _dates(plan)["B"] == [WEEK[1]] and plan["notes"] == []
    sheets[ms.SHEET] = [typed, {**typed, "name": "rest"}]
    plan = _make(_weeks([100, 300, 500], units, **sheets))
    assert "break the crew limit (1 unit(s)) on 7 day(s), first 2030-01-01" in plan["notes"][0] and _dates(plan)["B"] == [WEEK[1]]


def test_the_exact_method_finds_what_the_rule_cannot() -> None:
    """Three weeks, one unit at a time. A (1 week) prefers the low middle week; then B (2 weeks) has no place."""
    units = [{"name": "A", "p_nom": 300.0}, {"name": "B", "maintenance_duration": 336.0}]
    # Equal choice of starts for both, so that the larger A goes first.
    rules = _rules({"rule": "crew", "max_units": 1}, {"rule": "allowed", "column": "name", "values": "A", "start": "2030-01-01", "end": "2030-01-14"})
    plan = _make(_weeks([500, 100, 500], units, **rules))
    assert plan["method"] == "exact" and "exact method" in plan["notes"][0]
    assert _dates(plan) == {"A": [WEEK[0]], "B": [("2030-01-08", "2030-01-21")]}


def test_what_does_not_fit_is_named_with_the_limit_that_stops_it() -> None:
    crew, period = {"rule": "crew", "max_units": 1}, {"rule": "excluded", "start": "01-15", "end": "01-28"}
    units = [{"name": n} for n in ("A", "B", "C")]
    with pytest.raises(HTTPException) as err:
        _make(_weeks(FLAT, units, **_rules(crew, period)))
    text = err.value.detail
    assert "cannot be placed for" in text and text.count("7 days") == 1
    assert "crew limit (1 unit(s))" in text and "excluded period 01-15 to 01-28" in text
    with pytest.raises(HTTPException, match="No single limit is the cause"):
        _make(_weeks(FLAT, units, **_rules(crew, {"rule": "crew", "max_mw": 100}, period, {"rule": "excluded", "start": "01-15", "end": "01-27"})))
    with pytest.raises(HTTPException, match=r"longer than the 28 days of the model: A \(42 days\)"):
        _make(_weeks(FLAT, [{"name": "A", "maintenance_duration": 1000.0}]))


@pytest.mark.parametrize("row,text", [
    ({"rule": "crews"}, "rule must be one of"), ({"rule": "crew"}, "needs max_units or max_mw"), ({"rule": "gap"}, "needs min_days"),
    ({"rule": "crew", "max_units": 1, "column": "name", "values": "X"}, "finds no unit"), ({"rule": "crew", "max_units": 1, "column": "name"}, "both column and values"),
    ({"rule": "allowed", "start": "13-01", "end": "12-01"}, "not a day"), ({"rule": "excluded", "start": "01-01"}, "needs start and end"),
    ({"rule": "crew", "max_units": 1, "per": "site"}, "no unit has a value"),
])
def test_a_rule_that_cannot_be_read_is_refused(row: dict[str, Any], text: str) -> None:
    with pytest.raises(HTTPException, match=text):
        _make(_weeks(FLAT, [{"name": "A"}], **_rules(row)))


def test_the_rule_against_the_milp_on_random_systems() -> None:
    """Never better than the proven optimum, and on a system with room equal to it."""
    rng = np.random.default_rng(7)
    for _ in range(5):
        stress = rng.uniform(300, 600, 40)
        units = [pasa.Unit(str(i), float(rng.uniform(50, 150)), int(rng.integers(3, 10)), 1, np.ones(40, dtype=bool)) for i in range(5)]
        p = pasa.Problem(stress, units, [pasa.Limit(tuple(range(5)), np.full(40, 2.0), np.full(40, np.inf))])
        rule, exact = pasa.place_by_rule(p), pasa.place_exactly(p, 30)
        assert rule is not None and pasa.peak(p, rule) >= pasa.peak(p, exact) - 1e-6
        for starts in (rule, exact):
            out = sum(np.isin(np.arange(40), np.arange(s[0], s[0] + u.days)).astype(int) for s, u in zip(starts, units))
            assert out.max() <= 2 and all(s[0] + u.days <= 40 for s, u in zip(starts, units))


# ── runs obey the sheet ──────────────────────────────────────────────────────


def test_a_run_takes_the_unit_out_on_its_dates_and_places_nothing_itself() -> None:
    model = _weeks([300, 500], [{"name": "A", "p_min_pu": 0.4}, {"name": "B"}], **{ms.SHEET: [
        {"component": "generators", "name": "A", "start": "2030-01-02", "end": "2030-01-02", "share_out": 0.5},
        {"component": "generators", "name": "A", "start": "2030-01-05T03:00:00", "end": "2030-01-05T06:00:00"},
        {"component": "generators", "name": "gone", "start": "2030-01-02", "end": "2030-01-02"},
    ]})
    n, notes = build_network(model, {"discountRate": 0.0}, {"snapshotCount": 56})
    top, low = n.generators_t.p_max_pu["A"], n.generators_t.p_min_pu["A"]
    assert top.loc["2030-01-02"].tolist() == [0.5] * 4 and top.loc["2030-01-01"].tolist() == [1.0] * 4
    assert top.loc["2030-01-05"].tolist() == [0.5, 1.0, 1.0, 1.0]  # three of the first six hours
    assert low.loc["2030-01-02"].tolist() == [0.2] * 4
    assert not n.generators.at["A", "maintainable"] and n.generators.at["B", "maintainable"]
    assert any("generators gone" in x for x in notes) and any("1 unit(s) are out" in x for x in notes)


@pytest.mark.parametrize("row,text", [
    ({"start": "2030-01-05", "end": "2030-01-02"}, "end is before the start"), ({"start": "soon", "end": "2030-01-02"}, "not a date"),
    ({"start": "2030-01-05"}, "both a start and an end"), ({"share_out": 2}, "share_out"), ({"component": "generator"}, "component that is one of"),
])
def test_a_row_that_cannot_be_obeyed_stops_the_run(row: dict[str, Any], text: str) -> None:
    model = _weeks([300], [{"name": "A"}], **{ms.SHEET: [{"component": "generators", "name": "A", **row}]})
    with pytest.raises(HTTPException, match=text):
        build_network(model, {"discountRate": 0.0}, {})


def test_an_electrolyser_and_an_interconnector_take_no_capacity_away() -> None:
    model = _weeks([300, 310], [])
    model["buses"] += [{"name": "c"}, {"name": "h2", "carrier": "H2"}]
    link = {"carrier": "gas", "p_nom": 100.0, "maintainable": True, "maintenance_duration": 24.0}
    model["links"] = [{"name": "line", "bus0": "b", "bus1": "c", **link}, {"name": "ely", "bus0": "b", "bus1": "h2", **link},
                      {"name": "turbine", "bus0": "h2", "bus1": "b", "efficiency": 0.5, **link}]
    assert {u["name"]: u["mw"] for u in _make(model)["units"]} == {"line": 0, "ely": 0, "turbine": 50}
