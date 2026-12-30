"""How the core reads the run settings of a project, without importing the part that defines them.

The part ``run/scenarios`` knows every run setting: its name, its limits and where the app state holds it. It hands its functions over with
:func:`register` in its ``hooks.py``; the core asks :func:`reader`. Without the part no setting is known: nothing is read or changed, and a
``RAGNAROK_RunSettings`` sheet stays in the model as any other sheet.
"""
from __future__ import annotations

from typing import Any, Protocol

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")


class RunSettings(Protocol):
    """What the core asks of the run settings. ``state`` is the project's app state (:mod:`backend.app.project_settings.app_state`)."""

    def split_from_model(self, model: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """``(model without the sheet of the settings, its values or None)``."""

    def apply(self, state: dict[str, str] | None, values: dict[str, Any], *, labels: list[str] | None = None, step_hours: float = 1.0,
              filename: str | None = None) -> dict[str, str]:
        """``state`` with ``values`` written into it."""

    def window_for_model(self, state: dict[str, str], labels: list[str], *, filename: str, previous_filename: str,
                         previous_labels: list[str]) -> dict[str, str]:
        """``state`` for a model that takes the place of another one in the same session."""

    def read(self, state: dict[str, str] | None) -> dict[str, Any]:
        """The current value of every setting."""

    def payload_defaults(self, state: dict[str, str] | None) -> tuple[dict[str, Any], dict[str, Any]]:
        """``(scenario, options)`` of a run from the project's own settings."""

    def fill_unset(self, scenario: dict[str, Any] | None, options: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
        """``(scenario, options)`` of a run with every emptied setting (``None``) at its default."""


class _NoSettings:
    """No part has registered: no setting is known."""

    def split_from_model(self, model: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        return model, None

    def apply(self, state: dict[str, str] | None, values: dict[str, Any], *, labels: list[str] | None = None, step_hours: float = 1.0,
              filename: str | None = None) -> dict[str, str]:
        return dict(state or {})

    def window_for_model(self, state: dict[str, str], labels: list[str], *, filename: str, previous_filename: str,
                         previous_labels: list[str]) -> dict[str, str]:
        return state

    def read(self, state: dict[str, str] | None) -> dict[str, Any]:
        return {}

    def payload_defaults(self, state: dict[str, str] | None) -> tuple[dict[str, Any], dict[str, Any]]:
        return {}, {}

    def fill_unset(self, scenario: dict[str, Any] | None, options: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
        return dict(scenario or {}), dict(options or {})


_reader: RunSettings = _NoSettings()


def register(reader: RunSettings) -> None:
    """Hand over the functions of the run settings (a module that has them will do)."""
    global _reader
    _reader = reader


def reader() -> RunSettings:
    """The registered functions, or those of a program without run settings."""
    mh.load_modules()
    return _reader
