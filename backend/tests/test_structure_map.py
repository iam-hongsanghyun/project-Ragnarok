"""``docs/structure-map.tsv`` plans the folder structure: one row for each file, and no two files at one place.

A file that is added, renamed or removed needs its row in the same commit.
"""
from __future__ import annotations

import subprocess
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = ("backend/app", "backend/pypsa", "backend/mcp", "backend/tests", "frontend/Ragnarok_default/src")
ACTIONS = {"move", "split", "merge", "stay"}


def rows() -> list[tuple[str, list[str], str]]:
    """Path today, targets, action."""
    lines = (ROOT / "docs/structure-map.tsv").read_text(encoding="utf-8").splitlines()[1:]
    return [(present, target.split(" | "), action) for present, target, action, _ in (line.split("\t") for line in lines)]


def test_every_tracked_file_has_one_row() -> None:
    listed = subprocess.run(["git", "ls-files", "-z", "--", *FOLDERS], cwd=ROOT, capture_output=True, check=False)
    if listed.returncode:
        pytest.skip("no git checkout here")
    tracked = {f for f in listed.stdout.decode("utf-8").split("\0") if f and (ROOT / f).exists()}
    count = Counter(present for present, _, _ in rows())
    assert sorted(f for f, n in count.items() if n > 1) == [], "more than one row"
    assert sorted(tracked - set(count)) == [], "files without a row"
    assert sorted(set(count) - tracked) == [], "rows without a file"


def test_no_two_files_go_to_one_place() -> None:
    """Capitals are ignored, as Windows does. A ``merge`` row joins the file another row puts there."""
    places = Counter(t.lower() for _, targets, action in rows() if action != "merge" for t in targets)
    assert sorted(t for t, n in places.items() if n > 1) == []
    assert [present for present, targets, action in rows() if action == "merge" and targets[0].lower() not in places] == []


def test_the_action_fits_the_target() -> None:
    for present, targets, action in rows():
        assert action in ACTIONS, present
        assert (len(targets) > 1) == (action == "split"), present
        assert (targets == [present]) == (action == "stay"), present
