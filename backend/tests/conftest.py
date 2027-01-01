"""Pytest configuration for backend tests.

Adds the repository root to ``sys.path`` so tests can ``from backend.app...``
and ``from backend.run.engine...``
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

#: Ports of the server and the MCP server a user works in; no test may call them.
_USER_PORTS = (8000, 8765)
#: The default address of the MCP client for the whole test session: nothing listens there.
_CLOSED_PORT = 9
os.environ["RAGNAROK_API_BASE"] = f"http://127.0.0.1:{_CLOSED_PORT}"


def pytest_configure(config: pytest.Config) -> None:
    """Register custom marks so ``-W error`` / strict-markers runs stay clean."""
    config.addinivalue_line(
        "markers", "integration: live network / external-service test, opt in with RAGNAROK_INTEGRATION=1"
    )
    config.addinivalue_line("markers", "switch_not_stated: the switch of the experimental functions as the app reads it when a project does not state it")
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
def _experimental_functions_on(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project of a test that says nothing about the switch of the experimental functions has it on.

    In the app a switch that is not stated is off, and a run with an experimental function is refused. A test of the switch states it in the
    project's settings; one that checks what "not stated" means takes the mark ``switch_not_stated``.
    """
    if request.node.get_closest_marker("switch_not_stated"):
        return
    from backend import experimental
    from backend.run.flow import routes as flow_routes
    from backend.run.queue.options import experimental_use

    def on_unless_stated(state: dict[str, object] | None) -> bool:
        settings = experimental.parsed((state or {}).get(experimental.SETTINGS_KEY))
        return experimental.switch_is_on(state) or not (isinstance(settings, dict) and "showExperimental" in settings)

    monkeypatch.setattr(experimental_use, "switch_is_on", on_unless_stated)
    monkeypatch.setattr(flow_routes, "switch_is_on", on_unless_stated)


@pytest.fixture(autouse=True)
def _pandapower_autosetup_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never build the pandapower venv as a side effect of a test.

    The first pandapower import starts a background pip build when the environment is
    absent. Tests must not do that; the setup-state tests opt back in explicitly.
    """
    monkeypatch.setenv("RAGNAROK_PANDAPOWER_AUTOSETUP", "off")


@pytest.fixture(autouse=True)
def _no_real_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test whose MCP client would call a server the test did not start fails at once.

    Without a client of its own, a tool would reach the server a user works in and change that user's project. The
    failure is raised where the request leaves, so no tool can turn it into an error text. A stand-in client, the app
    called in the process (``ASGITransport``) and a server the test started on a port of its own all work as before.
    """
    import httpx

    send = httpx.AsyncHTTPTransport.handle_async_request

    async def guarded(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        if request.url.port in (_CLOSED_PORT, *_USER_PORTS):
            pytest.fail(f"This test would call a real server: {request.method} {request.url}. Give the MCP tools a client: "
                        "monkeypatch.setattr(server, \"_client\", ...).")
        return await send(self, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", guarded)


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
