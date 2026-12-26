"""The app of the interaction tests: one data folder, one app and one upload of the base model for all files of a run.

The app reads where its data is once, when it is imported, so the folder is set here and nowhere else. A file takes :func:`part`, makes its sessions as copies of
``base`` and leaves ``base`` as it is.
"""
from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from backend.tests import _base_model as base
from backend.tests import _function_check as check


@pytest.fixture(scope="package")
def part(tmp_path_factory: pytest.TempPathFactory) -> Iterator[check.Part]:
    """The app with its data, journal and registry below one folder and the base model put in as ``base``. All that is changed for it is put back afterwards."""
    from backend.app.project_settings.data_root import data_root

    folder: Path = tmp_path_factory.mktemp("interaction")
    before = data_root()
    with pytest.MonkeyPatch.context() as patch:
        for name, value in (check.own(folder) | {"RAGNAROK_MCP_AUTONOMY": "auto"}).items():
            patch.setenv(name, value)
        from backend.app.main import app
        from backend.mcp import server

        (folder / "files").mkdir()
        patch.setattr(server, "_FILE_DIR", folder / "files")
        for module in [m for name, m in list(sys.modules.items()) if name.startswith("backend.")]:
            for name, value in list(vars(module).items()):
                if not isinstance(value, Path):
                    continue
                if name in ("SECRETS_PATH", "ENV_FILE"):
                    patch.setattr(module, name, value)  # remembered: Part gives them a file of its own
                elif name.isupper() and name != "EXAMPLES_DIR" and value.is_relative_to(before):  # imported by a test outside this folder
                    patch.setattr(module, name, folder / "data" / value.relative_to(before))
        patch.setattr(check.Guard, "install", lambda *_: None)  # it holds for the whole process; backend/tests/conftest.py keeps real servers away
        patch.setattr(app, "middleware_stack", None)  # an app that has answered before takes no middleware
        patch.setattr(app, "user_middleware", list(app.user_middleware))
        made = check.Part("interaction", folder)
        base.load_once(made)
        yield made
        print("\ncounts:", dict(made.counts))


@pytest.fixture(autouse=True)
def _isolated_journal(part: check.Part, monkeypatch: pytest.MonkeyPatch) -> None:
    """The journal stays beside the sessions, not in a folder of each test: a copy of a session takes its journal along."""
    monkeypatch.setenv("RAGNAROK_JOURNAL_DIR", str(part.folder / "journal"))


@pytest.fixture(autouse=True)
def _isolated_backend_registry() -> None:
    """The registry is set with the folder of the run."""
