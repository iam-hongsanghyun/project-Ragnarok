"""The repository is in English: no Korean text in any tracked file but the user manual, nor inside a tracked archive
(the installable plugins). A user's own names in any script are data; a test or a table that needs one writes it as escapes."""

from __future__ import annotations

import io
import re
import subprocess
import zipfile
from collections.abc import Iterator

import pytest

from backend.paths import REPO_ROOT

ROOT = REPO_ROOT
KOREAN = re.compile("[\uac00-\ud7a3\u3131-\u318e]")
EXEMPT = {"docs/user-manual.md"}
# Compiled Vite output under build/ bundles third-party exceljs, which embeds
# ko-kr OOXML format tokens and the Malgun Gothic theme font XML in build/assets/index-*.js.
EXEMPT_PREFIXES = ("build/",)


def _lines_with_korean(name: str, data: bytes) -> Iterator[str]:
    if zipfile.is_zipfile(io.BytesIO(data)):  # .zip, .xlsx
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for member in archive.namelist():
                yield from _lines_with_korean(f"{name}!{member}", archive.read(member))
        return
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return  # not a text file
    for number, line in enumerate(text.split("\n"), start=1):
        if KOREAN.search(line):
            yield f"{name}:{number}: {line.strip()[:100]}"


def test_no_korean_text_in_the_repository() -> None:
    try:
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    found = [
        line
        for name in listed.decode("utf-8").split("\0")
        if name and name not in EXEMPT and not name.startswith(EXEMPT_PREFIXES) and (ROOT / name).is_file()
        for line in _lines_with_korean(name, (ROOT / name).read_bytes())
    ]
    assert not found, f"{len(found)} lines hold Korean text:\n" + "\n".join(found)
