"""The register of experimental functions (``backend/data/config/experimental.json``) and what a run may do with it.

An experimental function is one that no person has confirmed yet. While the switch of the project is off (Settings > Project defaults >
Experimental functions) no run that uses one starts: the app refuses it at the submission, at the dry run and in the worker
(:mod:`backend.run.queue.options.experimental_use`), and the MCP server before it sends the run, all with :func:`run_refusal`.

It stands beside ``backend.paths`` because both the app and :mod:`backend.mcp` read it, and the MCP server never imports ``backend.app``.
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from backend.paths import BACKEND_DIR

#: App-state key holding the Settings JSON (same key as ``backend.app.project_settings.app_state.SETTINGS_KEY``).
SETTINGS_KEY = "project_ragnarok_settings"

_CONFIG_PATH = BACKEND_DIR / "data" / "config" / "experimental.json"


@lru_cache(maxsize=1)
def load_experimental_config() -> dict[str, Any]:
    """Load the single experimental-function registry from disk."""
    if not _CONFIG_PATH.is_file():
        return {"version": 1, "entries": [], "confirmed": []}
    return json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))


def reset_cache() -> None:
    """Clear the cached registry (used by tests)."""
    load_experimental_config.cache_clear()


def _entries() -> list[dict[str, Any]]:
    raw = load_experimental_config().get("entries")
    return raw if isinstance(raw, list) else []


def entry_for_tool(tool_name: str) -> dict[str, Any] | None:
    """Return the experimental registry entry owning ``tool_name``, or ``None``."""
    for entry in _entries():
        if tool_name in (entry.get("mcp_tools") or ()):
            return entry
    return None


def entry_for_option(option_key: str) -> dict[str, Any] | None:
    """Return the experimental registry entry owning a ``submit_solve`` option key, or ``None``."""
    for entry in _entries():
        if option_key in (entry.get("options") or ()):
            return entry
    return None


def entry_for_study(study_id: str) -> dict[str, Any] | None:
    """Return the experimental registry entry owning a ``describe_studies`` id, or ``None``."""
    for entry in _entries():
        if study_id in (entry.get("studies") or ()):
            return entry
    return None


def entry_for_sheet(sheet: str) -> dict[str, Any] | None:
    """Return the experimental registry entry owning a model sheet, or ``None``."""
    for entry in _entries():
        if sheet in (entry.get("sheets") or ()):
            return entry
    return None


def entry_for_route(method: str, address: str) -> dict[str, Any] | None:
    """Return the experimental registry entry owning a route (``POST``, ``/api/outages``; the address as the app declares it), or ``None``."""
    for entry in _entries():
        if f"{method} {address}" in (entry.get("routes") or ()):
            return entry
    return None


def _row_acts(row: Any) -> bool:
    """Whether a row of a sheet says anything: it has a value, and does not say ``enabled`` = false (the screen keeps the sheets of the horizon while they are off)."""
    if not isinstance(row, dict) or all(v is None or (isinstance(v, str) and not v.strip()) for v in row.values()):
        return False
    return "enabled" not in row or str(row["enabled"]).strip().lower() in ("true", "1", "1.0", "yes")


def acting_rows(model: dict[str, Any] | None, sheet: str) -> int:
    """How many rows of a sheet say anything."""
    rows = (model or {}).get(sheet)
    return sum(1 for r in rows if _row_acts(r)) if isinstance(rows, list) else 0


def experimental_sheets(model: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    """``[(sheet, entry), ...]`` of the sheets of a model that belong to an experimental function and have rows, in the order of the register."""
    return [
        (sheet, entry)
        for entry in _entries()
        for sheet in (entry.get("sheets") or ())
        if isinstance(rows := (model or {}).get(sheet), list) and any(_row_acts(r) for r in rows)
    ]


def experimental_tool_names() -> frozenset[str]:
    """All MCP tool names marked experimental."""
    return frozenset(
        name
        for entry in _entries()
        for name in (entry.get("mcp_tools") or ())
    )


def experimental_study_ids() -> frozenset[str]:
    """All ``describe_studies`` ids marked experimental."""
    return frozenset(
        sid
        for entry in _entries()
        for sid in (entry.get("studies") or ())
    )


def parsed(value: Any) -> Any:
    """A JSON string read; any other value as it is; ``None`` when the text is not JSON."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return None


