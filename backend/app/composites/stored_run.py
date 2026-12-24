"""Series, sizes and effective costs of a stored run, as the results of plants read them."""
from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
row_exists_in = use("retirement_app.row_exists_in")
filter_series_by_period = use("utils.filter_series_by_period")

HOURS_PER_YEAR = 8760.0

#: ``name -> bundle`` (model, result with outputs, options, scenario); ``None`` for a run that is not there.
Opener = Callable[[str], dict[str, Any] | None]

_opener: Opener | None = None


def register_opener(opener: Opener) -> None:
    """How a stored run is opened by its name: the part that stores the runs says it in its ``hooks.py``."""
    global _opener
    _opener = opener


def open_run(name: str) -> dict[str, Any] | None:
    """The stored run ``name``; ``None`` when there is none, also when no part stores runs."""
    mh.load_modules()
    return None if _opener is None else _opener(name)


def to_float(v: Any, default: float = 0.0) -> float:
    """``v`` as a finite number, else ``default``."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


class StoredRunError(ValueError):
    """The stored run lacks what a reader needs."""


class StoredRun:
    """Series access for one stored run, optionally one investment period."""

    #: What is raised when the run lacks the series, or cannot be built again.
    error: type[ValueError] = StoredRunError

    def __init__(self, bundle: dict[str, Any], period: int | None) -> None:
        self.model: dict[str, list[dict[str, Any]]] = bundle.get("model") or {}
        result = bundle.get("result") or {}
        outputs = result.get("outputs") or {}
        series = outputs.get("series") or {}
        if not series:
            raise self.error("The run has no stored output series (was it solved and stored?).")
        self.static: dict[str, dict[str, dict[str, Any]]] = outputs.get("static") or {}
        self.options: dict[str, Any] = bundle.get("options") or {}
        self.scenario: dict[str, Any] = bundle.get("scenario") or {}
        self.meta: dict[str, Any] = result.get("runMeta") or {}
        self.period = period
        probe = next((rows for rows in series.values() if rows), [])
        total_rows = len(probe) or 1
        hours = to_float(self.meta.get("modeledHours"), 0.0)
        self.row_hours = hours / total_rows if hours > 0 else to_float(self.meta.get("snapshotWeight"), 1.0) or 1.0
        self.series = filter_series_by_period(series, period)
        rows = next((r for r in self.series.values() if r), [])
        self.snapshots: list[str] = [str(r.get("snapshot")) for r in rows]
        self.n = len(self.snapshots)
        self.w = np.full(self.n, self.row_hours, dtype=float)
        total_hours = total_rows * self.row_hours
        weights = self.meta.get("snapshotWeights") or []
        if len(weights) == len(probe):          # each snapshot has its own length; an older run has only the sum
            stamped = {"w": [{"period": r.get("period"), "hours": to_float(h)} for r, h in zip(probe, weights, strict=True)]}
            self.w = np.array([r["hours"] for r in filter_series_by_period(stamped, period)["w"]], dtype=float)
            total_hours = sum(to_float(h) for h in weights)
        self.years = float(self.w.sum()) / HOURS_PER_YEAR
        self.rows = {s: {str(r.get("name")): r for r in model_rows if r.get("name") not in (None, "")}
                     for s, model_rows in self.model.items() if isinstance(model_rows, list)}
        disc = self.scenario.get("discountRate")
        self.discount: float | None = to_float(disc) if disc not in (None, "") else None
        self._network: Any = None
        self.window_share = float(self.w.sum()) / total_hours if total_hours > 0 else 1.0   # period slice / stored window

    def network(self) -> Any:
        """The network rebuilt from the stored model, scenario and options (no solve): PyPSA's own effective costs live on it."""
        if self._network is None:
            from fastapi import HTTPException

            build_stored_network = use("network_engine.build_stored_network")
            try:
                self._network, _ = build_stored_network(self.model, self.scenario, self.options)
            except HTTPException as exc:
                raise self.error(f"Could not rebuild the run's network to read its effective costs: {exc.detail}") from exc
        return self._network

    def effective_capital(self, sheet: str, name: str) -> float:
        """PyPSA's effective capital cost of one component, per unit of nominal capacity, over the run window (currency per MW / MWh), times the share of the stored window a period slice covers.

        Read from ``n.components[<sheet>].capital_cost`` of the rebuilt network, i.e. PyPSA's ``periodized_cost`` without fom:
        ``overnight_cost x annuity(r, L) x n.nyears`` for an overnight row and the row's ``capital_cost`` as is otherwise.
        """
        try:
            return to_float(self.network().components[sheet].capital_cost[name]) * self.window_share
        except KeyError:
            return 0.0

    def effective_fom(self, sheet: str, name: str) -> float:
        """The row's ``fom_cost`` as PyPSA charges it: per unit of capacity for the run (per year in the workbook, times the years of the run)
        (``n.statistics.fom`` = ``fom_cost x p_nom_opt``), times the share of the stored window a period slice covers."""
        try:
            return to_float(self.network().components[sheet].static["fom_cost"][name]) * self.window_share
        except KeyError:
            return 0.0

    def col(self, sheet: str, name: str) -> np.ndarray:
        rows = self.series.get(sheet) or []
        return np.array([to_float(r.get(name)) for r in rows], dtype=float) if rows else np.zeros(self.n)

    def row(self, sheet: str, name: str) -> dict[str, Any]:
        return self.rows.get(sheet, {}).get(name, {})

    def capacity(self, sheet: str, name: str) -> float:
        comp = self.static.get(sheet, {}).get(name, {})
        attr = "e_nom_opt" if sheet == "stores" else "p_nom_opt"
        if comp.get(attr) is not None:
            return to_float(comp[attr])
        return to_float(self.row(sheet, name).get("e_nom" if sheet == "stores" else "p_nom"))

    def active(self, sheet: str, name: str) -> bool:
        """Whether the component is there in the period, by :mod:`backend.app.retirement.age` (always true for a single-period run)."""
        return self.period is None or row_exists_in(self.row(sheet, name), self.period)
