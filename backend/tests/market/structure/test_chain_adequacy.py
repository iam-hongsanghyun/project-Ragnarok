r"""The LT and PASA loop: LOLE, what is missing, the credits, and when the loop ends (docs/optimisation-chain.md, step c3).

Two units, by hand. 60 MW each, out 10 % and 20 % of the time, load 100 MW in every hour. Both must run, so
LOLE = 8760 * (1 - 0.9 * 0.8) = 2,452.8 h/yr. With 40 MW of firm power one unit is enough: 8760 * 0.1 * 0.2 = 175.2. With 100 MW: 0.
Every model has 24 hours, which stand for the year.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from backend.market.structure.stages.chain import adequacy_loop, definition, report, reserve_share, settings
from backend.results.results.history import run_store
from backend.tests._chain_small import STAMPS, START, STEP4, _chain, _model, _sized, _work, store  # noqa: F401 - store is a fixture
from backend.tests._outage_data import with_outages

WINDOW = {"snapshotStart": 0, "snapshotCount": 24}


def _settings(**values: Any) -> Any:
    return settings.to_settings(settings.clean({"loleSamples": 400, **values}))


def _two(**sheets: Any) -> dict[str, Any]:
    unit = {"bus": "b", "carrier": "gas", "p_nom": 60.0}
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": c} for c in ("gas", "solar", "battery")],
        "snapshots": [{"snapshot": t.isoformat()} for t in STAMPS],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [{"name": "a", **unit, "forced_outage_rate": 0.1, "mean_time_to_repair": 5}, {"name": "c", **unit, "forced_outage_rate": 0.2, "mean_time_to_repair": 5}], **sheets,
    }


def test_lole_of_two_units_is_the_hand_formula() -> None:
    system = adequacy_loop.System(_two(), WINDOW, _settings())
    lole, error = system.lole()
    # The 24 hours of a sample hang together: at most as uncertain as one draw per sample, 8760 * sqrt(p (1 - p) / 400) with p = 0.28.
    assert error is not None and 0 < error <= 8760 * (0.28 * 0.72 / 400) ** 0.5
    assert lole == pytest.approx(2452.8, abs=4 * error)
    assert adequacy_loop.System(_two(), WINDOW, _settings()).lole() == (lole, error)
    assert adequacy_loop.System(_two(), WINDOW, _settings(loleSeed=7)).lole()[0] != lole
    # What is missing is the step at which one unit is enough, or none is needed.
    assert system.shortfall(400.0) == pytest.approx(40.0, abs=1e-3)
    assert system.shortfall(0.0) == pytest.approx(100.0, abs=1e-3)
    assert system.shortfall(3000.0) == 0.0


def test_nothing_is_missing_in_an_adequate_system() -> None:
    model = _two()
    model["generators"].append({"name": "sure", "bus": "b", "carrier": "gas", "p_nom": 100.0, "forced_outage_rate": 0.0, "mean_time_to_repair": 5})
    system = adequacy_loop.System(model, WINDOW, _settings(loleTarget=0))
    assert system.lole() == (0.0, 0.0) and system.shortfall(0.0) == 0.0


def test_the_outages_of_a_unit_do_not_depend_on_the_rest() -> None:
    """Passes are compared on the same outages: another capacity or another unit does not draw them again."""
    model, more = _two(), _two()
    more["generators"] = [{"name": "new", "bus": "b", "carrier": "gas", "p_nom": 0.0}, *more["generators"]]
    assert (adequacy_loop.System(model, WINDOW, _settings()).generation == adequacy_loop.System(more, WINDOW, _settings()).generation).all()


def test_reservoir_inflow_counts() -> None:
    """A dam of a hydro cascade gives only the water it gets, not the full power of its turbine."""
    def lole(inflow: float) -> float:
        model = _two(
            buses=[{"name": "b", "carrier": "AC"}, {"name": "w", "carrier": "water"}],
            stores=[{"name": "dam", "bus": "w", "carrier": "water", "e_nom": 400.0}],
            links=[{"name": "turbine", "bus0": "w", "bus1": "b", "carrier": "hydro", "p_nom": 100.0, "efficiency": 1.0}],
        )
        if inflow:
            model["generators"].append({"name": "river", "bus": "w", "carrier": "water", "p_nom": inflow, "p_set": inflow})
        system = adequacy_loop.System(model, WINDOW, _settings())
        assert system.fleet.names == ("dam",) and ("links", "turbine") not in system.per_mw
        return system.lole()[0]

    assert lole(0.0) == adequacy_loop.System(_two(), WINDOW, _settings()).lole()[0]
    assert 0 < lole(10.0) < lole(5.0) < lole(0.0)
    assert lole(100.0) == 0.0  # the river alone carries the load


def test_a_planned_outage_counts_and_only_the_run_window_is_read() -> None:
    model = _two()
    for g in model["generators"]:
        g["forced_outage_rate"] = 0.0
    model["RAGNAROK_MaintenanceSchedule"] = [{"component": "generators", "name": "a", "start": "2030-01-02", "end": "2030-01-02"}]
    assert adequacy_loop.System(model, WINDOW, _settings()).lole()[0] == pytest.approx(8760 * 12 / 24, abs=1e-3)  # the 12 hours after midnight
    assert adequacy_loop.System(model, {"snapshotStart": 0, "snapshotCount": 12}, _settings()).lole()[0] == 0.0


def test_credits() -> None:
    """Short all the time by 40 MW. Solar gives half its power in every hour; a battery that starts empty is never filled."""
    model = _two(
        loads=[{"name": "L", "bus": "b", "p_set": 160.0}],
        storage_units=[{"name": "bat", "bus": "b", "carrier": "battery", "p_nom": 0.0, "max_hours": 4.0}],
    )
    model["generators"] = [
        {"name": "sure", "bus": "b", "carrier": "gas", "p_nom": 120.0, "forced_outage_rate": 0.0, "mean_time_to_repair": 5},
        {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 0.0, "forced_outage_rate": 0.1, "mean_time_to_repair": 5, "p_max_pu": 0.9},
        {"name": "sun", "bus": "b", "carrier": "solar", "p_nom": 0.0, "p_max_pu": 0.5},
    ]
    system = adequacy_loop.System(model, WINDOW, _settings(loleSamples=2))
    block = 100.0
    assert system.shortfall(0.0) == pytest.approx(40.0, abs=1e-3)
    found = {c["name"]: c["credit"] for c in system.credits([("generators", "gas"), ("generators", "sun"), ("storage_units", "bat"), ("lines", "x")], block)}
    # 100 MW of sun gives 50 MW, which removes the shortfall: worth the 40 MW that were missing.
    assert found == pytest.approx({"gas": 0.81, "sun": 0.4, "bat": 0.0, "x": 0.0}, abs=1e-2)


def test_fewer_search_steps_give_a_coarser_credit() -> None:
    """Short by 40 MW: sun is worth 0.4 of a 100 MW block. A search of ``n`` halvings is off by at most ``2**-n``."""
    model = _two(loads=[{"name": "L", "bus": "b", "p_set": 160.0}])
    model["generators"] = [
        {"name": "sure", "bus": "b", "carrier": "gas", "p_nom": 120.0, "forced_outage_rate": 0.0, "mean_time_to_repair": 5},
        {"name": "sun", "bus": "b", "carrier": "solar", "p_nom": 0.0, "p_max_pu": 0.5},
    ]

    def error(**values: Any) -> float:
        system = adequacy_loop.System(model, WINDOW, _settings(loleSamples=2, **values))
        return abs(system.credits([("generators", "sun")], 100.0)[0]["credit"] - 0.4)

    assert 0.01 < error(creditSteps=2) <= 2**-2
    assert error() == error(creditSteps=10) <= 2**-10
    with pytest.raises(HTTPException):
        _settings(creditSteps=0)


# ── when it ends ─────────────────────────────────────────────────────────────


class _Fake:
    """A system that lacks ``gap`` MW and has a LOLE of as many hours."""

    share = reserve_share.Share(None, "")

    peak = 1000.0

    def __init__(self, gap: float) -> None:
        self.gap = gap

    def lole(self) -> tuple[float, float | None]:
        return self.gap, None

    def network_about(self) -> None:
        return None

    def shortfall(self, target: float) -> float:
        return max(0.0, self.gap - target)

    def credits(self, assets: list[tuple[str, str]], _block: float) -> list[dict[str, Any]]:
        return [{"component": s, "name": name, "credit": 0.5} for s, name in assets]


def _search(gaps: list[float], rows: bool = True, **values: Any) -> tuple[dict[str, Any], list[float | None], int]:
    asked: list[float | None] = []

    def build(k: int, firm: dict[str, Any] | None) -> adequacy_loop.Pass:
        asked.append(firm["need"] if firm else None)
        chosen = [{"component": "generators", "name": "g", "value": 2.0 * (firm["need"] if firm else 0.0)}]
        return adequacy_loop.Pass(_Fake(gaps[k]), chosen if rows else [], 1.0, k)

    out, used = adequacy_loop.search(build, _settings(**{"loleTarget": 3, **values}))
    return out, asked, used.kept


def test_the_loop_ends_and_the_requirement_never_falls() -> None:
    out, asked, used = _search([100, 60, 80, 70, 50, 40], maxRounds=4)  # never enough, and once worse than before
    assert len(asked) == len(out["passes"]) == 5 and (out["status"], out["met"]) == ("rounds", False)
    needs = [x for x in asked if x is not None]
    assert needs == sorted(needs) and needs[0] == 97.0
    assert (out["lole"], out["used"], used) == (50, 5, 4)
    out, _, used = _search([100, 20, 30], maxRounds=2)
    assert (out["lole"], out["used"], used) == (20, 2, 1)  # the best pass, not the last


@pytest.mark.parametrize("gaps,values,status,passes", [
    ([2.0], {}, "met", 1), ([100.0, 3.0], {}, "met", 2), ([100.0], {"maxRounds": 0}, "rounds", 1),
    ([100.0, 7.5], {"toleranceMw": 5}, "tolerance", 2), ([100.0, 7.5], {"tolerancePct": 0.5}, "tolerance", 2),
])
def test_why_it_ends(gaps: list[float], values: dict[str, Any], status: str, passes: int) -> None:
    out, _, _ = _search(gaps, **values)
    assert (out["status"], len(out["passes"]), out["met"]) == (status, passes, status == "met")


def test_a_fixed_system_is_only_measured() -> None:
    out, asked, _ = _search([100.0], rows=False)
    assert out["status"] == "fixed" and asked == [None]


# ── in a chain ───────────────────────────────────────────────────────────────

LOOP = {**STEP4, "adequacyLoop": "on", "loleTarget": 100, "loleSamples": 50}


def _units(mw: float = 20.0) -> dict[str, Any]:
    """The model of step b, each row made of units of ``mw``."""
    model = _sized()
    for g in model["generators"]:
        g["outage_unit_mw"] = mw
    return model


def test_a_chain_builds_until_the_target_is_met(store: Path) -> None:  # noqa: F811
    """Without the loop LT builds the 200 MW of the peak, and any outage at 200 MW is then a shortfall."""
    signal, outcome = _work(store, with_outages(_units(), 0.1, 10), chainSettings=LOOP)
    assert signal == "ok", outcome
    seen = report.compare(outcome["runName"], START)
    a = seen["adequacy"]
    assert a["met"] and a["status"] == "met" and a["lole"] <= 100 < a["passes"][0]["lole"]
    needs = [p["requiredMw"] for p in a["passes"][1:]]
    assert needs and needs == sorted(needs)
    assert all(p["firmMw"] >= p["requiredMw"] - 1e-3 for p in a["passes"][1:])
    built = {r["name"]: r["value"] for r in seen["lt"]["capacities"]}
    assert sum(0.9 * v for v in built.values()) == pytest.approx(a["passes"][-1]["firmMw"], rel=1e-6) and sum(built.values()) > 200
    assert built["base"] == pytest.approx(100, abs=1e-2)  # the peak unit is the cheap way to firm capacity
    # The final LOLE is that of the model ST ran on.
    stored = run_store.get_run(outcome["runName"])
    again = adequacy_loop.System(stored["model"], stored["options"], settings.of_run(stored["options"]))
    assert again.lole()[0] == a["lole"]
    assert [m["chain"]["stage"] for m in run_store.list_runs()].count("lt") == 1
    assert not any("reliability" in w for w in seen["warnings"]) and any("The target is met" in n for n in stored["result"]["narrative"])
    with pytest.raises(HTTPException, match="loleTarget belong to LT, PASA or MT"):
        report.st_again(outcome["runName"], None, {"loleTarget": 1})
    assert report.st_again(outcome["runName"], None, {})["options"]["chainRun"]["adequacy"] == a


def test_the_loop_is_off_unless_asked_for(store: Path) -> None:  # noqa: F811
    seen = report.compare(_work(store, _sized())[1]["runName"], START)
    assert seen["adequacy"] is None and sum(r["value"] for r in seen["lt"]["capacities"]) == pytest.approx(200, abs=1e-3)


def test_maintenance_is_placed_again_in_every_pass(store: Path) -> None:  # noqa: F811
    model = _units()
    model["generators"][0] |= {"maintainable": True, "maintenance_duration": 24.0}
    seen = report.compare(_work(store, with_outages(model, 0.1, 10), chainSettings={**LOOP, "loleTarget": 400})[1]["runName"], START)
    assert len(seen["adequacy"]["passes"]) > 1 and seen["adequacy"]["met"]
    (unit,) = seen["maintenance"]["units"]
    assert unit["mw"] == pytest.approx(next(r["value"] for r in seen["lt"]["capacities"] if r["name"] == "base"), abs=1e-3)


def test_a_row_that_fails_as_one_block_is_named(store: Path) -> None:  # noqa: F811
    """More MW of the peak unit do not help while it is out: the loop stops at its limit and says why."""
    seen = report.compare(_work(store, with_outages(_sized(), 0.1, 10), chainSettings={**LOOP, "maxRounds": 2})[1]["runName"], START)
    assert seen["adequacy"]["status"] == "rounds" and len(seen["adequacy"]["passes"]) == 3
    assert any("maxRounds" in w for w in seen["warnings"])
    assert any(w.startswith("peak fails as one unit") and "cannot bring LOLE below" in w for w in seen["warnings"])


def test_a_target_that_cannot_be_reached_is_said(store: Path) -> None:  # noqa: F811
    model = _sized()
    for g in model["generators"]:
        g["p_nom_max"] = 110.0
    signal, outcome = _work(store, with_outages(model, 0.1, 10), chainSettings=LOOP)
    assert signal == "err" and "cannot be reached: LT has no solution with" in str(outcome)
    # Nothing to build: measured once, and a warning.
    seen = report.compare(_work(store, with_outages(_model(), 0.1, 10), chainSettings={**LOOP, "loleTarget": 0})[1]["runName"], START)
    assert seen["adequacy"]["status"] == "fixed" and any("No asset is extendable" in w for w in seen["warnings"])
    without = _chain()
    without["stages"] = [s for s in without["stages"] if s["kind"] != "adequacy"]
    without["links"] = definition.plan_links(without)
    with pytest.raises(HTTPException, match="needs the LT and PASA stages"):
        _work(store, with_outages(_sized(), 0.1, 10), without, chainSettings=LOOP)


# ── over investment periods ──────────────────────────────────────────────────


def _over_years(gaps: list[dict[int, float]], exists: tuple[int, ...] = (1, 2), **values: Any) -> tuple[dict[str, Any], list[dict[int, float]], int]:
    asked: list[dict[int, float]] = []

    def build(k: int, firm: dict[str, Any] | None) -> adequacy_loop.Pass:
        asked.append({p["period"]: p["need"] for p in (firm or {"periods": []})["periods"]})
        rows = [{"component": "generators", "name": "g", "value": 2.0 * max(asked[-1].values(), default=0.0), "periods": list(exists)}]
        return adequacy_loop.Pass({p: _Fake(gap) for p, gap in gaps[k].items()}, rows, 1.0, k)

    out, used = adequacy_loop.search(build, _settings(**{"loleTarget": 3, **values}))
    return out, asked, used.kept


def test_a_period_gets_its_requirement_at_its_first_miss_and_keeps_it() -> None:
    out, asked, _ = _over_years([{1: 2, 2: 50}, {1: 20, 2: 2}, {1: 3, 2: 3}])
    assert asked == [{}, {2: 47.0}, {1: 47.0 + 17.0, 2: 47.0}]
    assert (out["status"], out["met"], out["lole"]) == ("met", True, 3)


def test_the_best_pass_is_the_one_with_the_smallest_worst_period() -> None:
    out, _, used = _over_years([{1: 9, 2: 90}, {1: 40, 2: 40}, {1: 2, 2: 41}], maxRounds=2)
    assert (used, out["used"], out["status"], out["lole"]) == (1, 2, "rounds", 40)
    assert [p["met"] for p in out["periods"]] == [False, False]
    _, _, used = _over_years([{1: 50, 2: 40}, {1: 50, 2: 20}], maxRounds=1)  # the same worst period: the next one decides
    assert used == 1


def test_a_period_with_nothing_to_size_does_not_stop_the_others() -> None:
    out, asked, _ = _over_years([{1: 50, 2: 50}, {1: 50, 2: 2}], exists=(2,))
    assert asked[1] == {2: 47.0} and (out["status"], out["met"]) == ("fixed", False)
    assert [p["met"] for p in out["periods"]] == [False, True]
