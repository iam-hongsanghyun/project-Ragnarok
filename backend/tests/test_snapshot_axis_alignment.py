"""Every temporal sheet must align to the model's ONE shared snapshot axis.

`_apply_ts_sheet` reindexes each series onto `network.snapshots`, which drops rows
whose label is off the axis and leaves the uncovered snapshots undefined. The solve
reports NEITHER: a `loads-p_set` covering half the window returns "Optimal" with
the missing hours dispatched as ZERO demand, so the run produces a plausible wrong
answer. A row-count comparison cannot catch it — a sheet can have exactly the right
number of rows and still be for the wrong year.
"""
from __future__ import annotations

from typing import Any

from backend.app.core.session.payloads import RunPayload
from backend.pypsa.network.validators import validate_model

SNAPS = [f"2030-01-01T{h:02d}:00:00" for h in range(4)]


def _model(ts_rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    return {
        "buses": [{"name": "b"}],
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [
            {"name": "g", "bus": "b", "p_nom": 500.0, "marginal_cost": 10.0, "carrier": "gas"}
        ],
        "carriers": [{"name": "gas"}],
        "loads-p_set": ts_rows,
    }


def _report(ts_rows: list[dict[str, Any]]) -> dict[str, Any]:
    return validate_model(
        RunPayload(model=_model(ts_rows), scenario={"discountRate": 0.05}, options={})
    )


def _for_sheet(messages: list[str]) -> list[str]:
    return [m for m in messages if "loads-p_set" in m]


def test_uncovered_snapshots_are_an_error_not_a_silent_zero() -> None:
    report = _report([{"snapshot": SNAPS[0], "L": 10.0}, {"snapshot": SNAPS[1], "L": 20.0}])
    errors = _for_sheet(report["errors"])
    assert report["valid"] is False
    assert any("2 of 4 snapshots have no row" in e for e in errors), errors
    # The message has to name the consequence — the run looks Optimal either way.
    assert any("ZERO" in e for e in errors), errors


def test_off_axis_labels_are_reported_as_dropped() -> None:
    report = _report(
        [{"snapshot": s, "L": 10.0} for s in SNAPS]
        + [{"snapshot": "2029-06-01T00:00:00", "L": 999.0}]
    )
    errors = _for_sheet(report["errors"])
    assert report["valid"] is False
    assert any("not in the `snapshots` sheet" in e and "DROPPED" in e for e in errors), errors
    assert any("2029-06-01" in e for e in errors), errors


def test_a_fully_aligned_sheet_is_clean() -> None:
    report = _report([{"snapshot": s, "L": 10.0} for s in SNAPS])
    assert _for_sheet(report["errors"]) == []
    assert _for_sheet(report["warnings"]) == []


def test_the_same_instant_spelled_differently_is_still_aligned() -> None:
    """`2030-01-01T00:00:00` and `2030-01-01 00:00:00` are the same snapshot.

    Comparing raw strings would flag every well-aligned sheet, since the snapshots
    sheet is ISO-`T` and a hand-made CSV usually is not.
    """
    report = _report([{"snapshot": s.replace("T", " "), "L": 10.0} for s in SNAPS])
    assert _for_sheet(report["errors"]) == []
    assert _for_sheet(report["warnings"]) == []


def test_a_right_sized_sheet_for_the_wrong_year_is_still_caught() -> None:
    """The case a row-count check is blind to: 4 rows, 4 snapshots, zero overlap."""
    wrong_year = [{"snapshot": s.replace("2030", "2029"), "L": 10.0} for s in SNAPS]
    report = _report(wrong_year)
    errors = _for_sheet(report["errors"])
    assert report["valid"] is False
    assert any("DROPPED" in e for e in errors), errors
    assert any("4 of 4 snapshots have no row" in e for e in errors), errors
    # The old count check would have said nothing at all.
    assert not any("Row count" in w for w in _for_sheet(report["warnings"]))


def test_non_datetime_labels_fall_back_to_the_count_check() -> None:
    """An integer/`now` axis has no comparable timestamp; keep the old behaviour."""
    model = _model([{"snapshot": "1", "L": 1.0}, {"snapshot": "2", "L": 2.0}])
    model["snapshots"] = [{"snapshot": "1"}, {"snapshot": "2"}, {"snapshot": "3"}]
    report = validate_model(
        RunPayload(model=model, scenario={"discountRate": 0.05}, options={})
    )
    msgs = _for_sheet(report["errors"]) + _for_sheet(report["warnings"])
    assert any("snapshots have no row" in m or "Row count" in m for m in msgs), msgs


def test_inflow_of_another_year_is_allowed_when_a_scenario_reads_it() -> None:
    """An inflow scenario with source year reads rows outside the time axis; the rows of any other year are still an error."""
    from backend.app.model.model_check.checks import check_model

    model = _model([{"snapshot": s, "L": 10.0} for s in SNAPS])
    model["storage_units"] = [{"name": "R", "bus": "b", "p_nom": 10.0, "max_hours": 100.0}]
    model["storage_units-inflow"] = [{"snapshot": s.replace("2030", y), "R": 1.0} for y in ("2028", "2029", "2030") for s in SNAPS]
    scenarios = [{"name": "dry", "source": "year", "year": 2028}, {"name": "wet", "source": "Year", "year": "2029"}]

    def off_axis(rows: list[dict[str, Any]]) -> tuple[list[str], bool]:
        stated = {**model, "RAGNAROK_InflowScenarios": rows}
        report = validate_model(RunPayload(model=stated, scenario={"discountRate": 0.05}, options={}))
        found = any(f["code"] == "snapshot_off_axis" for f in check_model(stated)["findings"])
        return [e for e in report["errors"] if "storage_units-inflow" in e], found

    assert off_axis(scenarios) == ([], False)
    (error,), warned = off_axis(scenarios[:1])
    assert "4 snapshot label(s)" in error and "2029-01-01" in error and warned
    assert off_axis([])[1]


def test_a_series_of_whole_numbers_is_built_as_floats() -> None:
    """An int64 column refuses the fractions that clustering and a scenario override write into it."""
    import pypsa

    from backend.pypsa.network.components import _apply_ts_sheet

    network = pypsa.Network(snapshots=SNAPS)
    network.add("Bus", "b")
    network.add("Load", "L", bus="b")
    _apply_ts_sheet(network, [{"snapshot": s, "L": 50 + i} for i, s in enumerate(SNAPS)], "loads", "p_set")
    series = network.components["loads"].dynamic["p_set"]
    assert series["L"].dtype == float
    series.loc[:, "L"] = series["L"] * 1.15  # what a stochastic override does
    assert series["L"].tolist() == [50 * 1.15, 51 * 1.15, 52 * 1.15, 53 * 1.15]
