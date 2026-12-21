"""The shared repository and backend folders (module map, step 0.1).

Code under ``backend/app`` must not find these by counting parent folders:
a file moved one folder deeper would get a wrong folder and no error.
"""
from __future__ import annotations

import re
from pathlib import Path

from backend.paths import BACKEND_DIR, REPO_ROOT

_APP_DIR = BACKEND_DIR / "app"


def test_backend_dir_is_the_backend_package() -> None:
    assert (BACKEND_DIR / "__init__.py").is_file()
    assert (BACKEND_DIR / "app").is_dir()
    assert (BACKEND_DIR / "pypsa").is_dir()
    assert BACKEND_DIR.name == "backend"


def test_repo_root_holds_backend_and_docs() -> None:
    assert BACKEND_DIR.parent == REPO_ROOT
    assert (REPO_ROOT / "docs").is_dir()
    assert (REPO_ROOT / "frontend").is_dir()


def test_app_code_does_not_count_parent_folders() -> None:
    pattern = re.compile(r"__file__\)\.resolve\(\)\.parents\[|__file__\)\.parents\[")
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{n}"
        for path in sorted(_APP_DIR.rglob("*.py"))
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert offenders == [], "use backend.paths.REPO_ROOT / BACKEND_DIR instead: " + ", ".join(offenders)


def test_paths_module_needs_only_the_standard_library() -> None:
    source = Path(__file__).resolve().parents[1].joinpath("paths.py").read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", source, re.M)
    assert set(imports) <= {"__future__", "pathlib"}
