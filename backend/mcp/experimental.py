"""Experimental-function registry and runtime guard for the MCP server.

Reads ``backend/data/config/experimental.json`` directly so this module never
imports ``backend.app`` (an enforced boundary of :mod:`backend.mcp`).

Behaviour:
* When ``showExperimental`` is ``false`` (default) in the working session's
  ``project_ragnarok_settings`` app state, experimental tools — and experimental
  ``submit_solve`` options / ``get_study_result`` studies — refuse cleanly with
  an actionable message pointing to Settings.
* When ``showExperimental`` is ``true``, the call runs normally and attaches an
  ``experimentalWarning`` notice so the agent and user know the feature is not
  yet user-confirmed.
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


def option_is_on(key: str, value: Any) -> bool:
    """Whether a ``submit_solve`` option switches its function on.

    A block is on by its own ``enabled`` or that of one of its ``parts`` (``retirementConfig``). A block that has no such
    switch (``chainStage``, ``chainSettings``, ``riskPreference``) is on when it states anything; a ``...Config`` block
    without ``enabled`` is off, as the run reads it.
    """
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


def _dedupe_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for entry in entries:
        eid = str(entry.get("id") or entry.get("label") or "")
        if eid not in seen:
            seen.add(eid)
            out.append(entry)
    return out


async def is_experimental_enabled(client: Any) -> bool:
    """Read ``showExperimental`` from the working session's app state (defaults to ``False``)."""
    try:
        resp = await client.get_app_state()
    except Exception:  # noqa: BLE001 — fail closed (disabled) if app state cannot be read
        return False
    state = resp.get("state") if isinstance(resp, dict) else None
    if not isinstance(state, dict):
        return False
    raw = state.get(SETTINGS_KEY)
    if not raw:
        return False
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return False
    return isinstance(parsed, dict) and parsed.get("showExperimental") is True


def disabled_response(
    *,
    tool: str,
    entries: list[dict[str, Any]],
    subject: str | None = None,
) -> dict[str, Any]:
    """Clear refusal returned when an experimental tool/option/study is called while disabled."""
    unique = _dedupe_entries(entries)
    labels = [str(e.get("label") or e.get("id")) for e in unique]
    what = subject or f"Tool '{tool}'"
    return {
        "status": "disabled",
        "experimental": True,
        "tool": tool,
        "features": labels,
        "detail": (
            f"{what} is experimental and currently disabled because Experimental functions "
            "are off in project Settings (showExperimental=false)."
        ),
        "howToEnable": (
            "Enable 'Experimental functions' in Settings → Project defaults (or set "
            "showExperimental=true in project_ragnarok_settings via set_app_state) to use it."
        ),
    }


def attach_warning(result: Any, entries: list[dict[str, Any]]) -> Any:
    """Attach a visible experimental warning to a successful tool response."""
    unique = _dedupe_entries(entries)
    labels = ", ".join(str(e.get("label") or e.get("id")) for e in unique)
    warning = (
        f"Experimental function ({labels}): not yet user-confirmed. "
        "Verify inputs and outputs before relying on results."
    )
    if isinstance(result, dict):
        return {**result, "experimental": True, "experimentalWarning": warning}
    if isinstance(result, str):
        return f"[EXPERIMENTAL WARNING] {warning}\n\n{result}"
    return result
