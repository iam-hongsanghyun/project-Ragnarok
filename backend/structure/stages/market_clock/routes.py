"""``/api/market``: check the inputs of a market run, set it, start, follow, stop and continue it, and read its tables by page."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use
from backend.structure.stages.chain import settings as chain_settings

from ..market_optimise.sheets import chain_settings_used
from . import jobs
from . import settings as run_settings
from .inputs import check_inputs
from .parts import connected
from .store import RunError, RunStore, result_tables

events_bus = use("events.events_bus")
mago_gate = use("project_settings.mago_gate")
model_store = use("session.model_store")
refuse_while_off = use("options.refuse_while_off")
default_page_size = use("session.default_page_size")
app_state = use("project_settings.app_state")

router = APIRouter(prefix="/api/market", tags=["market"])
#: Query names of the table reader; every other one is a column.
_READER = ("table", "offset", "limit", "since", "until")


def _answer[T](work: Callable[[], T]) -> T:
    """The result; a run that is not there is 404, and a value that does not fit 422 with its table, row and column."""
    try:
        return work()
    except RunError as exc:
        raise HTTPException(404 if str(exc).startswith("no market run") else 409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _state(session: str) -> dict[str, str]:
    state = model_store.get_app_state(session)
    if state is None:
        raise HTTPException(409, f"No project in session {session!r}. Open or make one first.")
    return state


def _settings(session: str, more: dict[str, Any] | None = None) -> dict[str, Any]:
    stored = _answer(lambda: run_settings.stored(_state(session)))
    return stored if not more else _answer(lambda: run_settings.changed(stored, more))


def _period(settings: dict[str, Any]) -> dict[str, Any]:
    every, unit = run_settings.period(settings)
    return {"every": every, "unit": unit}


def _sheets(session: str) -> Tables:
    model = model_store.load_full_model(session)
    if not model:
        raise HTTPException(409, f"No model in session {session!r}.")
    sheets = {k: v for k, v in model.items() if v}
    if chain := _state(session).get(chain_settings.STATE_KEY):  # an optimised stage follows the settings of the chain, which the sheets do not have
        sheets[app_state.SHEET] = app_state.to_rows({chain_settings.STATE_KEY: chain})
    return sheets


class CheckRequest(BaseModel):
    sessionId: str = "default"
    settings: dict[str, Any] = Field({}, description="Settings to try in place of the stored ones; they are not saved.")


class StartRequest(CheckRequest):
    title: str = ""


class SettingsRequest(BaseModel):
    sessionId: str = "default"
    settings: dict[str, Any] = Field(..., description="Settings to change; null removes one.")


@router.get("/settings")
def get_settings(session_id: str = "default") -> dict[str, Any]:
    """The settings of the project, how each stage is done, the length of one round, what is missing, the parts that are connected, and by stage the
    settings of the chain it reads when it is optimised (set on the Chain tab)."""
    now = _settings(session_id)
    return {
        "settings": now, "stages": run_settings.choices(now), "period": _period(now), "missing": run_settings.missing(now), "connected": _answer(connected),
        "chainSettings": chain_settings_used(chain_settings.stored(_state(session_id))),
    }


@router.post("/settings")
def set_settings(body: SettingsRequest) -> dict[str, Any]:
    """Change settings of the project."""
    now = _settings(body.sessionId, body.settings)
    if model_store.set_app_state(body.sessionId, {run_settings.STATE_KEY: json.dumps(now, ensure_ascii=False)}, replace=False) is None:
        raise HTTPException(409, f"No project in session {body.sessionId!r}.")
    events_bus.publish(body.sessionId, "session.appState", {"keys": [run_settings.STATE_KEY]})
    return get_settings(body.sessionId)


def _checked(sheets: Tables, settings: dict[str, Any]) -> dict[str, Any]:
    """The check of every run a start makes. What does not hold for all of them names its policy set."""
    each = run_settings.one_each(settings)
    found = [_answer(lambda own=own: check_inputs(sheets, own)) for own in each]  # type: ignore[misc]

    def joined(key: str) -> list[str]:
        out = []
        for own, one in zip(each, found):
            out += [t if all(t in other[key] for other in found) else f"{own.get('policy') or 'no policy'}: {t}" for t in one[key]]
        return list(dict.fromkeys(out))

    return found[0] | {"ok": all(f["ok"] for f in found), "problems": joined("problems"), "notes": joined("notes"), "runs": len(each)}


def _require_mago_if_used(settings: dict[str, Any]) -> None:
    """Return HTTP 501 when ``actors`` is ``"mago"`` and the Mago extension is inactive."""
    if settings.get("actors") == "mago" and (reason := mago_gate.unavailable_reason()):
        raise HTTPException(501, reason)


def start_problems(session: str) -> list[str]:
    """Every reason a start would be refused for (:func:`check` and :func:`start_run`), for the list of run choices."""
    try:
        now = _settings(session)
        _require_mago_if_used(now)
        return _checked(_sheets(session), now)["problems"]
    except HTTPException as exc:
        return [str(exc.detail)]


@router.post("/check")
def check(body: CheckRequest) -> dict[str, Any]:
    """Everything that would stop a run, and remarks. Nothing is changed."""
    now = _settings(body.sessionId, body.settings)
    _require_mago_if_used(now)
    sheets = _sheets(body.sessionId)
    return _checked(sheets, now) | {"settings": now}


@router.get("/runs")
def list_runs() -> dict[str, Any]:
    return {"runs": _answer(jobs.listed)}


@router.post("/runs")
def start_run(body: StartRequest) -> dict[str, Any]:
    """Start a run on a copy of the model and settings as they are now. With ``policies`` one run for each set, one after the other: the answer is the
    first, and ``together`` names all."""
    now = _settings(body.sessionId, body.settings)
    _require_mago_if_used(now)
    sheets = _sheets(body.sessionId)
    checked = _checked(sheets, now)
    if not checked["ok"]:
        raise HTTPException(422, "\n".join(checked["problems"]))
    each = run_settings.one_each(now)
    if len(each) > 1:
        return _answer(lambda: jobs.start_together(sheets, each, body.title, body.sessionId))
    return _answer(lambda: jobs.start(sheets, now, body.title, body.sessionId))


@router.get("/runs/{run}")
def get_run(run: str) -> dict[str, Any]:
    """A run, how far it is, and its steps with remarks and daily prices."""
    return _answer(lambda: jobs.describe(run) | {"log": RunStore(run).steps(), "tables": result_tables()})


@router.post("/runs/{run}/stop")
def stop_run(run: str) -> dict[str, Any]:
    return _answer(lambda: jobs.stop(run))


@router.post("/runs/{run}/continue")
def continue_run(run: str) -> dict[str, Any]:
    refuse_while_off(_answer(lambda: jobs.describe(run))["session"], "actor-market-stages")  # the session is that of the stored run, which the request does not name
    return _answer(lambda: jobs.go_on(run))


@router.delete("/runs/{run}")
def delete_run(run: str) -> dict[str, Any]:
    _answer(lambda: jobs.delete(run))
    return {"deleted": run}


@router.get("/runs/{run}/table")
def read_table(run: str, request: Request, table: str, offset: int = 0, limit: int | None = None, since: str | None = None, until: str | None = None) -> dict[str, Any]:
    """A page of a result table. Every other query parameter is a column with the value it must have; an empty one asks for a blank."""
    if offset < 0 or (limit is not None and limit < 1):
        raise HTTPException(422, "offset must be 0 or more and limit 1 or more")
    where = {k: v for k, v in request.query_params.items() if k not in _READER}
    return _answer(lambda: RunStore(run).page(table, offset, limit or default_page_size(), where, since, until))


@router.get("/runs/{run}/state")
def read_state(run: str, year: int | None = None, at: str = "close") -> dict[str, Any]:
    """The state tables now, or at the opening (``at=open``) or the close (``at=close``) of a year."""
    if at not in ("open", "close"):
        raise HTTPException(422, "at is open or close")
    name = "latest" if year is None else f"{at}:{year:04d}"
    found = _answer(lambda: RunStore(run).state(name))
    if found is None:
        raise HTTPException(404, f"{run} has no state at the {at} of {year}" if year else f"{run} has done no step yet")
    return {"run": run, "at": name, "tables": found["tables"] if year is None else found}