def option_is_on(key: str, value: Any) -> bool:
    """Whether a ``submit_solve`` option switches its function on.

    A block is on by its own ``enabled`` or that of one of its ``parts`` (``retirementConfig``). A block that has no such
    switch (``chainStage``, ``chainSettings``, ``riskPreference``) is on when it states anything; a ``...Config`` block
    without ``enabled`` is off, as the run reads it. Control switches change a run only when one of them is off.
    """
    if key == "controlSwitches" and not isinstance(value, bool):
        rules = parsed(value)
        rules = rules.get("rules") if isinstance(rules, dict) else rules
        return isinstance(rules, list) and any(isinstance(r, dict) and r.get("on") is False for r in rules)
    if not isinstance(value, dict):
        return bool(value)
    if value.get("enabled") is True:
        return True
    parts = value.get("parts")
    if isinstance(parts, dict) and any(isinstance(p, dict) and p.get("enabled") is True for p in parts.values()):
        return True
    return bool(value) and "enabled" not in value and not key.endswith("Config")


def enabled_experimental_options(options: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    """Return ``[(option_key, entry), ...]`` for experimental options enabled in ``options``."""
    if not isinstance(options, dict):
        return []
    found: list[tuple[str, dict[str, Any]]] = []
    for key, val in options.items():
        entry = entry_for_option(key)
        if entry is None:
            continue
        if option_is_on(key, val):
            found.append((key, entry))
    return found


def experimental_run_uses(options: dict[str, Any] | None, saved: dict[str, Any], model: dict[str, Any] | None = None) -> list[tuple[str, str, dict[str, Any]]]:
    """``[(kind, name, entry), ...]`` of the experimental functions a run would use.

    ``kind`` is ``"stated"`` (an option the run carries), ``"saved"`` (one it takes from the project's settings: a key the
    run states wins, even when it states it off), ``"sheet"`` (a sheet its ``modelOverrides`` change) or ``"rows"`` (a sheet of
    ``model`` that has rows).
    """
    stated = options if isinstance(options, dict) else {}
    # Stated as null, the control switches still come from the project; every other stated key wins.
    rest = {k: v for k, v in saved.items() if k not in stated or (k == "controlSwitches" and stated[k] is None)}
    uses = [("stated", key, entry) for key, entry in enabled_experimental_options(stated)]
    uses += [("saved", key, entry) for key, entry in enabled_experimental_options(rest)]
    overrides = stated.get("modelOverrides")
    sheets = {str(o.get("sheet")): None for o in overrides if isinstance(o, dict)} if isinstance(overrides, list) else {}
    for sheet in sheets:
        entry = entry_for_sheet(sheet)
        if entry is not None:
            uses.append(("sheet", sheet, entry))
    uses += [("rows", sheet, entry) for sheet, entry in experimental_sheets(model)]
    return uses


def switch_is_on(state: dict[str, Any] | None) -> bool:
    """Whether the project with this app state shows the experimental functions. Not stated, or not readable: no."""
    settings = parsed((state or {}).get(SETTINGS_KEY))
    return isinstance(settings, dict) and settings.get("showExperimental") is True


def function_refusal(entry_id: str) -> str:
    """The message for a function with a start of its own (the actor market) while the switch is off."""
    label = next(str(e.get("label") or entry_id) for e in _entries() if e.get("id") == entry_id)
    return f"{label} is an experimental function, and they are off in this project. Turn on Settings > Project defaults > Experimental functions to use it."


def run_refusal(uses: list[tuple[str, str, dict[str, Any]]]) -> str:
    """The one message for a run that uses experimental functions (:func:`experimental_run_uses`) while the switch is off."""
    order = [e.get("id") for e in _entries()]
    names: dict[str, set[str]] = {}
    labels = {str(e.get("id")): str(e.get("label") or e.get("id")) for _, _, e in uses}
    for kind, name, entry in uses:
        said_as = {"sheet": f"{name} changed by modelOverrides", "rows": f"sheet {name}"}.get(kind, name)
        names.setdefault(str(entry.get("id")), set()).add(said_as)
    if any(said & {"chainRun", "chainStage"} for said in names.values()):  # the settings of a chain belong to it
        names = {i: left for i, said in names.items() if (left := said - {"chainSettings"})}
    shown = "; ".join(f"{labels[i]} ({', '.join(sorted(names[i]))})" for i in sorted(names, key=order.index))
    kinds = {kind for kind, _, _ in uses}
    ways = ["switch them off in the run, or clear the saved option in the project"] if kinds - {"rows"} else []
    ways += ["remove the rows of the named sheets"] if "rows" in kinds else []
    return (
        f"The run uses experimental functions while they are off in this project: {shown}. Turn on Settings > Project defaults > Experimental "
        f"functions to run it, or leave them out: {'; '.join(ways)}."
    )
