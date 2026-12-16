"""Files are read as UTF-8 whatever the machine's own code page is (Windows: cp1252, cp949)."""
from __future__ import annotations

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def test_no_read_text_without_an_encoding() -> None:
    """``read_text()`` alone uses the machine's code page: the Data tab failed to open on Windows."""
    bad = [f"{p.relative_to(BACKEND)}:{i}"
           for part in ("app", "mcp", "pypsa") for p in (BACKEND / part).rglob("*.py")
           for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if re.search(r"\.read_text\(\)", line)]
    assert not bad, bad
