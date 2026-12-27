"""A run submitted with ``options.dryRun``: built and checked as the run would be, not solved and not put in the queue."""
from __future__ import annotations

import contextlib
from typing import Any

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

get_backend = use("engines.get_backend")


class _FirstStage(BaseException):
    """Leaves a chain at its first stage. Not an ``Exception``: a chain may report those as a failed stage."""


def asked(payload: RunPayload) -> bool:
    """True when the submitter, or else the project's own settings, ask for a dry run."""
    return bool((payload.options or {}).get("dryRun"))


async def answer(payload: RunPayload) -> dict[str, Any]:
    """The reply to a submitted dry run whose payload is complete and already passed the checks before a run.

    Raises:
        HTTPException: 400 with the reason the run would fail for.
    """
    return await run_in_threadpool(_build, payload)


def _build(payload: RunPayload) -> dict[str, Any]:
    model, scenario, options = payload.model or {}, payload.scenario or {}, payload.options or {}
    backend = get_backend(options.get("backend"))
    chain = bool(options.get("chainRun"))
    try:
        built = _first_stage(backend, model, scenario, options) if chain else backend.prepare(model, scenario, options)
    except HTTPException as exc:
        raise HTTPException(status_code=400, detail=f"Dry run: {exc.detail}") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Dry run: the run would fail while it is built: {exc}") from exc
    return {
        "id": None, "status": "checked", "position": None, "dryRun": True, "built": built,
        "message": "Dry run (the setting dryRun is on): the model was checked and built, not solved, and nothing was put in the queue."
        + (" Of the chain only the first stage was built; the later ones start from its results." if chain else "")
        + " Send options.dryRun=false, or switch the setting off, to solve.",
    }


def _first_stage(backend: Any, model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    runner = use("chain.runner")

    built: dict[str, Any] = {}

    def stop(*stage: Any) -> dict[str, Any]:
        built.update(backend.prepare(*stage))
        raise _FirstStage

    with contextlib.suppress(_FirstStage):
        runner.solve(stop, model, scenario, options)
    return built
