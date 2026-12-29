"""A fake CLIMADA worker for tests that need a computed physical-risk run.

The app has no stand-in numbers, so a test that reads results brings its own:
:func:`install` replaces the subprocess with a function that returns a
worker-shaped ``result.json`` body (snake_case), parsed by the app's real parser.
Per-asset impact is ``value * FACTOR[peril]``.
"""
from __future__ import annotations

import time
from typing import Any

import pytest

from backend.results.analysis.climate_risk import worker
from backend.results.analysis.climate_risk.entities import Portfolio, Run, Scenario
from backend.results.analysis.climate_risk.store import PhysicalRiskStore

#: Damage curves of one class, as a user enters them.
CURVES: dict[str, Any] = {"tcVHalf": 74.7, "wfMaxMdd": 0.5, "floodMdr": [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7], "eqMdr": [0.0, 0.05, 0.1, 0.2, 0.4, 0.6]}
#: What the runs of the tests need of a scenario; the app has a value for none of it.
STATED: dict[str, Any] = {
    "perils": ["tropical_cyclone"], "climate": "rcp45", "horizonYear": 2050, "anchorYears": [2030, 2040, 2050], "discountRate": 0.05, "sector": "utilities",
    "supplierCountry": "KOR", "mriotType": "WIOD16", "mriotYear": 2010, "hazard": {"exposureRange": 0.2, "wfSteepness": 0.02, "wfMidpointK": 400.0},
}


def state(portfolio: dict[str, Any], **scenario: Any) -> dict[str, Any]:
    """Enter :data:`STATED`, ``scenario`` and :data:`CURVES` for each class of the assets into a portfolio document."""
    classes = {a["vulnerabilityClass"] for a in portfolio["assets"]}
    portfolio["scenario"].update({**STATED, "vulnerabilityOverrides": {c: CURVES for c in classes}, **scenario})
    return portfolio


FACTOR = {"tropical_cyclone": 0.0120, "river_flood": 0.0085, "wildfire": 0.0060}


def _per_asset(portfolio: Portfolio, peril: str) -> list[dict[str, Any]]:
    return [{"id": a.id, "eai": a.value * FACTOR[peril]} for a in portfolio.assets]


def result_body(
    kind: str,
    portfolio: Portfolio,
    perils: list[str],
    options: dict[str, Any],
    failing: tuple[str, ...] = (),
) -> dict[str, Any]:
    """One worker ``result.json`` body for the kinds the tests read."""
    if kind == "physical":
        blocks: list[dict[str, Any]] = []
        for peril in perils:
            if peril in failing:
                blocks.append({"peril": peril, "status": "error", "detail": "hazard file missing"})
                continue
            per_asset = _per_asset(portfolio, peril)
            total = sum(p["eai"] for p in per_asset)
            blocks.append(
                {
                    "peril": peril,
                    "status": "ok",
                    "aai_agg": total,
                    "per_asset": per_asset,
                    "freq_curve": {"return_periods": [10.0, 100.0], "impact": [3 * total, 16 * total]},
                    "delta_pct": 18.0,
                }
            )
        ok = [b for b in blocks if b["status"] == "ok"]
        status = "ok" if len(ok) == len(blocks) else "partial" if ok else "error"
        return {"status": status, "results": blocks, "detail": None}
    direct = sum(p["eai"] for p in _per_asset(portfolio, "tropical_cyclone"))
    if kind == "uncertainty":
        return {
            "status": "ok",
            "peril": "tropical_cyclone",
            "n_samples": options["nSamples"],
            "aai_mean": direct,
            "aai_std": 1.0,
            "aai_p5": 0.8 * direct,
            "aai_p50": direct,
            "aai_p95": 1.4 * direct,
        }
    if kind == "cost-benefit":
        return {
            "status": "ok",
            "peril": options.get("peril") or perils[0],
            "discount_rate": options["discountRate"],
            "tot_climate_risk": 10 * direct,
            "measures": [
                {"name": m.name, "cost": m.cost, "benefit": 2 * m.cost, "benefit_cost_ratio": 2.0}
                for m in options["measures"]
            ],
        }
    if kind == "supply-chain":
        return {
            "status": "ok",
            "mriot": "WIOD16 2010",
            "total_direct": direct,
            "total_indirect": 1.5 * direct,
            "amplification": 1.5,
            "by_sector": [{"sector": "utilities", "indirect": 1.5 * direct}],
        }
    if kind == "calibration":
        return {
            "status": "ok",
            "country": "KOR",
            "param": "v_half",
            "initial": 74.7,
            "calibrated": 78.7,
            "observed_annual_loss": 0.9 * direct,
        }
    return {
        "status": "ok",
        "n_tracks": 51,
        "total_impact": direct,
        "per_asset": _per_asset(portfolio, "tropical_cyclone"),
    }


def install(monkeypatch: pytest.MonkeyPatch, failing: tuple[str, ...] = ()) -> None:
    """Answer every run with :func:`result_body`; ``failing`` perils end as worker errors."""

    def run(
        kind: str, portfolio: Portfolio, perils: list[str], scenario: Scenario, options: dict[str, Any]
    ) -> Any:
        body = result_body(kind, portfolio, perils, options, failing)
        return worker.parse_result(kind, body, portfolio)

    monkeypatch.setattr(worker, "run", run)


def wait(store: PhysicalRiskStore, sid: str, rid: str, timeout: float = 10.0) -> Run:
    """Poll a run until it is done or failed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = store.poll_run(rid, session_id=sid)
        assert run is not None
        if run.status in ("done", "error"):
            return run
        time.sleep(0.01)
    pytest.fail(f"run {rid} did not finish within {timeout}s")
