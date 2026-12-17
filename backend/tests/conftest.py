"""Pytest configuration for backend tests.

Adds the repository root to ``sys.path`` so tests can ``from backend.app...``
and ``from backend.pypsa...``
when invoked from any working directory.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def pytest_configure(config: pytest.Config) -> None:
    """Register custom marks so ``-W error`` / strict-markers runs stay clean."""
    config.addinivalue_line(
        "markers", "integration: live network / external-service test, opt in with RAGNAROK_INTEGRATION=1"
    )
    config.addinivalue_line("markers", "model_s: the chain against one full solve on model S (some minutes); leave out with -m 'not model_s'")


@pytest.fixture(autouse=True)
def _pin_climada_worker_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the CLIMADA worker off in tests by default (runs are then refused).

    Worker selection defaults to ``auto`` (use the real CLIMADA conda worker
    when ``.climada-env`` exists). Once that env is built on a dev/CI machine,
    every physical-run test would otherwise spawn the real worker — minutes of
    compute + network downloads — making the suite slow and flaky. Pin it off
    here; the worker-seam tests re-enable it with their own ``monkeypatch.setenv``
    and tests that read results use :mod:`backend.tests._fake_climada`.
    """
    if not os.environ.get("RAGNAROK_CLIMADA_WORKER_TEST_REAL"):
        monkeypatch.setenv("RAGNAROK_CLIMADA_WORKER", "off")

@pytest.fixture(autouse=True)
def _pandapower_autosetup_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never build the pandapower venv as a side effect of a test.

    The first pandapower import starts a background pip build when the environment is
    absent. Tests must not do that; the setup-state tests opt back in explicitly.
    """
    monkeypatch.setenv("RAGNAROK_PANDAPOWER_AUTOSETUP", "off")


@pytest.fixture(autouse=True)
def _isolated_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the session mutation journal out of the repo during tests.

    The journal wraps the ``model_store`` facade at app import (main.py), so ANY
    test that saves or patches a session would otherwise append entries and undo
    snapshots under ``backend/data/journal/``. Point it at the test's tmp dir;
    journal-specific tests override with their own env as needed.
    """
    monkeypatch.setenv("RAGNAROK_JOURNAL_DIR", str(tmp_path / "_journal"))


@pytest.fixture(autouse=True)
def _isolated_backend_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep test apps out of the machine's backend registry (``~/.ragnarok``).

    A ``TestClient`` that runs the app's lifespan announces a backend; written to the real registry it would show
    up in the browser's Settings -> Sessions as a backend that is not there.
    """
    monkeypatch.setenv("RAGNAROK_REGISTRY_DIR", str(tmp_path / "_registry" / "backends"))
