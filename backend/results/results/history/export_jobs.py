"""Async export jobs.

Building a full-year workbook is CPU-bound and can take minutes. Doing it inside the download request blocks the event
loop and leaves the browser hanging on a pending download with no feedback (and risks proxy timeouts).

Instead: ``POST /api/exports`` kicks off a background build (run off-thread so the loop keeps serving), the client polls
``GET /api/exports/{id}`` for status, and ``GET /api/exports/{id}/download`` streams the finished file from disk and
deletes it afterwards. A TTL sweeper reaps artefacts the client never collected.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use

from . import run_store

data_root = use("project_settings.data_root")

_export_logger = logging.getLogger("pypsa_gui.exports")
_EXPORTS_DIR = data_root() / "exports"
_EXPORT_TTL_SECONDS = 30 * 60  # reap built-but-uncollected artefacts after 30 min
_EXPORT_PARTS = ("metadata", "model", "result")


@dataclass
class _ExportJob:
    id: str
    run_name: str
    kind: str  # 'xlsx' | 'package'
    parts: tuple[str, ...]  # for xlsx; ignored for package
    filename: str
    status: str = "pending"  # pending | running | ready | error
    error: str | None = None
    size: int = 0
    created_at: str = ""
    created_mono: float = 0.0
    file_path: Path | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "runName": self.run_name,
            "kind": self.kind,
            "parts": list(self.parts),
            "filename": self.filename,
            "status": self.status,
            "error": self.error,
            "size": self.size,
            "createdAt": self.created_at,
        }


_export_jobs: dict[str, _ExportJob] = {}


def _build_export_artifact(job: _ExportJob) -> None:
    """Build the export bytes and write them under the job's dir (off-thread)."""
    if job.kind == "package":
        data = run_store.run_to_package(job.run_name)
    else:
        data = run_store.run_to_xlsx(
            job.run_name,
            include_meta="metadata" in job.parts,
            include_model="model" in job.parts,
            include_result="result" in job.parts,
        )
    if data is None:
        raise RuntimeError("Stored run not found or produced no data.")
    out_dir = _EXPORTS_DIR / job.id
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / job.filename
    path.write_bytes(data)
    job.file_path = path
    job.size = len(data)


async def _run_export_job(job: _ExportJob) -> None:
    """Drive one export build to completion without blocking the event loop."""
    job.status = "running"
    try:
        await asyncio.to_thread(_build_export_artifact, job)
        job.status = "ready"
        _export_logger.info("Export %s ready: %s (%d bytes)", job.id, job.filename, job.size)
    except Exception as exc:  # noqa: BLE001 — surfaced to the client as a failed job
        job.status = "error"
        job.error = str(exc)
        _export_logger.exception("Export %s failed", job.id)


def _discard_export_job(job_id: str) -> None:
    """Remove a job from the registry and delete its on-disk artefact."""
    _export_jobs.pop(job_id, None)
    shutil.rmtree(_EXPORTS_DIR / job_id, ignore_errors=True)


async def _export_sweeper() -> None:
    """Reap export artefacts the client never downloaded (older than the TTL)."""
    # Clear anything left on disk from a previous backend process at startup.
    shutil.rmtree(_EXPORTS_DIR, ignore_errors=True)
    while True:
        try:
            now = time.monotonic()
            stale = [
                jid for jid, job in _export_jobs.items()
                if now - job.created_mono > _EXPORT_TTL_SECONDS
            ]
            for jid in stale:
                _export_logger.info("Reaping stale export %s", jid)
                _discard_export_job(jid)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _export_logger.exception("Export sweeper iteration failed")
        await asyncio.sleep(300)
