"""``/api/market/games``: the offers of a day as a game between companies. Neither the project nor a stored run is changed."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use

from ..market_clock import settings as run_settings
from ..market_clock.files import RunError
from ..market_clock.store import RunStore
from . import jobs
from . import settings as game_settings
from .day import Day, Source, from_opening
from .game import look

events_bus = use("events.events_bus")
mago_gate = use("project_settings.mago_gate")
model_store = use("session.model_store")
refuse_while_off = use("options.refuse_while_off")

router = APIRouter(prefix="/api/market/games", tags=["market"])


def _require_mago() -> None:
    """Return HTTP 501 whenever the optional Mago extension is inactive."""
    if reason := mago_gate.unavailable_reason():
        raise HTTPException(501, reason)


class GameRequest(BaseModel):
    sessionId: str = "default"
    day: str = Field(..., description="The day that is played, YYYY-MM-DD.")
    run: str = Field("", description="Stored market run whose state before the day counts; blank = the opening state of the project.")
    settings: dict[str, Any] = Field({}, description="Settings to use in place of the stored ones; they are not saved.")
    runSettings: dict[str, Any] = Field({}, description="For the opening state: settings of the market run to use in place of the stored ones; they are not saved.")


class SettingsRequest(BaseModel):
    sessionId: str = "default"
    settings: dict[str, Any] = Field(..., description="Settings to change; null removes one.")


def _answer[T](work: Callable[[], T]) -> T:
    """The result; a game or run that is not there is 404, and a value that does not fit 422 with its table, row and column."""
    try:
        return work()
    except RunError as exc:
        raise HTTPException(404 if str(exc).startswith("no ") else 409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _state(session: str) -> dict[str, str]:
    state = model_store.get_app_state(session)
    if state is None:
        raise HTTPException(409, f"No project in session {session!r}. Open or make one first.")
    return state


def _settings(session: str, more: dict[str, Any]) -> dict[str, Any]:
    return _answer(lambda: game_settings.clean(game_settings.stored(_state(session)) | more))


def _source(body: GameRequest) -> Source:
    if body.run:
        store = _answer(lambda: RunStore(body.run))
        return _answer(lambda: Source(store.sheets(), store.meta()["settings"], store.state_before(body.day), body.day, body.run))
    model = model_store.load_full_model(body.sessionId)
    if not model:
        raise HTTPException(409, f"No model in session {body.sessionId!r}.")
    return _answer(lambda: from_opening({k: v for k, v in model.items() if v}, run_settings.clean(run_settings.stored(_state(body.sessionId)) | body.runSettings), body.day))


@router.post("/settings")
def set_settings(body: SettingsRequest) -> dict[str, Any]:
    """Change settings of the project and return them all; without any, they are only returned."""
    _require_mago()
    now = _settings(body.sessionId, body.settings)
    if model_store.set_app_state(body.sessionId, {game_settings.STATE_KEY: json.dumps(now, ensure_ascii=False)}, replace=False) is None:
        raise HTTPException(409, f"No project in session {body.sessionId!r}.")
    events_bus.publish(body.sessionId, "session.appState", {"keys": [game_settings.STATE_KEY]})
    return {"settings": now}


@router.post("/check")
def check(body: GameRequest) -> dict[str, Any]:
    """The companies that play with their markups, and how many dispatches the search may take. Nothing is dispatched or stored."""
    _require_mago()
    refuse_while_off(body.sessionId, "actor-market-stages")
    now, source = _settings(body.sessionId, body.settings), _source(body)
    return {"day": body.day, "run": body.run, "settings": now, "count": _answer(lambda: look(Day(source), now))}


@router.get("")
def list_games() -> dict[str, Any]:
    _require_mago()
    return {"games": _answer(jobs.listed)}


@router.post("")
def start_game(body: GameRequest) -> dict[str, Any]:
    """Start a game on a copy of the day's inputs."""
    _require_mago()
    refuse_while_off(body.sessionId, "actor-market-stages")
    now, source = _settings(body.sessionId, body.settings), _source(body)
    return _answer(lambda: jobs.start(source, now, body.sessionId))


@router.get("/{game}")
def get_game(game: str) -> dict[str, Any]:
    """A game, how far it is, what it found, and every profile that was dispatched."""
    _require_mago()
    return _answer(lambda: jobs.describe(game, full=True))


@router.post("/{game}/stop")
def stop_game(game: str) -> dict[str, Any]:
    _require_mago()
    return _answer(lambda: jobs.stop(game))


@router.post("/{game}/continue")
def continue_game(game: str) -> dict[str, Any]:
    _require_mago()
    refuse_while_off(_answer(lambda: jobs.describe(game))["session"], "actor-market-stages")
    return _answer(lambda: jobs.go_on(game))


@router.delete("/{game}")
def delete_game(game: str) -> dict[str, Any]:
    _require_mago()
    _answer(lambda: jobs.delete(game))
    return {"deleted": game}
