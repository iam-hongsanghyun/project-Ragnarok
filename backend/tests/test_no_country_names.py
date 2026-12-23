"""The core names no country's companies, plans or market bodies, not even as an example. Tests may; data sources that are
about one country (their folder, a recipe, a currency list) are data, not core."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WHERE = ("backend/app", "backend/pypsa", "backend/mcp", "frontend/Ragnarok_default/src")
KINDS = {".py", ".json", ".ts", ".tsx", ".css"}
NAMES = re.compile(r"\ud55c\uc804|\ud55c\uad6d|\uc804\ub825\uac70\ub798\uc18c|\ud55c\uc218\uc6d0|\ubc1c\uc804\uc790\ud68c\uc0ac|\uc804\uae30\ubcf8|\bKPX\b|KEPCO|KHNP|jeongibon|\bkorean?\b|\bKOR\b|\bKRW\b", re.IGNORECASE)
#: a data source or a list of the world's currencies
DATA = ("backend/app/model/importers/databases/kpg193", "backend/app/model/importers/starter_packs/recipes/", "frontend/Ragnarok_default/src/config/currencies.json")
#: the language, not the country; and the name of a data source in a comment
ABOUT = re.compile(r"English and Korean|Korean scenario names|KPG193")


def test_the_core_names_no_country() -> None:
    found = []
    for top in WHERE:
        for path in (ROOT / top).rglob("*"):
            name = path.relative_to(ROOT).as_posix()
            if path.suffix not in KINDS or name.startswith(DATA) or ".test." in name or "fixture" in name or "node_modules" in name:
                continue
            for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                if NAMES.search(line) and not ABOUT.search(line):
                    found.append(f"{name}:{i}: {line.strip()[:100]}")
    assert not found, "\n".join(found)
