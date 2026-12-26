"""Backend registry — selects the optimisation backend for a run.

A run picks its backend via ``options["backend"]`` (default ``"pypsa"``). This
module owns the mapping from that string to a concrete adapter instance, so
adding a future backend is a one-line :func:`register_backend` call and the
rest of the app keeps calling :func:`get_backend`.
"""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

from .base import Backend, BackendError

PypsaBackend = use("engine.PypsaBackend")

DEFAULT_BACKEND = "pypsa"

_BACKENDS: dict[str, Backend] = {}


def register_backend(backend: Backend) -> None:
    """Register a backend under its ``name`` (last writer wins)."""
    _BACKENDS[backend.name.lower()] = backend


# Reference adapter is always available.
register_backend(PypsaBackend())

#: Engines Ragnarok had once. An old project, scenario or queued run can still name one: it opens as it was saved, and a
#: run of it stops with this text. It is never switched to another engine without the user.
REMOVED_ENGINES: dict[str, str] = {
    "mago": "This project is set to run on the engine 'mago', which is no longer part of Ragnarok. "
            "To run it with PyPSA (least-cost dispatch, so other results), set the engine to PyPSA: Run > Queue > Solver, "
            "or the run setting backend = pypsa.",
}


def _key(name: Any) -> str:
    return str(name or DEFAULT_BACKEND).strip().lower() or DEFAULT_BACKEND


def is_removed(name: Any) -> bool:
    """Whether ``name`` is an engine Ragnarok had once."""
    return _key(name) in REMOVED_ENGINES


def engine_problem(options: dict[str, Any] | None) -> str | None:
    """Why a run with these options has no engine to run on, or ``None``."""
    try:
        get_backend((options or {}).get("backend"))
    except BackendError as exc:
        return str(exc)
    return None


def get_backend(name: str | None = None) -> Backend:
    """Return the backend for ``name``, defaulting to PyPSA.

    Raises:
        BackendError: if ``name`` is given but not registered, or was removed.
    """
    key = _key(name)
    backend = _BACKENDS.get(key)
    if backend is None:
        if key in REMOVED_ENGINES:
            raise BackendError(REMOVED_ENGINES[key])
        available = ", ".join(sorted(_BACKENDS)) or "(none)"
        raise BackendError(f"Unknown backend '{name}'. Available: {available}.")
    return backend


def available_backends() -> list[dict[str, Any]]:
    """Return the capability descriptor of every registered backend."""
    return [b.capabilities() for b in _BACKENDS.values()]
