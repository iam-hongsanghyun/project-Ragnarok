"""backend/.env loader + .env.example parity (WA1)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

import pytest

from backend.env_file import environ_for_other_python, load_env_file, parse_env_text
from backend.paths import BACKEND_DIR, REPO_ROOT
from backend.tests._layout import LAYOUT

_BACKEND = BACKEND_DIR
# Quoted upper-case RAGNAROK_* / CLIMATERISK_* literals that are not env settings.
_NOT_SETTINGS = {
    "RAGNAROK_SECRET_",  # prefix; documented via the concrete RAGNAROK_SECRET_<NAME> example
    "RAGNAROK_AUTOSTART_FAILED",  # stderr marker, not a setting
    "RAGNAROK_P2X",  # workbook sheet name of the P2X chain registry, not an env var
    "RAGNAROK_PLANTS",  # workbook sheet name of the Build plant registry, not an env var
}


def test_parse_env_text_handles_comments_quotes_export() -> None:
    parsed = parse_env_text(
        "# c\n\nA=1\nexport B = two words \nC=\"q v\"\nD='s'\nbad line\n=x\nE=a=b\n"
    )
    assert parsed == {"A": "1", "B": "two words", "C": "q v", "D": "s", "E": "a=b"}


def test_load_env_file_sets_missing_and_keeps_existing(tmp_path, monkeypatch) -> None:
    f = tmp_path / ".env"
    f.write_text("WA1_NEW=file\nWA1_KEEP=file\n", encoding="utf-8")
    monkeypatch.delenv("WA1_NEW", raising=False)
    monkeypatch.setenv("WA1_KEEP", "shell")
    applied = load_env_file(f)
    try:
        assert applied == ["WA1_NEW"]
        assert os.environ["WA1_NEW"] == "file"
        assert os.environ["WA1_KEEP"] == "shell"
    finally:
        os.environ.pop("WA1_NEW", None)


def test_load_env_file_missing_file_is_noop(tmp_path) -> None:
    assert load_env_file(tmp_path / "absent.env") == []


@pytest.mark.parametrize("first", ["", "import pandas\n"], ids=["pandas after", "pandas before"])
@pytest.mark.parametrize("package", ["backend.zz_part.feature", "backend.app"])
def test_env_file_and_pandas_option_come_first_whatever_is_imported(tmp_path, package: str, first: str) -> None:
    """A part has no line for it: ``backend/__init__.py`` runs before every package below it."""
    for name in ("__init__.py", "env_file.py", "app/__init__.py", "app/_pandas_compat.py"):
        (tmp_path / "backend" / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(BACKEND_DIR / name, tmp_path / "backend" / name)
    (tmp_path / "backend/.env").write_text("ZZ_FROM_FILE=file\nZZ_FROM_SHELL=file\n", encoding="utf-8")
    probe = "import os, pandas\nSEEN = os.environ['ZZ_FROM_FILE'], os.environ['ZZ_FROM_SHELL'], str(pandas.Series(['a']).dtype)\n"
    (tmp_path / "backend/zz_part/feature").mkdir(parents=True)
    (tmp_path / "backend/zz_part/__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "backend/zz_part/feature/__init__.py").write_text(probe, encoding="utf-8")
    code = f"{first}import {package}\nfrom backend.zz_part.feature import SEEN\nprint(*SEEN)"
    env = {k: v for k, v in os.environ.items() if k not in ("ZZ_FROM_FILE", "PANDAS_FUTURE_INFER_STRING")} | {"ZZ_FROM_SHELL": "shell"}
    out = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    assert out.stdout.split() == ["file", "shell", "object"], out.stderr


def test_a_program_in_another_python_environment_does_not_get_the_pandas_option(monkeypatch) -> None:
    from backend.results.analysis.climate_risk import worker

    monkeypatch.setenv("PANDAS_FUTURE_INFER_STRING", "0")
    for env in (environ_for_other_python(), worker._worker_env()):
        assert "PANDAS_FUTURE_INFER_STRING" not in env and "PATH" in env


def test_the_light_mcp_install_gets_no_pandas_from_the_package() -> None:
    code = "import sys, backend.paths, backend.env_file\nprint([m for m in ('pandas', 'numpy', 'backend.app') if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert out.stdout.strip() == "[]", out.stderr


def test_every_env_var_the_backend_reads_is_in_env_example() -> None:
    example = (_BACKEND / ".env.example").read_text(encoding="utf-8")
    documented = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", example, flags=re.MULTILINE))
    read: set[str] = set()
    for sub in (*LAYOUT.read, "backend/mcp", "backend/physical_risk_worker"):
        for py in (REPO_ROOT / sub).rglob("*.py"):
            read |= set(re.findall(r"[\"']((?:RAGNAROK|CLIMATERISK)_[A-Z0-9_]+)[\"']", py.read_text(encoding="utf-8")))
    read -= _NOT_SETTINGS
    missing = sorted(read - documented)
    assert not missing, f"read by code but absent from backend/.env.example: {missing}"
    # The reverse: documented settings must be read somewhere (no dead knobs).
    dead = sorted(n for n in documented - read if n != "RAGNAROK_SECRET_EIA_KEY" and not n.startswith("RAGNAROK_SECRET_"))
    assert not dead, f"documented in backend/.env.example but never read: {dead}"
