"""One day on one bus, stored as a project and sent the way a person sends it: for the function checks of the run core, the model tools and the components.

:class:`Desk` keeps the project, submits a run or a dry run through the API, and solves exactly what the submission would have put in the queue, so that a
value entered in Settings is read by the way the app reads it. No server, no worker and no data folder of the user are involved.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from linopy import Model as Problem

from backend.app import main
from backend.app.session import model_store, session_store
from backend.run.engine.results import run_pypsa
from backend.run.queue import files as queue_files
from backend.run.queue import queue as run_queue

SID = "checks"
STAMPS = tuple(f"2030-06-03 {hour:02d}:00:00" for hour in range(24))
NIGHT, DAY = 20.0, 80.0  # MW in the first and in the last twelve hours
LOAD = (NIGHT,) * 12 + (DAY,) * 12
ENERGY = sum(LOAD)  # MWh, 1200
SIZE, COST = 100.0, 10.0  # MW, currency per MWh
YEARS = 24 / 8760  # the share of a year that a run of one day has of a cost per year
Rows = dict[str, list[dict[str, Any]]]


def annuity(rate: float, years: float) -> float:
    """r / (1 - (1 + r)^-n); r for an endless life."""
    return rate if math.isinf(years) else rate / (1 - (1 + rate) ** -years)


def cost(result: dict[str, Any]) -> float:
    """The cost of a run, currency."""
    return float(result["runMeta"]["totalCost"])


def one_day(load: tuple[float, ...] = LOAD, generator: dict[str, Any] | None = None, **sheets: Any) -> Rows:
    """One bus, one generator, one load, 24 hours. ``generator``: columns to add or change; ``sheets``: sheets to add or replace."""
    return {
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 5}],
        "snapshots": [{"snapshot": t} for t in STAMPS[:len(load)]],
        "carriers": [{"name": "AC"}, {"name": "gas"}],
        "buses": [{"name": "b", "carrier": "AC", "v_nom": 100}],
        "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": SIZE, "marginal_cost": COST, **(generator or {})}],
        "loads": [{"name": "l", "bus": "b"}],
        "loads-p_set": [{"snapshot": t, "l": mw} for t, mw in zip(STAMPS, load)],
        **sheets,
    }


def series(result: dict[str, Any], sheet: str, name: str) -> list[float]:
    """A column of the outputs of a run, such as ``generators-p``; a component that stands still all day has none."""
    return [float(r.get(name) or 0.0) for r in result["outputs"]["series"].get(sheet) or []]


def reason(response: Any) -> str:
    """The text of a refusal, without the words that only say which of the two ways refused."""
    said = response.json()["detail"]
    said = said if isinstance(said, str) else json.dumps(said)
    for start in ("Dry run: ", "The run was not started: "):
        said = said.removeprefix(start)
    return said


@dataclass
class Desk:
    """A project and the ways to run it."""

    client: TestClient
    patch: pytest.MonkeyPatch
    sent: list[Any]

    def store(self, model: Rows, settings: dict[str, Any] | None = None, state: dict[str, Any] | None = None) -> None:
        """``settings``: what is entered in Settings, by the names of the table there; ``state``: other keys of the project."""
        model_store.save_model(SID, deepcopy(model), filename="checks")
        model_store.set_app_state(SID, state or {})
        if settings:
            self.settings(**settings)

    def settings(self, **values: Any) -> None:
        said = self.client.put("/api/session/run-settings", json={"sessionId": SID, "values": values})
        assert said.status_code == 200, said.text

    def model(self) -> Rows:
        return model_store.load_full_model(SID)

    def submit(self, options: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None) -> Any:
        return self.client.post("/api/queue", json={"sessionId": SID, "options": options or {}, "scenario": scenario or {}})

    def dry_run(self, options: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None) -> Any:
        """The same submission as a dry run, in which a solve is a failure of the test."""
        with self.patch.context() as patch:
            patch.setattr(Problem, "solve", lambda *_a, **_k: pytest.fail("a dry run was solved"))
            return self.submit({**(options or {}), "dryRun": True}, scenario)

    def solve(self, options: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None) -> dict[str, Any]:
        """Submit, and solve what would have been queued."""
        said = self.submit(options, scenario)
        assert said.status_code == 200, said.text
        payload = self.sent[-1]
        return run_pypsa(payload.model, payload.scenario or {}, payload.options or {})

    def post(self, path: str, **body: Any) -> Any:
        return self.client.post(path, json={"sessionId": SID, **body})


def open_desk(tmp_path: Path, patch: pytest.MonkeyPatch) -> Desk:
    """A desk whose files are all below ``tmp_path``."""
    sent: list[Any] = []
    item = type("Item", (), {"id": "1", "status": "queued"})()
    patch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    patch.setattr(queue_files, "_QUEUE_DIR", tmp_path / "queue")
    patch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    for name in ("_enqueue_payload", "enqueue_payload"):
        patch.setattr(run_queue, name, lambda payload: (sent.append(payload), (item, 1))[1])
    run_queue._run_queue.clear()
    return Desk(TestClient(main.app), patch, sent)


@dataclass(frozen=True)
class Function:
    """One function that a run puts in use: a row of the table of a check file.

    Attributes:
        options: the options that put it in use, with every required value and no optional one.
        model: the smallest model in which it does something.
        required: field of ``options`` (``block.key``) or of the model (``sheet[row].column``) -> words the error must have.
        formula: reads the result of a run with ``full`` and compares it with the formula stated there.
        full: options with optional values too, where the formula needs them.
        full_model: the model for them.
    """

    model: Callable[[], Rows]
    options: dict[str, Any] = field(default_factory=dict)
    required: dict[str, tuple[str, ...]] = field(default_factory=dict)
    formula: Callable[[dict[str, Any]], None] | None = None
    full: dict[str, Any] = field(default_factory=dict)
    full_model: Callable[[], Rows] | None = None


def merged(options: dict[str, Any], more: dict[str, Any]) -> dict[str, Any]:
    """``more`` over ``options``; a block is filled up, not replaced."""
    out = deepcopy(options)
    for key, value in more.items():
        out[key] = merged(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else deepcopy(value)
    return out


def _emptied(block: Any, path: list[str]) -> bool:
    """Set the value at ``path`` to ``None``; a key may have dots of its own (``ccgt.capex``). Whether there was one."""
    if isinstance(block, list):
        return _emptied(block[int(path[0])], path[1:])
    whole = ".".join(path)
    if whole in block:
        given, block[whole] = block[whole], None
        return given is not None
    return _emptied(block[path[0]], path[1:])


def without(function: Function, field_name: str) -> tuple[Rows, dict[str, Any]]:
    """The model and the options of a function with one required value left empty."""
    model, options = deepcopy(function.model()), deepcopy(function.options)
    if "[" in field_name:
        sheet, rest = field_name.split("[", 1)
        row, column = rest.split("].", 1)
        given = model[sheet][int(row)].pop(column, None) is not None
    else:
        given = _emptied(options, field_name.split("."))
    assert given, f"{field_name} is not given in the first place"
    return model, options


def cases(functions: dict[str, Function]) -> list[Any]:
    """``(function, required field)`` of every row that has one."""
    return [pytest.param(name, key, id=f"{name}-{key}") for name, f in functions.items() for key in f.required]


def check_missing(desk: Desk, function: Function, field_name: str) -> None:
    """Check 2: the submission and the dry run stop with the same error, which names the input and where it is entered."""
    model, options = without(function, field_name)
    desk.store(model)
    submitted, dry = desk.submit(options), desk.dry_run(options)
    assert dry.status_code == 400, f"the dry run went on without {field_name}: {dry.text}"
    assert submitted.status_code == 400, f"the run was queued without {field_name}; the dry run says: {reason(dry)}"
    assert reason(submitted) == reason(dry)
    assert not desk.sent
    lacking = [word for word in function.required[field_name] if word.lower() not in reason(dry).lower()]
    assert not lacking, f"{lacking} not in: {reason(dry)}"


def check_required_only(desk: Desk, function: Function) -> dict[str, Any]:
    """Check 3: with the required values alone it is built and solved."""
    desk.store(function.model())
    dry = desk.dry_run(function.options)
    assert dry.status_code == 200, dry.text
    return desk.solve(function.options)


def check_formula(desk: Desk, function: Function) -> None:
    """Check 4: the result is that of the formula."""
    desk.store((function.full_model or function.model)())
    function.formula(desk.solve(merged(function.options, function.full)))


@dataclass(frozen=True)
class Step:
    """One function that changes the model of the project through a route: a row of the table of a check file.

    Attributes:
        path: the route.
        body: what it is sent, with every required value and no optional one.
        required: field of ``body`` (``a.b``) -> words the error must have.
        formula: reads the project (and the reply) after ``full`` was applied and compares them with the formula stated there.
        full: fields over those of ``body``, where the formula needs them.
        model: the smallest model in which it does something.
        previews: the route takes ``apply``; without it nothing is written, which is its dry run.
        preview_path: the route that shows what ``path`` would write, where that is another one.
    """

    path: str
    body: dict[str, Any] = field(default_factory=dict)
    required: dict[str, tuple[str, ...]] = field(default_factory=dict)
    formula: Callable[[Desk, dict[str, Any]], None] | None = None
    full: dict[str, Any] = field(default_factory=dict)
    model: Callable[[], Rows] = one_day
    previews: bool = True
    preview_path: str = ""

    def send(self, desk: Desk, body: dict[str, Any], apply: bool = True) -> Any:
        if self.preview_path:
            return desk.post(self.path if apply else self.preview_path, **body)
        return desk.post(self.path, **body, **({"apply": apply} if self.previews else {}))


def check_step_missing(desk: Desk, step: Step, field_name: str) -> None:
    """Check 2: the preview and the write stop with the same error, which names the input and where it is entered; the model stays as it was."""
    desk.store(step.model())
    before = desk.model()
    _, body = without(Function(dict, step.body), field_name)
    write, preview = step.send(desk, body), step.send(desk, body, apply=False)
    assert write.status_code == 400, f"it went on without {field_name}: {write.text}"
    assert (preview.status_code, reason(preview)) == (write.status_code, reason(write))
    assert desk.model() == before
    lacking = [word for word in step.required[field_name] if word.lower() not in reason(write).lower()]
    assert not lacking, f"{lacking} not in: {reason(write)}"


def check_step_required_only(desk: Desk, step: Step) -> dict[str, Any]:
    """Check 3: the required values are enough, and what is written can be built."""
    desk.store(step.model())
    said = step.send(desk, step.body)
    assert said.status_code == 200, said.text
    dry = desk.dry_run()
    assert dry.status_code == 200, dry.text
    return said.json()


def check_step_formula(desk: Desk, step: Step) -> None:
    """Check 4: what is written has the numbers of the formula."""
    desk.store(step.model())
    said = step.send(desk, merged(step.body, step.full))
    assert said.status_code == 200, said.text
    step.formula(desk, said.json())
