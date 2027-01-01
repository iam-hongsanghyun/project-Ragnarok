"""Persistence and Import/Export of a Flow inside ``project.db`` ``_app_state``."""
from __future__ import annotations

import json
from typing import Any

from backend.app.hook_registry.table import use

from .schema import APP_STATE_KEY, FLOW_VERSION, FlowValidationError, default_flow, normalize_flow

model_store = use("session.model_store")


def load_flow(session_id: str) -> dict[str, Any]:
    """Read the session's stored Flow from ``_app_state``, or return the default starter Flow when none is stored.

    Raises:
        FlowValidationError: the stored Flow cannot be read. It is not replaced by the starter, as the next run would save that over it.
    """
    state = model_store.get_app_state(session_id) or {}
    raw = state.get(APP_STATE_KEY)
    if not raw:
        return default_flow()
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        return normalize_flow(parsed)
    except ValueError as exc:
        raise FlowValidationError(f"The Flow stored in this project cannot be read: {exc} Import or save another one to replace it.") from exc


def has_saved_flow(session_id: str) -> bool:
    """True when the session has an explicitly saved Flow in ``_app_state``."""
    state = model_store.get_app_state(session_id) or {}
    return bool(state.get(APP_STATE_KEY))


def save_flow(session_id: str, flow: dict[str, Any]) -> dict[str, Any]:
    """Validate and save ``flow`` into the session's ``_app_state`` (persisted in ``project.db``)."""
    clean = normalize_flow(flow)
    model_store.set_app_state(session_id, {APP_STATE_KEY: json.dumps(clean, ensure_ascii=False)}, replace=False)
    return clean


def export_flow_package(session_id: str, *, include_model: bool = False) -> dict[str, Any]:
    """Build a portable ``.flow.json`` package (template only, or self-contained with model)."""
    flow = load_flow(session_id)
    # Strip transient cache pointers on template exports so another user runs cleanly on their data.
    exported_flow = {
        **flow,
        "nodes": [
            {**n, "cache": n.get("cache", {}) if include_model else {}}
            for n in flow["nodes"]
        ],
    }
    pkg: dict[str, Any] = {
        "format": "ragnarok-flow",
        "version": FLOW_VERSION,
        "mode": "package" if include_model else "template",
        "flow": exported_flow,
    }
    if include_model:
        pkg["model"] = model_store.load_full_model(session_id) or {}
    return pkg


def import_flow_package(
    session_id: str,
    package: dict[str, Any],
    *,
    load_model: bool = False,
) -> dict[str, Any]:
    """Import a ``.flow.json`` package (or raw Flow object) into ``session_id``."""
    if not isinstance(package, dict):
        raise FlowValidationError("Imported Flow must be a JSON object.")
    raw_flow = package.get("flow") if "flow" in package and isinstance(package.get("flow"), dict) else package
    saved = save_flow(session_id, raw_flow)
    model_loaded = False
    if load_model and isinstance(package.get("model"), dict) and package["model"]:
        model_store.save_model(session_id, package["model"])
        model_loaded = True
    return {"flow": saved, "modelLoaded": model_loaded}
