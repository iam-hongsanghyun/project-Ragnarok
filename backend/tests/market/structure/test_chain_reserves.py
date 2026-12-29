r"""Operating reserves in a chain: every stage holds them, and its result shows them and their price. Worked by hand.

Load 100 MW, then 200 MW from hour 100 of 200. C: 100 MW at 10/MWh, D: 100 MW at 30/MWh, diesel at 200/MWh, with enough. C and D hold a reserve of
10 % of the load; diesel may not.

100 MW: C runs full and D stands by, so the reserve is free. 200 MW: 20 MW of D must stay free, and diesel makes them: price 200 - 30 = 170.
Cost: 100 * 1,000 + 100 * (1,000 + 80 * 30 + 20 * 200) = 840,000.
While D is out, only C can hold the reserve, and diesel makes what C leaves: price 200 - 10 = 190.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from backend.app.outages import maintenance_schedule
from backend.app.outages import samples as outages
from backend.market.market.reserves import reserves
from backend.market.structure.stages.chain import definition, report, settings
from backend.results.results.history import run_store
from backend.tests.market.structure.test_chain_invest import _capacity, _lt, _sized, _total
from backend.tests.market.structure.test_chain_paths import STAMPS, _cost, _model
from backend.tests.market.structure.test_chain_periods import TWO, _built, _years
from backend.tests.market.structure.test_chain_run import STEP4, _chain, _work, store  # noqa: F401

RESERVE = {"enabled": True, "requirementType": "fraction", "fraction": 0.1, "providerSelector": "carrier=coal|gas"}
WINDOWS = {"rollingConfig": {"enabled": True, "horizonHours": 50, "overlapHours": 10}}


def _fleet(**sheets: Any) -> dict[str, Any]:
    model = _model(**sheets)
    model["generators"].append({"name": "C", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0})
    return model


def _runs(folder: Path, model: dict[str, Any], chain: Any = True, **options: Any) -> dict[tuple[str, int | None], dict[str, Any]]:
    """Run the chain with the reserve on: ``{(stage, period): stored run}``."""
    for old in run_store.list_runs():
        run_store.delete_run(old["name"])
    signal, outcome = _work(folder, model, chain, **{"reserveConfig": RESERVE, **WINDOWS, **options})
    assert signal == "ok", outcome
    return {(m["chain"]["stage"], m["chain"].get("period")): run_store.get_run(m["name"]) for m in run_store.list_runs()}


def _table(result: dict[str, Any]) -> pd.DataFrame:
    """Requirement, reserve held and price of every snapshot, in its order. All three must be there, and the requirement met."""
    r = result["reserve"]
    out = pd.DataFrame({k: [x["value"] for x in r[s]] for k, s in (("need", "requirementMwSeries"), ("held", "providedMwSeries"), ("price", "priceSeries"))})
    assert r["enabled"] and r["note"] is None and len(out) == len(result["outputs"]["series"]["generators-p"])
    assert (out["held"] >= out["need"] - 1e-6).all()
    return out


def _held(result: dict[str, Any], name: str) -> list[float]:
    """Stored with the run, one value per snapshot; a unit that held nothing has no column."""
    return [row.get(name, 0.0) for row in result["outputs"]["series"]["generators-r"]]


def test_mt_and_every_window_of_st_hold_the_reserve_at_the_price_by_hand(store: Path) -> None:  # noqa: F811
    runs = _runs(store, _fleet())
    for stage, hours in (("mt", 4), ("st", 1)):
        seen = _table(runs[stage, None]["result"])
        low = 100 // hours
        assert len(seen) == 2 * low
        assert seen["need"].tolist() == pytest.approx([10.0] * low + [20.0] * low)
        assert seen["price"].tolist() == pytest.approx([0.0] * low + [170.0] * low, abs=1e-6)
        (unit,) = runs[stage, None]["result"]["reserve"]["byGenerator"]
        assert unit["name"] == "D" and unit["meanReservePriceRevenue"] == pytest.approx(100 * 20 * 170)  # the same on both steps
    assert _cost(runs["st", None]["result"]) == pytest.approx(840_000, rel=1e-6)


def test_the_requirement_on_coarse_steps_is_the_mean_of_the_load(store: Path) -> None:  # noqa: F811
    model = _fleet()
    for i, row in enumerate(model["loads-p_set"]):
        row["L"] = 80.0 if i % 4 < 2 else 120.0
    runs = _runs(store, model)
    assert _table(runs["mt", None]["result"])["need"].tolist() == pytest.approx([10.0] * 50)
    assert _table(runs["st", None]["result"])["need"].tolist() == pytest.approx([8.0, 8.0, 12.0, 12.0] * 50)


def test_lt_builds_for_the_reserve() -> None:
    """Base 200 MW for the energy (700,000), and 20 MW of peak, the cheapest to build, for the reserve: 10,000. With ``reserve_max_pu`` 0.5, 40 MW."""
    for share, peak in ((None, 20.0), (0.5, 40.0)):
        model = _sized(2_000.0)
        for g in model["generators"]:
            g["reserve_max_pu"] = share
        res = _lt(model, 4, reserveConfig=RESERVE)
        assert _capacity(res) == pytest.approx({"base": 200.0, "peak": peak}, abs=1e-3)
        assert _total(res) == pytest.approx(700_000 + 500 * peak, rel=1e-6)
        assert (4 * _table(res)["price"]).sum() == pytest.approx(500 / (share or 1), rel=1e-6)  # the prices pay for one more MW


def test_columns_of_the_reserve_reach_the_coarse_stages(store: Path) -> None:  # noqa: F811
    """PyPSA does not know ``reserve_max_pu`` or ``team``, and its resample and slice drop them."""
    model = _fleet()
    for g in model["generators"]:
        g.update({"team": "x"} if g["name"] != "diesel" else {}, **({"reserve_max_pu": 0.15} if g["name"] == "D" else {}))
    for window in ({}, {"snapshotStart": 100, "snapshotCount": 100}):
        runs = _runs(store, model, reserveConfig={**RESERVE, "providerSelector": "team=x"}, **window)
        for run in runs.values():
            # D holds at most 15 MW of the 20: C holds the rest, and one more MW costs 190.
            high = _table(run["result"])["price"] > 100
            assert [p for p, h in zip(_held(run["result"], "D"), high) if h] == pytest.approx([15.0] * int(high.sum()))
            assert _table(run["result"])["price"][high].tolist() == pytest.approx([190.0] * int(high.sum())) and high.any()


def test_a_unit_that_is_switched_off_changes_nothing(store: Path) -> None:  # noqa: F811
    model = _fleet()
    model["generators"].append({"name": "off", "bus": "b", "carrier": "gas", "p_nom": 500.0, "marginal_cost": 1.0, "active": False})
    runs = _runs(store, model)
    assert _cost(runs["st", None]["result"]) == pytest.approx(840_000, rel=1e-6)
    for run in runs.values():
        assert _table(run["result"])["price"].max() == pytest.approx(170.0)
    # Nor is it the largest unit.
    runs = _runs(store, model, reserveConfig={**RESERVE, "requirementType": "largestUnit"})
    assert _table(runs["st", None]["result"])["need"].tolist() == pytest.approx([100.0] * 200)


def test_no_reserve_from_a_unit_in_maintenance(store: Path) -> None:  # noqa: F811
    placed = {"component": "generators", "name": "D", "start": "2030-01-02", "end": "2030-01-03", "source": "placed"}
    runs = _runs(store, _fleet(**{maintenance_schedule.SHEET: [placed]}))
    for stage, hours in (("mt", 4), ("st", 1)):
        result = runs[stage, None]["result"]
        days = slice(24 // hours, 72 // hours)
        assert _held(result, "D")[days] == pytest.approx([0.0] * (48 // hours), abs=1e-6)
        assert _table(result)["price"].tolist()[days] == pytest.approx([190.0] * (48 // hours))


def _failing() -> dict[str, Any]:
    model = _fleet()
    for g in model["generators"]:
        g.update(forced_outage_rate=0.3 if g["name"] == "D" else 0.0, mean_time_to_repair=12.0)
    return model


def _check_outages(run: dict[str, Any], scarce: float) -> None:
    """D holds nothing while it is out, and the price then is 190; else it is ``scarce`` at high load and 0 at low."""
    sample = run["options"][outages.OPTION_KEY]
    events = [r for r in run["model"][outages.SHEET] if r["sample"] == sample]
    out = [any(pd.Timestamp(e["start"]) <= t < pd.Timestamp(e["end"]) for e in events) for t in STAMPS]
    assert any(out) and not all(out)
    assert max(h for h, o in zip(_held(run["result"], "D"), out) if o) == pytest.approx(0.0, abs=1e-6)
    assert _table(run["result"])["price"].tolist() == pytest.approx([190.0 if o else 0.0 if i < 100 else scarce for i, o in enumerate(out)], abs=1e-6)


SAMPLES = {"chainSettings": {**STEP4, "outages": "samples", "outageSamples": 2}}


def test_outage_samples_keep_the_reserve(store: Path) -> None:  # noqa: F811
    runs = _runs(store, _failing(), **SAMPLES)
    _check_outages(runs["st", None], 170.0)
    _table(runs["mt", None]["result"])  # the average loss


def test_each_year_of_a_pathway_keeps_the_reserve_with_outages(store: Path) -> None:  # noqa: F811
    chain = _chain()
    chain["stages"] = [s for s in chain["stages"] if s["kind"] != "invest"]
    chain["links"] = definition.plan_links(chain)
    runs = _runs(store, _years(_failing(), {2030: 1.0, 2040: 1.0}), chain, pathwayConfig=TWO, **SAMPLES)
    assert set(runs) == {(s, p) for s in ("mt", "st") for p in (2030, 2040)}
    for (stage, _), run in runs.items():
        _table(run["result"])
        if stage == "st":
            _check_outages(run, 170.0)


def test_lt_over_periods_holds_the_reserve_with_the_units_of_each_period(store: Path) -> None:  # noqa: F811
    """``late`` exists from 2040. One more MW of reserve in 2040 needs a MW of peak in both periods: 500 * (1 + 0.5) = 750, or ``late``, which costs more."""
    runs = _runs(store, _built(), pathwayConfig=TWO)
    assert len(runs) == 5
    seen = {key: _table(run["result"]) for key, run in runs.items()}
    lt = runs["lt", None]["result"]
    assert seen["lt", None]["need"].tolist() == pytest.approx([10.0] * 25 + [20.0] * 50 + [40.0] * 25)
    assert _held(lt, "late")[:50] == pytest.approx([0.0] * 50, abs=1e-6)
    price = seen["lt", None]["price"]
    assert 4 * price[:50].sum() + 4 * 0.5 * price[50:].sum() == pytest.approx(750, rel=1e-6)
    assert seen["st", 2040]["need"].tolist() == pytest.approx([20.0] * 100 + [40.0] * 100)


def test_storage_holds_the_reserve_in_every_stage_of_a_pathway(store: Path) -> None:  # noqa: F811
    """40 MW that stand full hold all of it, so LT builds no peak. ``gone`` is switched off and changes nothing."""
    model = _built()
    full = {"bus": "b", "carrier": "water", "p_nom": 40.0, "max_hours": 10.0, "p_min_pu": 0.0, "state_of_charge_initial": 400.0, "marginal_cost": 500.0}
    model["storage_units"] = [{"name": "S", **full}, {"name": "gone", **full, "active": False}]
    runs = _runs(store, model, reserveConfig={**RESERVE, "includeStorageUnits": True, "reserveDurationHours": 1}, pathwayConfig=TWO)
    assert len(runs) == 5
    for run in runs.values():
        _table(run["result"])
    assert _capacity(runs["lt", None]["result"])["peak"] == pytest.approx(0.0, abs=1e-3)


@pytest.mark.parametrize("chain", [True, None])
def test_an_error_while_the_reserve_is_added_fails_the_job_with_the_reason(store: Path, monkeypatch: pytest.MonkeyPatch, chain: Any) -> None:  # noqa: F811
    """What the queue card and the MCP queue tool show is ``error`` of this outcome. Nothing is stored in History."""
    def boom(*args: Any) -> None:
        raise RuntimeError("caused on purpose")

    monkeypatch.setattr(reserves, "requirement_series", boom)
    signal, outcome = _work(store, _fleet(), chain, reserveConfig=RESERVE, **WINDOWS)
    assert signal == "err" and outcome["status"] == "error"
    assert "stopped rather than solved without it: caused on purpose" in outcome["error"]
    assert ("MT: " in outcome["error"]) == bool(chain) and run_store.list_runs() == []


def _missing(result: dict[str, Any]) -> tuple[float, float]:
    r = result["reserve"]
    return r["shortfallMwh"], r["shortfallCost"]


def test_missing_reserve_shows_in_lt_mt_and_st(store: Path) -> None:  # noqa: F811
    """20 MW of peak for the reserve cost 500 each. Missing, they cost 4 x 100 h = 400 each, so LT builds none: 20 x 100 = 2,000 MWh missing, 8,000."""
    config = {**RESERVE, "shortfallPrice": 4}
    runs = _runs(store, _sized(2_000.0), reserveConfig=config)
    assert _capacity(runs["lt", None]["result"]) == pytest.approx({"base": 200.0, "peak": 0.0}, abs=1e-3)
    assert _total(runs["lt", None]["result"]) == pytest.approx(708_000, rel=1e-6)
    for run in runs.values():
        assert _missing(run["result"]) == pytest.approx((2_000, 8_000), rel=1e-5)
        assert max(x["value"] for x in run["result"]["reserve"]["priceSeries"]) == pytest.approx(4.0)
    st = next(m["name"] for m in run_store.list_runs() if m["chain"]["stage"] == "st")
    seen = report.compare(st, settings.to_settings({}))
    assert [seen[k]["reserveShortMwh"] for k in ("lt", "mt", "st")] == pytest.approx([2_000] * 3, rel=1e-5)
    assert any("LT 2,000 MWh, MT 2,000 MWh, ST 2,000 MWh" in w for w in seen["warnings"])
    # At 6 it is cheaper to build: 100 h x 6 = 600.
    built = _lt(_sized(2_000.0), 4, reserveConfig={**config, "shortfallPrice": 6})
    assert _capacity(built)["peak"] == pytest.approx(20.0, abs=1e-3) and _missing(built) == pytest.approx((0, 0), abs=1e-3)


def test_the_penalty_carries_the_weight_of_the_investment_period(store: Path) -> None:  # noqa: F811
    """A MW of peak costs 500 x (1 + 0.5) = 750 and saves 4 x 100 h x (1 + 0.5) = 600. Missing: 20 MW in 2030, 40 MW in 2040, each 100 h."""
    runs = _runs(store, _built(), reserveConfig={**RESERVE, "shortfallPrice": 4}, pathwayConfig=TWO)
    lt = runs["lt", None]["result"]
    assert _capacity(lt)["peak"] == pytest.approx(0.0, abs=1e-3)
    assert _missing(lt) == pytest.approx((6_000, 4 * (2_000 + 0.5 * 4_000)), rel=1e-5)
    prices = [x["value"] for x in lt["reserve"]["priceSeries"]]
    assert (max(prices[:50]), max(prices[50:])) == pytest.approx((4.0, 4.0))
    st = next(m["name"] for m in run_store.list_runs() if m["chain"]["stage"] == "st")
    assert [y["reserveShortMwh"] for y in report.compare(st, settings.to_settings({}))["periods"]["rows"]] == pytest.approx([2_000, 4_000], rel=1e-5)


# ── R11: the capacity LT chooses ──


@pytest.mark.parametrize("kind, size, need", [("largestUnit", 200.0, 200.0), ("both", 220.0, 240.0)])
def test_from_an_empty_system_every_stage_asks_for_the_same_reserve(store: Path, kind: str, size: float, need: float) -> None:  # noqa: F811
    """Nothing exists. At 200 MW the reserve needs B + K - 200 >= max(B, K), so the smaller of the two is 200 MW: N-1.

    With 10 % of load on top, B + K - 200 >= max(B, K) + 20: both are 220 MW. Base makes all energy, 30,000 MWh at 10."""
    runs = _runs(store, _sized(2_000.0), reserveConfig={**RESERVE, "requirementType": kind})
    lt = runs["lt", None]["result"]
    assert _capacity(lt) == pytest.approx({"base": size, "peak": size}, abs=1e-3)
    assert _total(lt) == pytest.approx(size * (2_000 + 500) + 300_000, rel=1e-6)
    seen = {stage: _table(run["result"]) for (stage, _), run in runs.items()}
    assert set(seen) == {"lt", "mt", "st"}
    for table in seen.values():
        assert table["need"].iloc[-1] == pytest.approx(need, abs=1e-3)
    for stage in seen:
        assert _dispatch_mwh(runs[stage, None]["result"], "base") == pytest.approx(30_000, rel=1e-6)


def _dispatch_mwh(result: dict[str, Any], name: str) -> float:
    rows = result["outputs"]["series"]["generators-p"]
    return sum(row.get(name, 0.0) for row in rows) * 200 / len(rows)


def test_the_largest_unit_follows_the_periods_in_which_it_exists(store: Path) -> None:  # noqa: F811
    """Load up to 200 MW in 2030 and 400 in 2040. ``late`` exists from 2040 and is at least 250 MW.

    2030: base and peak of 200 each, as above, asks 200. 2040: 200 + 200 + 250 - 400 = 250, the size of ``late``."""
    model = _built()
    model["generators"][-1]["p_nom_min"] = 250.0
    runs = _runs(store, model, pathwayConfig=TWO, reserveConfig={**RESERVE, "requirementType": "largestUnit"})
    lt = runs["lt", None]["result"]
    assert _capacity(lt) == pytest.approx({"base": 200.0, "peak": 200.0, "late": 250.0}, abs=1e-2)
    assert _table(lt)["need"].tolist() == pytest.approx([200.0] * 50 + [250.0] * 50, abs=1e-2)
    for stage in ("mt", "st"):
        for year, need in ((2030, 200.0), (2040, 250.0)):
            asked = _table(runs[stage, year]["result"])["need"].tolist()
            assert asked == pytest.approx([need] * len(asked), abs=1e-2)


def test_lt_counts_the_reserve_of_storage_it_sizes(store: Path) -> None:  # noqa: F811
    """A store at 100 per MW is a cheaper stand-by than peak at 500: LT builds 20 MW of it and no peak. Its 100 MWh stay in it."""
    model = _sized(2_000.0)
    model["storage_units"] = [{"name": "S", "bus": "b", "carrier": "water", "p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 100.0, "max_hours": 10.0,
                               "marginal_cost": 500.0, "state_of_charge_initial": 100.0}]
    runs = _runs(store, model, reserveConfig={**RESERVE, "includeStorageUnits": True, "reserveDurationHours": 1})
    assert _capacity(runs["lt", None]["result"]) == pytest.approx({"base": 200.0, "peak": 0.0, "S": 20.0}, abs=1e-2)
    for run in runs.values():
        _table(run["result"])
        assert max(row["S"] for row in run["result"]["outputs"]["series"]["storage_units-r"]) == pytest.approx(20.0, abs=1e-2)
