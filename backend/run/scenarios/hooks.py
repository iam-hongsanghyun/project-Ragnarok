"""The cell changes of a scenario, and the run settings for the core (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

from . import run_settings
from .overrides import apply_model_overrides, override_problems

mh = use("hook_registry.module_hooks")
core_run_settings = use("project_settings.run_settings")


def _apply(data: dict[str, Any]) -> dict[str, Any]:
    """Per-scenario model overrides (capacity, etc.), applied to the snapshot now so the solved and stored run
    reflects them (batch scenario runs differ here)."""
    overrides = (data.get("options") or {}).get("modelOverrides") or []
    if isinstance(overrides, list):  # one that cannot be made is left out here, so that the check before the run still sees it and refuses the run
        overrides = [o for o in overrides if not override_problems(data["model"], [o])]
        data["model"] = apply_model_overrides(data["model"], overrides)
    return data


mh.register("submit", "scenario-overrides", _apply, module="scenario-overrides", order=10)
core_run_settings.register(run_settings)
