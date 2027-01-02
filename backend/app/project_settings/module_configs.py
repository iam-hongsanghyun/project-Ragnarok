"""Numbers a module calculates with that are no data of the model: tolerances, seeds, thresholds, window lengths (Settings -> Calculation).

One object setting for each module, kept in the Settings object of the project (``project_ragnarok_settings``) under its key. The module states them
(``numbers`` of :class:`backend.app.hook_registry.statements.Inputs`), with their defaults, and nobody else: it asks for its numbers (:func:`of_session` in a request, :func:`of_run` inside a run) and holds none
itself. Only what the user changed is stored. The screen has the same fields (``app/project_settings/logic/moduleConfigs.ts``), an agent
reads and writes them as run settings (:mod:`backend.run.scenarios.run_settings`).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use


@dataclass(frozen=True)
class Field:
    """One number, or one of ``choices``."""

    label: str
    default: Any
    unit: str
    meaning: str
    low: float | None = None
    high: float | None = None
    whole: bool = False
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Numbers:
    """The numbers that one module states of a setting. Two modules may have numbers in one setting."""

    label: str
    fields: dict[str, Field]
    #: A run reads them, so they go into its options. The others belong to requests.
    in_a_run: bool = False


def every() -> dict[str, Numbers]:
    """setting -> its heading on the screen and its fields, as the modules state them."""
    return {key: Numbers(parts[0].label, {n: f for p in parts for n, f in p.fields.items()}, any(p.in_a_run for p in parts))
            for key, parts in use("hook_registry.statements").module_numbers().items()}


def default(key: str) -> dict[str, Any]:
    """The setting as a new project has it."""
    return {name: f.default for name, f in every()[key].fields.items()}


def text(key: str) -> str:
    """The fields in one sentence, for the table of the settings."""
    title, fields = every()[key].label, every()[key].fields
    return f"{title}, numbers of the calculation: " + " ".join(
        f"{name}{f' ({f.unit})' if f.unit else ''}{f' [{chr(124).join(f.choices)}]' if f.choices else ''}: {f.meaning}" for name, f in fields.items()
    ) + " Fields that are not stated keep their value, {} = the defaults."


def coerce(key: str, value: Any) -> dict[str, Any]:
    """The stated fields, from an object or its JSON text. Raises ``HTTPException(400)`` naming the field and what it takes."""
    def refuse(message: str) -> HTTPException:
        return HTTPException(status_code=400, detail=f"Run setting {key}: {message}")

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise refuse("not valid JSON.") from None
    if not isinstance(value, dict):
        raise refuse("give an object.")
    fields = every()[key].fields
    if unknown := sorted(set(value) - set(fields)):
        raise refuse(f"unknown field(s) {', '.join(unknown)}; valid: {', '.join(fields)}.")
    out: dict[str, Any] = {}
    for name, given in value.items():
        f = fields[name]
        if given is None:
            continue
        if f.choices:
            if given not in f.choices:
                raise refuse(f"{name} must be one of {', '.join(f.choices)}, got {given!r}.")
            out[name] = given
            continue
        number = isinstance(given, (int, float)) and not isinstance(given, bool) and math.isfinite(given)
        zero_ok = name != "xTol"
        if not number or (f.whole and given != int(given)) or (f.low is not None and (given < f.low or (given == f.low == 0 and not zero_ok))) or (f.high is not None and given > f.high):
            reach = (f" {'from' if zero_ok else 'above'} {f.low:g}" if f.low is not None else "") + (f" to {f.high:g}" if f.high is not None else "")
            raise refuse(f"{name} must be a {'whole ' if f.whole else ''}number{reach}{f' ({f.unit})' if f.unit else ''}, got {given!r}.")
        out[name] = int(given) if f.whole else float(given)
    return out


def complete(key: str, stored: Any) -> dict[str, Any]:
    """Every field of the setting: what is stored, and the default for the rest."""
    fields = every()[key].fields
    return {**default(key), **{k: v for k, v in (stored if isinstance(stored, dict) else {}).items() if k in fields and v is not None}}


def of_session(session_id: str, key: str) -> dict[str, Any]:
    """The setting as the session's project holds it."""
    model_store = use("session.model_store")
    run_settings = use("project_settings.run_settings")
    return complete(key, run_settings.reader().read(model_store.get_app_state(session_id)).get(key))


def of_run(options: dict[str, Any] | None, key: str) -> dict[str, Any]:
    """The setting a run was submitted with (``options.<key>``)."""
    return complete(key, (options or {}).get(key))
