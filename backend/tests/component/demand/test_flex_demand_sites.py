"""Flexible demand in space (F3): one demand served at several sites, alone and together with shift, reduce and serve.

Two buses with a price each. The price at ``b`` is ``PRICES`` (10, 60, 90, 40), the one at ``c`` is given by the case.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.component.demand.ev import fleet
from backend.component.demand.flexible import flex
from backend.run.engine.network import build_network
from backend.tests._technology_values import EV_FLEET
from backend.tests.component.demand.test_flex_demand import CUT, JOB, MOVE, PRICES, SNAPS, _model
from backend.tests.component.demand.test_flex_demand_time import _resource, _run, _series

HERE = {"name": "here", "kind": "site", "load": "L", "bus": "b", "p_max_mw": 80}
THERE = {"name": "there", "kind": "site", "load": "L", "bus": "c", "p_max_mw": 60}


def _two(*resources: dict[str, Any], price: float = 40.0, load: float = 100.0, **sheets: Any) -> dict[str, Any]:
    """Buses ``b`` and ``c`` without a line, a generator that can serve everything at each, the load at ``b``."""
    m = _model(*resources, load=[load] * len(SNAPS), **sheets)
    m["buses"].append({"name": "c"})
    m["generators"].append({**m["generators"][0], "name": "H", "bus": "c", "marginal_cost": price})
    return m


def _total(result: dict[str, Any]) -> float:
    return sum(c["value"] for c in result["costBreakdown"])


def _drawn(result: dict[str, Any], site: str) -> list[float]:
    return _series(result, "links-p0", f"flexsite_{site}")


# ── solved by hand ──────────────────────────────────────────────────────────────────

def test_two_sites_share_the_demand_by_price_loss_and_cost() -> None:
    """A MWh served at c takes 1.25 MWh at 40 + 2, so 52.5. That beats b only at 60 and 90. Limits: 80 MW at b, 60 / 1.25 = 48 MW served at c."""
    got = _run(_two(HERE, {**THERE, "factor": 1.25, "cost": 2}))
    assert _drawn(got, "here") == [80, 52, 52, 80] and _drawn(got, "there") == [25, 60, 60, 25]
    there = _resource(got, "there")
    assert (there["place"], there["serves"], there["energyMWh"], there["servedMWh"], there["cost"]) == ("c", "L", 170, 136, 340)
    assert _total(got) == pytest.approx(80 * 10 + 52 * 60 + 52 * 90 + 80 * 40 + 170 * 42)


def test_the_flow_on_the_line_falls() -> None:
    """All power comes from b, and 60 MW are used at c, 40 of them by the cluster. A small cost at c moves the cluster to b."""
    def network(*resources: dict[str, Any]) -> dict[str, Any]:
        m = _two(*resources, price=500, load=40)
        m["loads"][0]["bus"] = "c"
        m["loads"].append({"name": "base", "bus": "c", "p_set": 20})
        m["lines"] = [{"name": "bc", "bus0": "b", "bus1": "c", "s_nom": 100, "x": 0.1, "r": 0.01}]
        return m

    fixed = _run(network())
    moved = _run(network({**HERE, "p_max_mw": 40}, {**THERE, "p_max_mw": 40, "cost": 1}))
    assert _series(fixed, "lines-p0", "bc") == [60] * 4 and _series(moved, "lines-p0", "bc") == [20] * 4


def test_sites_and_time_together() -> None:
    """b to 110 MW, c to 60 MW at 50, buffer 30 MWh. Hour 2 keeps 60 at c and 10 of its 40 MWh at b; the 30 go to b at 10, b at 40 and c at 50, 10 each."""
    move = {**MOVE, "p_min_mw": 0, "p_max_mw": 200, "energy_mwh": 30}
    got = _run(_two(move, {**HERE, "p_max_mw": 110}, THERE, price=50))
    assert _series(got, "links-p0", "drlink_L")[2] == 70
    assert _total(got) == pytest.approx(1000 + 5400 + 3900 + 4000 + 100 + 400 + 500)


def test_work_goes_to_the_cheaper_place_and_hour() -> None:
    """50 MWh by the end, 20 MW at most in all: b at 10, c at 30 in two hours; the last 10 MWh too."""
    job = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 50}
    got = _run(_two(job, {**HERE, "load": "job"}, {**THERE, "load": "job", "p_max_mw": 15}, price=30))
    here, there = np.array(_drawn(got, "here")), np.array(_drawn(got, "there"))
    assert here.tolist() == [20, 0, 0, 0] and there.sum() == pytest.approx(30) and there.max() <= 15
    assert _resource(got, "job")["energyMWh"] == 50


def test_a_reduction_beside_two_sites() -> None:
    """At 50 a MWh, 30 MW are reduced where both places cost more: the hours at 60 and 90, with c at 70."""
    got = _run(_two({**CUT, "energy_mwh": None, "cost": 50}, {**HERE, "p_max_mw": 100}, THERE, price=70))
    assert _series(got, "generators-p", "load_shedding_elastic_cut") == [0, 30, 30, 0]
    assert _drawn(got, "here") == [100, 70, 10, 100] and _drawn(got, "there") == [0, 0, 60, 0]


# ── one site is the bus itself ──────────────────────────────────────────────────────

@pytest.mark.parametrize("window", [None, 2])
@pytest.mark.parametrize("resources", [[], [{**MOVE, "ramp_mw_per_h": 12}], [MOVE, CUT], [{**MOVE, "per": "2h", "cost": 3}]])
def test_a_cluster_with_one_site_equals_the_demand_on_that_bus(resources: list[dict[str, Any]], window: int | None) -> None:
    site = {**HERE, "p_max_mw": 1000}
    alone, there = _run(_model(*resources), window), _run(_model(*resources, site), window)
    assert _total(there) == pytest.approx(_total(alone), rel=1e-9)
    assert _series(there, "generators-p", "G") == pytest.approx(_series(alone, "generators-p", "G"), abs=1e-5)


def test_work_with_one_site_equals_the_work_on_that_bus() -> None:
    at_c = {**JOB, "bus": "c"}
    alone = _run(_two(at_c))
    there = _run(_two({**JOB, "bus": "b"}, {**THERE, "load": JOB["name"], "p_max_mw": 1000}))
    assert _total(there) == pytest.approx(_total(alone), rel=1e-9)


# ── rolling windows ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("with_shift", [False, True])
def test_a_window_foresees_the_rate_of_change_of_a_site(with_shift: bool) -> None:
    """b may not draw in the last hour and changes by 30 MW an hour, so it has to come down from 90 in time although it is cheaper."""
    here = {**HERE, "p_max_mw": 100, "ramp_mw_per_h": 30}
    there = {**THERE, "p_max_mw": 100, "ramp_mw_per_h": 40}
    highs = [{"snapshot": s, "here": v} for s, v in zip(SNAPS, [100, 100, 100, 0])]
    extra = [{**MOVE, "p_min_mw": 0, "p_max_mw": 100}] if with_shift else []  # 100 MW at most: no room to move
    got = _run(_two(*extra, here, there, price=200, **{flex.SHEET_MAX: highs}), 1)
    assert _drawn(got, "here") == [90, 60, 30, 0] and _drawn(got, "there") == [10, 40, 70, 100]


def test_rolling_keeps_a_deadline_that_only_the_sites_make_tight() -> None:
    """The work may draw 40 MW, but its sites serve 20 together: 70 MWh in 4 hours need 10 in the first."""
    job = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 40, "energy_mwh": 70}
    got = _run(_two(job, {**HERE, "load": "job", "p_max_mw": 12}, {**THERE, "load": "job", "p_max_mw": 16, "factor": 2}, price=300), 1)
    served = _series(got, "links-p0", "flexlink_job")
    assert served[0] >= 10 - 1e-6 and sum(served) == pytest.approx(70) and max(served) <= 20 + 1e-6


# ── EV fleets ───────────────────────────────────────────────────────────────────────

FLEET = {"name": "cars", "bus": "b", "vehicles": 1000, "batteryKWh": 60, "chargerKW": 7, "dailyKWh": 8, "chargeEfficiency": 0.9,
         "dischargeEfficiency": 0.9, "v2gShare": 0, "cyclic": True, **{k: EV_FLEET[k] for k in ("availability", "driving")}}


def _day(price: float = 25) -> dict[str, Any]:
    """24 hours. The price at b runs from 5 to 35."""
    m = _two(price=price)
    snaps = [f"2030-01-01 {h:02d}:00:00" for h in range(24)]
    m["snapshots"] = [{"snapshot": s} for s in snaps]
    m["loads-p_set"] = [{"snapshot": s, "L": 100.0} for s in snaps]
    m["generators-marginal_cost"] = [{"snapshot": s, "G": 20.0 + 15.0 * np.sin(h)} for h, s in enumerate(snaps)]
    return m


def _as_resources(m: dict[str, Any], places: dict[str, float]) -> dict[str, Any]:
    """The fleet of ``FLEET`` in the common format: driving as a load, the battery as its buffer, chargers as sites (share of them by bus)."""
    spec = fleet.normalise_fleet(FLEET, {"b", "c"})
    power, battery = spec["vehicles"] * spec["chargerKW"] / 1000, spec["vehicles"] * spec["batteryKWh"] / 1000
    driving = spec["vehicles"] * spec["dailyKWh"] / 1000
    m["loads"].append({"name": "cars", "bus": "b"})
    m["loads-p_set"] = [{**r, "cars": driving * share} for r, share in zip(m["loads-p_set"], spec["driving"])]
    m[flex.SHEET] = [
        {"name": "battery", "kind": "shift", "load": "cars", "p_max_mw": power, "energy_mwh": battery},
        *({"name": f"at_{bus}", "kind": "site", "load": "cars", "bus": bus, "factor": 1 / 0.9} for bus in places),
    ]
    m[flex.SHEET_MAX] = [{"snapshot": r["snapshot"], **{f"at_{bus}": power * part * plugged for bus, part in places.items()}}
                         for r, plugged in zip(m["snapshots"], spec["availability"])]
    return m


def test_a_fleet_in_the_common_format_equals_the_ev_module() -> None:
    module = _run(fleet.compute_rows(_day(), {"fleets": [FLEET]})["model"])
    common = _run(_as_resources(_day(), {"b": 1.0}))
    assert _total(common) == pytest.approx(_total(module), rel=1e-7)
    assert _resource(common, "at_b")["energyMWh"] == pytest.approx(8 / 0.9, abs=1e-3)


def test_a_fleet_that_charges_in_two_places_uses_the_cheaper_one() -> None:
    """Half of the chargers stand at c, where the price is 1 all day and never above the one at b."""
    one, two = _run(_as_resources(_day(price=1), {"b": 1.0})), _run(_as_resources(_day(price=1), {"b": 0.5, "c": 0.5}))
    assert _resource(two, "at_c")["servedMWh"] == pytest.approx(8, abs=2e-3) and _resource(two, "at_b")["servedMWh"] == pytest.approx(0, abs=2e-3)
    assert _total(two) < _total(one)


# ── the old settings, and rows that cannot be used ──────────────────────────────────

def test_a_load_that_the_old_settings_move_may_have_sites() -> None:
    old = {"demandResponseConfig": {"enabled": True, "shiftFraction": 0.1, "maxShiftHours": 2, "loads": ["L"]}}
    alone, there = _run(_model(), **old), _run(_model({**HERE, "p_max_mw": 1000}), **old)
    assert _total(there) == pytest.approx(_total(alone), rel=1e-9) and _total(alone) < sum(PRICES) * 100


@pytest.mark.parametrize(("rows", "reason"), [
    ([{**HERE, "load": "gone"}], "'gone' is neither a load of the model nor a serve resource"),
    ([{**HERE, "bus": "gone"}], "the bus 'gone' is not in the model"),
    ([{**HERE, "bus": None}], "a site needs the column load"),
    ([{**HERE, "energy_mwh": 5}], "energy_mwh and per belong to the demand"),
    ([{**HERE, "factor": 0}], "factor is 0"),
    ([{**CUT, "factor": 1.1}], "factor belongs to a site"),
    ([{**JOB, "name": "L"}, HERE], "is a load and also a serve resource"),
    ([HERE], "the sites can serve 80 MW together, but it needs 100 MW"),
    ([HERE, {**THERE, "p_min_mw": 60}, {**HERE, "name": "more", "p_min_mw": 50}], "lower limits of the sites serve 110 MW, but it can take 100 MW"),
    ([{**HERE, "start": "2031-01-01 00:00:00"}], "no site of 'L' can draw anything"),
    ([MOVE, HERE], "with its sites"),
])
def test_an_unusable_site_stops_the_run_with_the_reason(rows: list[dict[str, Any]], reason: str) -> None:
    with pytest.raises(HTTPException, match=reason):
        build_network(_two(*rows), {}, {"snapshotStart": 0, "snapshotCount": 4, "snapshotWeight": 1.0})


def test_a_chain_with_sites_costs_what_one_solve_costs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.session import session_store
    from backend.results.results.history import run_store
    from backend.tests.market.structure import test_chain_run as chain

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    m = chain._model(limit=True)  # cut to one day: 100 MW, then 200 MW from noon, and coal for 1200 of the 3600 MWh
    m["snapshots"] = m["snapshots"][:24]
    m["loads-p_set"] = [{**r, "L": 100.0 if h < 12 else 200.0} for h, r in enumerate(m["loads-p_set"][:24])]
    next(g for g in m["generators"] if g["name"] == "C")["e_sum_max"] = 1200.0
    m["buses"].append({"name": "c"})
    m["links"] = [{"name": "bc", "bus0": "b", "bus1": "c", "p_nom": 50, "efficiency": 1.0}]
    m[flex.SHEET] = [
        {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 240, "end": m["snapshots"][20]["snapshot"]},
        {"name": "first", "kind": "site", "load": "job", "bus": "b", "p_max_mw": 12},
        {"name": "second", "kind": "site", "load": "job", "bus": "c", "p_max_mw": 12, "ramp_mw_per_h": 6},
    ]
    signal, outcome = chain._work(tmp_path, m, snapshotCount=24, rollingConfig={"enabled": True, "horizonHours": 12, "overlapHours": 0})
    assert signal == "ok", outcome.get("error")
    st = run_store.get_run(outcome["runName"])["result"]
    once = chain.run_pypsa(m, dict(chain.SCENARIO), {"snapshotStart": 0, "snapshotCount": 24, "snapshotWeight": 1.0, "enableLoadShedding": False})
    assert chain._cost(st) == pytest.approx(chain._cost(once), rel=1e-6)
    assert _resource(st, "first")["servedMWh"] + _resource(st, "second")["servedMWh"] == pytest.approx(240, abs=0.01)
