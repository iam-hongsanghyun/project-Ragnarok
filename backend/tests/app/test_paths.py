"""The shared repository and backend folders (module map, step 0.1).

Code of the server must not find these by counting parent folders:
a file moved one folder deeper would get a wrong folder and no error.
"""
from __future__ import annotations

import re

from backend.paths import BACKEND_DIR, PART_FOLDERS, REPO_ROOT

#: Started by path or in an environment without the package ``backend``, so they cannot import ``backend.paths``. They do not move.
_STANDALONE = ("scripts", "physical_risk_worker")


def test_backend_dir_is_the_backend_package() -> None:
    assert (BACKEND_DIR / "__init__.py").is_file()
    assert (BACKEND_DIR / "app").is_dir()
    assert (BACKEND_DIR / "run" / "engine").is_dir()
    assert BACKEND_DIR.name == "backend"


def test_repo_root_holds_backend_and_docs() -> None:
    assert BACKEND_DIR.parent == REPO_ROOT
    assert (REPO_ROOT / "docs").is_dir()
    assert (REPO_ROOT / "frontend").is_dir()


def test_server_code_does_not_count_parent_folders() -> None:
    pattern = re.compile(r"__file__\)?.*\.parent(s\[|\.parent)")
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{n}"
        for path in sorted(BACKEND_DIR.rglob("*.py"))
        if path.relative_to(BACKEND_DIR).parts[0] not in _STANDALONE and path not in (BACKEND_DIR / "paths.py", BACKEND_DIR / "tests" / "conftest.py")
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert offenders == [], "use backend.paths.REPO_ROOT / BACKEND_DIR instead: " + ", ".join(offenders)


def test_paths_module_needs_only_the_standard_library() -> None:
    source = BACKEND_DIR.joinpath("paths.py").read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", source, re.M)
    assert set(imports) <= {"__future__", "pathlib"}


def test_every_part_folder_is_a_package() -> None:
    assert [name for name in PART_FOLDERS if not (BACKEND_DIR / name / "__init__.py").is_file()] == []
