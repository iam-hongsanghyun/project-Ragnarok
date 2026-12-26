"""Tiny ``backend/.env`` loader (stdlib only; no python-dotenv dependency).

Called by ``backend/__init__.py``, which Python runs before any package below ``backend/``, so *before* any module
reads ``os.environ``: several settings are read at import time. A variable already present in the process environment
always wins, so a shell ``export`` or a launcher override beats the file.

Format: ``NAME=value`` per line; ``#`` comment lines and blank lines are ignored;
an optional leading ``export``; values may be wrapped in single or double quotes.
No interpolation, no multi-line values.
"""
from __future__ import annotations

import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent / ".env"

#: What pandas reads for ``future.infer_string`` when it is imported. ``backend/__init__.py`` sets it for this program only.
PANDAS_STRING_VAR = "PANDAS_FUTURE_INFER_STRING"


def parse_env_text(text: str) -> dict[str, str]:
    """Parse ``NAME=value`` lines into a dict (later lines override earlier ones)."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not name:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[name] = value
    return out


def load_env_file(path: Path | None = None) -> list[str]:
    """Load ``path`` (default ``backend/.env``) into ``os.environ``.

    Existing environment variables are never overwritten. Returns the names that
    were set (empty when the file is missing or unreadable).
    """
    target = path or ENV_FILE
    try:
        parsed = parse_env_text(target.read_text(encoding="utf-8"))
    except OSError:
        return []
    applied = [k for k, v in parsed.items() if k not in os.environ]
    for k in applied:
        os.environ[k] = parsed[k]
    return applied


def environ_for_other_python() -> dict[str, str]:
    """The environment for a program that runs in a Python environment of its own: it keeps the default of its own pandas."""
    return {name: value for name, value in os.environ.items() if name != PANDAS_STRING_VAR}
