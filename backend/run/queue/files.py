"""What the run queue keeps on disk: ``<data folder>/queue/<job id>/`` with the submitted payload, the item's meta and the
worker's outcome. The queue (:mod:`.queue`) and the child process that solves (:mod:`.worker`) both read and write it.

The submitted model is on disk, not in memory: large queued workbooks stay out of RAM and finished rows can be run again
until the user deletes them.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload
data_root = use("project_settings.data_root")

_QUEUE_DIR = data_root() / "queue"
_QUEUE_PAYLOAD = "payload.json"
_QUEUE_META = "meta.json"

# Written by the WORKER when a queue solve finishes ({status, runName, error,
# finishedAt}) — the disk-based completion signal that lets a solve survive a
# backend restart (the new process adopts it instead of marking the job lost).
_QUEUE_OUTCOME = "outcome.json"

# Server-wide queue settings (currently just the concurrency limit). Persisted at
# the queue root so a user's Queue-vs-Concurrency choice survives restarts.
_QUEUE_SETTINGS = "settings.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _payload_to_dict(payload: RunPayload) -> dict[str, Any]:
    """Return a JSON-serialisable dict for Pydantic v1 or v2."""
    if hasattr(payload, "model_dump"):
        return payload.model_dump(mode="json")  # type: ignore[attr-defined]
    return payload.dict()


def _queue_settings_path() -> Path:
    return _QUEUE_DIR / _QUEUE_SETTINGS


def _queue_item_dir(item_id: str) -> Path:
    return _QUEUE_DIR / item_id


def _queue_payload_path(item_id: str) -> Path:
    return _queue_item_dir(item_id) / _QUEUE_PAYLOAD


def _queue_meta_path(item_id: str) -> Path:
    return _queue_item_dir(item_id) / _QUEUE_META


def _queue_outcome_path(item_id: str) -> Path:
    return _queue_item_dir(item_id) / _QUEUE_OUTCOME


def _read_queue_outcome(item_id: str) -> dict[str, Any] | None:
    """The worker's on-disk completion record, or None if absent/unreadable."""
    path = _queue_outcome_path(item_id)
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _write_queue_payload(item_id: str, payload: RunPayload) -> Path:
    path = _queue_payload_path(item_id)
    _write_json_atomic(path, _payload_to_dict(payload))
    return path


def _read_queue_payload(path: Path) -> RunPayload:
    return RunPayload(**json.loads(path.read_text(encoding="utf-8")))
