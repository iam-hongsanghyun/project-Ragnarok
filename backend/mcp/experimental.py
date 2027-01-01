"""Experimental-function registry and runtime guard for the MCP server.

The register, what counts as switched on and the message of a refused run are in
:mod:`backend.experimental`, which the app uses too; this module never imports
``backend.app`` (an enforced boundary of :mod:`backend.mcp`).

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
from typing import Any

from backend.experimental import (  # some are re-exported for the tools
    SETTINGS_KEY,
    enabled_experimental_options,
    entry_for_option,
    entry_for_sheet,
    entry_for_study,
    entry_for_tool,
    experimental_run_uses,
    experimental_sheets,
    experimental_study_ids,
    experimental_tool_names,
    load_experimental_config,
    option_is_on,
    parsed,
    run_refusal,
    switch_is_on,
)

__all__ = [
    "CONTROLS_KEY", "CONTROL_SWITCHES_KEY", "RFNBO_KEY", "SETTINGS_KEY", "attach_warning", "disabled_response", "enabled_experimental_options", "entry_for_option", "entry_for_sheet",
    "entry_for_study", "entry_for_tool", "experimental_run_uses", "experimental_sheets", "experimental_study_ids", "experimental_tool_names", "is_experimental_enabled",
    "load_experimental_config", "option_is_on", "read_saved_run_options", "refused_run", "saved_run_options",
]

#: App-state keys a submitted run is completed from. Kept as text here because this module never imports the backend's
#: run code; ``test_mcp_experimental.py`` holds them equal to the originals.
CONTROLS_KEY = "ragnarok:session:controls"
RFNBO_KEY = "ragnarok:p2x:rfnbo"
CONTROL_SWITCHES_KEY = "ragnarok:control-panel:rules"

def saved_run_options(state: dict[str, Any] | None) -> dict[str, Any]:
    """The registered run options the project's saved settings add to a run that does not state them.

    ``state`` is the project's app state. Later sources win, as when the server completes a run: the active scenario,
    the run controls, Settings > Advanced, then the RFNBO settings and the control switches. ``chainSettings`` is left
    out: it only acts in a chain or rolling run, and those are options of their own.
    """
    state = state or {}

    def block(key: str) -> dict[str, Any]:
        value = parsed(state.get(key))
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
        found["controlSwitches"] = parsed(state[CONTROL_SWITCHES_KEY])
    found.pop("chainSettings", None)
    return found


def _off_value(key: str) -> Any:
    """What a run states to go without a saved option."""
    if key == "controlSwitches":
        return []
    if key == "riskPreference":
        return None
    return {"enabled": False} if key.endswith("Config") or key in ("iterativeExpansion", "twoStage") else False


def refused_run(tool: str, uses: list[tuple[str, str, dict[str, Any]]], where: str = "") -> dict[str, Any]:
    """The refusal of a run that would use experimental functions while they are off; ``where`` names the scenario or item."""
    out = {**disabled_response(tool=tool, entries=[e for _, _, e in uses]), "detail": run_refusal(uses) + where}
    names = {"saved": list(dict.fromkeys(n for k, n, _ in uses if k == "saved"))}
    if names["saved"]:
        off = json.dumps({key: _off_value(key) for key in names["saved"]})
        out["savedOptions"] = names["saved"]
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
    return switch_is_on(state if isinstance(state, dict) else None)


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
