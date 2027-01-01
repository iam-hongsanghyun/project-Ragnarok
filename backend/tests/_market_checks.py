"""The smallest model of the function checks of the market and policy parts, and the two ways a run is asked for.

One bus, one generator, one load, one snapshot. More snapshots (``hours``) only where a thing links hours: storage, ramps, windows, the stages of a chain. A yearly
amount counts with hours / 8760.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import linopy
import numpy as np
import pytest
from fastapi import HTTPException

import backend.app.main  # noqa: F401  (loads the routes, where the modules name their run options)
from backend.app.hook_registry import module_hooks as mh
from backend.app.session.payloads import RunPayload
from backend.run.engine.results import run_pypsa
from backend.run.queue import routes, submit

HOURS = 1
SIZE, COST, ETA, CO2, VOLL, RATE = 100.0, 20.0, 0.5, 0.2, 1000.0, 0.05


def load_of(hours: int) -> np.ndarray:
    """MW by hour: it rises by 1 MW an hour to 63."""
    return np.arange(64.0 - hours, 64.0)


def stamps_of(hours: int) -> list[str]:
    return [f"2030-01-01T{h:02d}:00:00" for h in range(hours)]


LOAD, STAMPS = load_of(HOURS), stamps_of(HOURS)
SHED = {"enableLoadShedding": True, "loadSheddingCost": VOLL}
Run = dict[str, Any]


def model(unit: dict[str, Any] | None = None, hours: int = HOURS, **sheets: Any) -> dict[str, Any]:
    """The smallest model. ``unit``: more columns of its generator; ``hours``: its snapshots; ``sheets``: more sheets, or others in their place."""
    stamps = stamps_of(hours)
    made: dict[str, Any] = {
        "buses": [{"name": "b"}], "carriers": [{"name": "gas", "co2_emissions": CO2}], "snapshots": [{"snapshot": s} for s in stamps],
        "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": SIZE, "marginal_cost": COST, "efficiency": ETA}],
        "loads": [{"name": "L", "bus": "b"}], "loads-p_set": [{"snapshot": s, "L": mw} for s, mw in zip(stamps, load_of(hours).tolist(), strict=True)],
    }
    made |= copy.deepcopy(sheets)
    if unit:
        made["generators"][0] |= unit
    return made


def _payload(given: dict[str, Any], scenario: dict[str, Any] | None, options: dict[str, Any]) -> RunPayload:
    return RunPayload(sessionId="none", model=copy.deepcopy(given), scenario={"discountRate": RATE, **(scenario or {})}, options={
        "snapshotStart": 0, "snapshotCount": len(given["snapshots"]), "enableLoadShedding": False, **copy.deepcopy(options)})


def run(given: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> Run:
    """The run as the queue takes it: the submission with its checks, then the solve."""
    made = submit._resolve_payload_model(_payload(given, scenario, options))
    submit._refuse_invalid_model(made)
    return run_pypsa(made.model, made.scenario or {}, made.options or {})


def dry_run(given: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    """``POST /api/queue`` with ``options.dryRun``: built and checked, not solved."""
    return asyncio.run(routes.enqueue_run(_payload(given, scenario, {**options, "dryRun": True})))


def refused(ask: Any, *args: Any, **options: Any) -> str:
    """What the user reads when ``ask`` (:func:`run` or :func:`dry_run`) is refused. Without the words that say it was a dry run."""
    with pytest.raises(HTTPException) as stopped:
        ask(*args, **options)
    assert stopped.value.status_code == 400
    return str(stopped.value.detail).removeprefix("Dry run: ")


@pytest.fixture
def no_solve(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any solve fails the test: an input that is missing is said before one."""
    def never(*_: Any, **__: Any) -> None:
        pytest.fail("a solve was started although an input is missing")

    monkeypatch.setattr(linopy.Model, "solve", never)


def series(result: Run, name: str, column: str) -> np.ndarray:
    """One column of an output series, as the results give it (``generators-p``, ``g``)."""
    return np.array([float(r[column]) for r in result["outputs"]["series"][name]])


def made(result: Run, unit: str = "g") -> np.ndarray:
    """MW by hour."""
    return series(result, "generators-p", unit)


def price(result: Run, bus: str = "b") -> np.ndarray:
    """Currency per MWh by hour."""
    return series(result, "buses-marginal_price", bus)


@dataclass(frozen=True)
class Function:
    """One function of the part.

    Attributes:
        name: as the test shows it.
        sheets, options, scenario, unit: what puts it in use, with its required values only.
        blank: the same places with every optional value there and empty (check 3).
        missing: what is taken away -> words of the message. The key is a path: ``options.reserveConfig.fraction``, ``sheets.RAGNAROK_X.0.price``.
        where: what every message names as the place to enter it.
        hours: snapshots of the model; more than one only where hours are linked.
    """

    name: str
    sheets: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    scenario: dict[str, Any] = field(default_factory=dict)
    unit: dict[str, Any] = field(default_factory=dict)
    blank: dict[str, Any] = field(default_factory=dict)
    missing: dict[str, str] = field(default_factory=dict)
    where: str = ""
    hours: int = HOURS

    def without(self, path: str = "") -> tuple[tuple[dict[str, Any], dict[str, Any]], dict[str, Any]]:
        """The run ``(model, scenario), options`` with the value at ``path`` taken away."""
        parts = copy.deepcopy({"sheets": self.sheets, "options": self.options, "scenario": self.scenario, "unit": self.unit})
        if path:
            *way, last = path.split(".")
            at: Any = parts
            for step in way:
                at = at[int(step)] if isinstance(at, list) else at[step]
            if way == ["unit"]:  # the generator has columns of its own under these
                at[last] = None
            else:
                del at[last]
        return (model(parts["unit"], self.hours, **parts["sheets"]), parts["scenario"]), parts["options"]

    def with_blanks(self) -> tuple[tuple[dict[str, Any], dict[str, Any]], dict[str, Any]]:
        """The run with every optional value stated and empty."""
        parts = copy.deepcopy({"sheets": self.sheets, "options": self.options, "scenario": self.scenario, "unit": self.unit})
        for path, names in self.blank.items():
            at: Any = parts
            for step in path.split("."):
                at = at[int(step)] if isinstance(at, list) else at[step]
            at.update(dict.fromkeys(names))
        return (model(parts["unit"], self.hours, **parts["sheets"]), parts["scenario"]), parts["options"]


def needing(functions: list[Function]) -> list[Any]:
    """The functions that need a value, one test each."""
    return [pytest.param(f, id=f.name) for f in functions if f.missing]


def check_stops(function: Function) -> None:
    """Check 2: without each required value in turn the run and the dry run stop with the same words, which name the input and where it is entered."""
    for path, said in function.missing.items():
        given, options = function.without(path)
        by_run, by_dry_run = refused(run, *given, **options), refused(dry_run, *given, **options)
        assert said in by_run and function.where in by_run, path
        assert by_dry_run == by_run, path


@contextlib.contextmanager
def without_module(*names: str) -> Iterator[None]:
    """The program as it is when the hooks of these modules are not loaded."""
    there = [h for kind in mh.registered() for h in mh.hooks(kind)]
    assert not (unknown := set(names) - {h.module for h in there}), f"no module is called {unknown}"
    kept = [h for h in there if h.module not in names]
    with mh.isolated(empty=True):
        for h in kept:
            mh.register(h.kind, h.hook_id, h.fn, module=h.module, order=h.order, payload_keys=h.payload_keys)
        yield
