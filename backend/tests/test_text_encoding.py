"""Files are read as UTF-8 whatever the machine's own code page is (Windows: cp1252, cp949)."""
from __future__ import annotations

import re

from backend.paths import REPO_ROOT
from backend.tests._layout import LAYOUT


def test_no_read_text_without_an_encoding() -> None:
    """``read_text()`` alone uses the machine's code page: the Data tab failed to open on Windows."""
    bad = [f"{p.relative_to(REPO_ROOT)}:{i}"
           for part in (*LAYOUT.read, "backend/mcp") for p in (REPO_ROOT / part).rglob("*.py")
           for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if re.search(r"\.read_text\(\)", line)]
    assert not bad, bad
