"""Experimental-function registry and runtime guard for the MCP server.

Reads ``backend/data/config/experimental.json`` directly so this module never
imports ``backend.app`` (an enforced boundary of :mod:`backend.mcp`).

Behaviour:
* When ``showExperimental`` is ``false`` (default) in the working session's
  ``project_ragnarok_settings`` app state, experimental tools — and experimental
  run options / ``get_study_result`` studies — refuse cleanly with an actionable
  message pointing to Settings. A run is checked for what it states, for what the
  project's saved settings add to it, and for the sheets its overrides change.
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

#: App-state keys a submitted run is completed from. Kept as text here because this module never imports the backend's
#: run code; ``test_mcp_experimental.py`` holds them equal to the originals.
CONTROLS_KEY = "ragnarok:session:controls"
RFNBO_KEY = "ragnarok:p2x:rfnbo"
CONTROL_SWITCHES_KEY = "ragnarok:control-panel:rules"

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


def _parsed(value: Any) -> Any:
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
        rules = _parsed(value)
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


def saved_run_options(state: dict[str, Any] | None) -> dict[str, Any]:
    """The registered run options the project's saved settings add to a run that does not state them.

    ``state`` is the project's app state. Later sources win, as when the server completes a run: the active scenario,
    the run controls, Settings > Advanced, then the RFNBO settings and the control switches. ``chainSettings`` is left
    out: it only acts in a chain or rolling run, and those are options of their own.
    """
    state = state or {}

    def block(key: str) -> dict[str, Any]:
        value = _parsed(state.get(key))
        return value if isinstance(value, dict) else {}

    controls, advanced = block(CONTROLS_KEY), block(SETTINGS_KEY).get("advancedSolve")
    live = controls.get("scenario")
    found: dict[str, Any] = {}
    for source in (live, controls, advanced):
        if isinstance(source, dict):
            found.update({k: v for k, v in source.items() if entry_for_option(k) is not None})
    if state.get(RFNBO_KEY):
        found["rfnboConfig"] = block(RFNBO_KEY)
    if state.get(CONTROL_SWITCHES_KEY):
        found["controlSwitches"] = _parsed(state[CONTROL_SWITCHES_KEY])
    found.pop("chainSettings", None)
    return found


def experimental_run_uses(options: dict[str, Any] | None, saved: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """``[(kind, name, entry), ...]`` of the experimental functions a run would use.

    ``kind`` is ``"stated"`` (an option the run carries), ``"saved"`` (one it takes from the project's settings: a key the
    run states wins, even when it states it off) or ``"sheet"`` (a sheet its ``modelOverrides`` change).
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
    return uses


def _off_value(key: str) -> Any:
    """What a run states to go without a saved option."""
    if key == "controlSwitches":
        return []
    if key == "riskPreference":
        return None
    return {"enabled": False} if key.endswith("Config") or key in ("iterativeExpansion", "twoStage") else False


def refused_run(tool: str, uses: list[tuple[str, str, dict[str, Any]]], where: str = "") -> dict[str, Any]:
    """The refusal of a run that would use experimental functions while they are off; ``where`` names the scenario or item."""
    names = {kind: list(dict.fromkeys(n for k, n, _ in uses if k == kind)) for kind in ("stated", "saved", "sheet")}
    parts = [f"{label} {', '.join(names[kind])}{tail}" for kind, label, tail in (
        ("stated", "Experimental run option(s)", ""),
        ("saved", "Experimental run option(s)", " saved in the project's settings"),
        ("sheet", "Experimental sheet(s)", " changed by modelOverrides"),
    ) if names[kind]]
    out = disabled_response(tool=tool, entries=[e for _, _, e in uses], subject=" and ".join(parts) + where)
    if names["saved"]:
        off = json.dumps({key: _off_value(key) for key in names["saved"]})
        out["savedOptions"] = names["saved"]
        out["detail"] += " Switch experimental functions on, or clear the saved option(s)."
        out["howToClear"] = (
            "Clear the option in the project (set_run_settings for a run mode or an Advanced option; set_app_state with null for "
            f"{RFNBO_KEY} or {CONTROL_SWITCHES_KEY}), or leave it out of this run only: options (options_patch for a scenario) = {off}."
        )
    return out


def _dedupe_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for entry in entries:
        eid = str(entry.get("id") or entry.get("label") or "")
        if eid not in seen:
            seen.add(eid)
            out.append(entry)
    return out


async def read_saved_run_options(client: Any) -> dict[str, Any]:
    """:func:`saved_run_options` of the open project. A failed read is raised: the run would start unchecked."""
    resp = await client.get_app_state()
    state = resp.get("state") if isinstance(resp, dict) else None
    return saved_run_options(state if isinstance(state, dict) else None)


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
